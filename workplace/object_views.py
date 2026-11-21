from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from core.models import ConstructionObject, Expertise
from .object_forms import ExpertiseForm, ObjectDetailsForm
from .permissions import require_access
from .views import save_related


@require_access("core.constructionobject", action="core.change_constructionobject")
@require_http_methods(["GET", "POST"])
def object_details(request, pk):
    obj = get_object_or_404(ConstructionObject, pk=pk)
    return save_related(request, ObjectDetailsForm, obj, "Дополнительные сведения объекта",
                        reverse("workplace:object", args=[pk]), "objects")


@require_access("core.constructionobject", "core.expertise", action="core.add_expertise")
@require_http_methods(["GET", "POST"])
def expertise_create(request, pk):
    obj = get_object_or_404(ConstructionObject, pk=pk)
    return save_related(request, ExpertiseForm, Expertise(object=obj), "Заключение экспертизы",
                        reverse("workplace:object", args=[pk]), "objects")


@require_access("core.constructionobject", "core.expertise", action="core.change_expertise")
@require_http_methods(["GET", "POST"])
def expertise_edit(request, pk):
    expertise = get_object_or_404(Expertise, pk=pk)
    return save_related(request, ExpertiseForm, expertise, "Изменить экспертизу",
                        reverse("workplace:object", args=[expertise.object_id]), "objects")
