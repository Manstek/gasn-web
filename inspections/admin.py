from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join
from django.utils.decorators import method_decorator
from django.views.decorators.http import require_GET
from photos.admin import InspectionPhotoInline, ViolationPhotoInline

from .act_pdf import (INSPECTION_PRINT_FORMS, party_options, protocol_available, render_act,
                      render_preventive_visit, render_protocol)
from .journal_admin import JournalAdminMixin
from .case_pdf import CASE_PRINT_FORMS, can_print_case, case_print_options, render_case_document

from .models import (AdminCase, Inspection, InspectionInspector, InspectionParticipant, MandatoryRequirement,
                     NormativeDocument, Notice, PreventiveMeasure, Refusal, Suspension, Violation,
                     ViolationTemplate, ViolationType)

LEGACY_FIELDS = ("legacy_source", "legacy_key", "legacy_extra")


def pdf_response(data, filename):
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


@admin.register(AdminCase)
class AdminCaseAdmin(JournalAdminMixin, admin.ModelAdmin):
    journal_key = "resolutions"
    list_display = ("__str__", "protocol_date", "resolution_no", "punishment", "fine", "inspector", "inspection")
    list_filter = ("punishment", "person_type", ("inspection", admin.EmptyFieldListFilter))
    search_fields = ("case_no", "protocol_no", "resolution_no", "prescription_no", "legal_entity", "legacy_key")
    autocomplete_fields = ("inspection", "inspector")
    list_select_related = ("inspection", "inspector")
    readonly_fields = ("document_links",)

    @admin.display(description="Документы дела")
    def document_links(self, obj):
        if not obj or not obj.pk:
            return "Сохраните дело"
        return format_html_join(" · ", '<a href="{}">{}</a>', (
            (reverse("admin:inspections_admincase_document_pdf", args=(obj.pk, key)), label)
            for key, label in case_print_options(obj)))

    def get_urls(self):
        return [path("<int:object_id>/print/<slug:variant>.pdf", self.admin_site.admin_view(self.document_pdf),
                     name="inspections_admincase_document_pdf")] + super().get_urls()

    @method_decorator(require_GET)
    def document_pdf(self, request, object_id, variant):
        if variant not in CASE_PRINT_FORMS:
            raise Http404
        if not can_print_case(request.user, variant):
            raise PermissionDenied
        obj = self.get_object(request, str(object_id))
        if obj is None:
            raise Http404
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        try:
            data = render_case_document(obj, variant)
        except ValueError as exc:
            raise Http404(str(exc)) from exc
        return pdf_response(data, f"case-{obj.pk}-{variant}.pdf")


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
    readonly_fields = ("visit_pdf_link",)

    @admin.display(description="Акт профилактического визита")
    def visit_pdf_link(self, obj):
        if obj and obj.pk:
            return format_html('<a href="{}">Открыть PDF</a>',
                               reverse("admin:inspections_preventivemeasure_pdf", args=(obj.pk,)))
        return "Сохраните мероприятие"

    def get_urls(self):
        return [
            path("<int:object_id>/visit.pdf", self.admin_site.admin_view(self.visit_pdf),
                 name="inspections_preventivemeasure_pdf"),
        ] + super().get_urls()

    def visit_pdf(self, request, object_id):
        obj = self.get_object(request, str(object_id))
        if obj is None:
            raise Http404
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        return pdf_response(render_preventive_visit(obj), f"preventive-visit-{obj.pk}.pdf")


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
class InspectionAdmin(JournalAdminMixin, admin.ModelAdmin):
    journal_key = "inspections"
    additional_journal_keys = ("completion-notices",)
    list_display = ("__str__", "object", "district", "kind", "result", "inspector_names", "is_archived")
    list_filter = ("is_archived", "kind", "form", "district", PreviousProgramFilter)
    search_fields = ("object__name", "result", "erknm_code", "legacy_key", "inspectors__full_name")
    date_hierarchy = "date_start"
    autocomplete_fields = ("object", "district")
    readonly_fields = ("act_pdf_links", "protocol_pdf_link")
    inlines = [InspectionInspectorInline, InspectionParticipantInline, ViolationInline, InspectionPhotoInline]
    fieldsets = (
        (None, {"fields": ("object", "district", ("number", "kind", "form", "kind_raw"), "knm_type",
                           "unscheduled_basis", ("date_start", "date_end", "act_date"), "program_date",
                           ("place", "work_type"), "documentary_address", "is_archived")}),
        ("Содержание акта", {"fields": ("subject", "order", "works_on_day", "text", "no_violations",
                                        "unfulfilled_prescription", "proposals", "result",
                                        "prescription_deadline")}),
        ("Протокол осмотра", {"classes": ("collapse",), "fields": (
            "protocol_number", "protocol_place", "protocol_date", "observation_start", "observation_end",
            "observation_result", "observation_video", "observation_attachments")}),
        ("Обязательный профвизит", {"classes": ("collapse",), "fields": (
            "mandatory_basis", "mandatory_assignment", "mandatory_activity", "mandatory_documentation",
            "mandatory_photography", "mandatory_interaction_duration", "mandatory_suspension_reason",
            "mandatory_suspended_from", "mandatory_suspended_until", "mandatory_attachments")}),
        ("Прочее", {"classes": ("collapse",), "fields": ("time_spent", "erknm_code", "qr_code", "notes")}),
        ("Печатные формы", {"fields": ("act_pdf_links", "protocol_pdf_link")}),
        ("Старая база", {"classes": ("collapse",), "fields": ("legacy_code_offset",) + LEGACY_FIELDS}),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("object", "district").prefetch_related("inspectors")

    def can_print_journal(self, request, key):
        return super().can_print_journal(request, key) and (
            key != self.journal_key or request.user.has_perm("inspections.view_admincase")
            or request.user.has_perm("inspections.change_admincase")
        )

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if not obj or not self.has_view_or_change_permission(request, obj):
            return tuple(group for group in fieldsets if group[0] != "Печатные формы")
        if not self.can_print_act(request, obj):
            return tuple((name, {"fields": ("protocol_pdf_link",)}) if name == "Печатные формы" else (name, data)
                         for name, data in fieldsets)
        return fieldsets

    def can_print_act(self, request, obj):
        return self.has_view_or_change_permission(request, obj) and (
            request.user.has_perm("inspections.view_violation") or request.user.has_perm("inspections.change_violation")
        )

    @admin.display(description="Акт проверки в PDF")
    def act_pdf_links(self, obj):
        if not obj or not obj.pk:
            return "Сохраните проверку"
        violations = list(obj.violations.all())
        forms = [
            (label, format_html_join(
                " · ", '<a href="{}">{}</a>',
                ((reverse("admin:inspections_inspection_act_pdf", args=(obj.pk, party.key))
                  if variant == "act" else reverse("admin:inspections_inspection_variant_pdf",
                                                    args=(obj.pk, variant, party.key)), party.label)
                 for party in party_options(obj, violations, variant)),
            ))
            for variant, label in INSPECTION_PRINT_FORMS.items()
        ]
        return format_html_join(
            "", '<div><strong>{}</strong><br>{}</div>',
            ((label, links) for label, links in forms if links),
        )

    @admin.display(description="Протокол осмотра")
    def protocol_pdf_link(self, obj):
        if obj and obj.pk and protocol_available(obj):
            return format_html('<a href="{}">Открыть PDF</a>',
                               reverse("admin:inspections_inspection_protocol_pdf", args=(obj.pk,)))
        return "В записи нет реквизитов осмотра"

    def get_urls(self):
        return [
            path("<int:object_id>/act/<slug:party_key>.pdf", self.admin_site.admin_view(self.act_pdf),
                 name="inspections_inspection_act_pdf"),
            path("<int:object_id>/protocol.pdf", self.admin_site.admin_view(self.protocol_pdf),
                 name="inspections_inspection_protocol_pdf"),
            path("<int:object_id>/<slug:variant>/<slug:party_key>.pdf", self.admin_site.admin_view(self.act_pdf),
                 name="inspections_inspection_variant_pdf"),
        ] + super().get_urls()

    def act_pdf(self, request, object_id, party_key, variant="act"):
        obj = self.get_object(request, str(object_id))
        if obj is None or variant not in ("act", "legacy", "mandatory"):
            raise Http404
        if not self.can_print_act(request, obj):
            raise PermissionDenied
        violations = list(obj.violations.select_related("requirement", "normative_doc").order_by("seq_no", "pk"))
        party = next((party for party in party_options(obj, violations, variant) if party.key == party_key), None)
        if party is None:
            raise Http404
        return pdf_response(render_act(obj, party, violations, variant), f"inspection-{obj.pk}-{variant}-{party.key}.pdf")

    def protocol_pdf(self, request, object_id):
        obj = self.get_object(request, str(object_id))
        if obj is None or not protocol_available(obj):
            raise Http404
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        return pdf_response(render_protocol(obj), f"inspection-{obj.pk}-protocol.pdf")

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
