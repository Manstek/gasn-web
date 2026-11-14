from django.contrib import admin
from inspections.journal_admin import JournalAdminMixin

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
    readonly_fields = LEGACY_FIELDS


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
