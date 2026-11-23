from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from core.models import ConstructionObject
from inspections.act_pdf import preventive_visit_place, render_preventive_visit
from inspections.case_pdf import can_print_case, case_party, case_print_options, render_case_document
from inspections.models import AdminCase, Inspection, PreventiveMeasure

from .permissions import require_access
from .registry_forms import AdminCaseForm, PreventiveForm, RegistryFilter, inspection_label
from .views import context, pdf_response


def preventive_queryset():
    return PreventiveMeasure.objects.select_related("object__district", "organization", "inspector").annotate(
        event_date=Coalesce("conducted_date", "act_date")).order_by(F("event_date").desc(nulls_last=True), "-pk")


def case_queryset():
    return AdminCase.objects.select_related("inspection__object__district", "inspector").annotate(
        event_date=Coalesce("resolution_date", "protocol_date", "prescription_date"),
        amount_difference=F("fine") - F("paid_amount")).order_by(F("event_date").desc(nulls_last=True), "-pk")


def registry_list(request, preventive):
    data = context(request, nav="preventive" if preventive else "cases", preventive=preventive,
                   title="Профилактические мероприятия" if preventive else "Административные дела")
    values = request.GET.copy()
    values.setdefault("scope", "mine" if data["profile"] else "all")
    values.setdefault("date_field", "conducted_date" if preventive else "resolution_date")
    form = RegistryFilter(values, preventive=preventive)
    qs = preventive_queryset() if preventive else case_queryset()
    if form.is_valid():
        cleaned = form.cleaned_data
        for name in ("object", "inspection"):
            if cleaned.get(name):
                qs = qs.filter(**{name: cleaned[name]})
        if cleaned["scope"] == "mine":
            qs = qs.filter(inspector=data["profile"]) if data["profile"] else qs.none()
        if cleaned.get("inspector"):
            qs = qs.filter(inspector=cleaned["inspector"])
        prefix = "object__" if preventive else "inspection__object__"
        if cleaned.get("district"):
            qs = qs.filter(**{prefix + "district": cleaned["district"]})
        for field, suffix in (("start", "__gte"), ("end", "__lte")):
            if cleaned.get(field):
                qs = qs.filter(**{cleaned["date_field"] + suffix: cleaned[field]})
        if cleaned.get("q"):
            query = cleaned["q"]
            condition = Q(**{prefix + "name__icontains": query}) | Q(**{prefix + "case_number__icontains": query})
            fields = (("act_no", "kind", "form", "info", "result", "result_text", "erknm_no", "organization__short_name")
                      if preventive else ("case_no", "protocol_no", "resolution_no", "prescription_no", "official",
                                          "legal_entity", "facts", "article_koap"))
            for field in fields:
                condition |= Q(**{field + "__icontains": query})
            qs = qs.filter(condition)
        if preventive and cleaned.get("kind"):
            qs = qs.filter(kind__icontains=cleaned["kind"])
        if not preventive:
            if cleaned.get("punishment"):
                qs = qs.filter(punishment=cleaned["punishment"])
            payment = cleaned.get("payment")
            if payment in ("less", "covered", "unknown"):
                qs = qs.filter(fine__gt=0)
                if payment == "less":
                    qs = qs.filter(paid_amount__lt=F("fine"))
                elif payment == "covered":
                    qs = qs.filter(paid_amount__gte=F("fine"))
                else:
                    qs = qs.filter(paid_amount__isnull=True)
    else:
        qs = qs.none()
    data.update(filter=form, page=Paginator(qs, 25).get_page(request.GET.get("page")))
    return render(request, "workplace/registries.html", data)


@require_access("inspections.preventivemeasure")
@require_GET
def preventive_list(request):
    return registry_list(request, True)


@require_access("inspections.admincase")
@require_GET
def case_list(request):
    return registry_list(request, False)


@require_access("inspections.preventivemeasure")
@require_GET
def preventive_detail(request, pk):
    measure = get_object_or_404(preventive_queryset(), pk=pk)
    return render(request, "workplace/preventive.html", context(
        request, nav="preventive", measure=measure, venue=preventive_visit_place(measure),
        title=f"Мероприятие № {measure.act_no or measure.pk}"))


@require_access("inspections.admincase")
@require_GET
def case_detail(request, pk):
    case = get_object_or_404(case_queryset(), pk=pk)
    options = [(key, label) for key, label in case_print_options(case) if can_print_case(request.user, key)]
    return render(request, "workplace/admin_case.html", context(
        request, nav="cases", case=case, respondent=case_party(case), print_options=options, title=f"Дело {case}"))


@require_access("inspections.admincase")
@require_GET
def case_pdf(request, pk, variant):
    from inspections.case_pdf import CASE_PRINT_FORMS
    if variant not in CASE_PRINT_FORMS:
        raise Http404
    if not can_print_case(request.user, variant):
        raise PermissionDenied
    case = get_object_or_404(case_queryset(), pk=pk)
    try:
        data = render_case_document(case, variant)
    except ValueError as exc:
        raise Http404(str(exc)) from exc
    return pdf_response(data, f"case-{pk}-{variant}.pdf")


def query_record(model, value):
    try:
        pk = int(value)
        if not 0 < pk < 2**63:
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise Http404 from exc
    return get_object_or_404(model, pk=pk)


def save_registry(request, preventive, instance=None):
    data = context(request, nav="preventive" if preventive else "cases")
    creating = instance is None
    initial = {"inspector": data["profile"]} if creating else {}
    if creating and preventive:
        initial["act_date"] = timezone.localdate()
        if request.GET.get("object"):
            if not data["access_objects"]:
                raise PermissionDenied
            obj = query_record(ConstructionObject, request.GET["object"])
            initial.update(object=obj, organization=obj.developer, inspector=data["profile"] or obj.inspector)
    if creating and not preventive and request.GET.get("inspection"):
        if not data["access_inspections"]:
            raise PermissionDenied
        check = query_record(Inspection, request.GET["inspection"])
        lead = check.inspector_links.select_related("inspector").order_by("seq", "pk").first()
        initial.update(inspection=check, inspector=data["profile"] or (lead.inspector if lead else None))
    form_class = PreventiveForm if preventive else AdminCaseForm
    form = form_class(request.POST if request.method == "POST" else None, instance=instance,
                      initial=initial, user=request.user)
    detail = "workplace:preventive" if preventive else "workplace:case"
    listing = "workplace:preventive_list" if preventive else "workplace:case_list"
    if request.method == "POST" and form.is_valid():
        instance = form.save()
        messages.success(request, "Мероприятие сохранено." if preventive else "Административное дело сохранено.")
        return redirect(detail, pk=instance.pk)
    return render(request, "workplace/form.html", {
        **data, "form": form,
        "title": ("Новое " if creating else "Изменить ") + ("профилактическое мероприятие" if preventive else "административное дело"),
        "cancel_url": reverse(listing) if creating else reverse(detail, args=[instance.pk]),
    })


@require_access("inspections.preventivemeasure", action="inspections.add_preventivemeasure")
@require_http_methods(["GET", "POST"])
def preventive_create(request):
    return save_registry(request, True)


@require_access("inspections.preventivemeasure", action="inspections.change_preventivemeasure")
@require_http_methods(["GET", "POST"])
def preventive_edit(request, pk):
    return save_registry(request, True, get_object_or_404(PreventiveMeasure, pk=pk))


@require_access("inspections.admincase", action="inspections.add_admincase")
@require_http_methods(["GET", "POST"])
def case_create(request):
    return save_registry(request, False)


@require_access("inspections.admincase", action="inspections.change_admincase")
@require_http_methods(["GET", "POST"])
def case_edit(request, pk):
    return save_registry(request, False, get_object_or_404(AdminCase, pk=pk))


@require_access("inspections.preventivemeasure")
@require_GET
def preventive_pdf(request, pk):
    measure = get_object_or_404(preventive_queryset(), pk=pk)
    return pdf_response(render_preventive_visit(measure), f"preventive-visit-{pk}.pdf")


@require_access("inspections.inspection")
@require_GET
def inspection_lookup(request):
    query = request.GET.get("q", "").strip()[:200]
    qs = Inspection.objects.none()
    if len(query) >= 2:
        condition = Q(object__name__icontains=query) | Q(object__case_number__icontains=query) | Q(erknm_code__icontains=query)
        if query.isdigit() and len(query) < 10:
            condition |= Q(number=int(query))
        qs = Inspection.objects.select_related("object").filter(condition).order_by(
            F("date_start").desc(nulls_last=True), "-pk")[:20]
    return JsonResponse({"results": [{"id": check.pk, "text": inspection_label(check)} for check in qs]})
