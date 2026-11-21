from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import ConstructionObject, Department, District, Inspector
from correspondence.models import IncomingLetter, OutgoingLetter


class LetterWorkplaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("letter-inspector")
        cls.profile = Inspector.objects.create(full_name="Иванов Иван Иванович", user=cls.user)
        cls.other = Inspector.objects.create(full_name="Петров Пётр Петрович")
        cls.district = District.objects.create(name="Район писем")
        cls.department = Department.objects.get(code=1)
        cls.obj = ConstructionObject.objects.create(district=cls.district, name="Строительство школы", case_number="Д-15")
        cls.incoming = IncomingLetter.objects.create(
            reg_no="01-13/100", reg_date=date(2025, 1, 15), letter_no="П-50", letter_date=date(2025, 1, 14),
            correspondent="Отправитель школы", summary="Проверка школы", executor=cls.profile,
            district=cls.district, department=cls.department, deadline=timezone.localdate()-timedelta(days=1),
            completion_mark="Старая отметка", legacy_source="main", legacy_key="100",
            legacy_extra={"ИсходныйТекст": "сохранить"}, district_raw="Исходный район")
        cls.foreign = IncomingLetter.objects.create(reg_no="Другой", executor=cls.other)
        cls.outgoing = OutgoingLetter.objects.create(
            number="25/01-13", date=date(2025, 1, 20), addressee="Получатель", text="Ответ школы", executor=cls.profile,
            reply_to=cls.incoming, object=cls.obj, reply_reference="На П-50 от 14.01.2025", reply_note="Старая ссылка",
            legacy_source="main", legacy_key="25", legacy_extra={"ИсходныйНомер": "25"}, district_raw="Старый район")
        cls.foreign_outgoing = OutgoingLetter.objects.create(number="Другой исходящий", executor=cls.other)

    def setUp(self):
        self.client.force_login(self.user)

    def grant(self, *names):
        self.user.user_permissions.add(*Permission.objects.filter(codename__in=names))

    def url(self, name, *args):
        return reverse("workplace:"+name, args=args)

    def test_login_and_independent_incoming_outgoing_permissions(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url("incoming_list")).status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url("incoming_list")).status_code, 403)
        self.grant("view_incomingletter")
        self.assertContains(self.client.get(self.url("incoming_list")), "01-13/100")
        self.assertEqual(self.client.get(self.url("outgoing_list")).status_code, 403)
        self.assertNotContains(self.client.get(self.url("incoming", self.incoming.pk)), "25/01-13")
        self.assertNotIn("relation", self.client.get(self.url("incoming_list")).context["filter"].fields)
        self.assertContains(self.client.get(self.url("dashboard")), "Входящие письма · 1")

    def test_personal_scope_and_unlinked_account(self):
        self.grant("view_incomingletter", "view_outgoingletter")
        self.assertEqual(list(self.client.get(self.url("incoming_list")).context["page"]), [self.incoming])
        self.assertEqual(list(self.client.get(self.url("outgoing_list")).context["page"]), [self.outgoing])
        self.assertEqual(self.client.get(self.url("incoming_list"), {"scope": "all"}).context["page"].paginator.count, 2)
        self.profile.user = None
        self.profile.save()
        response = self.client.get(self.url("incoming_list"))
        self.assertEqual(response.context["page"].paginator.count, 2)
        self.assertEqual(self.client.get(self.url("incoming_list"), {"scope": "mine"}).context["page"].paginator.count, 0)

    def test_filters_use_registration_date_and_reply_link_without_duplicate_rows(self):
        self.grant("view_incomingletter", "view_outgoingletter")
        OutgoingLetter.objects.create(number="Второй ответ", reply_to=self.incoming)
        filters = {"q": "П-50", "start": "2025-01-15", "end": "2025-01-15",
                   "district": self.district.pk, "executor": self.profile.pk, "department": self.department.pk,
                   "relation": "with_reply"}
        self.assertEqual(list(self.client.get(self.url("incoming_list"), filters).context["page"]), [self.incoming])
        self.assertEqual(self.client.get(self.url("incoming_list"), {"end": "2025-01-14"}).context["page"].paginator.count, 0)
        self.assertEqual(self.client.get(self.url("outgoing_list"), {"q": "Ответ школы", "relation": "linked"}).context["page"].paginator.count, 1)
        response = self.client.get(self.url("incoming", self.incoming.pk))
        self.assertEqual(response.context["replies"].paginator.count, 2)

    def test_deadline_filter_is_based_on_explicit_reply_not_raw_mark(self):
        self.grant("view_incomingletter", "view_outgoingletter")
        self.assertEqual(self.client.get(self.url("incoming_list"), {"relation": "overdue"}).context["page"].paginator.count, 0)
        self.outgoing.reply_to = None
        self.outgoing.save()
        response = self.client.get(self.url("incoming_list"), {"relation": "overdue"})
        self.assertEqual(list(response.context["page"]), [self.incoming])
        self.assertContains(response, "Старая отметка")

    def test_bad_filters_and_reply_identifiers_return_errors_not_server_failure(self):
        self.grant("view_incomingletter", "view_outgoingletter", "add_outgoingletter")
        for values in ({"start": "bad"}, {"district": "x"}, {"executor": "9"*100},
                       {"start": "2025-02-01", "end": "2025-01-01"}):
            response = self.client.get(self.url("incoming_list"), values)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["filter"].errors)
            self.assertEqual(response.context["page"].paginator.count, 0)
        for value in ("bad", "-1", "9"*100):
            self.assertEqual(self.client.get(self.url("outgoing_create"), {"reply": value}).status_code, 404)

    def test_view_permission_does_not_allow_writes(self):
        self.grant("view_incomingletter", "view_outgoingletter")
        for route, args in (("incoming_create", []), ("outgoing_create", []),
                            ("incoming_edit", [self.incoming.pk]), ("outgoing_edit", [self.outgoing.pk])):
            with self.subTest(route=route):
                self.assertEqual(self.client.post(self.url(route, *args), {}).status_code, 403)

    def test_incoming_create_edit_preserve_legacy_and_raw_district(self):
        self.grant("view_incomingletter", "add_incomingletter", "change_incomingletter")
        values = {"reg_no": "Вх-200", "reg_date": "2026-11-21", "correspondent": "Новое лицо",
                  "summary": "Содержание", "executor": self.profile.pk, "completion_mark": "Проверено"}
        response = self.client.post(self.url("incoming_create"), values)
        created = IncomingLetter.objects.get(reg_no="Вх-200")
        self.assertRedirects(response, self.url("incoming", created.pk))
        self.client.post(self.url("incoming_edit", self.incoming.pk), values)
        self.incoming.refresh_from_db()
        self.assertEqual(self.incoming.legacy_extra, {"ИсходныйТекст": "сохранить"})
        self.assertEqual(self.incoming.legacy_key, "100")
        self.assertEqual(self.incoming.district_raw, "Исходный район")
        self.assertEqual(self.incoming.completion_mark, "Проверено")

    def test_reply_creation_prefills_sender_and_saves_link(self):
        self.grant("view_incomingletter", "view_outgoingletter", "add_outgoingletter", "view_constructionobject")
        response = self.client.get(self.url("outgoing_create"), {"reply": self.incoming.pk})
        form = response.context["form"]
        self.assertEqual(form.initial["reply_to"], self.incoming)
        self.assertEqual(form.initial["addressee"], self.incoming.correspondent)
        self.assertEqual(form.initial["executor"], self.profile)
        self.assertContains(response, "15.01.2025")
        response = self.client.post(self.url("outgoing_create"), {"number": "100/01-13", "date": "2026-11-21",
            "addressee": self.incoming.correspondent, "reply_to": self.incoming.pk, "object": self.obj.pk,
            "executor": self.profile.pk, "subject": "Ответ", "text": "Текст ответа"})
        created = OutgoingLetter.objects.get(number="100/01-13")
        self.assertRedirects(response, self.url("outgoing", created.pk))
        self.assertEqual(created.reply_to, self.incoming)
        self.assertEqual(created.object, self.obj)
        self.assertContains(self.client.get(self.url("incoming", self.incoming.pk)), "100/01-13")

    def test_outgoing_edit_preserves_original_reference_and_bound_lookups(self):
        self.grant("view_outgoingletter", "change_outgoingletter", "view_incomingletter", "view_constructionobject")
        values = {"number": self.outgoing.number, "date": "2025-01-20", "text": "Изменённый ответ",
                  "reply_to": self.incoming.pk, "object": self.obj.pk, "reply_note": self.outgoing.reply_note}
        response = self.client.post(self.url("outgoing_edit", self.outgoing.pk), values)
        self.assertRedirects(response, self.url("outgoing", self.outgoing.pk))
        self.outgoing.refresh_from_db()
        self.assertEqual(self.outgoing.reply_reference, "На П-50 от 14.01.2025")
        self.assertEqual(self.outgoing.legacy_extra, {"ИсходныйНомер": "25"})
        self.assertEqual(self.outgoing.district_raw, "Старый район")
        self.assertEqual(self.outgoing.reply_to, self.incoming)
        self.assertEqual(self.outgoing.object, self.obj)
        self.assertContains(self.client.get(self.url("outgoing_edit", self.outgoing.pk)), "Отправитель школы")

    def test_disabled_references_cannot_be_forged_or_silently_cleared(self):
        self.grant("view_outgoingletter", "change_outgoingletter", "add_outgoingletter")
        response = self.client.get(self.url("outgoing_edit", self.outgoing.pk))
        self.assertNotContains(response, "Отправитель школы")
        self.assertTrue(response.context["form"].fields["reply_to"].disabled)
        values = {"number": self.outgoing.number, "reply_to": self.foreign.pk, "object": "99999"}
        self.assertEqual(self.client.post(self.url("outgoing_edit", self.outgoing.pk), values).status_code, 302)
        self.outgoing.refresh_from_db()
        self.assertEqual(self.outgoing.reply_to, self.incoming)
        self.assertEqual(self.outgoing.object, self.obj)
        self.assertEqual(self.client.get(self.url("outgoing_create"), {"reply": self.incoming.pk}).status_code, 403)

    def test_reference_lookup_limit_and_duplicate_registration_numbers_have_dates(self):
        self.grant("view_incomingletter", "view_constructionobject")
        IncomingLetter.objects.bulk_create([IncomingLetter(reg_no="Дубль", reg_date=date(2025, 1, day)) for day in range(1, 26)])
        result = self.client.get(self.url("incoming_lookup"), {"q": "Дубль"}).json()["results"]
        self.assertEqual(len(result), 20)
        self.assertIn("25.01.2025", result[0]["text"])
        self.assertEqual(self.client.get(self.url("incoming_lookup"), {"q": "Д"}).json()["results"], [])
        result = self.client.get(self.url("object_lookup"), {"q": "Д-15"}).json()["results"]
        self.assertEqual(result[0]["id"], self.obj.pk)

    def test_lookup_permissions_missing_records_and_csrf(self):
        self.assertEqual(self.client.get(self.url("incoming_lookup"), {"q": "100"}).status_code, 403)
        self.assertEqual(self.client.get(self.url("object_lookup"), {"q": "15"}).status_code, 403)
        self.grant("view_incomingletter", "change_incomingletter")
        self.assertEqual(self.client.get(self.url("incoming", 999999)).status_code, 404)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(self.url("incoming_edit", self.incoming.pk), {"reg_no": "Подмена"}).status_code, 403)
