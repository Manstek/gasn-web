"""Проверки границы серверной конфигурации и готовности БД."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from django.db import OperationalError
from django.test import SimpleTestCase, TestCase, override_settings


class LanSettingsTests(SimpleTestCase):
    def settings_process(self, **overrides):
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        for key in list(env):
            if key.startswith(("DJANGO_", "POSTGRES_", "GASN_")):
                del env[key]
        env.update({
            "DJANGO_SETTINGS_MODULE": "config.lan_settings",
            "DJANGO_SECRET_KEY": "server-test-secret-" * 5,
            "DJANGO_ALLOWED_HOSTS": "10.23.0.12, gasn.office",
            "POSTGRES_DB": "server_test", "POSTGRES_USER": "server_test",
            "POSTGRES_PASSWORD": "server-test-password-" * 3,
            "POSTGRES_HOST": "db",
        })
        env.update(overrides)
        code = (
            "import json; from django.conf import settings as s; "
            "print(json.dumps(dict(debug=s.DEBUG,hosts=s.ALLOWED_HOSTS,"
            "port=s.DATABASES['default']['PORT'],secure=s.SESSION_COOKIE_SECURE,csrf=s.CSRF_COOKIE_SECURE,"
            "redirect=s.SECURE_SSL_REDIRECT,photo=str(s.PHOTO_ROOT),dotenv=__import__('os').environ['GASN_LOAD_DOTENV'])))"
        )
        return subprocess.run([sys.executable, "-c", code], env=env,
                              cwd=Path(__file__).resolve().parent.parent,
                              capture_output=True, text=True, encoding="utf-8")

    def test_server_ignores_dev_dotenv_and_debug(self):
        result = self.settings_process(DJANGO_DEBUG="1", GASN_LOAD_DOTENV="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertFalse(data["debug"])
        self.assertEqual(data["dotenv"], "0")
        self.assertEqual(data["hosts"], ["10.23.0.12", "gasn.office", "localhost"])
        self.assertEqual(data["port"], "5432")
        self.assertEqual(data["photo"].replace("\\", "/"), "/data/photo_store")
        self.assertFalse(data["secure"])
        self.assertFalse(data["redirect"])

    def test_rejects_missing_or_development_credentials_and_wildcards(self):
        for values in [
            {"DJANGO_SECRET_KEY": ""}, {"DJANGO_SECRET_KEY": "dev-only-change-me"},
            {"POSTGRES_PASSWORD": "gasn"}, {"POSTGRES_HOST": ""},
            {"DJANGO_ALLOWED_HOSTS": "*"}, {"DJANGO_ALLOWED_HOSTS": "http://10.23.0.12"},
            {"GASN_HTTPS": "yes"},
        ]:
            with self.subTest(values=values):
                self.assertNotEqual(self.settings_process(**values).returncode, 0)

    def test_https_requires_secure_cookies_and_redirect(self):
        result = self.settings_process(GASN_HTTPS="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["secure"])
        self.assertTrue(data["csrf"])
        self.assertTrue(data["redirect"])


@override_settings(ROOT_URLCONF="config.lan_urls")
class HealthTests(TestCase):
    def test_ready_with_database(self):
        response = self.client.get("/healthz/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_database_failure_does_not_expose_details(self):
        with patch("config.lan_urls.connection.cursor", side_effect=OperationalError("private connection details")):
            response = self.client.get("/healthz/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})
        self.assertNotContains(response, "private", status_code=503)

    def test_health_is_read_only(self):
        self.assertEqual(self.client.post("/healthz/").status_code, 405)
