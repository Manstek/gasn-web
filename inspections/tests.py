"""Базовые проверки моделей и админки: создаются связанные записи, страницы админки открываются."""
from datetime import datetime, timezone

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import ConstructionObject, Department, District, Inspector, Organization, Permit
from inspections.models import Inspection, InspectionInspector, Violation, ViolationType


class ModelsAndAdminTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.district = District.objects.create(name="Чаплыгинский район")
        cls.inspector = Inspector.objects.create(full_name="Иванов Иван Иванович", short_name="Иванов")
        cls.org = Organization.objects.create(short_name="МУП «Водоканал»", inn="4800000000", is_customer=True)
        cls.obj = ConstructionObject.objects.create(
            legacy_code=8272, district=cls.district, name="Реконструкция водозабора",
            department=Department.objects.get(code=1), inspector=cls.inspector, customer=cls.org)
        Permit.objects.create(object=cls.obj, number="48-RU-1", seq=1)
        cls.inspection = Inspection.objects.create(
            object=cls.obj, district=cls.district, number=4, kind="final",
            date_start=datetime(2026, 7, 28, 9, tzinfo=timezone.utc), legacy_code_offset=10000)
        InspectionInspector.objects.create(inspection=cls.inspection, inspector=cls.inspector)
        Violation.objects.create(inspection=cls.inspection, text="Не представлена исполнительная документация",
                                 violation_type=ViolationType.objects.create(name="Документация"))
        cls.admin_user = get_user_model().objects.create_superuser("admin", "admin@example.com", "pass12345")

    def test_departments_seeded(self):
        self.assertEqual(list(Department.objects.values_list("code", flat=True)), [1, 2, 3, 4])

    def test_relations(self):
        self.assertEqual(self.obj.inspections.get().violations.count(), 1)
        self.assertEqual(list(self.inspection.inspectors.all()), [self.inspector])
        self.assertTrue(self.inspection.is_previous_program)
        self.assertEqual(self.org.objects_as_customer.get(), self.obj)

    def test_admin_pages_open(self):
        self.client.force_login(self.admin_user)
        for model in ["core/constructionobject", "core/organization", "core/inspector",
                      "inspections/inspection", "inspections/violation"]:
            app, name = model.split("/")
            with self.subTest(model=model):
                self.assertEqual(self.client.get(reverse(f"admin:{app}_{name}_changelist")).status_code, 200)
        for url in [reverse("admin:core_constructionobject_change", args=[self.obj.pk]),
                    reverse("admin:inspections_inspection_change", args=[self.inspection.pk]),
                    reverse("admin:inspections_inspection_changelist") + "?previous_program=yes"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
