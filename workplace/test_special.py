from copy import deepcopy
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from core.models import ConstructionObject, District
from inspections.act_pdf import PrintDocument, PARTIES, render_act, render_protocol
from inspections.models import Inspection
from inspections.test_case_pdf import story_text


class SpecialInspectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("special-editor")
        cls.user.user_permissions.set(Permission.objects.filter(codename__in=[
            "view_inspection", "change_inspection", "view_violation", "view_constructionobject"]))
        cls.district = District.objects.create(name="Район")
        cls.obj = ConstructionObject.objects.create(name="Школа", district=cls.district)
        cls.check = Inspection.objects.create(object=cls.obj, district=cls.district, form="onsite", place="Место акта",
            text="Общий текст акта", legacy_extra={})

    def setUp(self):
        self.client.force_login(self.user)

    def url(self, name, *args):
        return reverse("workplace:" + name, args=args or [self.check.pk])

    def protocol_data(self):
        return {"protocol_number": "ОС-101", "protocol_place": "Место протокола", "protocol_date": "2026-12-04T12:15:00",
                "observation_start": "2026-12-04T10:00:00", "observation_end": "2026-12-04T12:00:00",
                "observation_result": "Отдельный результат осмотра", "observation_video": "Видеозапись проводилась",
                "observation_attachments": "Носитель и фотографии"}

    def pdf_text(self, name, *args):
        url = self.url(name, *args)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF-"))
        with patch.object(PrintDocument, "build", lambda p: "\n".join(story_text(p.story))):
            return self.client.get(url).content.decode("utf8")

    def test_new_protocol_is_entered_without_source_fields_and_printed(self):
        self.assertEqual(self.client.get(self.url("protocol_pdf")).status_code, 404)
        response = self.client.post(self.url("protocol_details"), self.protocol_data())
        self.assertRedirects(response, self.url("inspection"))
        text = self.pdf_text("protocol_pdf")
        for value in ("ОС-101", "Место протокола", "04.12.2026 10:00", "04.12.2026 12:00", "04.12.2026 12:15",
                      "Отдельный результат осмотра", "Видеозапись проводилась", "Носитель и фотографии"):
            self.assertIn(value, text)
        self.check.refresh_from_db()
        self.assertEqual(self.check.legacy_extra, {})
        self.assertEqual(self.check.text, "Общий текст акта")
        self.assertContains(self.client.get(self.url("inspection")), "Протокол осмотра ↗")

    def test_protocol_date_falls_back_to_observation_end(self):
        data = self.protocol_data(); data["protocol_date"] = ""
        self.assertEqual(self.client.post(self.url("protocol_details"), data).status_code, 302)
        text = self.pdf_text("protocol_pdf")
        self.assertIn("Дата и время составления: 04.12.2026 12:00", text)

    def test_protocol_requires_complete_new_data_and_valid_dates(self):
        for changes in ({"protocol_number": "ОС-1"},
                        {**self.protocol_data(), "observation_end": "2026-12-04T09:00"},
                        {**self.protocol_data(), "protocol_date": "2026-12-04T11:00"}):
            response = self.client.post(self.url("protocol_details"), changes)
            self.assertTrue(response.context["form"].errors)
            self.check.refresh_from_db()
            self.assertEqual(self.check.protocol_number, "")

    def test_new_mandatory_visit_prints_entered_values_and_explicit_choices(self):
        self.assertEqual(self.client.get(self.url("act_pdf", self.check.pk, "mandatory", "developer")).status_code, 404)
        data = {"mandatory_basis": "Основание профвизита", "mandatory_assignment": "Поручение № 101",
                "mandatory_activity": "Деятельность на объекте", "mandatory_documentation": "true",
                "mandatory_photography": "true", "mandatory_interaction_duration": "2 часа",
                "mandatory_suspension_reason": "Ожидание представителя", "mandatory_suspended_from": "2026-12-04T10:30",
                "mandatory_suspended_until": "2026-12-04T11:00", "mandatory_attachments": "Приложение профвизита"}
        self.assertEqual(self.client.post(self.url("mandatory_details"), data).status_code, 302)
        text = self.pdf_text("act_pdf", self.check.pk, "mandatory", "developer")
        for value in ("Основание профвизита", "Поручение № 101", "Деятельность на объекте", "2 часа",
                      "Ожидание представителя", "04.12.2026 10:30", "04.12.2026 11:00", "Приложение профвизита",
                      "представлена производственная", "велась фотосъёмка"):
            self.assertIn(value, text)
        data.update(mandatory_photography="false", mandatory_documentation="false")
        self.client.post(self.url("mandatory_details"), data)
        text = self.pdf_text("act_pdf", self.check.pk, "mandatory", "developer")
        self.assertNotIn("велась фотосъёмка", text)
        self.assertNotIn("представлена производственная", text)
        self.check.refresh_from_db(); self.assertEqual(self.check.legacy_extra, {})

    def test_unknown_photography_does_not_assert_fact_in_new_visit(self):
        self.client.post(self.url("mandatory_details"), {"mandatory_basis": "Основание"})
        self.assertNotIn("велась фотосъёмка", self.pdf_text("act_pdf", self.check.pk, "mandatory", "developer"))

    def test_mandatory_validates_basis_and_suspension(self):
        for data in ({"mandatory_assignment": "Поручение"},
                     {"mandatory_basis": "Основание", "mandatory_suspension_reason": "Причина"},
                     {"mandatory_basis": "Основание", "mandatory_suspension_reason": "Причина",
                      "mandatory_suspended_from": "2026-12-04T12:00", "mandatory_suspended_until": "2026-12-04T11:00"}):
            response = self.client.post(self.url("mandatory_details"), data)
            self.assertTrue(response.context["form"].errors)
            self.check.refresh_from_db(); self.assertEqual(self.check.mandatory_basis, "")

    def test_legacy_pdf_text_stays_identical_after_empty_new_forms(self):
        self.check.legacy_source = "main"
        self.check.legacy_extra = {"НомПротОсмотр": "П-1", "НомПротОсмотр2": "П-2",
            "ДатНачОсмотр": "2025-01-01T10:00", "ДатОкончОсмотр": "2025-01-01T11:00",
            "ДатНачОсмотр2": "2025-01-02T10:00", "ДатаОкончОсмотр2": "2025-01-02T11:00",
            "ОснованиеОбПрофВиз": "Исходное основание", "ПредстИспДок": "Да", "Деятельность": "Исходная деятельность",
            "ПрилагДокум": "Приложение из Access", "ПрилОсмотр2": "Приложение протокола", "ВидеоОсмтр2": "Исходное видео"}
        self.check.save()
        original = deepcopy(self.check.legacy_extra)
        before_protocol = self.pdf_text("protocol_pdf")
        before_mandatory = self.pdf_text("act_pdf", self.check.pk, "mandatory", "developer")
        self.client.post(self.url("protocol_details"), {})
        self.client.post(self.url("mandatory_details"), {})
        self.assertEqual(before_protocol, self.pdf_text("protocol_pdf"))
        self.assertEqual(before_mandatory, self.pdf_text("act_pdf", self.check.pk, "mandatory", "developer"))
        self.check.refresh_from_db(); self.assertEqual(self.check.legacy_extra, original)

    def test_view_only_and_anonymous_cannot_edit_special_details(self):
        self.user.user_permissions.remove(Permission.objects.get(codename="change_inspection"))
        for name in ("protocol_details", "mandatory_details"):
            self.assertEqual(self.client.get(self.url(name)).status_code, 403)
            self.assertEqual(self.client.post(self.url(name), self.protocol_data()).status_code, 403)
        response = self.client.get(self.url("inspection"))
        self.assertNotContains(response, self.url("protocol_details"))
        self.client.logout()
        self.assertEqual(self.client.get(self.url("mandatory_details")).status_code, 302)

    def test_explicit_values_override_legacy_without_modifying_snapshot(self):
        original = {"НомПротОсмотр2": "СТАРЫЙ", "ДатаОкончОсмотр2": "2025-01-02T11:00",
                    "ВидеоОсмтр2": "Старое видео", "ОснованиеОбПрофВиз": "Старое основание", "ПредстИспДок": "Да"}
        self.check.legacy_source = "main"
        self.check.legacy_extra = original
        self.check.save()
        self.client.post(self.url("protocol_details"), self.protocol_data())
        text = self.pdf_text("protocol_pdf")
        self.assertIn("ОС-101", text)
        self.assertNotIn("СТАРЫЙ", text)
        self.assertNotIn("Старое видео", text)
        self.client.post(self.url("mandatory_details"), {
            "mandatory_basis": "Новое основание", "mandatory_documentation": "false", "mandatory_photography": "false"})
        text = self.pdf_text("act_pdf", self.check.pk, "mandatory", "developer")
        self.assertIn("Новое основание", text)
        self.assertNotIn("Старое основание", text)
        self.assertNotIn("представлена производственная", text)
        self.assertNotIn("велась фотосъёмка", text)
        self.check.refresh_from_db()
        self.assertEqual(self.check.legacy_extra, original)

    def test_each_special_form_preserves_other_document_and_main_fields(self):
        self.client.post(self.url("protocol_details"), self.protocol_data())
        self.client.post(self.url("mandatory_details"), {"mandatory_basis": "Основание"})
        self.check.refresh_from_db()
        self.assertEqual(self.check.protocol_number, "ОС-101")
        self.assertEqual(self.check.text, "Общий текст акта")
        self.client.post(self.url("protocol_details"), self.protocol_data())
        self.check.refresh_from_db(); self.assertEqual(self.check.mandatory_basis, "Основание")
