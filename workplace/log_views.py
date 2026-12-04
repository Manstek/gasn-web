from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from core.models import ConstructionObject
from inspections.models import Notice, Refusal, Suspension
from .log_forms import LogFilter, NoticeForm, RefusalForm, SuspensionForm
from .permissions import can_view
from .registry_views import query_record
from .views import context


LOGS = {
    "notices": ("Журнал регистрации извещений", Notice, NoticeForm, "inspector",
                ("reg_date", "date"), ("reg_number", "reg_date", "number", "date", "object", "inspector", "note")),
    "suspensions": ("Журнал приостановок строительства", Suspension, SuspensionForm, "object__inspector",
                    ("suspended_date", "notice_date", "resumed_date"),
                    ("object", "notice_date", "suspended_date", "resume_notice_date", "resumed_date", "conservation_order_date")),
    "refusals": ("Журнал отказов в выдаче заключений", Refusal, RefusalForm, "object__inspector",
                 ("date",), ("number", "date", "object", "inspection", "approved_by", "requested_conclusion")),
}


def log_spec(request, key, action=None):
    if key not in LOGS:
        raise Http404
    spec = LOGS[key]
    model = spec[1]
    if not can_view(request.user, f"inspections.{model._meta.model_name}"):
        raise PermissionDenied
    if action and not request.user.has_perm(f"inspections.{action}_{model._meta.model_name}"):
        raise PermissionDenied
    return spec


def log_queryset(model):
    qs = model.objects.select_related("object__inspector")
    if model is Notice:
        qs = qs.select_related("inspector")
    if model is Refusal:
        qs = qs.select_related("inspection")
    return qs


def value(record, name):
    result = getattr(record, name)
    if isinstance(result, date):
        return result.strftime("%d.%m.%Y")
    return str(result) if result is not None and result != "" else "—"


@login_required
@require_GET
def log_list(request, key):
    title, model, form_class, inspector_field, dates, columns = log_spec(request, key)
    data = context(request, nav="journals", title=title, key=key)
    params = request.GET.copy()
    params.setdefault("scope", "mine" if data["profile"] else "all")
    params.setdefault("date_field", dates[0])
    form = LogFilter(params, date_fields=[(name, model._meta.get_field(name).verbose_name) for name in dates])
    qs = log_queryset(model).order_by(F(dates[0]).desc(nulls_last=True), "-pk")
    if form.is_valid():
        cleaned = form.cleaned_data
        if cleaned.get("object") and data["access_objects"]:
            data["selected_object"] = cleaned["object"]
        if cleaned["scope"] == "mine":
            qs = qs.filter(**{inspector_field: data["profile"]}) if data["profile"] else qs.none()
        if cleaned.get("inspector"):
            qs = qs.filter(**{inspector_field: cleaned["inspector"]})
        if cleaned.get("object"):
            qs = qs.filter(object=cleaned["object"])
        for field, suffix in (("start", "__gte"), ("end", "__lte")):
            if cleaned.get(field):
                qs = qs.filter(**{cleaned["date_field"] + suffix: cleaned[field]})
        if cleaned.get("q"):
            fields = ["object__name", "object__case_number", "object__address"]
            fields += [name for name in columns if model._meta.get_field(name).get_internal_type() in ("CharField", "TextField")]
            condition = Q()
            for name in fields:
                condition |= Q(**{name + "__icontains": cleaned["q"]})
            qs = qs.filter(condition)
    else:
        qs = qs.none()
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    data.update(filter=form, page=page, headers=[model._meta.get_field(name).verbose_name for name in columns],
                rows=[(record.pk, [value(record, name) for name in columns]) for record in page],
                can_add=request.user.has_perm(f"inspections.add_{model._meta.model_name}"))
    return render(request, "workplace/log.html", data)


@login_required
@require_GET
def log_detail(request, key, pk):
    title, model, form_class, *_ = log_spec(request, key)
    record = get_object_or_404(log_queryset(model), pk=pk)
    fields = [(model._meta.get_field(name).verbose_name, value(record, name)) for name in form_class.Meta.fields]
    return render(request, "workplace/log_record.html", context(
        request, nav="journals", key=key, title=title, record=record, fields=fields,
        can_change=request.user.has_perm(f"inspections.change_{model._meta.model_name}")))


@login_required
@require_http_methods(["GET", "POST"])
def log_edit(request, key, pk=None):
    title, model, form_class, *_ = log_spec(request, key, "change" if pk else "add")
    record = get_object_or_404(model, pk=pk) if pk else model()
    data = context(request, nav="journals")
    initial = {"inspector": data["profile"]} if model is Notice and not pk else {}
    if not pk and request.GET.get("object"):
        if not data["access_objects"]:
            raise PermissionDenied
        initial["object"] = query_record(ConstructionObject, request.GET["object"])
    form = form_class(request.POST if request.method == "POST" else None, instance=record, initial=initial, user=request.user)
    if request.method == "POST" and form.is_valid():
        record = form.save()
        messages.success(request, "Запись журнала сохранена.")
        return redirect("workplace:log_record", key=key, pk=record.pk)
    cancel = reverse("workplace:log_record", args=[key, pk]) if pk else reverse("workplace:log", args=[key])
    if not pk and initial.get("object"):
        cancel += f'?scope=all&object={initial["object"].pk}'
    return render(request, "workplace/form.html", {**data, "form": form, "title": title + (" — изменить запись" if pk else " — новая запись"), "cancel_url": cancel})
