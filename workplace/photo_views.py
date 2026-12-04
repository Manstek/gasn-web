from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from core.models import ConstructionObject
from inspections.models import Inspection, Violation
from photos.uploads import MAX_FILES, MAX_TOTAL_SIZE, save_images, validate_image
from .permissions import can_upload_photos, can_view
from .views import context


class MultipleFiles(forms.ClearableFileInput):
    allow_multiple_selected = True


class PhotoFiles(forms.FileField):
    widget = MultipleFiles(attrs={"accept": "image/jpeg,image/png,image/bmp"})

    def clean(self, data, initial=None):
        if not data:
            raise ValidationError("Выберите хотя бы одну фотографию.")
        if not isinstance(data, (list, tuple)):
            data = [data]
        if len(data) > MAX_FILES:
            raise ValidationError("За один раз можно загрузить не больше 20 фотографий.")
        files = [super(PhotoFiles, self).clean(item, initial) for item in data]
        if sum(item.size for item in files) > MAX_TOTAL_SIZE:
            raise ValidationError("Общий размер выбранных файлов должен быть не больше 100 МБ.")
        return [validate_image(item) for item in files]


class PhotoUploadForm(forms.Form):
    files = PhotoFiles(label="Фотографии", help_text="JPEG, PNG или BMP. До 20 файлов, каждый до 20 МБ, всего до 100 МБ.")
    violation = forms.ModelChoiceField(label="Нарушение", queryset=Violation.objects.none(), required=False,
                                     empty_label="Общий вид проверки")

    def __init__(self, *args, check=None, user, **kwargs):
        super().__init__(*args, **kwargs)
        if check is not None and can_view(user, "inspections.violation") and user.has_perm("inspections.change_violation"):
            self.fields["violation"].queryset = check.violations.order_by("seq_no", "pk")
        else:
            del self.fields["violation"]


@login_required
@require_http_methods(["GET", "POST"])
def upload(request, kind, pk):
    model = "core.constructionobject" if kind == "object" else "inspections.inspection"
    if not can_upload_photos(request.user, model):
        raise PermissionDenied
    if kind == "object":
        target = get_object_or_404(ConstructionObject, pk=pk)
        check, targets, nav = None, {"object": target}, "objects"
    else:
        target = check = get_object_or_404(Inspection.objects.select_related("object"), pk=pk)
        targets, nav = {"inspection": check}, "inspections"
        if check.object_id and can_view(request.user, "core.constructionobject"):
            targets["object"] = check.object
    cancel = reverse("workplace:" + ("object" if kind == "object" else "inspection"), args=[pk])
    form = PhotoUploadForm(request.POST if request.method == "POST" else None,
                           request.FILES if request.method == "POST" else None, check=check, user=request.user)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data.get("violation"):
            targets["violation"] = form.cleaned_data["violation"]
        try:
            added, reused, links = save_images(form.cleaned_data["files"], targets)
        except OSError:
            form.add_error(None, "Не удалось сохранить фотографии. Проверьте доступность хранилища и повторите загрузку.")
        else:
            messages.success(request, f"Новых фотографий: {added}. Уже были в хранилище: {reused}. Добавлено связей: {links}.")
            return redirect(cancel)
    return render(request, "workplace/photo_upload.html", context(request, nav=nav, form=form,
        title="Добавить фотографии", subtitle=str(target), cancel_url=cancel, check=check))
