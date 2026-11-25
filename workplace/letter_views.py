from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Exists, F, OuterRef, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from core.models import ConstructionObject
from correspondence.models import IncomingLetter, LetterTemplate, OutgoingLetter
from correspondence.letter_pdf import render_outgoing_letter

from .letter_forms import IncomingForm, LetterFilter, OutgoingForm, incoming_label
from .permissions import can_view, require_access
from .views import context, pdf_response


def incoming_queryset():
    return IncomingLetter.objects.select_related("executor", "department", "district").order_by(
        F("reg_date").desc(nulls_last=True), "-pk")


def outgoing_queryset():
    return OutgoingLetter.objects.select_related("executor", "department", "district", "reply_to", "object").order_by(
        F("date").desc(nulls_last=True), "-pk")


def letter_list(request, incoming):
    data = context(request, nav="incoming" if incoming else "outgoing", incoming=incoming,
                   title="Входящие письма" if incoming else "Исходящие письма")
    see_related = data["access_outgoing"] if incoming else data["access_incoming"]
    values = request.GET.copy()
    values.setdefault("scope", "mine" if data["profile"] else "all")
    values.setdefault("relation", "all")
    form = LetterFilter(values, incoming=incoming, see_related=see_related)
    qs = incoming_queryset() if incoming else outgoing_queryset()
    if incoming and see_related:
        qs = qs.annotate(has_reply=Exists(OutgoingLetter.objects.filter(reply_to_id=OuterRef("pk"))))
    if form.is_valid():
        cleaned = form.cleaned_data
        if cleaned["scope"] == "mine":
            qs = qs.filter(executor=data["profile"]) if data["profile"] else qs.none()
        for name in ("executor", "district", "department"):
            if cleaned.get(name):
                qs = qs.filter(**{name: cleaned[name]})
        date = "reg_date" if incoming else "date"
        if cleaned.get("start"):
            qs = qs.filter(**{date + "__gte": cleaned["start"]})
        if cleaned.get("end"):
            qs = qs.filter(**{date + "__lte": cleaned["end"]})
        if cleaned.get("q"):
            fields = ("reg_no", "letter_no", "correspondent", "summary", "resolution") if incoming else (
                "number", "subject", "text", "addressee", "second_addressee", "reply_reference", "reply_note")
            condition = Q()
            for name in fields:
                condition |= Q(**{name + "__icontains": cleaned["q"]})
            qs = qs.filter(condition)
        relation = cleaned.get("relation")
        if incoming:
            if relation in ("with_reply", "without_reply", "overdue"):
                qs = qs.filter(has_reply=relation == "with_reply")
            if relation == "overdue":
                qs = qs.filter(deadline__lt=timezone.localdate())
        elif relation in ("linked", "unlinked"):
            qs = qs.filter(reply_to__isnull=relation == "unlinked")
    else:
        qs = qs.none()
    data.update(filter=form, page=Paginator(qs, 25).get_page(request.GET.get("page")))
    return render(request, "workplace/letters.html", data)


@require_access("correspondence.incomingletter")
@require_GET
def incoming_list(request):
    return letter_list(request, True)


@require_access("correspondence.outgoingletter")
@require_GET
def outgoing_list(request):
    return letter_list(request, False)


@require_access("correspondence.incomingletter")
@require_GET
def incoming_detail(request, pk):
    letter = get_object_or_404(incoming_queryset(), pk=pk)
    data = context(request, nav="incoming", letter=letter, title=f"Входящее № {letter}")
    data["replies"] = (Paginator(outgoing_queryset().filter(reply_to=letter), 15).get_page(request.GET.get("page"))
                       if data["access_outgoing"] else None)
    return render(request, "workplace/incoming_letter.html", data)


@require_access("correspondence.outgoingletter")
@require_GET
def outgoing_detail(request, pk):
    letter = get_object_or_404(outgoing_queryset(), pk=pk)
    return render(request, "workplace/outgoing_letter.html", context(
        request, nav="outgoing", letter=letter, title=f"Исходящее № {letter.number}"))


@require_access("correspondence.outgoingletter")
@require_GET
def outgoing_pdf(request, pk):
    letter = get_object_or_404(OutgoingLetter.objects.select_related("executor", "district"), pk=pk)
    return pdf_response(render_outgoing_letter(letter), f"outgoing-{pk}.pdf")


def save_letter(request, incoming, instance=None):
    data = context(request, nav="incoming" if incoming else "outgoing")
    creating = instance is None
    form_class = IncomingForm if incoming else OutgoingForm
    initial = {"reg_date" if incoming else "date": timezone.localdate(), "executor": data["profile"]} if creating else {}
    if creating and not incoming and request.GET.get("reply"):
        if not data["access_incoming"]:
            raise PermissionDenied
        try:
            reply_pk = int(request.GET["reply"])
            if not 0 < reply_pk < 2**63:
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise Http404 from exc
        letter = get_object_or_404(IncomingLetter, pk=reply_pk)
        initial.update(reply_to=letter, addressee=letter.correspondent, executor=data["profile"] or letter.executor,
                       department=letter.department, district=letter.district)
    if creating and not incoming and request.GET.get("template"):
        if not data["access_templates"]:
            raise PermissionDenied
        from .registry_views import query_record
        template = query_record(LetterTemplate, request.GET["template"])
        initial.update(letter_template=template, **{name: getattr(template, name) for name in ("greeting", "text", "attachments")})
    kwargs = {} if incoming else {"user": request.user}
    form = form_class(request.POST if request.method == "POST" else None, instance=instance, initial=initial, **kwargs)
    detail = "workplace:incoming" if incoming else "workplace:outgoing"
    listing = "workplace:incoming_list" if incoming else "workplace:outgoing_list"
    applying = request.method == "POST" and request.POST.get("action") == "apply_template" and not incoming
    if applying:
        if not data["access_templates"]:
            raise PermissionDenied
        try:
            template = form.fields["letter_template"].clean(request.POST.get("letter_template"))
            if template is None:
                raise ValidationError("Выберите шаблон письма.")
        except ValidationError as exc:
            form.add_error("letter_template", exc)
        else:
            posted = {name: request.POST.get(name, "") for name, field in form.fields.items() if not field.disabled}
            posted.update({name: getattr(template, name) for name in ("greeting", "text", "attachments")})
            form = form_class(instance=instance, initial={**initial, **posted}, **kwargs)
            messages.info(request, "Шаблон подставлен в форму. Проверьте текст и сохраните письмо.")
    if request.method == "POST" and not applying and form.is_valid():
        instance = form.save()
        messages.success(request, "Письмо сохранено.")
        return redirect(detail, pk=instance.pk)
    return render(request, "workplace/form.html", {
        **data, "form": form, "title": ("Новое " if creating else "Изменить ") + ("входящее письмо" if incoming else "исходящее письмо"),
        "cancel_url": reverse(listing) if creating else reverse(detail, args=[instance.pk]),
    })


@require_access("correspondence.incomingletter", action="correspondence.add_incomingletter")
@require_http_methods(["GET", "POST"])
def incoming_create(request):
    return save_letter(request, True)


@require_access("correspondence.incomingletter", action="correspondence.change_incomingletter")
@require_http_methods(["GET", "POST"])
def incoming_edit(request, pk):
    return save_letter(request, True, get_object_or_404(IncomingLetter, pk=pk))


@require_access("correspondence.outgoingletter", action="correspondence.add_outgoingletter")
@require_http_methods(["GET", "POST"])
def outgoing_create(request):
    return save_letter(request, False)


@require_access("correspondence.outgoingletter", action="correspondence.change_outgoingletter")
@require_http_methods(["GET", "POST"])
def outgoing_edit(request, pk):
    return save_letter(request, False, get_object_or_404(OutgoingLetter, pk=pk))


@require_access("correspondence.incomingletter")
@require_GET
def incoming_lookup(request):
    query = request.GET.get("q", "").strip()[:200]
    rows = IncomingLetter.objects.none()
    if len(query) >= 2:
        rows = incoming_queryset().filter(Q(reg_no__icontains=query) | Q(letter_no__icontains=query)
                                         | Q(correspondent__icontains=query) | Q(summary__icontains=query))[:20]
    return JsonResponse({"results": [{"id": row.pk, "text": incoming_label(row)} for row in rows]})


@require_access("core.constructionobject")
@require_GET
def object_lookup(request):
    query = request.GET.get("q", "").strip()[:200]
    rows = ConstructionObject.objects.none()
    if len(query) >= 2:
        rows = ConstructionObject.objects.filter(
            Q(name__icontains=query) | Q(address__icontains=query) | Q(case_number__icontains=query)
        ).select_related("district").order_by("name", "pk")[:20]
    return JsonResponse({"results": [{"id": row.pk, "text": f"{row.case_number or 'Без номера дела'} · {row.name[:120]} · {row.district}"}
                                     for row in rows]})
