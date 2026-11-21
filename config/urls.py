from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "ГАСН — государственный строительный надзор"
admin.site.site_title = "ГАСН"
admin.site.index_title = "Учёт объектов и проверок"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("workplace.urls")),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
