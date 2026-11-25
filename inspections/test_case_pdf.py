from datetime import date, datetime, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from reportlab.platypus import Image, Paragraph, Table
from .case_pdf import add_violation_table

from core.models import ConstructionObject, District, Inspector
from .act_pdf import PrintDocument
from .case_pdf import (CASE_PRINT_FORMS, case_print_options, case_violations, protocol_date, render_case_document,
                       decision_details, render_case_prescription, render_case_protocol, render_resolution_record)
from .models import AdminCase, Inspection, MandatoryRequirement, Violation


def story_text(items):
    for item in items:
        if isinstance(item, Paragraph):
            yield item.getPlainText()
        elif isinstance(item, Table):
            for row in item._cellvalues:
                for cell in row:
                    yield from story_text(cell if isinstance(cell, (list, tuple)) else [cell])
        elif hasattr(item, "_content"):
            yield from story_text(item._content)


class CaseDocumentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("case-print", is_staff=True)
        cls.inspector = Inspector.objects.create(full_name="Иванов Иван Иванович", name_dative="Ивановым Иваном Ивановичем",
            position="Инспектор", position_dative="инспектором", name_with_initials="И.И. Иванов")
        cls.obj = ConstructionObject.objects.create(name="Текущее название объекта", address="Текущий адрес",
            district=District.objects.create(name="Район"), case_number="02-4/1", work_type_raw="строительство")
        cls.act = Inspection.objects.create(object=cls.obj, number=7, order="Приказ застройщика",
            date_start=timezone.make_aware(datetime(2025, 1, 10, 9)),
            date_end=timezone.make_aware(datetime(2025, 1, 12, 14)),
            legacy_extra={"ПриказПод": "Приказ подрядчика", "НомерАктаПод": "7-П"})
        cls.case = AdminCase.objects.create(inspection=cls.act, inspector=cls.inspector, person_type="Ю",
            protocol_no="19", protocol_date=date(2025, 1, 12), prescription_no="1", prescription_date=date(2025, 1, 12),
            prescription_deadline=date(2025, 2, 12), resolution_no="27", resolution_date=date(2025, 2, 20),
            punishment="warning", fine=0, legal_entity="Полное имя юридического лица", article_koap="ч.1 ст.9.4",
            official="Директор", legacy_source="main", legacy_key='["71","Иванов"]',
            legacy_extra={"ВидН": "Под", "ДатПроток": "2025-01-12 11:15:00", "Объект": "Исходное название объекта",
                "АдресОбъекта": "Исходный адрес объекта", "ЮрЛицоДатПод": 'ООО "Адресат"',
                "ОтвПредставит": "Представитель", "НомДатаИзвещПротокол": "Извещение 123 от 10.01.2025"})
        cls.requirement = MandatoryRequirement.objects.create(code="Т-1", name="Обязательное требование", law="Закон о требовании")
        cls.issue = Violation.objects.create(inspection=cls.act, seq_no=1, violator="Под", article_koap="ч.1 ст.9.4",
            text="Нарушение подрядчика", place="Первый этаж", wording="Формулировка нарушения", requirement=cls.requirement,
            deadline=date(2025, 2, 10), fixed_date=date(2025, 2, 9), measures="Меры и дополнение",
            legacy_source="main", legacy_extra={"Меры": "Исходные меры", "Меры1": "Дополнение мер",
                "НаимНормДок": "Название нормы", "НормДок": "СП-1"}, clause="п. 2", tech_regulation_ref="ТР-1")
        cls.other_article = Violation.objects.create(inspection=cls.act, seq_no=2, violator="Под", article_koap="ч.6 ст.19.5",
            text="Другая статья", measures="Меры по другой статье")
        cls.other_party = Violation.objects.create(inspection=cls.act, seq_no=3, violator="зак", article_koap="ч.1 ст.9.4",
            text="Чужое нарушение", measures="Меры заказчика")

    def text(self, renderer, case=None):
        with patch.object(PrintDocument, "build", lambda pdf: "\n".join(story_text(pdf.story))):
            return renderer(case or self.case)

    def grant(self, *names):
        self.user.user_permissions.add(*Permission.objects.filter(codename__in=names))

    def test_sql_filters_differ_for_protocol_and_prescription(self):
        self.assertEqual([v.pk for v in case_violations(self.case)], [self.issue.pk])
        self.assertEqual([v.pk for v in case_violations(self.case, prescription=True)],
                         [self.issue.pk, self.other_article.pk])
        self.case.article_koap = ""
        self.assertEqual(case_violations(self.case), [])

    def test_prescription_requires_original_measures_not_measures1(self):
        Violation.objects.create(inspection=self.act, violator="Под", text="Только дополнительные меры", legacy_source="main",
            measures="Дополнение", legacy_extra={"Меры": None, "Меры1": "Дополнение"})
        blank = Violation.objects.create(inspection=self.act, violator="Под", text="Пустая строка мер", legacy_source="main",
                                        legacy_extra={"Меры": ""})
        self.assertEqual({v.pk for v in case_violations(self.case, prescription=True)},
                         {self.issue.pk, self.other_article.pk, blank.pk})

    def test_new_cases_use_selected_respondent_and_article(self):
        self.case.legacy_source = ""; self.case.legacy_extra = {}; self.case.respondent_role = "customer"
        self.assertEqual([v.pk for v in case_violations(self.case)], [self.other_party.pk])
        self.case.respondent_role = ""
        self.assertEqual(case_violations(self.case), [])

    def test_unknown_legacy_role_does_not_infer_an_order(self):
        self.case.legacy_extra["ВидН"] = "Подрядчик"
        self.assertEqual(decision_details(self.case), ("", ""))

    def test_order_number_sign_is_not_duplicated(self):
        self.act.legacy_extra["ПриказПод"] = "№123 от 02.01.2025"
        self.act.save()
        self.case.refresh_from_db()
        for renderer in (render_case_protocol, render_case_prescription):
            text = self.text(renderer)
            self.assertIn("№123 от 02.01.2025", text)
            self.assertNotIn("№ №", text)

    def test_workplace_edits_print_role_and_time_without_changing_original(self):
        self.grant("view_admincase", "change_admincase", "view_inspection")
        self.client.force_login(self.user)
        response = self.client.post(reverse("workplace:case_edit", args=(self.case.pk,)), {
            "inspection": self.act.pk, "protocol_date": "2025-01-12", "protocol_time": "10:12:37",
            "respondent_role": "customer", "article_koap": "ч.1 ст.9.4"})
        self.assertEqual(response.status_code, 302)
        self.case.refresh_from_db()
        self.assertEqual(self.case.respondent_role, "customer")
        self.assertEqual(protocol_date(self.case), "12.01.2025 10:12:37")
        self.assertEqual(self.case.legacy_extra["ВидН"], "Под")
        self.assertEqual([v.pk for v in case_violations(self.case)], [self.other_party.pk])

    def test_protocol_preserves_time_but_uses_edited_date(self):
        self.assertEqual(protocol_date(self.case), "12.01.2025 11:15:00")
        self.case.protocol_date = date(2025, 1, 13)
        self.assertEqual(protocol_date(self.case), "13.01.2025")
        self.case.protocol_time = time(10, 12, 37)
        self.assertEqual(protocol_date(self.case), "13.01.2025 10:12:37")

    def test_missing_act_dates_use_case_date_like_source_queries(self):
        self.case.legacy_extra["ДатаПроверки"] = "2025-01-15 11:10:37"
        self.act.date_start = None; self.act.date_end = None; self.act.save()
        text = self.text(render_case_protocol)
        self.assertIn("15.01.2025 11:10:37", text)
        self.assertIn("Установлено, что", text)
        text = self.text(render_case_prescription)
        self.assertIn("составлен акт № 7-П от 15.01.2025", text)

    def test_protocol_uses_case_snapshot_and_selected_party(self):
        text = self.text(render_case_protocol)
        for value in ("Исходное название объекта", "Исходный адрес объекта", "Приказ подрядчика",
                      "12.01.2025 11:15", "Первый этаж Нарушение подрядчика", "Формулировка нарушения",
                      "ТР-1 Название нормы СП-1 п. 2", "Ивановым Иваном Ивановичем"):
            self.assertIn(value, text)
        for value in ("Текущее название объекта", "Приказ застройщика", "Чужое нарушение", "Другая статья", "не явился"):
            self.assertNotIn(value, text)
        self.assertEqual(text.count("Представитель"), 2)

    def test_protocol_absence_notice_includes_notification(self):
        self.case.legacy_extra.pop("ОтвПредставит")
        self.case.legacy_extra.update({"Должн": "директор", "ДолжЛицо": "Директор"})
        text = self.text(render_case_protocol)
        self.assertIn("протокол составлен в его отсутствие", text)
        self.assertIn("Извещение 123 от 10.01.2025", text)

    def test_protocol_does_not_assert_absence_without_source_notification(self):
        self.case.legacy_extra.update({"ОтвПредставит": None, "НомДатаИзвещПротокол": None})
        self.assertNotIn("не явился", self.text(render_case_protocol))
        self.case.legacy_source = ""
        self.case.legacy_extra = {}
        self.assertNotIn("не явился", self.text(render_case_protocol))

    def test_prescription_uses_recipient_measures_and_planned_deadline(self):
        text = self.text(render_case_prescription)
        for value in ('ООО "Адресат"', "7-П", "Исходные меры", "10.02.2025", "12.02.2025", "Закон о требовании"):
            self.assertIn(value, text)
        for value in ("Полное имя юридического лица", "Дополнение мер", "09.02.2025", "Меры заказчика"):
            self.assertNotIn(value, text)
        self.assertLess(text.index("Согласно ч. 6 ст. 52"), text.index("О выполнении настоящего предписания"))

    def test_unlinked_case_and_unavailable_documents(self):
        self.case.inspection = None
        self.assertTrue(render_case_protocol(self.case).startswith(b"%PDF-"))
        self.assertNotIn("prescription", dict(case_print_options(self.case)))
        with self.assertRaises(ValueError):
            render_case_document(self.case, "prescription")
        with self.assertRaises(ValueError):
            render_case_document(self.case, "unknown")

    def test_resolution_is_explicitly_a_record_and_keeps_zero_fine(self):
        text = self.text(render_resolution_record)
        self.assertIn("Бланк постановления", text)
        self.assertIn("не воспроизведён", text)
        self.assertIn("Штраф, ₽: 0.00", text)
        self.assertNotIn("ПОСТАНОВИЛ", text)

    def test_resolution_record_keeps_unclassified_punishment_text(self):
        self.case.punishment = "other"
        self.case.punishment_raw = "Особая исходная формулировка наказания"
        text = self.text(render_resolution_record)
        self.assertIn("Наказание: другое", text)
        self.assertIn("Исходный вид наказания: Особая исходная формулировка наказания", text)

    def test_pdf_handles_long_text_and_markup_as_literal_text(self):
        self.case.legal_entity = '<Лицо> & "Организация"'
        self.issue.wording = 'Нарушение <тега> & текста. ' * 600
        self.issue.save()
        for key in CASE_PRINT_FORMS:
            self.assertTrue(render_case_document(self.case, key).startswith(b"%PDF-"))

    def test_workplace_permissions_links_methods_and_missing_records(self):
        self.client.force_login(self.user)
        url = reverse("workplace:case_pdf", args=(self.case.pk, "protocol"))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("view_admincase")
        self.assertEqual(self.client.get(url).status_code, 403)
        detail = self.client.get(reverse("workplace:case", args=(self.case.pk,)))
        self.assertNotContains(detail, url)
        self.assertContains(detail, reverse("workplace:case_pdf", args=(self.case.pk, "resolution")))
        self.grant("view_inspection", "view_violation")
        for key in CASE_PRINT_FORMS:
            target = reverse("workplace:case_pdf", args=(self.case.pk, key))
            response = self.client.get(target)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.content.startswith(b"%PDF-"))
            self.assertEqual(self.client.post(target).status_code, 405)
        self.assertEqual(self.client.get(reverse("workplace:case_pdf", args=(self.case.pk, "bad"))).status_code, 404)
        self.assertEqual(self.client.get(reverse("workplace:case_pdf", args=(9999999, "protocol"))).status_code, 404)
        self.case.refresh_from_db()
        self.assertEqual(self.case.legacy_extra["Объект"], "Исходное название объекта")

    def test_admin_print_uses_same_permission_checks(self):
        self.client.force_login(self.user)
        url = reverse("admin:inspections_admincase_document_pdf", args=(self.case.pk, "protocol"))
        self.grant("view_admincase")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("view_inspection", "view_violation")
        for variant in CASE_PRINT_FORMS:
            url = reverse("admin:inspections_admincase_document_pdf", args=(self.case.pk, variant))
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.post(url).status_code, 405)

    def test_old_protocol_preserves_its_punishment_block_without_new_report_fields(self):
        self.case.facts = "Исходный факт события"
        self.case.legacy_extra["ВСоотвСКодексом"] = "предупреждение или штраф"
        self.act.legacy_extra.update({"Деятельность": "Только новый протокол", "ПредстИспДок": "да"})
        self.act.save()
        text = self.text(lambda case: render_case_document(case, "protocol-legacy"))
        for value in ("Исходный факт события", "предупреждение или штраф", "Приказ подрядчика",
                      "Первый этаж Нарушение подрядчика", "ТР-1 Название нормы СП-1 п. 2"):
            self.assertIn(value, text)
        for value in ("Разрешение на строительство", "Только новый протокол", "Рассмотрев представленную"):
            self.assertNotIn(value, text)
        self.assertLess(text.index("Права и обязанности"), text.index("Объяснения физического лица"))
        self.assertEqual(text.count("Представитель"), 2)

    def test_old_prescription_uses_act_point_numbers_and_only_measures(self):
        self.issue.seq_no = 9; self.issue.save()
        self.case.legacy_extra["Район"] = "Исходный район"
        text = self.text(lambda case: render_case_document(case, "prescription-legacy"))
        for value in ("Исходный район", "ООО \"Адресат\"", "Пункт акта", "9", "Исходные меры", "10.02.2025"):
            self.assertIn(value, text)
        for value in ("Дополнение мер", "Нарушение подрядчика", "Закон о требовании", "Приказ подрядчика", "ИНН:"):
            self.assertNotIn(value, text)
        self.assertIn("составлен акт № 7-П от 12.01.2025", text)
        self.assertLess(text.index("Согласно ч. 6 ст. 52"), text.index("За неисполнение"))
        self.assertLess(text.index("За неисполнение"), text.index("О выполнении"))

    def test_old_variants_share_availability_and_permissions(self):
        options = dict(case_print_options(self.case))
        self.assertIn("protocol-legacy", options)
        self.assertIn("prescription-legacy", options)
        self.case.inspection = None
        options = dict(case_print_options(self.case))
        self.assertNotIn("prescription-legacy", options)
        self.assertTrue(render_case_document(self.case, "protocol-legacy").startswith(b"%PDF-"))
        with self.assertRaises(ValueError):
            render_case_document(self.case, "prescription-legacy")

    def test_only_old_prescription_omits_emblem(self):
        for variant in ("protocol", "protocol-legacy", "prescription", "prescription-legacy"):
            with patch.object(PrintDocument, "build", lambda pdf: sum(isinstance(item, Image) for item in pdf.story)):
                count = render_case_document(self.case, variant)
            self.assertEqual(count, 0 if variant == "prescription-legacy" else 1)

    def test_old_prescription_reproduces_access_running_sum_without_changing_points(self):
        pdf = PrintDocument("Предписание")
        add_violation_table(pdf, [self.issue, self.other_article], prescription=True, compact=True)
        table = next(item for item in pdf.story if isinstance(item, Table))
        self.assertEqual([row[0].getPlainText() for row in table._cellvalues[1:]], ["1", "3"])
        self.other_article.refresh_from_db()
        self.assertEqual(self.other_article.seq_no, 2)
