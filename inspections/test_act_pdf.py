from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from reportlab.platypus import Paragraph

from datetime import date, datetime
from django.utils import timezone

from core.models import ConstructionObject, District, Organization, Permit
from .act_pdf import APPEAL_URL, PARTIES, qr_drawing, registry_url, render_act, render_preventive_visit, render_protocol
from .models import Inspection, InspectionForm, InspectionParticipant, PreventiveMeasure, Violation


class ActPdfTests(TestCase):
    def setUp(self):
        self.act = Inspection.objects.create(number=7, form=InspectionForm.ONSITE,
                                             text="Данные <объекта> & сведения", erknm_code="12345678")
        self.customer = InspectionParticipant.objects.create(
            inspection=self.act, role="customer", seq=10, act_number="7-З", erknm_code="87654321")
        self.url = reverse("admin:inspections_inspection_act_pdf", args=(self.act.pk, "customer"))

    def test_admin_requires_permissions_for_inspection_and_violations(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        user = get_user_model().objects.create_user("reviewer", is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename="view_inspection"))
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        user.user_permissions.add(Permission.objects.get(codename="view_violation"))
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertIn("customer.pdf", response["Content-Disposition"])
        self.assertEqual(self.client.get(reverse("admin:inspections_inspection_act_pdf",
                                                 args=(self.act.pk, "unknown"))).status_code, 404)

    def test_documentary_print_filters_violations_and_uses_party_registry_code(self):
        self.act.form = InspectionForm.DOCUMENTARY
        violations = [
            Violation(violator="зак", text="Требование заказчика"),
            Violation(violator="застр", text="Требование застройщика"),
            Violation(violator="", text="Неопределённая организация"),
            Violation(violator="зак", text="", normative_doc_text="Пустая строка Access"),
        ]
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            result = render_act(self.act, PARTIES[1], violations)
        text = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertTrue(result.startswith(b"%PDF-"))
        self.assertIn("ДОКУМЕНТАРНОЙ", text)
        self.assertIn("Требование заказчика", text)
        self.assertNotIn("Требование застройщика", text)
        self.assertNotIn("Неопределённая организация", text)
        self.assertNotIn("Пустая строка Access", text)
        self.assertIn("требуют сверки: 1", text)
        self.assertIn("public-knm/87654321", text)
        self.assertIn("Данные &lt;объекта&gt; &amp; сведения", text)

    def test_qr_does_not_use_an_unverified_url(self):
        self.act.erknm_code = ""
        self.act.qr_code = "https://example.test/card"
        self.assertEqual(registry_url(self.act, PARTIES[0]), "")

    def test_act_uses_postal_address_and_includes_appeal_notice(self):
        self.customer.organization = Organization.objects.create(
            short_name="Заказчик", postal_code="398600", postal_address="г. Липецк, ул. Ленина, 1",
            legal_address="МИФНС №6 Липецкой области",
        )
        self.customer.save(update_fields=["organization"])

        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph, \
                patch("inspections.act_pdf.qr_drawing", wraps=qr_drawing) as draw_qr:
            render_act(self.act, PARTIES[1], [])

        body = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertIn("398600, г. Липецк, ул. Ленина, 1", body)
        self.assertNotIn("МИФНС", body)
        self.assertIn("Порядок обжалования", body)
        self.assertIn(f'href="{APPEAL_URL}"', body)
        self.assertEqual([call.args[0] for call in draw_qr.call_args_list], [
            "https://proverki.gov.ru/portal/public-knm/87654321", APPEAL_URL,
        ])

    def test_representatives_match_the_access_party(self):
        for seq, name in ((1, "Представитель заказчика"), (5, "Представитель застройщика")):
            InspectionParticipant.objects.create(inspection=self.act, seq=seq, role="present", full_name=name)
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            render_act(self.act, PARTIES[1], [])
        body = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertIn("Представитель заказчика", body)
        self.assertNotIn("Представитель застройщика", body)

    def test_protocol_uses_second_inspection_dates_and_results(self):
        self.act.legacy_extra = {
            "НомПротОсмотр": "П-1", "НомПротОсмотр2": "П-2",
            "ДатНачОсмотр": "2025-01-01 09:00:00", "ДатОкончОсмотр": "2025-01-01 11:00:00",
            "ДатНачОсмотр2": "2025-01-02 09:00:00", "ДатаОкончОсмотр2": "2025-01-02 11:00:00",
        }
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            render_protocol(self.act)
        body = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertIn("ПРОТОКОЛ ОСМОТРА № П-2", body)
        self.assertIn("02.01.2025 11:00", body)
        self.assertNotIn("01.01.2025 11:00", body)
        self.assertIn("Дата и время составления: 02.01.2025 11:00", body)

    def test_documentary_result_uses_latest_filled_permit_details(self):
        obj = ConstructionObject.objects.create(district=District.objects.create(name="Район"), name="Объект")
        Permit.objects.create(object=obj, seq=1, number="РС-1", issue_date=date(2022, 3, 21),
                              valid_until=date(2024, 9, 21))
        Permit.objects.create(object=obj, seq=2, number="РС-2", issue_date=date(2022, 8, 2),
                              valid_until=date(2025, 4, 24), extended_until=date(2025, 8, 1))
        Permit.objects.create(object=obj, seq=3, issued_by="Орган без новых реквизитов")
        self.act.object = obj
        self.act.form = InspectionForm.DOCUMENTARY
        self.act.legacy_extra = {"ПредстИспДок": "Да"}
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            render_act(self.act, PARTIES[0], [])
        body = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertIn("ДОКУМЕНТАРНОЙ ВНЕПЛАНОВОЙ", body)
        self.assertIn("Разрешение на строительство № РС-2", body)
        self.assertIn("от 02.08.2022", body)
        self.assertIn("Срок действия до 01.08.2025", body)
        self.assertIn("представлена производственная и исполнительная документация", body)
        self.assertNotIn("РС-1", body)

    def test_protocol_includes_date_and_signature_for_each_representative(self):
        InspectionParticipant.objects.create(inspection=self.act, seq=5, role="present", full_name="Представитель")
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            render_protocol(self.act)
        body = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertIn("Представитель<br/>Дата __________     Подпись", body)

    def test_mandatory_visit_includes_permit_and_documentation_mark(self):
        obj = ConstructionObject.objects.create(district=District.objects.create(name="Район"), name="Объект")
        Permit.objects.create(object=obj, number="РС-ОПВ", issue_date=date(2024, 1, 15))
        self.act.object = obj
        self.act.legacy_extra = {
            "ОснованиеОбПрофВиз": "Основание", "ПредстИспДок": "Да",
            "НомПротОсмотр": "П-Осмотр", "ПрилПротОпрос": "Приложение к протоколу",
        }
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            render_act(self.act, PARTIES[0], [], variant="mandatory")
        body = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertIn("В ходе обязательного профилактического визита представлена", body)
        self.assertIn("Разрешение на строительство № РС-ОПВ", body)
        self.assertIn("от 15.01.2024", body)
        self.assertIn("10. Проверочные листы", body)
        self.assertNotIn("Протоколы, заполненные при визите", body)
        self.assertNotIn("Приложение к протоколу", body)
        self.assertIn("Порядок обжалования", body)
        self.assertIn(f'href="{APPEAL_URL}"', body)

    def test_mandatory_visit_prints_contractor_function_and_agreement(self):
        self.customer.organization = Organization.objects.create(short_name="Техзаказчик")
        self.customer.save(update_fields=["organization"])
        self.act.act_date = timezone.make_aware(datetime(2026, 1, 21, 11))
        self.act.legacy_extra = {
            "ОснованиеОбПрофВиз": "Основание", "ДеятЗак": "Технический заказчик", "ДоговорЗак": "№ 1 от 01.06.2021",
        }
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            render_act(self.act, PARTIES[1], [], variant="mandatory")
        body = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertIn("Дата составления: 21.01.2026 11:00", body)
        self.assertIn("Техзаказчик осуществляет функцию технического заказчика на основании договора № 1 от 01.06.2021", body)

    def test_preventive_visit_place_matches_access_query_and_preserves_entered_place(self):
        obj = ConstructionObject.objects.create(
            district=District.objects.create(name="Район"), name="Объект", address="Адрес объекта")
        measure = PreventiveMeasure(object=obj, form="ВКС")
        for form, place, expected in [
            ("ВКС", "", "г.Липецк, ул. Доватора, 12Б"),
            ("профилактическая беседа по месту осуществления деятельности контролируемого лица", "", "Адрес объекта"),
            ("ВКС", "Уточнённый адрес", "Уточнённый адрес"),
        ]:
            with self.subTest(form=form, place=place):
                measure.form, measure.place = form, place
                with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
                    render_preventive_visit(measure)
                body = " ".join(call.args[0] for call in paragraph.call_args_list)
                self.assertIn(f"Место проведения профилактического визита: {expected}", body)

    def test_legacy_act_prints_compilation_time_and_journal_marks(self):
        self.act.date_end = timezone.make_aware(datetime(2025, 4, 1, 10))
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            render_act(self.act, PARTIES[0], [], variant="legacy")
        body = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertIn("Дата составления: 01.04.2025 10:00", body)
        self.assertIn("Отметка о внесении записи", body)
        self.assertIn("Отметка об отсутствии журнала", body)

    def test_print_forms_open_from_admin_when_required_data_is_available(self):
        self.client.force_login(get_user_model().objects.create_superuser("admin"))
        mandatory = reverse("admin:inspections_inspection_variant_pdf", args=(self.act.pk, "mandatory", "customer"))
        protocol = reverse("admin:inspections_inspection_protocol_pdf", args=(self.act.pk,))
        self.assertEqual(self.client.get(mandatory).status_code, 404)
        self.assertEqual(self.client.get(protocol).status_code, 404)
        self.act.legacy_extra = {"ОснованиеОбПрофВиз": "Решение № 1", "НомПротОсмотр": "П-2"}
        self.act.save(update_fields=["legacy_extra"])
        measure = PreventiveMeasure.objects.create(act_no="ПВ-1", qr_code="12345678")
        for url in (
            mandatory, protocol,
            reverse("admin:inspections_inspection_variant_pdf", args=(self.act.pk, "legacy", "customer")),
            reverse("admin:inspections_preventivemeasure_pdf", args=(measure.pk,)),
        ):
            with self.subTest(url=url):
                self.assertTrue(self.client.get(url).content.startswith(b"%PDF-"))
