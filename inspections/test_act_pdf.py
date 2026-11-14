from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from reportlab.platypus import Paragraph

from .act_pdf import PARTIES, registry_url, render_act
from .models import Inspection, InspectionForm, InspectionParticipant, Violation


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
        ]
        with patch("inspections.act_pdf.Paragraph", wraps=Paragraph) as paragraph:
            result = render_act(self.act, PARTIES[1], violations)
        text = " ".join(call.args[0] for call in paragraph.call_args_list)
        self.assertTrue(result.startswith(b"%PDF-"))
        self.assertIn("ДОКУМЕНТАРНОЙ", text)
        self.assertIn("Требование заказчика", text)
        self.assertNotIn("Требование застройщика", text)
        self.assertNotIn("Неопределённая организация", text)
        self.assertIn("требуют сверки: 1", text)
        self.assertIn("public-knm/87654321", text)
        self.assertIn("Данные &lt;объекта&gt; &amp; сведения", text)

    def test_qr_does_not_use_an_unverified_url(self):
        self.act.erknm_code = ""
        self.act.qr_code = "https://example.test/card"
        self.assertEqual(registry_url(self.act, PARTIES[0]), "")
