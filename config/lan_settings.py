"""Сервер в офисной сети. Секреты передаются окружением, локальный .env не читается."""
import os

from django.core.exceptions import ImproperlyConfigured

os.environ["GASN_LOAD_DOTENV"] = "0"
from .settings import *  # noqa: E402,F403


def required(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ImproperlyConfigured(f"Не задана переменная {name}")
    return value


DEBUG = False
SECRET_KEY = required("DJANGO_SECRET_KEY")
if len(SECRET_KEY) < 50 or SECRET_KEY.startswith(("dev-only", "CHANGE_ME", "django-insecure-")):
    raise ImproperlyConfigured("DJANGO_SECRET_KEY: нужен отдельный случайный ключ от 50 символов")

ALLOWED_HOSTS = [host.strip() for host in required("DJANGO_ALLOWED_HOSTS").split(",") if host.strip()]
if not ALLOWED_HOSTS or any("*" in host or "://" in host or "/" in host for host in ALLOWED_HOSTS):
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS: перечислите адреса/имена без схемы, пути и масок")
if "localhost" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append("localhost")  # Внутренняя проверка готовности Gunicorn.

DATABASES["default"].update(  # noqa: F405
    NAME=required("POSTGRES_DB"), USER=required("POSTGRES_USER"),
    PASSWORD=required("POSTGRES_PASSWORD"), HOST=required("POSTGRES_HOST"),
    PORT=os.environ.get("POSTGRES_PORT", "5432"),
    CONN_MAX_AGE=60, CONN_HEALTH_CHECKS=True,
    OPTIONS={"connect_timeout": 5},
)
if len(DATABASES["default"]["PASSWORD"]) < 20 or DATABASES["default"]["PASSWORD"].startswith("CHANGE_ME"):
    raise ImproperlyConfigured("POSTGRES_PASSWORD: нужен отдельный случайный пароль от 20 символов")

STATIC_URL = "/static/"
MEDIA_URL = "/media/"
MEDIA_ROOT = Path("/data/media")  # noqa: F405
PHOTO_ROOT = Path("/data/photo_store")  # noqa: F405
CSRF_TRUSTED_ORIGINS = [value.strip() for value in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if value.strip()]

# Только nginx имеет доступ к web:8000 и перезаписывает этот заголовок.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = False
_https = os.environ.get("GASN_HTTPS", "0")
if _https not in {"0", "1"}:
    raise ImproperlyConfigured("GASN_HTTPS должен быть 0 или 1")
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = _https == "1"
SECURE_SSL_REDIRECT = _https == "1"
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
SESSION_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

ROOT_URLCONF = "config.lan_urls"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
