from django import forms
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from correspondence.models import LetterTemplate
from .forms import WorkForm
from .permissions import require_access
from .views import context, save_related


class TemplateForm(WorkForm):
    class Meta:
        model = LetterTemplate
        fields = ("code", "greeting", "text", "attachments")


class TemplateSearch(forms.Form):
    q = forms.CharField(label="Поиск по коду или тексту", required=False, max_length=200)


@require_access("correspondence.lettertemplate")
@require_GET
def template_list(request):
    form = TemplateSearch(request.GET)
    qs = LetterTemplate.objects.order_by("code", "pk")
    if form.is_valid():
        q = form.cleaned_data.get("q")
        if q:
            qs = qs.filter(Q(code__icontains=q) | Q(text__icontains=q) | Q(greeting__icontains=q))
    else:
        qs = qs.none()
    return render(request, "workplace/letter_templates.html", context(
        request, nav="templates", search=form, page=Paginator(qs, 20).get_page(request.GET.get("page"))))


@require_access("correspondence.lettertemplate")
@require_GET
def template_detail(request, pk):
    template = get_object_or_404(LetterTemplate, pk=pk)
    return render(request, "workplace/letter_template.html", context(request, nav="templates", template=template))


@require_access("correspondence.lettertemplate", action="correspondence.add_lettertemplate")
@require_http_methods(["GET", "POST"])
def template_create(request):
    return save_related(request, TemplateForm, LetterTemplate(), "Новый шаблон письма",
                        reverse("workplace:template_list"), "templates")


@require_access("correspondence.lettertemplate", action="correspondence.change_lettertemplate")
@require_http_methods(["GET", "POST"])
def template_edit(request, pk):
    template = get_object_or_404(LetterTemplate, pk=pk)
    return save_related(request, TemplateForm, template, "Изменить шаблон письма",
                        reverse("workplace:template", args=[pk]), "templates")
