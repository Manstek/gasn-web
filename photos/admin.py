from django.contrib import admin
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.urls import path, reverse
from django.utils.html import format_html

from .models import Photo, PhotoLink
from .storage import photo_path


class PhotoLinkInline(admin.TabularInline):
    model = PhotoLink
    extra = 0
    fields = ("object", "inspection", "violation")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class LinkedPhotoInline(PhotoLinkInline):
    verbose_name_plural = "Фотографии"
    fields = ("photo", "open_photo")
    readonly_fields = fields

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("photo")

    @admin.display(description="Файл")
    def open_photo(self, obj):
        return format_html('<a href="{}">Открыть фотографию</a>',
                           reverse("admin:photos_photo_file", args=[obj.photo_id]))


class ObjectPhotoInline(LinkedPhotoInline):
    fk_name = "object"


class InspectionPhotoInline(LinkedPhotoInline):
    fk_name = "inspection"


class ViolationPhotoInline(LinkedPhotoInline):
    fk_name = "violation"


@admin.register(Photo)
class PhotoAdmin(admin.ModelAdmin):
    list_display = ("__str__", "format", "size", "preview")
    list_filter = ("format",)
    search_fields = ("sha256",)
    fields = ("sha256", "format", "size", "preview", "source_rows")
    readonly_fields = fields
    inlines = (PhotoLinkInline,)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Файл")
    def preview(self, obj):
        return format_html('<a href="{}">Открыть фотографию</a>', reverse("admin:photos_photo_file", args=[obj.pk]))

    @admin.display(description="Строки старой базы")
    def source_rows(self, obj):
        url = reverse("admin:core_legacyrecord_changelist")
        ct = ContentType.objects.get_for_model(Photo)
        return format_html('<a href="{}?content_type__id__exact={}&amp;object_id={}">Открыть соответствия</a>',
                           url, ct.pk, obj.pk)

    def get_urls(self):
        return [
            path("<int:object_id>/file/", self.admin_site.admin_view(self.serve_file), name="photos_photo_file"),
        ] + super().get_urls()

    def serve_file(self, request, object_id):
        obj = self.get_object(request, str(object_id))
        if obj is None:
            raise Http404
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        try:
            handle = photo_path(obj.sha256, obj.format).open("rb")
        except (OSError, ValueError) as exc:
            raise Http404 from exc
        content_type = "image/jpeg" if obj.format == Photo.Format.JPEG else "image/bmp"
        response = FileResponse(handle, content_type=content_type)
        response["X-Content-Type-Options"] = "nosniff"
        return response
