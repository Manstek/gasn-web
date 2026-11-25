from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from reportlab.platypus import Paragraph, Table

from core.models import District, Inspector
from inspections.act_pdf import PrintDocument
from .letter_pdf import postal_address, render_outgoing_letter, reply_reference
from .models import IncomingLetter, OutgoingLetter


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


class LetterPDFTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("letter-pdf", is_staff=True)
        cls.executor = Inspector.objects.create(full_name="Исполнитель письма", phone="12-34-56")
        cls.incoming = IncomingLetter.objects.create(reg_no="СЕКРЕТНЫЙ ВХОДЯЩИЙ", correspondent="Секретный корреспондент")
        cls.letter = OutgoingLetter.objects.create(number="4/01-13", date=date(2026, 1, 13), subject="Тема письма",
            text="Первый абзац.\n\nВторой абзац <тег> & данные.", greeting="Уважаемый адресат!",
            attachments="Приложение: копия акта на 2 л.", signed_by="Подписант из карточки",
            addressee="Первый получатель", addressee_position="Директору первой организации",
            second_addressee="Второй получатель", second_addressee_position="Руководителю второй организации",
            street_type="ул.", street="Барашева", house="3а", apartment="0", postal_code="398059", locality="Липецк",
            district=District.objects.create(name="Липецкий район"), executor=cls.executor, reply_to=cls.incoming,
            reply_note="На № 17 от 10.01.2026", reply_reference="Исходная ссылка",
            legacy_source="main", legacy_key="print-test", legacy_extra={"ИсходныйТекст": "не менять"})

    def text(self):
        with patch.object(PrintDocument, "build", lambda pdf: "\n".join(story_text(pdf.story))):
            return render_outgoing_letter(self.letter)

    def grant(self, *names):
        self.user.user_permissions.add(*Permission.objects.filter(codename__in=names))

    def test_letter_keeps_all_own_fields_and_literal_markup(self):
        text = self.text()
        for value in ("13.01.2026", "4/01-13", "Тема письма", "Первый получатель", "Второй получатель",
                      "Директору первой организации", "Руководителю второй организации", "Уважаемый адресат!",
                      "Второй абзац <тег> & данные.", "Приложение: копия акта на 2 л.", "Подписант из карточки",
                      "Исполнитель письма", "12-34-56", "ул. Барашева, д. 3а, кв. 0", "398059"):
            self.assertIn(value, text)
        self.assertLess(text.index("ул. Барашева"), text.index("Второй получатель"))
        self.assertNotIn("Пузиков", text)
        self.assertNotIn("0742", text)
        self.assertNotIn("27-03-64", text)
        self.assertNotIn("СЕКРЕТНЫЙ ВХОДЯЩИЙ", text)
        self.assertNotIn("Секретный корреспондент", text)

    def test_prints_saved_reply_note_and_never_reads_linked_incoming(self):
        self.assertEqual(reply_reference(self.letter), "На № 17 от 10.01.2026")
        self.assertNotIn("На № На №", self.text())
        self.letter.reply_note = ""
        self.assertEqual(reply_reference(self.letter), "Исходная ссылка")
        self.letter.reply_reference = ""
        self.assertEqual(reply_reference(self.letter), "")
        self.assertNotIn("СЕКРЕТНЫЙ ВХОДЯЩИЙ", self.text())

    def test_address_without_street_does_not_lose_house_or_apartment(self):
        self.letter.street = ""; self.letter.street_type = ""
        self.assertIn("д. 3а, кв. 0", postal_address(self.letter))
        self.letter.district = None; self.letter.district_raw = "Исходный район"
        self.assertIn("Исходный район", postal_address(self.letter))

    def test_missing_signer_executor_and_dates_are_not_invented(self):
        self.letter.signed_by = ""; self.letter.executor = None; self.letter.date = None
        text = self.text()
        self.assertNotIn("Подписант из карточки", text)
        self.assertNotIn("Исполнитель:", text)
        self.assertNotIn("Пузиков", text)
        self.assertTrue(render_outgoing_letter(self.letter).startswith(b"%PDF-"))

    def test_historical_letters_and_empty_records_can_print(self):
        self.letter.date = date(2010, 1, 1)
        self.assertIn("01.01.2010", self.text())
        self.assertTrue(render_outgoing_letter(OutgoingLetter(number="Черновик")).startswith(b"%PDF-"))

    def test_long_body_addresses_and_attachments_paginate(self):
        self.letter.text = "Длинное письмо <тег> & текст. " * 1800
        self.letter.attachments = "Копия приложения. " * 300
        self.assertTrue(render_outgoing_letter(self.letter).startswith(b"%PDF-"))
        self.letter.text = "Короткий текст"; self.letter.attachments = ""
        self.letter.addressee_position = "Очень длинный адресат. " * 400
        self.assertTrue(render_outgoing_letter(self.letter).startswith(b"%PDF-"))

    def test_workplace_authorization_get_only_and_original_unchanged(self):
        url = reverse("workplace:outgoing_pdf", args=(self.letter.pk,))
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("view_outgoingletter")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertEqual(self.client.post(url).status_code, 405)
        self.assertContains(self.client.get(reverse("workplace:outgoing", args=(self.letter.pk,))), url)
        self.assertEqual(self.client.get(reverse("workplace:outgoing_pdf", args=(9999999,))).status_code, 404)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.legacy_extra, {"ИсходныйТекст": "не менять"})
        self.assertEqual(self.letter.signed_by, "Подписант из карточки")

    def test_admin_uses_same_permissions_and_get_only(self):
        url = reverse("admin:correspondence_outgoingletter_pdf", args=(self.letter.pk,))
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("change_outgoingletter")
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 405)
        self.assertEqual(self.client.get(reverse("admin:correspondence_outgoingletter_pdf", args=(9999999,))).status_code, 404)
