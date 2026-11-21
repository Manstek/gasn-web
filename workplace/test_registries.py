from datetime import date, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import ConstructionObject, District, Inspector, Organization
from inspections.models import AdminCase, Inspection, InspectionInspector, PreventiveMeasure


class RegistryWorkplaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("registry-inspector")
        cls.inspector = Inspector.objects.create(full_name="Иванов Иван Иванович", user=cls.user)
        cls.other = Inspector.objects.create(full_name="Петров Пётр Петрович")
        cls.district = District.objects.create(name="Район мероприятий")
        cls.org = Organization.objects.create(short_name="Застройщик")
        cls.obj = ConstructionObject.objects.create(name="Школа", district=cls.district, developer=cls.org, case_number="Д-20")
        cls.check = Inspection.objects.create(number=20, object=cls.obj, date_start=timezone.now())
        InspectionInspector.objects.create(inspection=cls.check, inspector=cls.inspector)
        cls.measure = PreventiveMeasure.objects.create(
            act_no="ПВ-10", kind="Профилактический визит", object=cls.obj, organization=cls.org,
            inspector=cls.inspector, act_date=date(2025, 1, 10), conducted_date=date(2025, 1, 9),
            legacy_key="10", legacy_extra={"СтароеПоле": "сохранить"})
        cls.case = AdminCase.objects.create(
            case_no="АД-20", inspection=cls.check, inspector=cls.inspector, protocol_no="П-20",
            resolution_date=date(2025, 1, 20), punishment="fine", fine=Decimal("1000"), paid_amount=Decimal("250"),
            invitation_time=time(10, 15, 37), punishment_raw="Старое наказание", legacy_key="20", legacy_extra={"Исходное": "да"})

    def setUp(self):
        self.client.force_login(self.user)

    def grant(self, *names):
        self.user.user_permissions.add(*Permission.objects.filter(codename__in=names))

    def url(self, name, *args):
        return reverse("workplace:"+name, args=args)

    def test_authentication_and_independent_permissions(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url("preventive_list")).status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url("case_list")).status_code, 403)
        self.grant("view_preventivemeasure")
        self.assertContains(self.client.get(self.url("preventive_list")), "ПВ-10")
        self.assertEqual(self.client.get(self.url("case", self.case.pk)).status_code, 403)
        self.assertContains(self.client.get(self.url("dashboard")), "Мероприятия · 1")

    def test_personal_scope_uses_direct_inspector_and_unlinked_user_sees_all(self):
        self.grant("view_preventivemeasure", "view_admincase")
        PreventiveMeasure.objects.create(act_no="Чужое", inspector=self.other)
        AdminCase.objects.create(case_no="Чужое", inspector=self.other)
        for route in ("preventive_list", "case_list"):
            self.assertEqual(self.client.get(self.url(route)).context["page"].paginator.count, 1)
            self.assertEqual(self.client.get(self.url(route), {"scope": "all"}).context["page"].paginator.count, 2)
        self.inspector.user = None
        self.inspector.save()
        self.assertEqual(self.client.get(self.url("case_list")).context["page"].paginator.count, 2)
        self.assertEqual(self.client.get(self.url("case_list"), {"scope": "mine"}).context["page"].paginator.count, 0)

    def test_date_district_and_parent_filters(self):
        self.grant("view_preventivemeasure", "view_admincase")
        response = self.client.get(self.url("preventive_list"), {"start": "2025-01-09", "end": "2025-01-09",
            "kind": "визит", "q": "Д-20", "district": self.district.pk, "object": self.obj.pk})
        self.assertEqual(list(response.context["page"]), [self.measure])
        self.assertEqual(self.client.get(self.url("preventive_list"), {"start": "2025-01-10"}).context["page"].paginator.count, 0)
        self.assertEqual(self.client.get(self.url("preventive_list"), {"date_field": "act_date", "start": "2025-01-10"}).context["page"].paginator.count, 1)
        response = self.client.get(self.url("case_list"), {"inspection": self.check.pk, "q": "П-20", "punishment": "fine"})
        self.assertEqual(list(response.context["page"]), [self.case])

    def test_payment_filters_do_not_infer_full_payment_from_date(self):
        self.grant("view_admincase")
        AdminCase.objects.create(inspector=self.inspector, case_no="Сумма неизвестна", fine=1000, paid_date=date(2025, 1, 1))
        AdminCase.objects.create(inspector=self.inspector, case_no="Покрыто", fine=1000, paid_amount=1000)
        for payment, expected in (("less", "АД-20"), ("unknown", "Сумма неизвестна"), ("covered", "Покрыто")):
            response = self.client.get(self.url("case_list"), {"payment": payment})
            self.assertEqual(response.context["page"].paginator.count, 1)
            self.assertEqual(response.context["page"][0].case_no, expected)
        self.assertEqual(self.client.get(self.url("case", self.case.pk)).context["case"].amount_difference, Decimal("750"))

    def test_null_links_and_dates_do_not_break_lists_or_cards(self):
        self.grant("view_preventivemeasure", "view_admincase")
        measure = PreventiveMeasure.objects.create()
        case = AdminCase.objects.create()
        for name, args in (("preventive_list", []), ("case_list", []), ("preventive", [measure.pk]), ("case", [case.pk])):
            self.assertEqual(self.client.get(self.url(name, *args), {"scope": "all"}).status_code, 200)

    def test_invalid_filters_and_prefill_identifiers(self):
        self.grant("view_preventivemeasure", "view_admincase", "add_preventivemeasure", "add_admincase",
                   "view_constructionobject", "view_inspection")
        for route in ("preventive_list", "case_list"):
            for values in ({"district": "bad"}, {"start": "2025-02-01", "end": "2025-01-01"}, {"date_field": "invalid"}):
                response = self.client.get(self.url(route), values)
                self.assertTrue(response.context["filter"].errors)
                self.assertEqual(response.context["page"].paginator.count, 0)
        for route, field in (("preventive_create", "object"), ("case_create", "inspection")):
            for value in ("bad", "-1", "9"*100):
                self.assertEqual(self.client.get(self.url(route), {field: value}).status_code, 404)

    def test_view_only_does_not_allow_write_forms(self):
        self.grant("view_preventivemeasure", "view_admincase")
        for route, args in (("preventive_create", []), ("case_create", []),
                            ("preventive_edit", [self.measure.pk]), ("case_edit", [self.case.pk])):
            self.assertEqual(self.client.post(self.url(route, *args), {}).status_code, 403)

    def test_preventive_create_from_object_and_preserve_legacy_on_edit(self):
        self.grant("view_preventivemeasure", "add_preventivemeasure", "change_preventivemeasure", "view_constructionobject")
        form = self.client.get(self.url("preventive_create"), {"object": self.obj.pk}).context["form"]
        self.assertEqual(form.initial["object"], self.obj)
        self.assertEqual(form.initial["organization"], self.org)
        values = {"act_no": "ПВ-11", "kind": "Профилактический визит", "object": self.obj.pk,
                  "organization": self.org.pk, "inspector": self.inspector.pk, "conducted_date": "2026-11-21"}
        response = self.client.post(self.url("preventive_create"), values)
        created = PreventiveMeasure.objects.get(act_no="ПВ-11")
        self.assertRedirects(response, self.url("preventive", created.pk))
        self.client.post(self.url("preventive_edit", self.measure.pk), values)
        self.measure.refresh_from_db()
        self.assertEqual(self.measure.legacy_key, "10")
        self.assertEqual(self.measure.legacy_extra, {"СтароеПоле": "сохранить"})

    def test_case_create_from_inspection_and_edit_all_requisites(self):
        self.grant("view_admincase", "add_admincase", "change_admincase", "view_inspection")
        form = self.client.get(self.url("case_create"), {"inspection": self.check.pk}).context["form"]
        self.assertEqual(form.initial["inspection"], self.check)
        values = {"case_no": "АД-21", "inspection": self.check.pk, "inspector": self.inspector.pk,
                  "fine": "1000.50", "paid_amount": "250.25", "prescription_no": "Пр-1",
                  "extended_until": "2027-02-01", "invitation_time": "10:15:37"}
        response = self.client.post(self.url("case_create"), values)
        created = AdminCase.objects.get(case_no="АД-21")
        self.assertRedirects(response, self.url("case", created.pk))
        self.assertEqual(created.fine, Decimal("1000.50"))
        self.assertEqual(created.invitation_time, time(10, 15, 37))
        self.client.post(self.url("case_edit", self.case.pk), values)
        self.case.refresh_from_db()
        self.assertEqual(self.case.punishment_raw, "Старое наказание")
        self.assertEqual(self.case.legacy_extra, {"Исходное": "да"})
        self.assertEqual(self.case.extended_until, date(2027, 2, 1))

    def test_disabled_parent_links_cannot_be_changed_by_post(self):
        self.grant("view_preventivemeasure", "change_preventivemeasure", "view_admincase", "change_admincase")
        self.client.post(self.url("preventive_edit", self.measure.pk), {"act_no": "ПВ-10", "object": "99999"})
        self.client.post(self.url("case_edit", self.case.pk), {"case_no": "АД-20", "inspection": "99999"})
        self.measure.refresh_from_db(); self.case.refresh_from_db()
        self.assertEqual(self.measure.object, self.obj)
        self.assertEqual(self.case.inspection, self.check)

    def test_negative_amount_rejected_but_unchanged_imported_amount_preserved(self):
        self.grant("view_admincase", "add_admincase", "change_admincase")
        response = self.client.post(self.url("case_create"), {"case_no": "Ошибка", "fine": "-1"})
        self.assertContains(response, "Сумма не может быть отрицательной")
        self.assertFalse(AdminCase.objects.filter(case_no="Ошибка").exists())
        self.case.fine = -1
        self.case.save()
        response = self.client.post(self.url("case_edit", self.case.pk), {"case_no": "Изменено", "fine": "-1"})
        self.assertEqual(response.status_code, 302)

    def test_pdf_permissions_and_existing_resolution_journal(self):
        self.assertEqual(self.client.get(self.url("preventive_pdf", self.measure.pk)).status_code, 403)
        self.grant("view_preventivemeasure", "view_admincase")
        self.assertTrue(self.client.get(self.url("preventive_pdf", self.measure.pk)).content.startswith(b"%PDF-"))
        self.assertTrue(self.client.get(self.url("journal", "resolutions"), {"start": "2025-01-01", "end": "2025-12-31"}).content.startswith(b"%PDF-"))

    def test_inspection_search_is_bounded_and_handles_unlinked_objects(self):
        self.assertEqual(self.client.get(self.url("inspection_lookup"), {"q": "20"}).status_code, 403)
        self.grant("view_inspection")
        Inspection.objects.bulk_create([Inspection(number=20) for _ in range(25)])
        result = self.client.get(self.url("inspection_lookup"), {"q": "20"}).json()["results"]
        self.assertEqual(len(result), 20)
        self.assertIn("без привязанного объекта", result[-1]["text"])
        self.assertEqual(self.client.get(self.url("inspection_lookup"), {"q": "2"}).json()["results"], [])

    def test_organization_lookup_for_preventive_user_and_csrf(self):
        self.grant("view_preventivemeasure", "change_preventivemeasure")
        self.assertEqual(self.client.get(self.url("organization_lookup"), {"q": "Застрой"}).json()["results"][0]["id"], self.org.pk)
        client = Client(enforce_csrf_checks=True); client.force_login(self.user)
        self.assertEqual(client.post(self.url("preventive_edit", self.measure.pk), {"act_no": "Подмена"}).status_code, 403)

    def test_preventive_card_uses_same_venue_as_pdf(self):
        self.grant("view_preventivemeasure")
        self.measure.form = "профилактическая беседа по месту осуществления деятельности контролируемого лица"
        self.obj.address = "Адрес объекта"
        self.obj.save()
        self.measure.save()
        self.assertEqual(self.client.get(self.url("preventive", self.measure.pk)).context["venue"], "Адрес объекта")
        self.measure.place = "Уточнённое место"
        self.measure.save()
        self.assertEqual(self.client.get(self.url("preventive", self.measure.pk)).context["venue"], "Уточнённое место")
