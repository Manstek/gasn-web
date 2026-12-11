from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from core.models import ConstructionObject
from inspections.controlled_parties import party_details
from inspections.models import Inspection, SRONotice
from inspections.object_documents import render_conclusion, render_program
from inspections.sro_documents import notice_initial, notice_numbers, render_sro
from .forms import WorkForm
from .permissions import require_access
from .views import context, pdf_response


class NoticeForm(WorkForm):
    class Meta:
        model = SRONotice
        exclude = ("inspection",)

    def clean(self):
        data = super().clean()
        if any(value for field, value in data.items() if field.endswith("_number")) and not data.get("issued_on"):
            self.add_error("issued_on", "Укажите дату уведомления.")
        return data


@require_access("core.constructionobject", "inspections.inspection")
@require_GET
def program_pdf(request, pk, variant):
    if variant not in ("original", "correction"):
        raise Http404
    obj = get_object_or_404(ConstructionObject.objects.select_related("developer").prefetch_related("permits", "expertises"), pk=pk)
    if variant == "correction" and not obj.program_corrected_date:
        raise Http404
    return pdf_response(render_program(obj, variant), f"object-{pk}-program-{variant}.pdf")


@require_access("core.constructionobject", "inspections.inspection")
@require_GET
def conclusion_pdf(request, pk):
    obj = get_object_or_404(ConstructionObject.objects.select_related("developer").prefetch_related("permits", "expertises"),
                            pk=pk, conclusion_date__isnull=False)
    return pdf_response(render_conclusion(obj), f"object-{pk}-conclusion.pdf")


@require_access("inspections.inspection", action="inspections.change_inspection")
@require_http_methods(["GET", "POST"])
def notice_edit(request, pk):
    check = get_object_or_404(Inspection.objects.select_related("sro_notice"), pk=pk)
    notice = getattr(check, "sro_notice", None)
    initial = None if notice else notice_initial(check)
    form = NoticeForm(request.POST if request.method == "POST" else None,
                      instance=notice or SRONotice(inspection=check), initial=initial)
    cancel_url = reverse("workplace:inspection", args=[pk])
    if request.method == "POST" and form.is_valid():
        SRONotice.objects.update_or_create(inspection=check, defaults=form.cleaned_data)
        messages.success(request, "Реквизиты уведомления сохранены.")
        return redirect(cancel_url)
    return render(request, "workplace/form.html", context(
        request, nav="inspections", form=form, title="Реквизиты уведомления СРО", cancel_url=cancel_url))


@require_access("inspections.inspection", "inspections.violation")
@require_GET
def notice_pdf(request, pk, party_key):
    check = get_object_or_404(Inspection.objects.select_related("object", "sro_notice").prefetch_related(
        "participants__organization", "inspector_links__inspector"), pk=pk)
    number = notice_numbers(check).get(party_key)
    target = next(((party, org) for party, org, _, _ in party_details(check) if party.key == party_key and org), None)
    if not number or target is None or not target[1].sro_name:
        raise Http404
    notice = getattr(check, "sro_notice", None)
    data = notice_initial(check) if notice is None else {field: getattr(notice, field) for field in
                                                         ("issued_on", "subject", "signatory", "position")}
    issues = check.violations.select_related("requirement", "normative_doc").order_by("seq_no", "pk")
    return pdf_response(render_sro(check, *target, number, issues=issues, **{
        field: data[field] for field in ("issued_on", "subject", "signatory", "position")
    }), f"inspection-{pk}-sro-{party_key}.pdf")
