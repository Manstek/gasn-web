from datetime import date, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import ConstructionObject, District, Expertise, Inspector, Organization
from correspondence.models import LetterTemplate, OutgoingLetter
from inspections.journal_pdf import conclusion_rows, inspection_rows, outgoing_rows, resolution_rows, unpaid_fine_rows, unarchived_rows
from inspections.models import AdminCase, Inspection, InspectionInspector, Notice, Refusal, Suspension
from .forms import ObjectForm
from .object_forms import ObjectDetailsForm


class AdditionalWorkplaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("additional-reader")
        cls.inspector = Inspector.objects.create(full_name="Иванов Иван Иванович", user=cls.user)
        cls.district = District.objects.create(name="Район")
        cls.obj = ConstructionObject.objects.create(name="Школа", district=cls.district, inspector=cls.inspector,
            conclusion_number="20", conclusion_date=date(2025, 1, 10), case_number="Д-1",
            legacy_key="1", legacy_extra={"Исходное": "сохранить"})
        cls.check = Inspection.objects.create(object=cls.obj, number=15, date_start=timezone.now(), result="составлен акт")
        InspectionInspector.objects.create(inspection=cls.check, inspector=cls.inspector, seq=1)
        cls.template = LetterTemplate.objects.create(code="Т-1", greeting="Обращение", text="Текст шаблона", attachments="Приложение",
            legacy_key="Т-1", legacy_extra={"Старое": "да"})
        cls.letter = OutgoingLetter.objects.create(number="Исх-1", text="Рабочий текст", subject="Тема", object=cls.obj)

    def setUp(self):
        self.client.force_login(self.user)

    def grant(self, *codes):
        self.user.user_permissions.add(*Permission.objects.filter(codename__in=codes))

    def url(self, name, *args):
        return reverse("workplace:"+name, args=args)

    def test_object_forms_cover_editable_business_fields(self):
        expected = {f.name for f in ConstructionObject._meta.fields if f.editable and not f.primary_key
                    and not f.name.startswith("legacy_") and f.name != "kind"}
        self.assertEqual(set(ObjectForm.Meta.fields) | set(ObjectDetailsForm.Meta.fields), expected)

    def test_additional_object_edit_preserves_basic_and_legacy_fields(self):
        self.grant("view_constructionobject")
        url = self.url("object_details", self.obj.pk)
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.grant("change_constructionobject")
        org = Organization.objects.create(short_name="Подрядчик 2")
        response = self.client.post(url, {"contractor2": org.pk, "quantity": "0", "conclusion_number": "21",
            "conclusion_date": "2025-02-01", "case_closed": "2025-03-01", "state": "Строится", "is_hazardous": "on"})
        self.assertRedirects(response, self.url("object", self.obj.pk))
        self.obj.refresh_from_db()
        self.assertEqual(self.obj.name, "Школа")
        self.assertEqual(self.obj.case_number, "Д-1")
        self.assertEqual(self.obj.legacy_extra, {"Исходное": "сохранить"})
        self.assertEqual(self.obj.quantity, 0)
        self.assertEqual(self.obj.contractor2, org)
        self.assertTrue(self.obj.is_hazardous)
        self.assertContains(self.client.get(self.url("object", self.obj.pk)), "Подрядчик 2")

    def test_expertise_create_and_edit_with_separate_permissions(self):
        self.grant("view_constructionobject")
        self.assertEqual(self.client.get(self.url("expertise_create", self.obj.pk)).status_code, 403)
        self.grant("view_expertise", "add_expertise", "change_expertise")
        self.client.post(self.url("expertise_create", self.obj.pk), {"kind": "project", "conclusion": "Э-1", "issued_by": "Эксперт"})
        expertise = Expertise.objects.get(object=self.obj)
        self.client.post(self.url("expertise_edit", expertise.pk), {"kind": "ecological", "conclusion": "Э-2"})
        expertise.refresh_from_db()
        self.assertEqual(expertise.conclusion, "Э-2")

    def test_template_permissions_create_edit_and_unique_code(self):
        self.assertEqual(self.client.get(self.url("template_list")).status_code, 403)
        self.grant("view_lettertemplate")
        self.assertContains(self.client.get(self.url("template_list")), "Т-1")
        self.assertEqual(self.client.post(self.url("template_edit", self.template.pk), {}).status_code, 403)
        self.grant("change_lettertemplate", "add_lettertemplate")
        values = {"code": "Т-2", "text": "Новый текст", "greeting": "Здравствуйте"}
        self.client.post(self.url("template_create"), values)
        self.assertTrue(LetterTemplate.objects.filter(code="Т-2").exists())
        self.assertEqual(self.client.post(self.url("template_create"), values).status_code, 200)
        values["code"] = "Т-1"
        self.client.post(self.url("template_edit", self.template.pk), values)
        self.template.refresh_from_db()
        self.assertEqual(self.template.legacy_extra, {"Старое": "да"})

    def test_new_letter_from_template_is_not_saved_until_submit(self):
        self.grant("view_lettertemplate", "view_outgoingletter", "add_outgoingletter")
        before = OutgoingLetter.objects.count()
        response = self.client.get(self.url("outgoing_create"), {"template": self.template.pk})
        self.assertEqual(response.context["form"].initial["text"], "Текст шаблона")
        self.assertEqual(OutgoingLetter.objects.count(), before)
        response = self.client.post(self.url("outgoing_create"), {"number": "Исх-2", "text": "Текст шаблона",
            "greeting": "Обращение", "letter_template": self.template.pk})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(OutgoingLetter.objects.get(number="Исх-2").text, "Текст шаблона")

    def test_apply_template_keeps_unsaved_fields_and_does_not_write_database(self):
        self.grant("view_lettertemplate", "view_outgoingletter", "change_outgoingletter")
        response = self.client.post(self.url("outgoing_edit", self.letter.pk), {"action": "apply_template",
            "letter_template": self.template.pk, "number": "Черновой номер", "subject": "Новая тема", "object": "99999"})
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        self.assertEqual(form.initial["number"], "Черновой номер")
        self.assertEqual(form.initial["subject"], "Новая тема")
        self.assertEqual(form.initial["text"], "Текст шаблона")
        self.assertEqual(form.initial["object"], self.obj.pk)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.text, "Рабочий текст")
        self.assertEqual(self.letter.number, "Исх-1")

    def test_template_apply_without_number_and_bad_selection(self):
        self.grant("view_lettertemplate", "view_outgoingletter", "add_outgoingletter")
        response = self.client.post(self.url("outgoing_create"), {"action": "apply_template", "letter_template": self.template.pk})
        self.assertFalse(response.context["form"].is_bound)
        self.assertEqual(response.context["form"].initial["attachments"], "Приложение")
        for value in ("bad", "999999", ""):
            response = self.client.post(self.url("outgoing_create"), {"action": "apply_template", "letter_template": value})
            self.assertEqual(response.status_code, 200)
            self.assertIn("letter_template", response.context["form"].errors)

    def test_template_cannot_be_read_or_applied_without_permission(self):
        self.grant("view_outgoingletter", "add_outgoingletter")
        self.assertEqual(self.client.get(self.url("outgoing_create"), {"template": self.template.pk}).status_code, 403)
        self.assertEqual(self.client.post(self.url("outgoing_create"), {"action": "apply_template", "letter_template": self.template.pk}).status_code, 403)

    def test_conclusion_and_unarchived_report_conditions(self):
        self.obj.is_archived = True
        self.obj.legacy_code = 0
        self.obj.save()
        self.assertEqual(len(list(unarchived_rows(ConstructionObject.objects.all(), date(2000,1,1), date(2030,1,1)))), 1)
        self.assertEqual(list(unarchived_rows(ConstructionObject.objects.all(), date(2000,1,1), date(2030,1,1)))[0][6], "0")
        self.assertEqual(list(conclusion_rows(ConstructionObject.objects.all(), date(2025,1,1), date(2025,12,31)))[0][0], "20")
        self.obj.archive_note = "Передано"
        self.obj.save()
        self.assertEqual(list(unarchived_rows(ConstructionObject.objects.all(), date(2000,1,1), date(2030,1,1))), [])
        self.obj.archive_note = ""
        self.obj.conclusion_date = date(2017,1,1)
        self.obj.save()
        self.assertEqual(list(unarchived_rows(ConstructionObject.objects.all(), date(2000,1,1), date(2030,1,1))), [])

    def test_unpaid_report_matches_source_date_mark_not_amount(self):
        base = {"inspection": self.check, "resolution_date": date(2025,1,20), "punishment": "fine", "fine": 1000,
                "legacy_source": "main", "legacy_extra": {"ДатаПроверки": "2025-01-10", "ВСоотвСКодексом": "штраф"}}
        included = AdminCase.objects.create(**base, paid_amount=1000)
        AdminCase.objects.create(**base, paid_date=date(2025,1,21))
        base["legacy_extra"] = {"ДатаПроверки": "2019-01-01", "ВСоотвСКодексом": "штраф"}
        AdminCase.objects.create(**base)
        rows = list(unpaid_fine_rows(AdminCase.objects.all(), date(2025,1,1), date(2025,12,31)))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], "Д-1")

    def test_conclusion_report_excludes_written_off_and_caseless_objects(self):
        ConstructionObject.objects.create(name="Списанный", district=self.district, case_number="Д-2",
            conclusion_number="21", conclusion_date=date(2025,1,11), is_written_off=True)
        ConstructionObject.objects.create(name="Без дела", district=self.district,
            conclusion_number="22", conclusion_date=date(2025,1,12))
        rows = list(conclusion_rows(ConstructionObject.objects.all(), date(2025,1,1), date(2025,12,31)))
        self.assertEqual([row[0] for row in rows], ["20"])

    def test_unpaid_fines_with_same_date_sort_by_fine_like_access(self):
        base = {"inspection": self.check, "resolution_date": date(2025, 1, 20), "punishment": "fine",
                "legacy_source": "main", "legacy_extra": {"ДатаПроверки": "2025-01-10", "ВСоотвСКодексом": "штраф"}}
        AdminCase.objects.create(**base, fine=6000)
        AdminCase.objects.create(**base, fine=5000)
        rows = list(unpaid_fine_rows(AdminCase.objects.all(), date(2025, 1, 1), date(2025, 12, 31)))
        self.assertEqual([row[-1] for row in rows], ["5000.00", "6000.00"])

    def test_imported_unpaid_report_uses_code_penalty_instead_of_punishment_kind(self):
        base = {"inspection": self.check, "resolution_date": date(2025, 1, 20), "fine": 1000,
                "legacy_source": "main"}
        AdminCase.objects.create(**base, punishment="warning", legal_entity="Включить",
            legacy_extra={"ДатаПроверки": "2025-01-10", "ВСоотвСКодексом": "ШТРАФ или предупреждение"})
        AdminCase.objects.create(**base, punishment="fine", legal_entity="Не включать",
            legacy_extra={"ДатаПроверки": "2025-01-10", "ВСоотвСКодексом": "предупреждение"})
        AdminCase.objects.create(**base, punishment="fine", legal_entity="Без исходного основания",
            legacy_extra={"ДатаПроверки": "2025-01-10"})
        rows = list(unpaid_fine_rows(AdminCase.objects.all(), date(2025, 1, 1), date(2025, 12, 31)))
        self.assertEqual([row[4] for row in rows], ["Включить"])

    def test_new_unpaid_report_uses_entered_punishment(self):
        AdminCase.objects.create(inspection=self.check, resolution_date=date(2025, 1, 20), fine=1000,
                                 punishment="fine", legal_entity="Новое дело")
        rows = list(unpaid_fine_rows(AdminCase.objects.all(), date(2025, 1, 1), date(2025, 12, 31)))
        self.assertEqual([row[4] for row in rows], ["Новое дело"])

    def test_inspection_journal_prescription_uses_legacy_recipient(self):
        AdminCase.objects.create(inspection=self.check, prescription_date=date(2025, 1, 20),
            legal_entity="Полное имя лица по делу", legacy_source="main",
            legacy_extra={"ЮрЛицоДатПод": 'ООО "БОС"'})
        rows = list(inspection_rows(Inspection.objects.filter(pk=self.check.pk), date(2020, 1, 1),
                                    date(2040, 12, 31), executor_report=True))
        self.assertEqual(rows[0][8], 'ООО "БОС"\n20.01.2025')

    def test_executor_report_preserves_time_and_leaves_notes_unfilled(self):
        self.check.date_start = timezone.make_aware(datetime(2025, 1, 20, 9, 15))
        self.check.date_end = timezone.make_aware(datetime(2025, 1, 22, 17, 30))
        self.check.save()
        qs = Inspection.objects.filter(pk=self.check.pk)
        rows = list(inspection_rows(qs, date(2025, 1, 1), date(2025, 12, 31), executor_report=True))
        self.assertEqual(rows[0][6], "20.01.2025 09:15\n22.01.2025 17:30")
        self.assertEqual(rows[0][-1], "")
        self.assertEqual(list(inspection_rows(qs, date(2025, 1, 1), date(2025, 12, 31)))[0][-1], self.check.result)

    def test_new_journal_permissions_and_required_inspector(self):
        self.assertEqual(self.client.get(self.url("journal", "conclusions")).status_code, 403)
        self.grant("view_constructionobject", "view_inspection", "view_admincase")
        dates = {"start": "2025-01-01", "end": "2025-12-31"}
        for key in ("conclusions", "unpaid-fines", "unarchived"):
            self.assertTrue(self.client.get(self.url("journal", key), dates).content.startswith(b"%PDF-"))
        for key in ("inspections-by-inspector", "unarchived-inspector"):
            self.assertEqual(self.client.get(self.url("journal", key), dates)["Content-Type"], "text/html; charset=utf-8")
            self.assertTrue(self.client.get(self.url("journal", key), {**dates, "inspector": self.inspector.pk}).content.startswith(b"%PDF-"))

    def test_inspector_journal_uses_primary_slot(self):
        self.grant("view_inspection", "view_admincase")
        secondary = Inspection.objects.create(date_start=timezone.now(), object=self.obj, result="составлен акт")
        InspectionInspector.objects.create(inspection=secondary, inspector=self.inspector, seq=2)
        with patch("workplace.views.render_journal", return_value=b"%PDF-test") as render:
            self.client.get(self.url("journal", "inspections-by-inspector"), {
                "start": "2000-01-01", "end": "2040-01-01", "inspector": self.inspector.pk})
            self.assertEqual(len(list(render.call_args.args[3])), 1)
            self.assertIn(self.inspector.full_name, render.call_args.kwargs["subtitle"])

    def test_executor_report_case_column_uses_primary_inspector_initials_like_access(self):
        self.grant("view_inspection", "view_admincase")
        assigned = Inspector.objects.create(full_name="Ответственный за объект")
        self.obj.inspector = assigned; self.obj.save()
        self.inspector.name_with_initials = "И.И. Иванов"; self.inspector.save()
        secondary = Inspector.objects.create(full_name="Второй проверяющий", name_with_initials="П.П. Петров")
        InspectionInspector.objects.create(inspection=self.check, inspector=secondary, seq=2)
        with patch("workplace.views.render_journal", return_value=b"%PDF-test") as render:
            self.client.get(self.url("journal", "inspections-by-inspector"), {
                "start": "2000-01-01", "end": "2040-01-01", "inspector": self.inspector.pk})
            rows = list(render.call_args.args[3])
            self.assertEqual(rows[0][1], "Д-1\nИ.И. Иванов")

    def test_working_log_crud_permissions_and_legacy_preservation(self):
        self.grant("view_constructionobject")
        for key, model, data in (("notices", Notice, {"reg_number": "И-1", "reg_date": "2025-01-01"}),
                                ("suspensions", Suspension, {"suspended_date": "2025-01-01"}),
                                ("refusals", Refusal, {"number": "О-1", "date": "2025-01-01"})):
            with self.subTest(key=key):
                self.assertEqual(self.client.get(self.url("log", key)).status_code, 403)
                self.grant("view_"+model._meta.model_name, "add_"+model._meta.model_name, "change_"+model._meta.model_name)
                response = self.client.post(self.url("log_create", key), {**data, "object": self.obj.pk})
                record = model.objects.get()
                self.assertRedirects(response, self.url("log_record", key, record.pk))
                record.legacy_extra = {"Оригинал": "да"}; record.save()
                self.client.post(self.url("log_edit", key, record.pk), {**data, "object": self.obj.pk})
                record.refresh_from_db(); self.assertEqual(record.legacy_extra, {"Оригинал": "да"})
                self.assertEqual(self.client.get(self.url("log", key), {"scope": "all"}).context["page"].paginator.count, 1)

    def test_working_log_rejects_parent_mismatch_and_invalid_dates(self):
        self.grant("view_refusal", "add_refusal", "view_constructionobject", "view_inspection")
        other = ConstructionObject.objects.create(district=self.district, name="Другой")
        response = self.client.post(self.url("log_create", "refusals"), {"object": other.pk, "inspection": self.check.pk})
        self.assertContains(response, "относится к другому объекту")
        self.assertFalse(Refusal.objects.exists())
        response = self.client.get(self.url("log", "refusals"), {"start": "bad"})
        self.assertTrue(response.context["filter"].errors)

    def test_working_log_disabled_reference_and_view_only(self):
        self.grant("view_notice")
        record = Notice.objects.create(object=self.obj)
        self.assertEqual(self.client.post(self.url("log_edit", "notices", record.pk), {}).status_code, 403)
        self.grant("change_notice")
        self.assertEqual(self.client.post(self.url("log_edit", "notices", record.pk), {"object": "9999"}).status_code, 302)
        record.refresh_from_db(); self.assertEqual(record.object, self.obj)

    def test_working_log_keeps_object_when_creating_from_filtered_list(self):
        self.grant("view_constructionobject")
        for key, name in (("notices", "notice"), ("suspensions", "suspension"), ("refusals", "refusal")):
            with self.subTest(key=key):
                self.grant("view_" + name, "add_" + name)
                create = self.url("log_create", key) + f"?object={self.obj.pk}"
                response = self.client.get(self.url("log", key), {"scope": "all", "object": self.obj.pk})
                self.assertContains(response, f'href="{create}"')
                response = self.client.get(create)
                self.assertEqual(response.context["form"].initial["object"], self.obj)
                self.assertEqual(response.context["cancel_url"],
                                 self.url("log", key) + f"?scope=all&object={self.obj.pk}")
                response = self.client.get(self.url("log", key))
                self.assertNotContains(response, create)

    def test_journal_executor_falls_back_to_full_name_and_keeps_source_priority(self):
        self.letter.date = date(2025, 1, 20)
        self.letter.executor = self.inspector
        self.letter.save()
        case = AdminCase.objects.create(inspection=self.check, inspector=self.inspector,
                                       resolution_no="QA-RES", resolution_date=date(2025, 1, 20))
        def executors():
            return (list(outgoing_rows(OutgoingLetter.objects.filter(pk=self.letter.pk), date(2025, 1, 1), date(2025, 12, 31)))[0][-1],
                    list(resolution_rows(AdminCase.objects.filter(pk=case.pk), date(2025, 1, 1), date(2025, 12, 31)))[0][-1])
        self.assertEqual(executors(), (self.inspector.full_name,) * 2)
        self.inspector.short_name = "Иванов"
        self.inspector.save(update_fields=["short_name"])
        self.assertEqual(executors(), ("Иванов", "Иванов"))
        for record in (self.letter, case):
            record.legacy_extra = {"Исполнит": "Подпись из Access"}
            record.save(update_fields=["legacy_extra"])
        self.assertEqual(executors(), ("Подпись из Access",) * 2)
