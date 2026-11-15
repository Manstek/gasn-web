from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from inspections.journal_admin import JournalAdminMixin
from photos.admin import ObjectPhotoInline

from .models import (ConstructionKind, ConstructionObject, Department, District, Expertise, Inspector,
                     LegacyRecord, LegacySkip, Organization, OrganizationRepresentative, Permit)

LEGACY_FIELDS = ("legacy_source", "legacy_key", "legacy_extra")
SKIP_REASON_LABELS = {
    "orphan_inspection_before_2016": "Акт без объекта до 2016 года",
    "orphan_inspection_without_valid_date": "Акт без объекта и допустимой даты",
    "missing_inspection_code": "У нарушения нет кода проверки",
    "parent_inspection_skipped": "Проверка пропущена по правилам переноса",
    "inspection_not_found": "Проверка не найдена ни в одном источнике",
    "photo_without_file": "В строке архива отсутствует файл фотографии",
}


class SkipReasonFilter(admin.SimpleListFilter):
    title = "причина пропуска"
    parameter_name = "reason"

    def lookups(self, request, model_admin):
        return tuple(SKIP_REASON_LABELS.items())

    def queryset(self, request, queryset):
        return queryset.filter(reason=self.value()) if self.value() else queryset


@admin.register(LegacySkip)
class LegacySkipAdmin(admin.ModelAdmin):
    list_display = ("table", "key", "reason_label", "imported_at")
    list_filter = ("table", SkipReasonFilter)
    search_fields = ("key",)
    fields = ("table", "key", "reason_label", "source_data", "fingerprint", "imported_at")
    readonly_fields = fields

    @admin.display(description="причина пропуска")
    def reason_label(self, obj):
        return SKIP_REASON_LABELS.get(obj.reason, obj.reason)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LegacyRecord)
class LegacyRecordAdmin(admin.ModelAdmin):
    list_display = ("table", "key", "target_link", "needs_review", "imported_at")
    list_filter = ("table", "needs_review", "content_type")
    search_fields = ("key",)
    readonly_fields = ("table", "key", "content_type", "object_id", "target_link", "source_data", "fingerprint",
                       "needs_review", "imported_at")

    @admin.display(description="запись в новой базе")
    def target_link(self, obj):
        content_type = obj.content_type
        url = reverse(f"admin:{content_type.app_label}_{content_type.model}_change", args=[obj.object_id])
        return format_html('<a href="{}">{} #{}</a>', url, content_type, obj.object_id)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(District)
class DistrictAdmin(admin.ModelAdmin):
    list_display = ("name", "legacy_code")
    search_fields = ("name",)


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("code", "name")


@admin.register(ConstructionKind)
class ConstructionKindAdmin(admin.ModelAdmin):
    list_display = ("name", "legacy_code")
    search_fields = ("name",)


@admin.register(Inspector)
class InspectorAdmin(admin.ModelAdmin):
    list_display = ("full_name", "short_name", "position", "department", "is_active")
    list_filter = ("is_active", "department")
    search_fields = ("full_name", "short_name")
    fieldsets = (
        (None, {"fields": ("full_name", "short_name", "name_with_initials", "position", "position_full",
                           "position_in_act", "phone", "department", "user", "is_active")}),
        ("Падежные формы для документов", {"classes": ("collapse",), "fields": (
            "name_dative", "name_genitive", "name_prepositional", "name_possessive",
            "position_dative", "position_genitive", "position_prepositional")}),
        ("Старая база", {"classes": ("collapse",), "fields": LEGACY_FIELDS}),
    )


class OrganizationRepresentativeInline(admin.TabularInline):
    model = OrganizationRepresentative
    extra = 0


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("short_name", "inn", "head_last_name", "head_phone",
                    "is_developer", "is_customer", "is_contractor", "is_designer")
    list_filter = ("is_developer", "is_customer", "is_contractor", "is_designer", "msp_status")
    search_fields = ("short_name", "full_name", "inn", "ogrn", "head_last_name")
    inlines = [OrganizationRepresentativeInline]
    fieldsets = (
        (None, {"fields": ("short_name", "full_name", "inn", "ogrn", "registration_number",
                           ("is_developer", "is_customer", "is_contractor", "is_designer"), "activity_raw")}),
        ("Адреса и связь", {"fields": ("legal_address", "postal_code", "postal_address", "other_addresses",
                                       "email", "phones", "fax")}),
        ("Руководитель", {"fields": ("head_last_name", "head_first_name", "head_middle_name", "head_position",
                                     "head_phone")}),
        ("Для документов", {"classes": ("collapse",), "fields": (
            "full_name_dative", "name_genitive", "head_position_dative", "head_name_dative", "greeting",
            "bank_details")}),
        ("Лицензия и СРО", {"classes": ("collapse",), "fields": (
            "license_number", "license_issued_at", "certificate_issued_by", "sro_name", "sro_email",
            "msp_status", "flag")}),
        ("Старая база", {"classes": ("collapse",), "fields": LEGACY_FIELDS}),
    )


class PermitInline(admin.TabularInline):
    model = Permit
    extra = 0


class ExpertiseInline(admin.TabularInline):
    model = Expertise
    extra = 0


@admin.register(ConstructionObject)
class ConstructionObjectAdmin(JournalAdminMixin, admin.ModelAdmin):
    journal_key = "objects"
    list_display = ("legacy_code", "short_name", "district", "kind", "inspector", "developer",
                    "planned_date", "is_archived")
    list_display_links = ("legacy_code", "short_name")
    list_filter = ("is_archived", "district", "department", "kind", "risk_category", "work_type",
                   "is_not_supervised", "is_written_off")
    search_fields = ("name", "address", "case_number", "cadastral_number", "legacy_key")
    autocomplete_fields = ("developer", "customer", "contractor", "contractor2", "contractor3", "designer",
                           "inspector", "district", "kind")
    inlines = [PermitInline, ExpertiseInline, ObjectPhotoInline]
    fieldsets = (
        (None, {"fields": ("name", "district", "address", "residential_area", "okrug", "cadastral_number",
                           ("kind", "work_type", "work_type_raw"), "department", "inspector", "is_archived")}),
        ("Участники строительства", {"fields": ("developer", "customer", "contractor", "contractor2",
                                                "contractor3", "designer", "other_contractors")}),
        ("Характеристики", {"classes": ("collapse",), "fields": (
            "unit", "quantity", "floors", "material", "land_area", "built_area", "length", "financing",
            "ownership", "risk_category")}),
        ("Сроки", {"fields": (("start_date", "planned_date"), ("pos_date", "actual_date"), "actual_area")}),
        ("Дело и заключение", {"classes": ("collapse",), "fields": (
            "case_number", ("case_started", "case_closed"), "archive_note",
            ("conclusion_number", "conclusion_date"))}),
        ("Программа проверок", {"classes": ("collapse",), "fields": (
            ("program_date", "program_corrected_date"), "program_change_reason")}),
        ("Отметки", {"classes": ("collapse",), "fields": (
            "is_not_supervised", "is_hazardous", "is_sez", "is_written_off", "state", "special_marks", "notes")}),
        ("Старая база", {"classes": ("collapse",), "fields": ("legacy_code",) + LEGACY_FIELDS}),
    )

    @admin.display(description="наименование")
    def short_name(self, obj):
        return obj.name[:90]
