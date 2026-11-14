from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.urls import path, reverse
from django.utils.html import format_html_join
from photos.admin import InspectionPhotoInline, ViolationPhotoInline

from .act_pdf import party_options, render_act

from .models import (AdminCase, Inspection, InspectionInspector, InspectionParticipant, MandatoryRequirement,
                     NormativeDocument, Notice, PreventiveMeasure, Refusal, Suspension, Violation,
                     ViolationTemplate, ViolationType)

LEGACY_FIELDS = ("legacy_source", "legacy_key", "legacy_extra")


@admin.register(AdminCase)
class AdminCaseAdmin(admin.ModelAdmin):
    list_display = ("__str__", "protocol_date", "resolution_no", "punishment", "fine", "inspector", "inspection")
    list_filter = ("punishment", "person_type", ("inspection", admin.EmptyFieldListFilter))
    search_fields = ("case_no", "protocol_no", "resolution_no", "prescription_no", "legal_entity", "legacy_key")
    autocomplete_fields = ("inspection", "inspector")
    list_select_related = ("inspection", "inspector")


@admin.register(Refusal)
class RefusalAdmin(admin.ModelAdmin):
    list_display = ("__str__", "date", "object", "inspection")
    list_filter = ("date", ("object", admin.EmptyFieldListFilter))
    search_fields = ("number", "object__name", "legacy_key")
    autocomplete_fields = ("inspection", "object")
    list_select_related = ("object", "inspection")


@admin.register(Suspension)
class SuspensionAdmin(admin.ModelAdmin):
    list_display = ("__str__", "object", "notice_date", "suspended_date", "resumed_date")
    list_filter = ("suspended_date", ("object", admin.EmptyFieldListFilter))
    search_fields = ("object__name", "legacy_key")
    autocomplete_fields = ("object",)
    list_select_related = ("object",)


@admin.register(Notice)
class NoticeAdmin(admin.ModelAdmin):
    list_display = ("__str__", "object", "inspector", "reg_date")
    list_filter = ("reg_date", ("object", admin.EmptyFieldListFilter))
    search_fields = ("number", "reg_number", "object__name", "legacy_key")
    autocomplete_fields = ("object", "inspector")
    list_select_related = ("object", "inspector")


@admin.register(PreventiveMeasure)
class PreventiveMeasureAdmin(admin.ModelAdmin):
    list_display = ("__str__", "act_date", "object", "organization", "inspector")
    list_filter = ("kind", "act_date", ("object", admin.EmptyFieldListFilter))
    search_fields = ("act_no", "erknm_no", "object__name", "organization__short_name", "legacy_key")
    autocomplete_fields = ("object", "organization", "inspector")
    list_select_related = ("object", "organization", "inspector")


@admin.register(ViolationType)
class ViolationTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "legacy_code")
    search_fields = ("name",)


@admin.register(MandatoryRequirement)
class MandatoryRequirementAdmin(admin.ModelAdmin):
    list_display = ("code", "name")
    search_fields = ("code", "name")


@admin.register(NormativeDocument)
class NormativeDocumentAdmin(admin.ModelAdmin):
    list_display = ("code", "short_name", "full_name")
    search_fields = ("code", "short_name", "full_name")


@admin.register(ViolationTemplate)
class ViolationTemplateAdmin(admin.ModelAdmin):
    list_display = ("text", "normative_doc_code", "clause", "classification")
    search_fields = ("text", "normative_doc_code", "normative_doc_name")


class InspectionInspectorInline(admin.TabularInline):
    model = InspectionInspector
    extra = 0
    autocomplete_fields = ("inspector",)


class InspectionParticipantInline(admin.TabularInline):
    model = InspectionParticipant
    extra = 0
    autocomplete_fields = ("organization",)


class ViolationInline(admin.StackedInline):
    model = Violation
    extra = 0
    fields = (("seq_no", "violation_type", "requirement"), "text", "normative_doc_text", ("clause", "article_koap"),
              ("violator", "deadline", "fixed_date"), "measures")
    autocomplete_fields = ("violation_type", "requirement")
    show_change_link = True


class PreviousProgramFilter(admin.SimpleListFilter):
    title = "акт предыдущей программы"
    parameter_name = "previous_program"

    def lookups(self, request, model_admin):
        return (("yes", "да"), ("no", "нет"))

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.filter(legacy_code_offset__gt=0)
        if self.value() == "no":
            return queryset.filter(legacy_code_offset=0)
        return queryset


@admin.register(Inspection)
class InspectionAdmin(admin.ModelAdmin):
    list_display = ("__str__", "object", "district", "kind", "result", "inspector_names", "is_archived")
    list_filter = ("is_archived", "kind", "form", "district", PreviousProgramFilter)
    search_fields = ("object__name", "result", "erknm_code", "legacy_key", "inspectors__full_name")
    date_hierarchy = "date_start"
    autocomplete_fields = ("object", "district")
    readonly_fields = ("act_pdf_links",)
    inlines = [InspectionInspectorInline, InspectionParticipantInline, ViolationInline, InspectionPhotoInline]
    fieldsets = (
        (None, {"fields": ("object", "district", ("number", "kind", "form", "kind_raw"), "knm_type",
                           "unscheduled_basis", ("date_start", "date_end", "act_date"), "program_date",
                           ("place", "work_type"), "is_archived")}),
        ("Содержание акта", {"fields": ("subject", "order", "works_on_day", "text", "no_violations",
                                        "unfulfilled_prescription", "proposals", "result",
                                        "prescription_deadline")}),
        ("Прочее", {"classes": ("collapse",), "fields": ("time_spent", "erknm_code", "qr_code", "notes")}),
        ("Печатные формы", {"fields": ("act_pdf_links",)}),
        ("Старая база", {"classes": ("collapse",), "fields": ("legacy_code_offset",) + LEGACY_FIELDS}),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("object", "district").prefetch_related("inspectors")

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if not obj or not self.can_print_act(request, obj):
            return tuple(group for group in fieldsets if group[0] != "Печатные формы")
        return fieldsets

    def can_print_act(self, request, obj):
        return self.has_view_or_change_permission(request, obj) and (
            request.user.has_perm("inspections.view_violation") or request.user.has_perm("inspections.change_violation")
        )

    @admin.display(description="Акт проверки в PDF")
    def act_pdf_links(self, obj):
        options = party_options(obj, obj.violations.all()) if obj and obj.pk else []
        if not options:
            return "Укажите форму проверки, чтобы сформировать акт."
        return format_html_join(
            " · ", '<a href="{}">{}</a>',
            ((reverse("admin:inspections_inspection_act_pdf", args=(obj.pk, party.key)), party.label)
             for party in options),
        )

    def get_urls(self):
        return [
            path("<int:object_id>/act/<slug:party_key>.pdf", self.admin_site.admin_view(self.act_pdf),
                 name="inspections_inspection_act_pdf"),
        ] + super().get_urls()

    def act_pdf(self, request, object_id, party_key):
        obj = self.get_object(request, str(object_id))
        if obj is None:
            raise Http404
        if not self.can_print_act(request, obj):
            raise PermissionDenied
        violations = list(obj.violations.select_related("requirement", "normative_doc").order_by("seq_no", "pk"))
        party = next((party for party in party_options(obj, violations) if party.key == party_key), None)
        if party is None:
            raise Http404
        response = HttpResponse(render_act(obj, party, violations), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="inspection-{obj.pk}-{party.key}.pdf"'
        return response

    @admin.display(description="проверяющие")
    def inspector_names(self, obj):
        return ", ".join(i.short_name or i.full_name for i in obj.inspectors.all())


@admin.register(Violation)
class ViolationAdmin(admin.ModelAdmin):
    inlines = [ViolationPhotoInline]
    list_display = ("short_text", "inspection", "violation_type", "violator", "deadline", "fixed_date")
    list_filter = ("violation_type", "violator")
    search_fields = ("text", "wording", "normative_doc_text", "legacy_key")
    autocomplete_fields = ("inspection", "violation_type", "requirement", "normative_doc")

    @admin.display(description="нарушение")
    def short_text(self, obj):
        return obj.text[:90]
