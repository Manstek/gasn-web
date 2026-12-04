from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from inspections.models import Inspection
from .permissions import require_access
from .special_forms import MandatoryVisitForm, ObservationProtocolForm
from .views import context


@require_access("inspections.inspection", action="inspections.change_inspection")
@require_http_methods(["GET", "POST"])
def special_details(request, pk, kind):
    check = get_object_or_404(Inspection, pk=pk)
    form_class, title = ((ObservationProtocolForm, "Реквизиты протокола осмотра") if kind == "protocol"
                         else (MandatoryVisitForm, "Реквизиты обязательного профвизита"))
    form = form_class(request.POST if request.method == "POST" else None, instance=check)
    if request.method == "POST" and form.is_valid():
        # ModelForm.save() обновил бы также поля, открытые в другом окне.
        check = form.save(commit=False)
        check.save(update_fields=form_class.Meta.fields)
        messages.success(request, "Специальные реквизиты сохранены. Печатные формы доступны в карточке проверки.")
        return redirect("workplace:inspection", pk=pk)
    subtitle = str(check)
    if check.legacy_source:
        subtitle += ". Пустые новые поля сохраняют подстановку исходных реквизитов Access."
    return render(request, "workplace/form.html", context(request, nav="inspections", form=form,
        title=title, subtitle=subtitle, cancel_url=reverse("workplace:inspection", args=[pk])))
