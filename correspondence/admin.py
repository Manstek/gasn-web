from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.views.decorators.http import require_GET
from inspections.journal_admin import JournalAdminMixin

from .letter_pdf import render_outgoing_letter
from .models import IncomingLetter, LetterTemplate, OutgoingLetter, TextTemplate


LEGACY_FIELDS = ("legacy_source", "legacy_key", "legacy_extra")


@admin.register(IncomingLetter)
class IncomingLetterAdmin(admin.ModelAdmin):
    list_display = ("__str__", "reg_date", "correspondent", "executor", "deadline")
    list_filter = ("reg_date", "department", "district")
    search_fields = ("reg_no", "letter_no", "correspondent", "summary", "legacy_key")
    autocomplete_fields = ("executor", "district")
    list_select_related = ("executor",)
    readonly_fields = LEGACY_FIELDS


@admin.register(OutgoingLetter)
class OutgoingLetterAdmin(JournalAdminMixin, admin.ModelAdmin):
    journal_key = "outgoing"
    list_display = ("number", "date", "subject", "addressee", "executor", "reply_to")
    list_filter = ("date", "department", ("reply_to", admin.EmptyFieldListFilter))
    search_fields = ("number", "subject", "addressee", "reply_reference", "legacy_key")
    autocomplete_fields = ("executor", "district", "object", "reply_to")
    list_select_related = ("executor", "reply_to")
    readonly_fields = (*LEGACY_FIELDS, "letter_link")

    @admin.display(description="Печать письма")
    def letter_link(self, obj):
        if not obj or not obj.pk:
            return "Сохраните письмо"
        return format_html('<a href="{}">Письмо в PDF</a>',
            reverse("admin:correspondence_outgoingletter_pdf", args=(obj.pk,)))

    def get_urls(self):
        return [path("<int:object_id>/letter.pdf", self.admin_site.admin_view(self.letter_pdf),
                     name="correspondence_outgoingletter_pdf")] + super().get_urls()

    @method_decorator(require_GET)
    def letter_pdf(self, request, object_id):
        obj = self.get_object(request, str(object_id))
        if obj is None:
            raise Http404
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        return HttpResponse(render_outgoing_letter(obj), content_type="application/pdf",
                            headers={"Content-Disposition": f'inline; filename="outgoing-{obj.pk}.pdf"'})


@admin.register(LetterTemplate)
class LetterTemplateAdmin(admin.ModelAdmin):
    search_fields = ("code", "text")
    readonly_fields = LEGACY_FIELDS


@admin.register(TextTemplate)
class TextTemplateAdmin(admin.ModelAdmin):
    list_display = ("code", "kind")
    list_filter = ("kind",)
    search_fields = ("code", "text")
    readonly_fields = LEGACY_FIELDS
