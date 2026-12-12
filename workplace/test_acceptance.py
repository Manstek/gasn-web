from datetime import date, datetime
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import ConstructionKind, ConstructionObject, Department, District, Inspector, LegacyRecord, Organization, Permit
from correspondence.models import TextTemplate
from inspections.activity_reports import (activity_rows, executor_activity_rows, inspection_activity_rows,
                                          inspection_violation_rows, requirement_rows)
from inspections.act_pdf import PrintDocument
from inspections.journal_pdf import object_registration_rows
from inspections.models import (AdminCase, Inspection, InspectionInspector, InspectionKind, InspectionParticipant,
                                MandatoryRequirement, PreventiveMeasure, Refusal, SRONotice, Suspension, Violation,
                                ViolationType)
from inspections.object_reports import (construction_rows, district_rows, final_inspection_rows, frozen_rows,
                                        inspector_object_rows, purpose_rows, supervised_rows, work_type_rows)
from inspections.test_case_pdf import story_text
from .activity_views import AS_OF_REPORTS, DISTRICT_REPORTS, REPORTS


START = date(2026, 1, 1)
END = date(2026, 12, 31)


def moment(year, month, day, hour=10, minute=0):
    return timezone.make_aware(datetime(year, month, day, hour, minute))


class MeetingAcceptanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reader = get_user_model().objects.create_user("acceptance-inspector")
        cls.reader.user_permissions.add(*Permission.objects.filter(
            content_type__app_label__in=("core", "inspections", "correspondence"),
            codename__regex="^(add|change|view)_"))
        cls.district = District.objects.create(name="Контрольный район")
        cls.department = Department.objects.get(code=1)
        cls.org = Organization.objects.create(short_name="Контрольный застройщик", msp_status="Да",
                                              sro_name="Контрольная СРО застройщика", sro_email="test@example.invalid")
        cls.inspector = Inspector.objects.create(full_name="Контрольный Инспектор", short_name="Контрольный",
                                                 position="Начальник отдела")
        cls.obj = ConstructionObject.objects.create(
            name="Контрольный объект", case_number="К-26", district=cls.district, developer=cls.org,
            inspector=cls.inspector, department=cls.department, work_type="construction",
            construction_class="housing", case_started=START, start_date=START, program_date=START,
        )
        cls.check = Inspection.objects.create(object=cls.obj, district=cls.district, date_start=moment(2026, 2, 1),
                                              kind="program", form="onsite", result="составлен акт", erknm_code="КНМ-1")
        InspectionInspector.objects.create(inspection=cls.check, inspector=cls.inspector, seq=1)
        cls.requirement = MandatoryRequirement.objects.create(code="ГСН48-1", name="Контроль качества", law="Норма, пункт 1")
        cls.template = TextTemplate.objects.create(kind="inspection_subject", code="01", text="Контрольный предмет")
        cls.docs = TextTemplate.objects.create(kind="document_list", code="01", text="Контрольный перечень")

    def setUp(self):
        self.client.force_login(self.reader)

    @staticmethod
    def url(name, *args):
        return reverse(f"workplace:{name}", args=args)

    def printed(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))
        with patch.object(PrintDocument, "build", lambda pdf: "\n".join(story_text(pdf.story))):
            return self.client.get(url).content.decode()

    def test_access_register_boundaries_and_dashboard_count(self):
        for label, kwargs in (
            ("На границе", {"conclusion_date": START}), ("После границы", {"conclusion_date": date(2026, 1, 2)}),
            ("Списан", {"is_written_off": True}), ("Архив", {"is_archived": True}),
            ("Передан в архив", {"archive_note": "Дело передано"}), ("Неподнадзорный", {"is_not_supervised": True}),
            ("Без дела", {"case_number": ""}), ("Таблица ЖС", {"legacy_source": "js"}),
        ):
            ConstructionObject.objects.create(name=label, district=self.district, **({"case_number": label} | kwargs))
        with patch("workplace.views.timezone.localdate", return_value=date(2026, 12, 10)):
            self.assertEqual(self.client.get(self.url("dashboard")).context["object_count"], 5)
            for year, count in ((2025, 6), (2026, 5), (2027, 4)):
                response = self.client.get(self.url("objects"), {"year": year})
                self.assertEqual(response.context["page"].paginator.count, count)
        with patch("workplace.views.timezone.localdate", return_value=date(2027, 1, 1)):
            self.assertEqual(self.client.get(self.url("objects")).context["page"].paginator.count, 4)
        self.assertEqual(self.client.get(self.url("objects"), {"status": "all"}).context["page"].paginator.count, 9)
        self.assertEqual(self.client.get(self.url("objects"), {"status": "archived"}).context["page"].paginator.count, 3)
        self.assertTrue(self.client.get(self.url("objects"), {"year": 10000}).context["filter"].errors)

    def test_register_ignores_import_supplement_and_respects_source_time(self):
        merged = ConstructionObject.objects.create(name="Дополнен из ЖС", district=self.district, case_number="ЖС-1",
                                                   legacy_source="main", legacy_extra={"НомерДела": None})
        LegacyRecord.objects.create(table="ОбъектыЖС", key="test-housing", source_data={"НомерДела": " ЖС-1 "},
                                    content_type=ContentType.objects.get_for_model(merged), object_id=merged.pk)
        blank = ConstructionObject.objects.create(name="Пустая строка Access", district=self.district,
                                                  legacy_source="main", legacy_extra={"НомерДела": ""})
        first = ConstructionObject.objects.create(
            name="ЗОС через миллисекунду", district=self.district, case_number="Д-1", legacy_source="main",
            planned_date=date(2026, 2, 1), conclusion_date=START,
            legacy_extra={"НомерДела": "Д-1", "ДатаЗакл": "2026-01-01 00:00:00.003"},
        )
        ConstructionObject.objects.create(
            name="ЗОС ровно в полночь", district=self.district, case_number="Д-2", legacy_source="main",
            conclusion_date=START, legacy_extra={"НомерДела": "Д-2", "ДатаЗакл": "2026-01-01 00:00:00.000"},
        )
        response = self.client.get(self.url("objects"), {"year": 2026})
        self.assertEqual(list(response.context["page"]), [first, blank, self.obj])
        merged.case_number = "Номер установлен во время работы"
        merged.save(update_fields=["case_number"])
        self.assertIn(merged, self.client.get(self.url("objects"), {"year": 2026}).context["page"])

    def test_inspection_year_default_manual_range_and_clear(self):
        old = Inspection.objects.create(object=self.obj, date_start=moment(2025, 12, 31, 23, 59))
        future = Inspection.objects.create(object=self.obj, date_start=moment(2027, 1, 1))
        for params, expected in (
            ({"timing": "all"}, {self.check.pk}),
            ({"timing": "all", "start": "2025-01-01", "end": "2025-12-31"}, {old.pk}),
            ({"timing": "all", "start": "", "end": ""}, {self.check.pk, old.pk, future.pk}),
        ):
            with patch("workplace.views.timezone.localdate", return_value=date(2026, 12, 10)):
                response = self.client.get(self.url("inspections"), params)
            self.assertEqual({row.pk for row in response.context["page"]}, expected)

    def test_conclusion_uses_access_act_and_completion_date(self):
        approver = Inspector.objects.create(full_name="Утверждающий ЗОС", short_name="Заместитель",
                                           position_prepositional="заместителя руководителя", name_with_initials="А. Б. Утверждающий")
        LegacyRecord.objects.create(table="Исполнители", key="approver-source",
                                    content_type=ContentType.objects.get_for_model(approver), object_id=approver.pk,
                                    source_data={"ИсполнитКоротк": "Утверждающий", "ДолжностьПП": "руководителя инспекции",
                                                 "ИсполнитСИнициал": approver.name_with_initials})
        second = Inspector.objects.create(full_name="Дополнительный проверяющий", position="Консультант")
        self.obj.legacy_source = "main"
        self.obj.legacy_extra = {"ДатаСдачи": "2026-03-10 00:00:00.000", "ЗаключенУтверждено": "Утверждающий",
                                 "НомРабДокум": "РД-26", "РазрабПроектДокум": "Разработчик РД"}
        self.obj.conclusion_date = date(2026, 3, 25)
        self.obj.actual_date = date(2026, 3, 11)
        self.obj.work_type = "reconstruction"
        self.obj.save()
        Inspection.objects.create(object=self.obj, kind=InspectionKind.FINAL, legacy_source="main", number=105,
                                  date_start=moment(2026, 3, 20), act_date=moment(2026, 3, 21),
                                  legacy_extra={"АктЗаключение": "Да ", "Провер2": second.full_name})
        Inspection.objects.create(object=self.obj, kind=InspectionKind.FINAL, legacy_source="main", number=305,
                                  date_start=moment(2026, 3, 23), legacy_extra={"АктЗаключение": "Нет"})
        Inspection.objects.create(object=self.obj, kind=InspectionKind.FINAL, legacy_source="main", number=405,
                                  date_start=moment(2026, 3, 24), legacy_code_offset=10000,
                                  legacy_extra={"АктЗаключение": "Да"})

        text = self.printed(self.url("conclusion_pdf", self.obj.pk))
        for expected in ("№ 105 от 21.03.2026", "Окончание реконструкции: 10.03.2026", "руководителя инспекции",
                         approver.name_with_initials, self.inspector.full_name, second.full_name, "РД-26", "Разработчик РД"):
            self.assertIn(expected, text)
        for unexpected in ("№ 305", "№ 405", "11.03.2026", approver.position_prepositional):
            self.assertNotIn(unexpected, text)

    def test_object_fields_flow_to_registration_program_and_conclusion(self):
        Permit.objects.create(object=self.obj, number="РС-26", issue_date=START)
        self.obj.kind = ConstructionKind.objects.create(name="Здравоохранение")
        self.obj.construction_class = ""
        self.obj.save()
        self.assertEqual(self.obj.construction_class_label, "Объекты гражданского назначения")
        response = self.client.post(self.url("object_edit", self.obj.pk), {
            "name": self.obj.name, "district": self.district.pk, "construction_class": "industrial",
            "developer": self.org.pk, "case_number": self.obj.case_number, "case_started": START,
        })
        self.assertEqual(response.status_code, 302)
        self.obj.refresh_from_db()
        self.assertEqual(self.obj.construction_class, "industrial")
        self.assertEqual(self.obj.kind.name, "Здравоохранение")
        response = self.client.post(self.url("object_details", self.obj.pk), {
            "assignment_number": "ПР-26", "assignment_date": "2026-01-02", "start_notice_number": "И-26",
            "start_notice_date": "2026-01-03", "notification_number": "Р-26", "notification_date": "2026-01-04",
            "project_code": "П-26", "project_author": "Проектировщик", "other_characteristics": "Площадь 26 м²",
            "program_date": "2026-01-01", "program_corrected_date": "2026-03-01", "program_change_reason": "Новый этап",
            "program_approver": "Утверждающий ФИО", "program_approver_position": "Руководитель",
            "program_endorser": "Визирующий ФИО", "program_endorser_position": "Начальник",
            "conclusion_date": "2026-12-01", "conclusion_number": "ЗОС-26",
        })
        self.assertEqual(response.status_code, 302)
        row = next(object_registration_rows(ConstructionObject.objects.all(), START, END))
        for value in ("ПР-26 от 02.01.2026", "РС-26", "И-26 от 03.01.2026", "Р-26 от 04.01.2026", "П-26"):
            self.assertIn(value, " ".join(row))
        self.assertContains(self.client.get(self.url("object", self.obj.pk)), "Корректировка программы")
        text = self.printed(self.url("conclusion_pdf", self.obj.pk))
        self.assertIn("Площадь 26 м²", text)
        self.assertIn("ЗОС-26", text)
        Inspection.objects.create(object=self.obj, legacy_code_offset=10000, program_event="Прежний этап",
                                  kind="program", date_start=moment(2026, 1, 2))
        values = {"form": "onsite", "kind": "program", "program_date": "2026-05-04", "time_spent": 8,
                  "program_event": "Текущий этап", "subject_template": self.template.pk, "documents_template": self.docs.pk}
        self.assertEqual(self.client.post(self.url("inspection_create", self.obj.pk), {
            **values, "subject_template": self.docs.pk}).status_code, 200)
        self.assertEqual(self.client.post(self.url("inspection_create", self.obj.pk), values).status_code, 302)
        created = self.obj.inspections.get(program_event="Текущий этап")
        self.assertEqual(created.program_subject, self.template.text)
        self.assertEqual(created.provided_documents, self.docs.text)
        original = self.printed(self.url("program_pdf", self.obj.pk, "original"))
        corrected = self.printed(self.url("program_pdf", self.obj.pk, "correction"))
        self.assertIn("Прежний этап", original)
        self.assertNotIn("Текущий этап", original)
        for value in ("Текущий этап", "Новый этап", "Утверждающий ФИО", "Визирующий ФИО",
                      "04.05.2026", self.template.text, self.docs.text, "РС-26"):
            self.assertIn(value, corrected)
        self.assertNotIn("Прежний этап", corrected)
        self.assertEqual(self.client.get(self.url("program_pdf", self.obj.pk, "unknown")).status_code, 404)

    def test_new_violation_validation_and_preservation_of_archive_fields(self):
        url = self.url("violation_create", self.check.pk)
        response = self.client.get(url)
        for name in ("violation_type", "place", "normative_doc_text"):
            self.assertNotIn(name, response.context["form"].fields)
        values = {"requirement": self.requirement.pk, "wording": "Фактическое нарушение"}
        invalid = self.client.post(url, {**values, "violator": "под3", "article_koap": "нет в списке"})
        self.assertEqual(set(invalid.context["form"].errors), {"violator", "article_koap"})
        self.assertEqual(self.client.post(url, {**values, "violator": "застр", "article_koap": "ч. 1 ст.9.4"}).status_code, 302)
        issue = self.check.violations.get()
        self.assertContains(self.client.get(self.url("inspection", self.check.pk)), self.requirement.name)
        self.assertIn("Норма, пункт 1", self.printed(self.url("act_pdf", self.check.pk, "act", "developer")))
        issue.legacy_source = "main"
        issue.place = "Архивное место"
        issue.normative_doc_text = "Архивная норма"
        issue.article_koap = "Архивная статья"
        issue.violator = "Иное историческое лицо"
        issue.save()
        response = self.client.post(self.url("violation_edit", issue.pk), {
            **values, "violator": issue.violator, "article_koap": issue.article_koap, "wording": "Уточнение",
        })
        self.assertEqual(response.status_code, 302)
        issue.refresh_from_db()
        self.assertEqual((issue.place, issue.normative_doc_text, issue.text, issue.wording),
                         ("Архивное место", "Архивная норма", "Фактическое нарушение", "Уточнение"))

    def test_organizations_sro_five_roles_and_guest_access(self):
        roles = ("developer", "customer", "contractor", "contractor2", "contractor3")
        payload = {"issued_on": "2026-02-02", "subject": "Содержание для СРО",
                   "signatory": "Подписант СРО", "position": "Руководитель"}
        for idx, key in enumerate(roles, 1):
            organization = Organization.objects.create(short_name=f"Организация {idx}", sro_name=f"Получатель {idx}")
            setattr(self.obj, key, organization)
            payload[f"{key}_number"] = f"СРО-{idx}"
        self.obj.save()
        contractor = self.obj.contractor
        self.assertEqual(self.client.post(self.url("organization_edit", contractor.pk), {
            "short_name": contractor.short_name, "sro_name": contractor.sro_name, "msp_status": "Да",
        }).status_code, 302)
        self.assertContains(self.client.get(self.url("inspection", self.check.pk)), "Субъекты МСП")
        self.assertContains(self.client.get(self.url("organizations"), {"q": "Организация 3"}), "Организация 3")
        self.assertEqual(self.client.post(self.url("organization_create"), {"short_name": "Новая организация"}).status_code, 302)
        self.assertEqual(self.client.post(self.url("sro_edit", self.check.pk), {**payload, "issued_on": ""}).status_code, 200)
        self.assertFalse(SRONotice.objects.exists())
        self.assertEqual(self.client.post(self.url("sro_edit", self.check.pk), payload).status_code, 302)
        self.assertEqual(self.client.post(self.url("sro_edit", self.check.pk), payload).status_code, 302)
        self.assertEqual(SRONotice.objects.count(), 1)
        Violation.objects.create(inspection=self.check, wording="Только застройщик", text="Только застройщик", violator="застр")
        for idx, key in enumerate(roles, 1):
            text = self.printed(self.url("sro_pdf", self.check.pk, key))
            self.assertIn(f"СРО-{idx}", text)
            self.assertIn(f"Получатель {idx}", text)
            self.assertIn("Подписант СРО", text)
            self.assertNotIn("Только застройщик", text)
        self.assertEqual(self.client.get(self.url("sro_pdf", self.check.pk, "designer")).status_code, 404)
        outsider = get_user_model().objects.create_user("acceptance-guest")
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(self.url("organizations")).status_code, 403)
        self.assertEqual(self.client.post(self.url("organization_edit", contractor.pk), {}).status_code, 403)
        self.assertEqual(self.client.get(self.url("sro_pdf", self.check.pk, "contractor")).status_code, 403)

    def test_activity_counts_check_knm_msp_and_objects_independently(self):
        InspectionParticipant.objects.create(inspection=self.check, organization=self.org, role="contractor",
                                             seq=11, erknm_code="КНМ-2")
        InspectionParticipant.objects.create(inspection=self.check, organization=self.org, role="contractor",
                                             seq=2, erknm_code="КНМ-2")
        Inspection.objects.create(object=self.obj, date_start=moment(2026, 12, 31, 23, 59), form="onsite",
                                  legacy_source="main", result="акт", legacy_extra={
                                      "КодЕРКНМПод": "legacy-knm", "НомПровПод": "2", "МСППод1": "Нет",
                                      "НомПровЗак": "3", "МСПЗак": "Да",
                                  })
        Inspection.objects.create(object=self.obj, date_start=moment(2026, 12, 30))
        Inspection.objects.create(object=self.obj, date_start=moment(2027, 1, 1, 0), result="акт")
        AdminCase.objects.create(inspection=self.check, protocol_no="П-2", protocol_date=START, article_koap="ч.1 ст.9.4")
        rows = {row[0]: row[-1] for row in activity_rows(Inspection.objects.all(), START, END)}
        self.assertEqual(rows["Количество проверок"], 2)
        self.assertEqual(rows["Количество КНМ"], 3)
        self.assertEqual(rows["Количество КНМ в отношении МСП"], 3)
        self.assertEqual(rows["Количество проверенных объектов"], 1)
        self.assertEqual(rows["Протоколы по ст. 9.4"], 1)

    def test_activity_prescriptions_payments_prevention_refusal_and_basis(self):
        self.check.kind = "unscheduled"
        self.check.unscheduled_basis = "совместно с прокуратурой"
        self.check.save()
        AdminCase.objects.create(inspection=self.check, prescription_no="П-2", prescription_date=START,
                                 resolution_no="ПСТ-2", resolution_date=START, fine=100, paid_amount=79,
                                 paid_date=date(2027, 1, 1), article_koap="ч.1 ст.9.4",
                                 legacy_extra={"СрокИсполнен": "2026-03-01"})
        AdminCase.objects.create(inspection=self.check, prescription_no="П-3", prescription_date=START,
                                 paid_amount=37, paid_date=END, legacy_extra={"ИсполнПредпис": "Не исполнено"})
        Refusal.objects.create(inspection=self.check, date=START, number="О-2")
        Refusal.objects.create(inspection=self.check, date=END, number="")
        PreventiveMeasure.objects.create(object=self.obj, conducted_date=START, inspector=self.inspector)
        other = Inspector.objects.create(full_name="Другой инспектор")
        PreventiveMeasure.objects.create(object=self.obj, conducted_date=START, inspector=other)
        rows = {row[0]: row[-1] for row in activity_rows(Inspection.objects.all(), START, END, inspector=self.inspector)}
        for label, amount in {
            "Выдано предписаний": 2, "Исполнено предписаний": 1, "Не исполнено предписаний": 1,
            "Вынесено постановлений": 1, "Наложено штрафов": 1, "Сумма штрафов, руб.": 100, "Уплачено, руб.": 37,
            "Постановления по ст. 9.4": 1, "Отказы в выдаче заключения": 1, "Профилактические мероприятия": 1,
            "Совместные проверки с прокуратурой": 1, "Проверки по требованию прокуратуры": 0,
        }.items():
            self.assertEqual(rows[label], amount, label)

    def test_executor_report_uses_access_object_codes_and_case_date(self):
        lead = self.inspector.full_name
        self.check.legacy_source = "main"
        self.check.legacy_extra = {"Код": "301", "ФИОПровер": lead}
        self.check.save()
        for code in ("301", "302"):
            Inspection.objects.create(legacy_source="main", legacy_extra={"Код": code},
                                      date_start=moment(2026, 3, 10), result="Составлен акт")
        Inspection.objects.create(legacy_source="js", legacy_extra={"Код": "999"},
                                  date_start=moment(2026, 3, 10), result="Составлен акт")
        common = {"inspection": self.check, "legacy_source": "main", "protocol_date": date(2027, 1, 5),
                  "article_koap": "ч.2 ст.9.5"}
        AdminCase.objects.create(**common, legacy_extra={"ДатаПроверки": "2026-02-01", "Исполнит": lead})
        AdminCase.objects.create(**common, legacy_extra={"ДатаПроверки": "2026-02-01", "Исполнит": "Другой инспектор"})
        AdminCase.objects.create(**common, legacy_extra={"ДатаПроверки": "2025-02-01", "Исполнит": lead})
        rows = {r[0]:r[1:] for r in executor_activity_rows(Inspection.objects.all(), START, END)}
        self.assertEqual(rows["Количество проверок"][-1], 3)
        self.assertEqual(rows["Количество проверенных объектов"], ("", "", "", 2))
        self.assertEqual(rows["Составлено протоколов"][-1], 1)
        self.assertEqual(rows["Протоколы по ст. 9.5 ч.2"][-1], 1)

    def test_inspection_activity_uses_original_refusal_link_and_default_year(self):
        self.obj.legacy_source = "main"
        self.obj.legacy_code = 135
        self.obj.save()
        for raw_code in ("135", "10135"):
            check = Inspection.objects.create(
                object=self.obj, district=self.district, legacy_source="main",
                legacy_extra={"Код": raw_code}, date_start=moment(2026, 4, 1),
            )
            Refusal.objects.create(
                inspection=check, object=self.obj, legacy_source="main", number=raw_code,
                date=date(2026, 4, 2),
            )
        rows = {r[0]: r[1:] for r in inspection_activity_rows(Inspection.objects.all(), START, END)}
        self.assertEqual(rows["Отказы в выдаче заключения"], (1, 0, 0, 1))
        with patch("workplace.activity_views.timezone.localdate", return_value=date(2026, 12, 12)):
            response = self.client.get(self.url("report", "inspection-activity"))
        self.assertContains(response, 'value="2026-01-01"')
        self.assertContains(response, 'value="2026-12-31"')

    def test_legacy_sro_matches_object_party_and_output_time(self):
        self.check.legacy_source = "main"
        self.check.legacy_extra = {"НомУведСРО": "ИСХ-1", "ДатаУведСРО": "2026-02-02",
                                   "ПредметПровСРО": "Предмет для СРО", "УведПодпис": self.inspector.short_name}
        self.check.date_end = moment(2026, 2, 1, 14)
        self.check.save()
        address = self.url("sro_pdf", self.check.pk, "developer")
        self.assertEqual(self.client.get(address).status_code, 404)
        issue = Violation.objects.create(inspection=self.check, text="Историческое нарушение", violator="застр")
        text = self.printed(address)
        for value in ("ИСХ-1", "01.02.2026 10:00:00", "01.02.2026 14:00:00", "Предмет для СРО", self.org.sro_name):
            self.assertIn(value, text)
        self.assertNotIn(issue.text, text)

    def test_violations_classification_and_fixed_date(self):
        kind = ViolationType.objects.create(name="Земляные работы")
        for fixed, requirement in ((END, self.requirement), (date(2027, 1, 1), self.requirement), (None, None)):
            Violation.objects.create(inspection=self.check, requirement=requirement, violation_type=kind,
                                     text="Проверка подсчёта", fixed_date=fixed)
        detail = list(requirement_rows(Inspection.objects.all(), START, END))
        self.assertEqual(detail[0][-3:], ("ГСН48-1: 2 / 1", 3, 1))
        self.assertEqual(detail[-1][-2:], (3, 1))
        summary = list(inspection_violation_rows(Inspection.objects.all(), START, END))
        self.assertEqual(summary[0][-4:], ("составлен акт", "Земляные работы: 3 / 1", 3, 1))

    def test_violation_reports_use_access_numbering_and_deadline(self):
        self.obj.legacy_source = "main"
        self.obj.legacy_code = 135
        self.obj.work_type_raw = "строительство"
        self.obj.save()
        check = Inspection.objects.create(
            district=self.district, date_start=moment(2026, 8, 1), legacy_source="main",
            legacy_extra={"Код": "135", "КодПров": "8256", "ВидПров": "итоговая", "Результат": ""},
        )
        Inspection.objects.create(
            district=self.district, date_start=moment(2026, 12, 31), legacy_source="main",
            legacy_extra={"Код": "135", "КодПров": "8257", "Результат": "Составлен акт"},
        )
        Violation.objects.create(inspection=check, legacy_source="main", text="")
        for seq, clock_time in enumerate(("00:00:00", "12:00:00"), start=1):
            Violation.objects.create(
                inspection=check, legacy_source="main", seq_no=seq, text="Историческое нарушение",
                fixed_date=END, legacy_extra={
                    "НаимТреб": "ГСН48-1", "КодВидаНар": "1", "СрокФактичВыполнен": f"{END}T{clock_time}",
                },
            )
        Violation.objects.create(inspection=check, legacy_source="js", seq_no=3, text="Из журнала ЖС")
        rows = list(requirement_rows(Inspection.objects.filter(legacy_source="main"), START, END))
        self.assertEqual([row for row in rows if row[0]], [
            ("8256", self.obj.name, "01.08.2026", "Программная проверка", "строительство", "ГСН48-1: 2 / 1", 2, 1),
        ])
        self.assertEqual(rows[-1], ("", "Всего", "", "", "", "ГСН48-1: 2 / 1", 2, 1))
        summary = list(inspection_violation_rows(Inspection.objects.filter(legacy_source="main"), START, END))
        category = "1. Земляные работы, устройство фундаментов: 2 / 1"
        self.assertEqual([row for row in summary if row[0]], [
            ("8256", self.obj.name, "01.08.2026", "Программная проверка", "строительство", "", category, 2, 1),
        ])
        self.assertEqual(summary[-1], ("", "Всего", "", "", "", "", category, 2, 1))

    def test_object_reports_filters_without_duplicate_events(self):
        for day in (2, 3):
            Suspension.objects.create(object=self.obj, suspended_date=date(2026, 2, day))
        ConstructionObject.objects.create(name="ЗОС с начала периода", district=self.district, case_number="2",
                                           case_started=date(2025, 1, 2), conclusion_date=START)
        ConstructionObject.objects.create(name="Объект вне периода", district=self.district, case_number="3",
                                           case_started=date(2027, 1, 1))
        self.assertEqual(list(district_rows(ConstructionObject.objects.all(), START, END))[-1][2:4], (1, 1))
        self.assertEqual(len(list(construction_rows(ConstructionObject.objects.all(), START, END))), 2)
        self.assertEqual(list(purpose_rows(ConstructionObject.objects.all(), START, END))[-2][2:], (1, 0, 0, 0, 1))

    def test_supervised_report_matches_access_r242_selection(self):
        source_with_developer = {"НеПоднадзорнОбъект": None, "КодЗастр": "123"}
        cases = (
            ("А-1", {"archive_note": "Дело передано", "is_archived": True, "legacy_extra": source_with_developer}),
            ("А-2", {"legacy_extra": {"НеПоднадзорнОбъект": "0", "КодЗастр": None}}),
            ("А-3", {"legacy_extra": {"НеПоднадзорнОбъект": None, "КодЗастр": None}}),
            ("А-4", {"is_not_supervised": True, "legacy_extra": source_with_developer}),
            ("А-5", {"legacy_source": "js", "legacy_extra": source_with_developer}),
            ("А-6", {"is_written_off": True, "legacy_extra": source_with_developer}),
            ("А-7", {"conclusion_date": START, "legacy_extra": source_with_developer}),
        )
        for case_number, values in cases:
            ConstructionObject.objects.create(
                name=case_number, district=self.district, case_number=case_number,
                **({"legacy_source": "main"} | values),
            )
        rows = supervised_rows(ConstructionObject.objects.all(), START, date(2026, 12, 11))
        self.assertCountEqual([row[1] for row in rows], [self.obj.case_number, "А-1", "А-2"])

    def test_frozen_report_uses_main_journal_and_latest_event(self):
        archived = ConstructionObject.objects.create(
            name="В архиве", district=self.district, case_number="А-1", legacy_source="main", is_archived=True,
        )
        resumed = ConstructionObject.objects.create(
            name="Работы возобновлены", district=self.district, case_number="А-2", legacy_source="main",
        )
        housing = ConstructionObject.objects.create(
            name="Карточка ЖС", district=self.district, case_number="А-3", legacy_source="js",
        )
        for obj, source, seq, suspended, restarted in (
            (archived, "main", "9", date(2026, 2, 1), date(2026, 2, 3)),
            (archived, "main", "10", START, None),
            (archived, "js", "901", date(2026, 3, 1), date(2026, 3, 10)),
            (resumed, "main", "19", START, None),
            (resumed, "main", "20", date(2026, 2, 1), date(2026, 2, 5)),
            (housing, "main", "111", START, None),
            (self.obj, "", "", START, date(2027, 1, 5)),
        ):
            Suspension.objects.create(
                object=obj, legacy_source=source, legacy_extra={"НомПП": seq} if seq else {},
                suspended_date=suspended, resumed_date=restarted,
            )
        rows = list(frozen_rows(ConstructionObject.objects.all(), START, END))
        self.assertCountEqual([(row[1], row[-2]) for row in rows],
                              [(archived.case_number, "01.02.2026"), (self.obj.case_number, "01.01.2026")])

    def test_district_report_counts_conclusions_separately_and_uses_access_final_checks(self):
        closed = ConstructionObject.objects.create(
            name="С заключением", district=self.district, case_number="Р-1", legacy_source="main",
            construction_class="housing", conclusion_date=date(2026, 3, 5),
        )
        Suspension.objects.create(object=closed, suspended_date=START)
        for number, source_archive in (("Р-2", None), ("Р-3", "")):
            obj = ConstructionObject.objects.create(
                name=number, district=self.district, case_number=number, legacy_source="main",
                legacy_extra={"СданоВАрхив": source_archive}, construction_class="housing", start_date=START,
            )
            Inspection.objects.create(
                object=obj, kind=InspectionKind.FINAL, date_start=moment(2026, 6, 1),
                legacy_source="main", legacy_extra={"Результат": ""},
            )
        ConstructionObject.objects.create(
            name="Перенесён из ЖС", district=self.district, case_number="Р-4", legacy_source="js",
            construction_class="housing",
        )
        rows = list(district_rows(ConstructionObject.objects.all(), START, END))
        self.assertEqual(rows, [
            (self.district.name, "1.Объекты жилищного назначения", 4, 1, 0, 1, 1),
            ("Итого", "", 4, 1, 0, 1, 1),
        ])

    def test_construction_report_matches_access_period_and_numbered_objects(self):
        self.district.legacy_code = 19
        self.district.save(update_fields=["legacy_code"])
        cases = (
            ("С-1", {"conclusion_date": START, "is_archived": True}),
            ("С-2", {"case_started": END, "legacy_extra": {"НачатоДело": "2026-12-31T00:00:00.000"}}),
            ("С-3", {"case_started": END, "legacy_extra": {"НачатоДело": "2026-12-31T00:00:00.003"}}),
            ("С-4", {"legacy_source": "js"}),
            ("С-5", {"conclusion_date": date(2025, 12, 31)}),
            ("С-6", {"legacy_extra": {"НомерДела": None}}),
        )
        for case_number, values in cases:
            obj = ConstructionObject.objects.create(
                name=case_number, district=self.district, case_number=case_number,
                **({"legacy_source": "main", "case_started": START} | values),
            )
            if case_number == "С-6":
                LegacyRecord.objects.create(
                    table="ОбъектыЖС", key="construction-housing-number", source_data={"НомерДела": case_number},
                    content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk,
                )
        rows = construction_rows(ConstructionObject.objects.all(), START, END)
        self.assertCountEqual([row[2] for row in rows], [self.obj.case_number, "С-1", "С-2"])

    def test_work_type_report_uses_access_date_condition_and_class_totals(self):
        selected = date(2026, 3, 31)
        archived = ConstructionObject.objects.create(
            name="В архиве", district=self.district, case_number="В-1", legacy_source="main", is_archived=True,
            construction_class="housing", work_type="construction", case_started=START, start_date=START,
            quantity=10.125,
        )
        Suspension.objects.create(
            object=archived, legacy_source="main", suspended_date=date(2026, 4, 5), legacy_extra={"НомПП": "10"},
        )
        for case_number, flag in (("В-2", "0"), ("В-3", None)):
            ConstructionObject.objects.create(
                name=case_number, district=self.district, case_number=case_number, legacy_source="main",
                legacy_extra={"НеПоднадзорнОбъект": flag}, construction_class="housing", work_type="reconstruction",
                case_started=date(2026, 4, 1), quantity=20.25,
            )
        rows = list(work_type_rows(ConstructionObject.objects.all(), START, selected))
        category = "1.Объекты жилищного назначения"
        self.assertEqual(rows, [
            (category, "Строительство", 2, 1, 0, ""),
            (category, "Реконструкция", 1, 0, 1, ""),
            (category, "По классу", 3, 1, 1, "30.375"),
            ("Итого объектов", "", 3, 1, 1, "30.375"),
        ])

    def test_objects_by_executor_counts_independent_statuses_and_department_totals(self):
        other_department = Department.objects.get(code=3)
        obj = ConstructionObject.objects.create(
            name="С выданным заключением", district=self.district, case_number="СИ-1", legacy_source="main",
            inspector=self.inspector, department=self.department, conclusion_date=date(2026, 4, 5),
        )
        Suspension.objects.create(object=obj, suspended_date=START)
        ConstructionObject.objects.create(
            name="В другом отделе", district=self.district, case_number="СИ-2", inspector=self.inspector,
            department=other_department, start_date=START,
        )
        rows = list(inspector_object_rows(ConstructionObject.objects.all(), START, END))
        self.assertEqual(rows, [
            (self.department.name, self.inspector.short_name, 2, 1, 1, 0, -1, 1),
            (self.department.name, "Итого по отделу", 2, 1, 1, 0, -1, 1),
            (other_department.name, self.inspector.short_name, 1, 0, 0, 0, 1, 0),
            (other_department.name, "Итого по отделу", 1, 0, 0, 0, 1, 0),
            ("", "Итого по инспекции", 3, 1, 1, 0, 0, 1),
        ])

    def test_purpose_report_matches_access_class_kind_and_department_counts(self):
        industrial = Department.objects.get(code=2)
        ConstructionObject.objects.create(
            name="Сдан в архив", district=self.district, case_number="Н-1", legacy_source="main",
            department=self.department, is_archived=True, legacy_extra={"ВидОбъекта": "Жилищное строительство"},
        )
        ConstructionObject.objects.create(
            name="Без класса", district=self.district, case_number="Н-2", legacy_source="main",
            department=industrial, legacy_extra={"ВидОбъекта": "Учебный полигон"},
        )
        ConstructionObject.objects.create(
            name="Без вида и отдела", district=self.district, case_number="Н-3", construction_class="housing",
        )
        ConstructionObject.objects.create(
            name="Зарегистрирован после полуночи", district=self.district, case_number="Н-4", legacy_source="main",
            case_started=END, legacy_extra={"НачатоДело": f"{END}T12:00:00"},
        )
        rows = list(purpose_rows(ConstructionObject.objects.exclude(pk=self.obj.pk), START, END))
        category = "1.Объекты жилищного назначения"
        self.assertEqual(rows, [
            ("", "Учебный полигон", 0, 1, 0, 0, 1),
            ("", "Итого по классу", 0, 1, 0, 0, 0),
            (category, "", 0, 0, 0, 0, 0),
            (category, "Жилищное строительство", 1, 0, 0, 0, 1),
            (category, "Итого по классу", 1, 0, 0, 0, 2),
            ("", "Итого объектов по отделам", 1, 1, 0, 0, 2),
            ("", "Итого объектов по инспекции", "", "", "", "", 2),
        ])

    def test_final_inspections_include_prior_years_and_print_only_single_check_dates(self):
        old = ConstructionObject.objects.create(
            name="Проверен в прошлом году", district=self.district, case_number="И-1",
            legacy_source="main", legacy_code=101,
        )
        repeated = ConstructionObject.objects.create(
            name="Проверен дважды", district=self.district, case_number="И-2",
            legacy_source="main", legacy_code=102,
        )
        archived = ConstructionObject.objects.create(
            name="Архивная отметка", district=self.district, case_number="И-3", legacy_source="main",
            legacy_extra={"СданоВАрхив": ""},
        )
        for obj, when in (
            (old, moment(2025, 9, 2)), (repeated, moment(2025, 9, 3)),
            (repeated, moment(2026, 6, 1)), (archived, moment(2026, 8, 1)),
        ):
            Inspection.objects.create(
                object=obj, kind=InspectionKind.FINAL, date_start=when, legacy_source="main",
                legacy_extra={"Результат": ""},
            )
        rows = list(final_inspection_rows(ConstructionObject.objects.all(), None, END))
        self.assertCountEqual([(row[2], row[3], row[-1]) for row in rows],
                              [(101, "И-1", "02.09.2025"), (102, "И-2", "")])
        rows = list(final_inspection_rows(ConstructionObject.objects.all(), START, END))
        self.assertEqual([(row[3], row[-1]) for row in rows], [("И-2", "")])
        response = self.client.get(self.url("report", "final-inspections"), {"end": END})
        self.assertEqual(response["Content-Type"], "application/pdf")

    def test_each_report_endpoint_builds_pdf_and_enforces_access(self):
        self.check.kind = "final"
        self.check.save()
        Suspension.objects.create(object=self.obj, suspended_date=START, resumed_date=END)
        Violation.objects.create(inspection=self.check, requirement=self.requirement, text="Проверка PDF")
        listing = self.client.get(self.url("journals"))
        for key, spec in REPORTS.items():
            with self.subTest(key=key):
                self.assertContains(listing, spec[0])
                filters = {"end": END.isoformat()}
                if key not in AS_OF_REPORTS:
                    filters["start"] = START.isoformat()
                if key.startswith("executor-"):
                    filters["inspector"] = self.inspector.pk
                if key in DISTRICT_REPORTS:
                    filters["district"] = self.district.pk
                pdf = self.client.get(self.url("report", key), filters)
                self.assertEqual(pdf["Content-Type"], "application/pdf")
                self.assertTrue(pdf.content.startswith(b"%PDF-"))
        self.assertContains(self.client.get(self.url("report", "executor-activity"), {
            "start": START, "end": END}), "Обязательное поле")
        outsider = get_user_model().objects.create_user("limited-reports")
        outsider.user_permissions.add(Permission.objects.get(codename="view_constructionobject"))
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(self.url("report", "inspection-violations")).status_code, 403)
        self.assertNotContains(self.client.get(self.url("journals")), "Количество нарушений по инспекции")

    def test_migrations_populate_legacy_fields_preserve_raw_and_grant_group(self):
        self.obj.legacy_source = "main"
        extra = {"НомПриказа": "Архив ПР", "ДатаИзвещНачало": "2026-02-05T00:00:00",
                 "ПрочХарактер": "Архивная характеристика", "ПрограммаУтверждена": self.inspector.short_name}
        self.obj.legacy_extra = extra
        self.obj.save()
        self.check.legacy_source = "main"
        self.check.legacy_extra = {"Текст": "Старый текст акта", "ПредметПроверки": "Старый этап",
                                   "ПредметПроверки1": "Старый предмет",
                                   "ПредстДокум": "Старые документы", "НомУведСРО": "ИСХ-1", "УведПодпис": self.inspector.short_name}
        self.check.save()
        edited_check = Inspection.objects.create(object=self.obj, legacy_source="main",
            legacy_extra={"Текст": "Старый текст", "ПредметПроверки": "Историческое событие"})
        group = Group.objects.create(name="Инспекторы")
        editor = SimpleNamespace(connection=connection)
        object_migration = import_module("core.migrations.0006_fill_object_document_fields")
        object_migration.fill_fields(apps, editor)
        object_migration.grant_existing_group(apps, editor)
        fill_program = import_module("inspections.migrations.0009_fill_inspection_program_fields").fill_program
        fill_program(apps, editor)
        Inspection.objects.filter(pk=edited_check.pk).update(program_event="Текст уточнён инспектором")
        import_module("inspections.migrations.0010_correct_program_event").correct_program_events(apps, editor)
        self.obj.refresh_from_db()
        self.check.refresh_from_db()
        self.assertEqual(self.obj.legacy_extra, extra)
        self.assertEqual(self.obj.assignment_date, START)
        self.assertEqual(self.obj.start_notice_date, date(2026, 2, 5))
        self.assertEqual(self.obj.program_approver, self.inspector.full_name)
        self.assertEqual(self.obj.program_approver_position, self.inspector.position)
        self.assertEqual(group.permissions.filter(content_type__model="organization").count(), 3)
        self.assertEqual(self.check.provided_documents, "Старые документы")
        self.assertEqual(self.check.program_event, "Старый этап")
        edited_check.refresh_from_db()
        self.assertEqual(edited_check.program_event, "Текст уточнён инспектором")
        Violation.objects.create(inspection=self.check, text="Историческое нарушение", violator="застр")
        self.assertIn("ИСХ-1", self.printed(self.url("sro_pdf", self.check.pk, "developer")))
