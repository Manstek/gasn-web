from django import forms
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from core.models import Organization
from inspections.controlled_parties import msp_status
from .forms import WorkForm
from .permissions import require_access
from .views import context, save_related


ORG_FIELDS = (
    "short_name", "full_name", "inn", "ogrn", "legal_address", "postal_code", "postal_address",
    "email", "phones", "head_last_name", "head_first_name", "head_middle_name", "head_position",
    "head_phone", "sro_name", "sro_email", "msp_status", "is_developer", "is_customer", "is_contractor", "is_designer",
)


class OrganizationForm(WorkForm):
    msp_status = forms.ChoiceField(label="Субъект МСП", required=False,
                                   choices=[("", "Не указано"), ("Да", "Да"), ("Нет", "Нет")])

    class Meta:
        model = Organization
        fields = ORG_FIELDS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.msp_status:
            label = msp_status(self.instance.msp_status)
            if not label:
                self.fields["msp_status"].choices += [(self.instance.msp_status, self.instance.msp_status)]
            self.initial["msp_status"] = label or self.instance.msp_status


@require_access("core.organization")
@require_GET
def organizations(request):
    q = request.GET.get("q", "").strip()[:200]
    queryset = Organization.objects.order_by("short_name", "pk")
    if q:
        queryset = queryset.filter(Q(short_name__icontains=q) | Q(full_name__icontains=q) | Q(inn__icontains=q))
    return render(request, "workplace/organizations.html", context(
        request, nav="organizations", title="Организации", q=q,
        page=Paginator(queryset, 25).get_page(request.GET.get("page"))))


@require_access("core.organization")
@require_GET
def organization(request, pk):
    org = get_object_or_404(Organization, pk=pk)
    fields = []
    for name in ORG_FIELDS:
        value = getattr(org, name)
        if value:
            fields.append((org._meta.get_field(name).verbose_name, "Да" if value is True else value))
    return render(request, "workplace/organization.html", context(
        request, nav="organizations", title=org.short_name, org=org, fields=fields))


@require_access("core.organization", action="core.add_organization")
@require_http_methods(["GET", "POST"])
def organization_create(request):
    return save_related(request, OrganizationForm, Organization(), "Новая организация",
                        reverse("workplace:organizations"), "organizations")


@require_access("core.organization", action="core.change_organization")
@require_http_methods(["GET", "POST"])
def organization_edit(request, pk):
    org = get_object_or_404(Organization, pk=pk)
    return save_related(request, OrganizationForm, org, "Изменить организацию",
                        reverse("workplace:organization", args=[pk]), "organizations")
