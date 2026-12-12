from django import forms
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.urls import path

from .journal_pdf import JOURNALS, render_journal


class JournalPeriod(forms.Form):
    start = forms.DateField(label="С", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    end = forms.DateField(label="По", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def clean(self):
        data = super().clean()
        start, end = data.get("start"), data.get("end")
        if start is not None and end is not None and end < start:
            self.add_error("end", "Дата окончания должна быть не раньше даты начала.")
        return data


class JournalAdminMixin:
    change_list_template = "admin/journal_change_list.html"
    additional_journal_keys = ()

    def can_print_journal(self, request, key):
        return self.has_view_or_change_permission(request)

    def journal_url_name(self, key):
        name = f"{self.opts.app_label}_{self.opts.model_name}_journal"
        return name if key == self.journal_key else f"{name}_{key.replace('-', '_')}"

    def get_urls(self):
        view = self.admin_site.admin_view(self.journal)
        urls = [path("journal/", view, {"key": self.journal_key}, name=self.journal_url_name(self.journal_key))]
        urls.extend(path(f"journal/{key}/", view, {"key": key}, name=self.journal_url_name(key))
                    for key in self.additional_journal_keys)
        return urls + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        context = dict(extra_context or {})
        context["journal_links"] = [
            (f"{self.admin_site.name}:{self.journal_url_name(key)}", JOURNALS[key][0])
            for key in (self.journal_key, *self.additional_journal_keys) if self.can_print_journal(request, key)
        ]
        return super().changelist_view(request, extra_context=context)

    def journal(self, request, key):
        if not self.can_print_journal(request, key):
            raise PermissionDenied
        title, _, _, row_source = JOURNALS[key]
        form = JournalPeriod(request.GET or None)
        if form.is_valid():
            start, end = form.cleaned_data["start"], form.cleaned_data["end"]
            rows = row_source(self.get_queryset(request), start, end)
            response = HttpResponse(render_journal(key, start, end, rows), content_type="application/pdf")
            response["Content-Disposition"] = f'inline; filename="{key}-{start}-{end}.pdf"'
            return response
        return TemplateResponse(request, "admin/journal_period.html", {
            **self.admin_site.each_context(request), "opts": self.opts, "title": title, "form": form,
        })
