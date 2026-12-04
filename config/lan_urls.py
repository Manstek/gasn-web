from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.urls import path
from django.views.decorators.http import require_safe

from .urls import urlpatterns as application_urls


@require_safe
def health(request):
    """Готовность БД без раскрытия настроек и содержимого пользователям."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


urlpatterns = [path("healthz/", health)] + application_urls
