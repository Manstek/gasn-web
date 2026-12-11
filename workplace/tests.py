from datetime import date, timedelta
from tempfile import TemporaryDirectory
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import ConstructionObject, District, Inspector, Organization, Permit
from inspections.models import Inspection, InspectionInspector, InspectionParticipant, MandatoryRequirement, Violation
from photos.models import Photo, PhotoLink
from photos.storage import photo_path


class WorkplaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("inspector")
        cls.district = District.objects.create(name="Район")
        cls.inspector = Inspector.objects.create(full_name="Иванов Иван Иванович", user=cls.user)
        cls.other = Inspector.objects.create(full_name="Петров Пётр Петрович")
        cls.obj = ConstructionObject.objects.create(
            district=cls.district, inspector=cls.inspector, name="Школа", case_number="02-4/10",
            legacy_extra={"СтараяОтметка": "сохранить"}, legacy_key="10", legacy_source="main")
        cls.foreign = ConstructionObject.objects.create(district=cls.district, inspector=cls.other, name="Склад", case_number="02-4/11")
        cls.check = Inspection.objects.create(object=cls.obj, district=cls.district, number=15,
                                             date_start=timezone.now(), form="onsite", legacy_code_offset=10000)
        InspectionInspector.objects.create(inspection=cls.check, inspector=cls.inspector, seq=2)
        cls.foreign_check = Inspection.objects.create(object=cls.foreign, number=16)
        InspectionInspector.objects.create(inspection=cls.foreign_check, inspector=cls.other)
        cls.issue = Violation.objects.create(inspection=cls.check, text="Не устранено", deadline=timezone.localdate()-timedelta(days=1))

    def setUp(self):
        self.client.force_login(self.user)

    def grant(self, *codes):
        self.user.user_permissions.add(*Permission.objects.filter(codename__in=codes))

    def url(self, name, *args):
        return reverse("workplace:"+name, args=args)

    def test_anonymous_login_required_and_no_staff_requirement(self):
        self.client.logout()
        self.assertRedirects(self.client.get(self.url("objects")), self.url("login")+"?next=/objects/", fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url("login")), "Вход в систему")
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url("objects")).status_code, 403)
        self.grant("view_constructionobject")
        self.assertContains(self.client.get(self.url("objects")), "Школа")

    def test_personal_scope_uses_explicit_inspector_links_and_can_show_all(self):
        self.grant("view_constructionobject", "view_inspection", "view_violation")
        response = self.client.get(self.url("objects"), {"scope": "mine"})
        self.assertContains(response, "Школа")
        self.assertNotContains(response, "Склад")
        self.assertContains(self.client.get(self.url("objects")), "02-4/10")
        self.assertContains(self.client.get(self.url("objects")), "Склад")
        self.assertEqual(list(self.client.get(self.url("inspections")).context["page"]), [self.check])
        self.assertEqual(self.client.get(self.url("dashboard")).context["overdue_count"], 1)

    def test_unlinked_user_defaults_to_all_and_mine_is_empty(self):
        user = get_user_model().objects.create_user("unlinked")
        user.user_permissions.add(Permission.objects.get(codename="view_constructionobject"))
        self.client.force_login(user)
        response = self.client.get(self.url("objects"))
        self.assertEqual(response.context["page"].paginator.count, 2)
        self.assertContains(response, "свяжите учётную запись")
        self.assertEqual(self.client.get(self.url("objects"), {"scope": "mine"}).context["page"].paginator.count, 0)

    def test_search_archive_invalid_filters_and_pagination(self):
        self.grant("view_constructionobject", "view_inspection")
        self.foreign.is_archived = True
        self.foreign.save()
        self.assertEqual(self.client.get(self.url("objects"), {"q": "02-4/10"}).context["page"].paginator.count, 1)
        self.assertEqual(self.client.get(self.url("objects"), {"scope": "all", "status": "archived"}).context["page"].paginator.count, 1)
        for values in ({"district": "nonsense"}, {"scope": "invalid"}, {"district": "9"*100}):
            response = self.client.get(self.url("objects"), values)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["filter"].errors)
            self.assertEqual(response.context["page"].paginator.count, 0)
        response = self.client.get(self.url("inspections"), {"start": "2025-02-01", "end": "2025-01-01"})
        self.assertContains(response, "не раньше даты начала")
        self.assertEqual(self.client.get(self.url("objects"), {"page": "bad"}).status_code, 200)

    def test_dashboard_does_not_disclose_unpermitted_models(self):
        self.grant("view_constructionobject")
        response = self.client.get(self.url("dashboard"))
        self.assertIsNone(response.context["inspection_count"])
        self.assertIsNone(response.context["overdue_count"])
        self.assertNotContains(response, "Не устранено")
        self.assertNotContains(self.client.get(self.url("object", self.obj.pk)), "Акт № 15")

    def test_creation_and_change_require_separate_permissions(self):
        self.grant("view_constructionobject", "view_inspection", "view_violation")
        for name, args in (("object_create", []), ("object_edit", [self.obj.pk]),
                           ("inspection_create", [self.obj.pk]), ("inspection_edit", [self.check.pk]),
                           ("violation_create", [self.check.pk]), ("violation_edit", [self.issue.pk])):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(self.url(name, *args)).status_code, 403)
                self.assertEqual(self.client.post(self.url(name, *args), {}).status_code, 403)

    def test_object_create_and_edit_preserve_legacy_and_non_form_fields(self):
        self.grant("view_constructionobject", "add_constructionobject", "change_constructionobject")
        organization = Organization.objects.create(short_name="Организация")
        values = {"name": "Новая школа", "district": self.district.pk, "inspector": self.inspector.pk,
                  "developer": organization.pk, "case_number": "20"}
        response = self.client.post(self.url("object_create"), values)
        created = ConstructionObject.objects.get(name="Новая школа")
        self.assertRedirects(response, self.url("object", created.pk))
        self.obj.cadastral_number = "48:10"
        self.obj.contractor2 = organization
        self.obj.save()
        values["cadastral_number"] = "48:10"
        response = self.client.post(self.url("object_edit", self.obj.pk), values)
        self.assertRedirects(response, self.url("object", self.obj.pk))
        self.obj.refresh_from_db()
        self.assertEqual(self.obj.legacy_extra, {"СтараяОтметка": "сохранить"})
        self.assertEqual(self.obj.legacy_key, "10")
        self.assertEqual(self.obj.contractor2, organization)
        self.assertContains(self.client.get(self.url("object_edit", self.obj.pk)), 'value="'+str(organization.pk)+'" selected')

    def test_inspection_workflow_validates_dates_and_keeps_inspector_order(self):
        self.grant("view_constructionobject", "view_inspection", "add_inspection", "change_inspection")
        values = {"number": 18, "date_start": "2026-11-20T10:00", "date_end": "2026-11-20T09:00",
                  "inspectors": [self.inspector.pk, self.other.pk], "form": "onsite", "text": "Результаты"}
        response = self.client.post(self.url("inspection_create", self.obj.pk), values)
        self.assertContains(response, "не раньше её начала")
        self.assertFalse(Inspection.objects.filter(number=18).exists())
        values["date_end"] = "2026-11-20T12:00"
        response = self.client.post(self.url("inspection_create", self.obj.pk), values)
        created = Inspection.objects.get(number=18)
        self.assertRedirects(response, self.url("inspection", created.pk))
        self.assertEqual(created.object, self.obj)
        self.assertEqual(created.district, self.district)
        self.assertEqual(created.inspectors.count(), 2)
        response = self.client.post(self.url("inspection_edit", self.check.pk), values)
        self.assertRedirects(response, self.url("inspection", self.check.pk))
        self.assertEqual(self.check.inspector_links.get(inspector=self.inspector).seq, 2)
        self.assertGreater(self.check.inspector_links.get(inspector=self.other).seq, 2)
        self.check.refresh_from_db()
        self.assertEqual(self.check.legacy_code_offset, 10000)

    def test_violation_create_and_mark_fixed_updates_overdue(self):
        self.grant("view_inspection", "view_violation", "add_violation", "change_violation")
        requirement = MandatoryRequirement.objects.create(code="ОТ", name="Контроль")
        response = self.client.post(self.url("violation_create", self.check.pk), {
            "requirement": requirement.pk, "wording": "Новое нарушение", "deadline": "2026-11-20", "seq_no": 2})
        created = Violation.objects.get(text="Новое нарушение")
        self.assertRedirects(response, self.url("inspection", self.check.pk))
        response = self.client.post(self.url("violation_edit", created.pk), {
            "requirement": requirement.pk, "wording": created.wording, "deadline": "2026-11-20",
            "fixed_date": "2026-11-21", "seq_no": 2})
        self.assertRedirects(response, self.url("inspection", self.check.pk))
        self.assertEqual(self.client.get(self.url("violations"), {"status": "closed"}).context["page"].paginator.count, 1)
        created.refresh_from_db()
        self.assertEqual(created.fixed_date, date(2026, 11, 21))

    def test_prints_are_available_without_staff_but_respect_model_permissions(self):
        self.grant("view_inspection")
        url = self.url("act_pdf", self.check.pk, "act", "developer")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("view_violation")
        response = self.client.get(url)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertEqual(self.client.get(self.url("act_pdf", self.check.pk, "missing", "developer")).status_code, 404)
        self.assertEqual(self.client.get(self.url("protocol_pdf", self.check.pk)).status_code, 404)

    def test_journals_require_all_source_models_and_validate_period(self):
        self.grant("view_inspection")
        url = self.url("journal", "inspections")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("view_admincase")
        self.assertContains(self.client.get(self.url("journals")), "Журнал проверок")
        self.assertContains(self.client.get(url, {"start": "2025-02-01", "end": "2025-01-01"}), "не раньше даты начала")
        response = self.client.get(url, {"start": "2026-01-01", "end": "2026-12-31"})
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertEqual(self.client.get(self.url("journal", "unknown")).status_code, 404)

    def test_organization_search_is_bounded_and_permission_protected(self):
        self.assertEqual(self.client.get(self.url("organization_lookup"), {"q": "Строй"}).status_code, 403)
        self.grant("view_constructionobject")
        Organization.objects.bulk_create([Organization(short_name=f"Строй {i}", inn=f"1234{i}") for i in range(25)])
        self.assertEqual(len(self.client.get(self.url("organization_lookup"), {"q": "Строй"}).json()["results"]), 20)
        self.assertEqual(self.client.get(self.url("organization_lookup"), {"q": "С"}).json()["results"], [])

    def test_photo_permission_missing_file_and_safe_serving(self):
        photo = Photo.objects.create(sha256="a"*64, format="jpg", size=3)
        url = self.url("photo", photo.pk)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("view_photo")
        with TemporaryDirectory() as folder, override_settings(PHOTO_ROOT=Path(folder)):
            self.assertEqual(self.client.get(url).status_code, 404)
            path = photo_path(photo.sha256, photo.format)
            path.parent.mkdir()
            path.write_bytes(b"jpg")
            response = self.client.get(url)
            self.assertEqual(response["Content-Type"], "image/jpeg")
            self.assertEqual(b"".join(response.streaming_content), b"jpg")

    def test_write_forms_require_csrf_and_logout_is_post_only(self):
        self.grant("view_constructionobject", "change_constructionobject")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(self.url("object_edit", self.obj.pk), {"name": "Подмена"}).status_code, 403)
        self.assertEqual(client.get(self.url("logout")).status_code, 405)

    def test_dashboard_separates_future_checks_and_archive_deadlines(self):
        self.grant("view_inspection", "view_violation")
        future = Inspection.objects.create(object=self.obj, date_start=timezone.now()+timedelta(days=5))
        InspectionInspector.objects.create(inspection=future, inspector=self.inspector)
        archived = Inspection.objects.create(object=self.obj, is_archived=True)
        InspectionInspector.objects.create(inspection=archived, inspector=self.inspector)
        Violation.objects.create(inspection=archived, text="Архивное нарушение", deadline=timezone.localdate()-timedelta(days=1))
        response = self.client.get(self.url("dashboard"))
        self.assertEqual(list(response.context["recent"]), [self.check])
        self.assertEqual(list(response.context["upcoming"]), [future])
        self.assertEqual(response.context["overdue_count"], 1)
        self.assertEqual(list(self.client.get(self.url("inspections"), {"timing": "future"}).context["page"]), [future])
        self.assertEqual(self.client.get(self.url("violations"), {"archive": "archived"}).context["page"].paginator.count, 1)

    def test_permit_creation_edit_and_sequence_validation(self):
        url = self.url("permit_create", self.obj.pk)
        self.grant("view_constructionobject")
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.grant("view_permit", "add_permit", "change_permit")
        values = {"seq": 1, "number": "РС-1", "issue_date": "2025-01-01", "valid_until": "2026-12-31"}
        self.assertRedirects(self.client.post(url, values), self.url("object", self.obj.pk))
        permit = Permit.objects.get(object=self.obj)
        self.assertEqual(permit.number, "РС-1")
        self.assertContains(self.client.post(url, values), "уже есть у объекта")
        values["extended_until"] = "2027-12-31"
        self.assertRedirects(self.client.post(self.url("permit_edit", permit.pk), values), self.url("object", self.obj.pk))
        permit.refresh_from_db()
        self.assertEqual(permit.extended_until, date(2027, 12, 31))

    def test_participant_is_assigned_to_the_correct_print_form_slot(self):
        self.grant("view_inspection", "view_inspectionparticipant", "add_inspectionparticipant", "change_inspectionparticipant")
        url = self.url("participant_create", self.check.pk)
        values = {"slot": "5", "full_name": "Представитель застройщика", "position": "Директор"}
        response = self.client.post(url, values)
        self.assertRedirects(response, self.url("inspection", self.check.pk))
        participant = InspectionParticipant.objects.get(inspection=self.check)
        self.assertEqual(participant.seq, 5)
        self.assertEqual(participant.role, "developer")
        self.assertContains(self.client.post(url, values), "уже указан")
        values["full_name"] = "Уточнённое имя"
        self.assertRedirects(self.client.post(self.url("participant_edit", participant.pk), values), self.url("inspection", self.check.pk))
        participant.refresh_from_db()
        self.assertEqual(participant.full_name, "Уточнённое имя")
        participant.role = "present"
        participant.save(update_fields=["role"])
        self.client.post(self.url("participant_edit", participant.pk), values)
        participant.refresh_from_db()
        self.assertEqual(participant.role, "present")

    def test_edit_widget_preserves_datetime_seconds(self):
        self.grant("view_inspection", "change_inspection")
        self.check.date_start = timezone.now().replace(second=37, microsecond=0)
        self.check.save()
        response = self.client.get(self.url("inspection_edit", self.check.pk))
        expected = timezone.localtime(self.check.date_start).strftime("%Y-%m-%dT%H:%M:%S")
        self.assertContains(response, 'value="'+expected+'"')

    def test_inspection_gallery_includes_violation_photos_for_view_only_user(self):
        self.grant("view_inspection", "view_violation", "view_photo")
        photo = Photo.objects.create(sha256="b"*64, format="jpg", size=3)
        PhotoLink.objects.create(photo=photo, violation=self.issue)
        PhotoLink.objects.create(photo=photo, inspection=self.check)
        response = self.client.get(self.url("inspection", self.check.pk))
        self.assertEqual(list(response.context["photos"]), [photo])
        self.assertContains(response, self.url("photo", photo.pk))

    def test_object_without_inspector_is_visible_in_all_records(self):
        self.grant("view_constructionobject")
        ConstructionObject.objects.create(name="Без ответственного", district=self.district, case_number="02-4/12")
        self.assertContains(self.client.get(self.url("objects"), {"scope": "all"}), "Без ответственного")
