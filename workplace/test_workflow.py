"""Сквозной сценарий на новых записях, без полей снимка Access."""
from unittest.mock import patch
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from core.models import ConstructionObject, District, Inspector, Organization
from correspondence.models import LetterTemplate, OutgoingLetter
from inspections.act_pdf import PrintDocument
from inspections.models import AdminCase, Inspection, MandatoryRequirement, Violation
from inspections.test_case_pdf import story_text
from photos.models import Photo, PhotoLink
from workplace.test_photos import image_file


class InspectorWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("workflow-inspector")
        cls.user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label__in=["core", "inspections", "correspondence"],
            codename__regex=r"^(view|add|change)_"))
        cls.inspector = Inspector.objects.create(full_name="Тестов Инспектор Иванович", user=cls.user,
            position="Инспектор", position_dative="инспектором", name_dative="Тестовым Инспектором Ивановичем")
        cls.district = District.objects.create(name="Тестовый район")
        cls.org = Organization.objects.create(short_name='ООО "Тестовый подрядчик"',
            full_name='Общество "Тестовый подрядчик"', legal_address="Адрес организации для PDF", inn="1234567890")
        cls.template = LetterTemplate.objects.create(code="QA-WORKFLOW", greeting="Уважаемый получатель!",
            text="Направляем акт и предписание.", attachments="Приложение: акт и предписание.")
        cls.requirement = MandatoryRequirement.objects.create(code="QA-41", name="Защитное ограждение", law="Норма QA-41, п. 7")

    def setUp(self):
        self.client.force_login(self.user)

    def url(self, name, *args):
        return reverse("workplace:" + name, args=args)

    def post(self, name, data, *args):
        response = self.client.post(self.url(name, *args), data)
        self.assertEqual(response.status_code, 302,
            str(response.context["form"].errors) if response.context and "form" in response.context else response.content[:500])
        return response

    def printed(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF-"))
        with patch.object(PrintDocument, "build", lambda pdf: "\n".join(story_text(pdf.story))):
            return self.client.get(url).content.decode("utf8")

    def create_chain(self, form="onsite"):
        self.post("object_create", {"name": "Сценарий инспектора: новая школа", "address": "Адрес нового объекта",
            "district": self.district.pk, "case_number": "QA-41", "inspector": self.inspector.pk,
            "work_type": "construction", "contractor": self.org.pk})
        obj = ConstructionObject.objects.get(case_number="QA-41")
        initial = self.client.get(self.url("inspection_create", obj.pk)).context["form"].initial
        self.assertEqual(initial["inspectors"], [self.inspector.pk])
        self.post("inspection_create", {"number": 41, "kind": "program", "form": form,
            "date_start": "2026-11-25T09:00:00", "date_end": "2026-11-25T10:12:37",
            "act_date": "2026-11-25T10:30:00", "inspectors": [self.inspector.pk],
            "documentary_address": "Адрес проведения документарной проверки" if form == "documentary" else "",
            "place": "Место составления нового акта", "subject": "Предмет новой проверки",
            "order": "Приказ застройщика, не использовать для подрядчика"}, obj.pk)
        check = obj.inspections.get()
        self.post("participant_create", {"slot": "11", "organization": self.org.pk,
            "act_number": "41-П", "order": "Приказ подрядчика QA-41", "erknm_code": "123456789"}, check.pk)
        self.post("participant_create", {"slot": "2", "full_name": "Представитель нового подрядчика",
            "position": "по доверенности"}, check.pk)
        self.post("violation_create", {"seq_no": 1, "wording": "Отсутствует защитное ограждение",
            "requirement": self.requirement.pk, "violator": "под", "article_koap": "ч. 1 ст.9.4", "deadline": "2026-12-10",
            "measures": "Установить защитное ограждение"}, check.pk)
        issue = check.violations.get()
        self.assertFalse(issue.legacy_source)
        initial = self.client.get(self.url("case_create") + f"?inspection={check.pk}").context["form"].initial
        self.assertEqual(initial["inspection"], check)
        self.post("case_create", {"inspection": check.pk, "inspector": self.inspector.pk, "respondent_role": "contractor",
            "person_type": "Ю", "legal_entity": self.org.full_name,
            "protocol_no": "41-ПР", "protocol_date": "2026-11-25", "protocol_time": "11:12:37",
            "prescription_no": "41-ПД", "prescription_date": "2026-11-25", "prescription_deadline": "2026-12-10"})
        return obj, check, issue, AdminCase.objects.get(inspection=check)

    def test_new_object_to_documents_to_template_letter(self):
        obj, check, issue, case = self.create_chain()
        self.user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="photos", codename__in=["view_photo", "add_photo", "add_photolink"]))
        with TemporaryDirectory() as photo_root, self.settings(PHOTO_ROOT=photo_root):
            for _ in range(2):
                self.post("inspection_photo_upload", {"files": [image_file()], "violation": issue.pk}, check.pk)
            self.assertEqual(Photo.objects.count(), 1)
            self.assertEqual(PhotoLink.objects.count(), 3)
            photo = Photo.objects.get()
            response = self.client.get(self.url("photo", photo.pk))
            self.assertEqual(response.status_code, 200)
            self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG"))
            self.assertContains(self.client.get(self.url("object", obj.pk)), "Открыть фотографию 1")
            self.assertContains(self.client.get(self.url("inspection", check.pk)), "Открыть фотографию 1")
            self.assertContains(self.client.get(self.url("violation_edit", issue.pk)), "Открыть фотографию 1")
        self.assertContains(self.client.get(self.url("objects")), "QA-41")
        self.assertContains(self.client.get(self.url("inspections") + "?timing=all"), "41")
        act = self.printed(self.url("act_pdf", check.pk, "act", "contractor"))
        for value in ("41-П", "Приказ подрядчика QA-41", issue.text, "Норма QA-41"):
            self.assertIn(value, act)
        protocol = self.printed(self.url("case_pdf", case.pk, "protocol"))
        prescription = self.printed(self.url("case_pdf", case.pk, "prescription"))
        with self.subTest("Вид работ из новой карточки"):
            self.assertIn("При строительстве объекта", protocol)
            self.assertIn("ПРИ СТРОИТЕЛЬСТВЕ", prescription)
        with self.subTest("Реквизиты участника из формы проверки"):
            for text in (protocol, prescription):
                self.assertIn("Приказ подрядчика QA-41", text)
                self.assertIn("Представитель нового подрядчика", text)
            self.assertIn("составлен акт № 41-П", prescription)
        with self.subTest("Введённые описание и норма в предписании"):
            for value in (issue.text, "Норма QA-41", "п. 7", issue.measures, "10.12.2026"):
                self.assertIn(value, prescription)
        with self.subTest("Адрес нового контролируемого лица"):
            self.assertIn(self.org.legal_address, protocol)
        before = OutgoingLetter.objects.count()
        response = self.client.post(self.url("outgoing_create"), {"action": "apply_template",
            "letter_template": self.template.pk, "number": "QA-41/01-13", "object": obj.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(OutgoingLetter.objects.count(), before)
        self.assertEqual(str(response.context["form"]["object"].value()), str(obj.pk))
        self.post("outgoing_create", {"number": "QA-41/01-13", "date": "2026-11-25", "object": obj.pk,
            "executor": self.inspector.pk, "addressee": self.org.short_name, "signed_by": "Тестовый подписант",
            **{name: getattr(self.template, name) for name in ("greeting", "text", "attachments")}})
        letter = OutgoingLetter.objects.get(number="QA-41/01-13")
        self.assertEqual(letter.object, obj)
        text = self.printed(self.url("outgoing_pdf", letter.pk))
        for value in (self.template.text, self.template.attachments, "Тестовый подписант", "Тестов Инспектор"):
            self.assertIn(value, text)
        self.assertFalse(self.user.is_staff)
        self.assertFalse(self.user.is_superuser)
        for record in (obj, check, issue, case, letter):
            record.refresh_from_db()
            self.assertEqual(record.legacy_extra, {})

    def test_documentary_act_keeps_place_entered_in_new_inspection(self):
        obj, check, issue, case = self.create_chain(form="documentary")
        text = self.printed(self.url("act_pdf", check.pk, "act", "contractor"))
        self.assertIn("Адрес проведения документарной проверки", text.split("6. Место проведения проверки")[1].split("7.")[0])

    def test_other_case_entity_does_not_get_organizations_address(self):
        obj, check, issue, case = self.create_chain()
        case.legal_entity = "Совсем другое лицо"; case.save()
        text = self.printed(self.url("case_pdf", case.pk, "protocol"))
        self.assertNotIn(self.org.legal_address, text)

    def test_overhaul_and_missing_work_type_do_not_become_construction(self):
        obj, check, issue, case = self.create_chain()
        obj.work_type = "overhaul"; obj.save()
        self.assertIn("При капитальном ремонте", self.printed(self.url("case_pdf", case.pk, "protocol")))
        self.assertIn("ПРИ КАПИТАЛЬНОМ РЕМОНТЕ", self.printed(self.url("case_pdf", case.pk, "prescription")))
        obj.work_type = ""; obj.save()
        self.assertNotIn("При реконструкции", self.printed(self.url("case_pdf", case.pk, "protocol")))
        self.assertNotIn("КАПИТАЛЬНОМ РЕМОНТЕ", self.printed(self.url("case_pdf", case.pk, "prescription")))

    def test_new_documentary_address_required_but_legacy_missing_address_can_be_saved(self):
        obj, check, issue, case = self.create_chain()
        posted = {"form": "documentary", "documentary_address": "", "number": check.number}
        response = self.client.post(self.url("inspection_edit", check.pk), posted)
        self.assertEqual(response.status_code, 200)
        self.assertIn("documentary_address", response.context["form"].errors)
        check.legacy_source = "main"; check.legacy_key = "QA-legacy"; check.save()
        self.post("inspection_edit", posted, check.pk)
        check.refresh_from_db()
        self.assertEqual(check.documentary_address, "")
