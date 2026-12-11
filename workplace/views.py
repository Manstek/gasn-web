from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import F, Max, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from core.models import ConstructionObject, Inspector, Organization, Permit
from core.object_selection import access_register_objects
from correspondence.models import IncomingLetter, OutgoingLetter
from inspections.act_pdf import INSPECTION_PRINT_FORMS, party_options, protocol_available, render_act, render_protocol
from inspections.controlled_parties import msp_status, party_details
from inspections.journal_pdf import JOURNALS, render_journal
from inspections.models import AdminCase, Inspection, InspectionParticipant, PreventiveMeasure, Violation
from inspections.sro_documents import notice_numbers
from photos.models import Photo
from photos.storage import photo_path

from .forms import InspectionForm, ObjectForm, ParticipantForm, PermitForm, RecordFilter, ViolationForm
from .permissions import can_upload_photos, can_view, require_access
from .report_forms import REPORT_NOTES, WorkJournalPeriod
from .object_forms import OBJECT_DETAIL_GROUPS


def context(request, **kwargs):
    return {
        "access_objects": can_view(request.user, "core.constructionobject"),
        "access_organizations": can_view(request.user, "core.organization"),
        "access_inspections": can_view(request.user, "inspections.inspection"),
        "access_violations": can_view(request.user, "inspections.violation"),
        "access_photos": can_view(request.user, "photos.photo"),
        "access_permits": can_view(request.user, "core.permit"),
        "access_participants": can_view(request.user, "inspections.inspectionparticipant"),
        "access_incoming": can_view(request.user, "correspondence.incomingletter"),
        "access_outgoing": can_view(request.user, "correspondence.outgoingletter"),
        "access_preventive": can_view(request.user, "inspections.preventivemeasure"),
        "access_cases": can_view(request.user, "inspections.admincase"),
        "access_expertises": can_view(request.user, "core.expertise"),
        "access_templates": can_view(request.user, "correspondence.lettertemplate"),
        "access_logs": any(can_view(request.user, "inspections." + name) for name in ("notice", "suspension", "refusal")),
        "profile": Inspector.objects.filter(user=request.user).first(),
        "today": timezone.localdate(),
        **kwargs,
    }


def filtered(request, queryset, kind, profile, *, default_timing="past", current_year=False, default_scope=None):
    data = request.GET.copy()
    data.setdefault("scope", default_scope or ("mine" if profile else "all"))
    data.setdefault("status", "open" if kind == "violations" else "active")
    if kind == "inspections":
        data.setdefault("timing", default_timing)
        if current_year and "start" not in data and "end" not in data:
            year = timezone.localdate().year
            data["start"] = date(year, 1, 1).isoformat()
            data["end"] = date(year, 12, 31).isoformat()
    if kind == "objects":
        data.setdefault("year", timezone.localdate().year)
    if kind == "violations":
        data.setdefault("archive", "active")
    form = RecordFilter(data, kind=kind)
    if not form.is_valid():
        return queryset.none(), form
    values = form.cleaned_data
    if values["scope"] == "mine":
        if not profile:
            return queryset.none(), form
        condition = {
            "objects": Q(inspector=profile),
            "inspections": Q(inspectors=profile),
            "violations": Q(inspection__inspectors=profile),
        }[kind]
        queryset = queryset.filter(condition)
    status = values["status"]
    if kind == "violations":
        if values.get("archive") in ("active", "archived"):
            queryset = queryset.filter(inspection__is_archived=values["archive"] == "archived")
        if status in ("open", "overdue"):
            queryset = queryset.filter(fixed_date__isnull=True)
        if status == "closed":
            queryset = queryset.filter(fixed_date__isnull=False)
        if status == "overdue":
            queryset = queryset.filter(deadline__lt=timezone.localdate())
    elif kind == "objects" and status == "active":
        queryset = access_register_objects(queryset, values["year"] or timezone.localdate().year)
    elif kind == "objects" and status == "archived":
        queryset = queryset.filter(Q(is_archived=True) | Q(is_written_off=True) | ~Q(archive_note=""))
    elif status in ("active", "archived"):
        queryset = queryset.filter(is_archived=status == "archived")
    prefix = {"objects": "", "inspections": "object__", "violations": "inspection__object__"}[kind]
    if values.get("district"):
        district_field = {"objects": "district", "inspections": "district", "violations": "inspection__district"}[kind]
        queryset = queryset.filter(**{district_field: values["district"]})
    if values.get("q"):
        query = values["q"]
        condition = (Q(**{prefix + "name__icontains": query}) | Q(**{prefix + "address__icontains": query})
                     | Q(**{prefix + "case_number__icontains": query}))
        if kind == "objects":
            condition |= Q(cadastral_number__icontains=query)
        elif kind == "inspections":
            condition |= Q(erknm_code__icontains=query) | Q(result__icontains=query)
            if query.isdigit() and len(query) < 10:
                condition |= Q(number=int(query))
        else:
            condition |= Q(text__icontains=query)
        queryset = queryset.filter(condition)
    if values.get("start"):
        queryset = queryset.filter(date_start__date__gte=values["start"])
    if values.get("end"):
        queryset = queryset.filter(date_start__date__lte=values["end"])
    if values.get("timing") == "past":
        queryset = queryset.filter(date_start__lte=timezone.now())
    elif values.get("timing") == "future":
        queryset = queryset.filter(date_start__gt=timezone.now()).order_by("date_start", "pk")
    return queryset, form


def inspection_queryset():
    return Inspection.objects.select_related("object", "district").prefetch_related("inspectors").order_by(
        F("date_start").desc(nulls_last=True), "-pk")


@login_required
@require_GET
def dashboard(request):
    data = context(request, nav="dashboard", today=timezone.localdate())
    profile = data["profile"]
    objects, _ = filtered(request, ConstructionObject.objects.all(), "objects", profile)
    checks, _ = filtered(request, inspection_queryset(), "inspections", profile, default_timing="all")
    issues, _ = filtered(request, Violation.objects.select_related("inspection__object"), "violations", profile)
    today = data["today"]
    data.update(
        object_count=objects.count() if data["access_objects"] else None,
        inspection_count=checks.count() if data["access_inspections"] else None,
        overdue_count=issues.filter(deadline__lt=today, fixed_date__isnull=True).count() if data["access_violations"] else None,
        due=issues.filter(fixed_date__isnull=True, deadline__lte=today + timedelta(days=7)).order_by("deadline", "pk")[:10]
            if data["access_violations"] else [],
        recent=checks.filter(date_start__lte=timezone.now())[:6] if data["access_inspections"] else [],
        upcoming=checks.filter(date_start__gt=timezone.now()).order_by("date_start", "pk")[:4]
            if data["access_inspections"] else [],
        scope="mine" if profile and request.GET.get("scope", "mine") != "all" else "all",
    )
    for key, model in (("incoming", IncomingLetter), ("outgoing", OutgoingLetter),
                       ("preventive", PreventiveMeasure), ("cases", AdminCase)):
        qs = model.objects.all()
        if data["scope"] == "mine":
            field = "executor" if key in ("incoming", "outgoing") else "inspector"
            qs = qs.filter(**{field: profile}) if profile else qs.none()
        data[key + "_count"] = qs.count() if data["access_" + key] else None
    return render(request, "workplace/dashboard.html", data)


@require_access("core.constructionobject")
@require_GET
def objects(request):
    data = context(request, nav="objects")
    qs = ConstructionObject.objects.select_related("district", "inspector", "developer").order_by(
        F("case_started").desc(nulls_last=True), "-pk")
    qs, form = filtered(request, qs, "objects", data["profile"], default_scope="all")
    if form.cleaned_data.get("status") == "active":
        qs = qs.order_by(F("planned_date").asc(nulls_last=True), F("inspector__short_name").asc(nulls_first=True),
                         F("quantity").asc(nulls_first=True), "legacy_code", "district__name", "pk")
    data.update(page=Paginator(qs, 25).get_page(request.GET.get("page")), filter=form, title="Объекты строительства")
    return render(request, "workplace/objects.html", data)


@require_access("core.constructionobject")
@require_GET
def object_detail(request, pk):
    obj = get_object_or_404(ConstructionObject.objects.select_related(
        "district", "inspector", "department", "kind", "developer", "customer", "contractor", "contractor2", "contractor3", "designer"
    ).prefetch_related("permits", "expertises"), pk=pk)
    data = context(request, nav="objects", obj=obj)
    if can_upload_photos(request.user, "core.constructionobject"):
        data["photo_upload_url"] = reverse("workplace:object_photo_upload", args=[pk])
    def display(value):
        if isinstance(value, bool):
            return "Да" if value else "Нет"
        if isinstance(value, date):
            return value.strftime("%d.%m.%Y")
        return str(value) if value is not None and value != "" else "—"
    data["details_groups"] = [(title, [(obj._meta.get_field(name).verbose_name, display(getattr(obj, name)))
                                       for name in fields]) for title, fields in OBJECT_DETAIL_GROUPS]
    data["checks"] = (Paginator(inspection_queryset().filter(object=obj), 15).get_page(request.GET.get("page"))
                      if data["access_inspections"] else [])
    data["photos"] = Photo.objects.filter(links__object=obj).distinct().order_by("pk") if data["access_photos"] else []
    from .log_views import LOGS
    data["object_logs"] = [(key, spec[0], request.user.has_perm("inspections.add_" + spec[1]._meta.model_name))
                           for key, spec in LOGS.items() if can_view(request.user, "inspections." + spec[1]._meta.model_name)]
    return render(request, "workplace/object.html", data)


def save_related(request, form_class, instance, title, cancel_url, nav, initial=None):
    form = form_class(request.POST if request.method == "POST" else None, instance=instance, initial=initial)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Сведения сохранены.")
        return redirect(cancel_url)
    return render(request, "workplace/form.html", context(
        request, nav=nav, form=form, title=title, cancel_url=cancel_url))


@require_access("core.constructionobject", "core.permit", action="core.add_permit")
@require_http_methods(["GET", "POST"])
def permit_create(request, pk):
    obj = get_object_or_404(ConstructionObject, pk=pk)
    seq = (obj.permits.aggregate(value=Max("seq"))["value"] or 0) + 1
    return save_related(request, PermitForm, Permit(object=obj), "Разрешение на строительство",
                        reverse("workplace:object", args=[pk]), "objects", initial={"seq": seq})


@require_access("core.constructionobject", "core.permit", action="core.change_permit")
@require_http_methods(["GET", "POST"])
def permit_edit(request, pk):
    permit = get_object_or_404(Permit, pk=pk)
    return save_related(request, PermitForm, permit, "Изменить разрешение",
                        reverse("workplace:object", args=[permit.object_id]), "objects")


def save_object(request, obj=None):
    profile = Inspector.objects.filter(user=request.user).first()
    form = ObjectForm(request.POST if request.method == "POST" else None, instance=obj,
                      initial={"inspector": profile} if obj is None else None)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        messages.success(request, "Объект сохранён.")
        return redirect("workplace:object", pk=obj.pk)
    return render(request, "workplace/form.html", context(
        request, nav="objects", form=form, title="Изменить объект" if obj else "Новый объект",
        cancel_url=reverse("workplace:object", args=[obj.pk]) if obj else reverse("workplace:objects")))


@require_access("core.constructionobject", action="core.add_constructionobject")
@require_http_methods(["GET", "POST"])
def object_create(request):
    return save_object(request)


@require_access("core.constructionobject", action="core.change_constructionobject")
@require_http_methods(["GET", "POST"])
def object_edit(request, pk):
    return save_object(request, get_object_or_404(ConstructionObject, pk=pk))


@require_access("inspections.inspection")
@require_GET
def inspections(request):
    data = context(request, nav="inspections", title="Проверки")
    qs, form = filtered(request, inspection_queryset(), "inspections", data["profile"], current_year=True)
    data.update(page=Paginator(qs, 25).get_page(request.GET.get("page")), filter=form)
    return render(request, "workplace/inspections.html", data)


@require_access("inspections.inspection")
@require_GET
def inspection_detail(request, pk):
    check = get_object_or_404(inspection_queryset().select_related(
        "sro_notice", "object__developer", "object__customer", "object__contractor",
        "object__contractor2", "object__contractor3").prefetch_related("participants__organization"), pk=pk)
    data = context(request, nav="inspections", check=check)
    if can_upload_photos(request.user, "inspections.inspection"):
        data["photo_upload_url"] = reverse("workplace:inspection_photo_upload", args=[pk])
    issues = list(check.violations.select_related("requirement").order_by("seq_no", "pk")) if data["access_violations"] else []
    data["issues"] = issues
    data["print_forms"] = [
        (label, [(party.label, reverse("workplace:act_pdf", args=[pk, variant, party.key]))
                 for party in party_options(check, issues, variant)])
        for variant, label in INSPECTION_PRINT_FORMS.items()
    ] if data["access_violations"] else []
    data["has_protocol"] = protocol_available(check)
    parties = list(party_details(check))
    data["msp_parties"] = [(party.label, org, msp_status(org.msp_status) if org else "")
                           for party, org, _, _ in parties]
    numbers = notice_numbers(check)
    data["sro_links"] = [(party.label, numbers[party.key], reverse("workplace:sro_pdf", args=[pk, party.key]))
                         for party, org, _, _ in parties if org and org.sro_name and numbers.get(party.key)]
    data["photos"] = Photo.objects.filter(
        Q(links__inspection=check) | Q(links__violation__inspection=check)
    ).distinct().order_by("pk") if data["access_photos"] else []
    return render(request, "workplace/inspection.html", data)


@require_access("inspections.inspection", "inspections.inspectionparticipant", action="inspections.add_inspectionparticipant")
@require_http_methods(["GET", "POST"])
def participant_create(request, pk):
    check = get_object_or_404(Inspection, pk=pk)
    return save_related(request, ParticipantForm, InspectionParticipant(inspection=check), "Участник проверки",
                        reverse("workplace:inspection", args=[pk]), "inspections")


@require_access("inspections.inspection", "inspections.inspectionparticipant", action="inspections.change_inspectionparticipant")
@require_http_methods(["GET", "POST"])
def participant_edit(request, pk):
    participant = get_object_or_404(InspectionParticipant, pk=pk)
    return save_related(request, ParticipantForm, participant, "Изменить участника проверки",
                        reverse("workplace:inspection", args=[participant.inspection_id]), "inspections")


def save_inspection(request, check, creating=False):
    profile = Inspector.objects.filter(user=request.user).first()
    initial = {}
    if creating:
        initial = {"date_start": timezone.localtime(), "act_date": timezone.localtime(),
                   "inspectors": [profile.pk] if profile else ([check.object.inspector_id] if check.object.inspector_id else [])}
    form = InspectionForm(request.POST if request.method == "POST" else None, instance=check, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            check = form.save()
            form.save_inspectors()
        messages.success(request, "Проверка сохранена.")
        return redirect("workplace:inspection", pk=check.pk)
    cancel_url = (reverse("workplace:object", args=[check.object_id]) if creating
                  else reverse("workplace:inspection", args=[check.pk]))
    return render(request, "workplace/form.html", context(
        request, nav="inspections", form=form, title="Новая проверка" if creating else "Изменить проверку",
        subtitle=check.object.name if check.object_id else "Проверка без привязанного объекта", cancel_url=cancel_url))


@require_access("core.constructionobject", "inspections.inspection", action="inspections.add_inspection")
@require_http_methods(["GET", "POST"])
def inspection_create(request, pk):
    obj = get_object_or_404(ConstructionObject, pk=pk)
    return save_inspection(request, Inspection(object=obj, district=obj.district), creating=True)


@require_access("inspections.inspection", action="inspections.change_inspection")
@require_http_methods(["GET", "POST"])
def inspection_edit(request, pk):
    return save_inspection(request, get_object_or_404(Inspection.objects.select_related("object"), pk=pk))


@require_access("inspections.violation")
@require_GET
def violations(request):
    data = context(request, nav="violations", title="Нарушения и сроки", today=timezone.localdate())
    qs = Violation.objects.select_related("inspection__object", "requirement").order_by("deadline", "pk")
    qs, form = filtered(request, qs, "violations", data["profile"])
    data.update(page=Paginator(qs, 25).get_page(request.GET.get("page")), filter=form)
    return render(request, "workplace/violations.html", data)


def save_violation(request, issue, creating=False):
    initial = {}
    if creating:
        initial["seq_no"] = (issue.inspection.violations.aggregate(value=Max("seq_no"))["value"] or 0) + 1
    form = ViolationForm(request.POST if request.method == "POST" else None, instance=issue, initial=initial)
    if request.method == "POST" and form.is_valid():
        issue = form.save()
        messages.success(request, "Нарушение сохранено.")
        return redirect("workplace:inspection", pk=issue.inspection_id)
    data = context(request, nav="violations", form=form,
                   title="Новое нарушение" if creating else "Изменить нарушение",
                   cancel_url=reverse("workplace:inspection", args=[issue.inspection_id]))
    if issue.pk and data["access_photos"]:
        data["photos"] = Photo.objects.filter(links__violation=issue).order_by("pk")
    return render(request, "workplace/form.html", data)


@require_access("inspections.inspection", "inspections.violation", action="inspections.add_violation")
@require_http_methods(["GET", "POST"])
def violation_create(request, pk):
    check = get_object_or_404(Inspection, pk=pk)
    return save_violation(request, Violation(inspection=check), creating=True)


@require_access("inspections.inspection", "inspections.violation", action="inspections.change_violation")
@require_http_methods(["GET", "POST"])
def violation_edit(request, pk):
    return save_violation(request, get_object_or_404(Violation.objects.select_related("inspection"), pk=pk))


def pdf_response(data, filename):
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


@require_access("inspections.inspection", "inspections.violation")
@require_GET
def act_pdf(request, pk, variant, party_key):
    if variant not in INSPECTION_PRINT_FORMS:
        raise Http404
    check = get_object_or_404(Inspection.objects.select_related("object"), pk=pk)
    issues = list(check.violations.select_related("requirement", "normative_doc").order_by("seq_no", "pk"))
    party = next((party for party in party_options(check, issues, variant) if party.key == party_key), None)
    if party is None:
        raise Http404
    return pdf_response(render_act(check, party, issues, variant), f"inspection-{pk}-{variant}-{party.key}.pdf")


@require_access("inspections.inspection")
@require_GET
def protocol_pdf(request, pk):
    check = get_object_or_404(Inspection, pk=pk)
    if not protocol_available(check):
        raise Http404
    return pdf_response(render_protocol(check), f"inspection-{pk}-protocol.pdf")


JOURNAL_ACCESS = {
    "objects": (ConstructionObject, ("core.constructionobject",)),
    "inspections": (Inspection, ("inspections.inspection", "inspections.admincase")),
    "completion-notices": (Inspection, ("inspections.inspection",)),
    "outgoing": (OutgoingLetter, ("correspondence.outgoingletter",)),
    "resolutions": (AdminCase, ("inspections.admincase",)),
    "inspections-by-inspector": (Inspection, ("inspections.inspection", "inspections.admincase")),
    "conclusions": (ConstructionObject, ("core.constructionobject",)),
    "unpaid-fines": (AdminCase, ("inspections.admincase",)),
    "unarchived-inspector": (ConstructionObject, ("core.constructionobject",)),
    "unarchived": (ConstructionObject, ("core.constructionobject",)),
}


@login_required
@require_GET
def journals(request):
    from .activity_views import REPORTS, report_allowed
    reports = [(key, spec[0]) for key, spec in REPORTS.items() if report_allowed(request.user, key)]
    available = [(key, JOURNALS[key][0]) for key, (_, models) in JOURNAL_ACCESS.items()
                 if all(can_view(request.user, model) for model in models)]
    from .log_views import LOGS
    logs = [(key, spec[0]) for key, spec in LOGS.items() if can_view(request.user, "inspections." + spec[1]._meta.model_name)]
    return render(request, "workplace/journals.html", context(
        request, nav="journals", journals=available, logs=logs, reports=reports))


@login_required
@require_GET
def journal(request, key):
    if key not in JOURNAL_ACCESS:
        raise Http404
    model, required = JOURNAL_ACCESS[key]
    if not all(can_view(request.user, name) for name in required):
        raise PermissionDenied
    form = WorkJournalPeriod(request.GET if request.GET else None, key=key)
    if form.is_valid():
        start, end = form.cleaned_data["start"], form.cleaned_data["end"]
        qs = model.objects.all()
        inspector = form.cleaned_data.get("inspector")
        if inspector:
            qs = qs.filter(inspector_links__inspector=inspector, inspector_links__seq=1) if model is Inspection else qs.filter(inspector=inspector)
        rows = JOURNALS[key][3](qs, start, end)
        subtitle = REPORT_NOTES.get(key, "")
        if inspector:
            subtitle = inspector.full_name + ". " + subtitle
        return pdf_response(render_journal(key, start, end, rows, subtitle=subtitle), f"{key}-{start}-{end}.pdf")
    return render(request, "workplace/journal.html", context(
        request, nav="journals", form=form, title=JOURNALS[key][0], report_note=REPORT_NOTES.get(key)))


@require_access("photos.photo")
@require_GET
def photo_file(request, pk):
    photo = get_object_or_404(Photo, pk=pk)
    try:
        handle = photo_path(photo.sha256, photo.format).open("rb")
    except (OSError, ValueError) as exc:
        raise Http404 from exc
    response = FileResponse(handle, content_type=photo.content_type)
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@require_GET
def organization_lookup(request):
    if not any(can_view(request.user, model) for model in (
            "core.organization", "core.constructionobject", "inspections.inspection", "inspections.preventivemeasure")):
        raise PermissionDenied
    query = request.GET.get("q", "").strip()[:200]
    rows = Organization.objects.none()
    if len(query) >= 2:
        rows = Organization.objects.filter(Q(short_name__icontains=query) | Q(inn__icontains=query)).order_by("short_name", "pk")[:20]
    return JsonResponse({"results": [{"id": row.pk, "text": f"{row.short_name}" + (f" · ИНН {row.inn}" if row.inn else "")}
                                     for row in rows]})
