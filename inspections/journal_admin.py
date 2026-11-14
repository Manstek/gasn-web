from django import forms
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.urls import path

from .journal_pdf import JOURNALS, render_journal


class JournalPeriod(forms.Form):
    start = forms.DateField(label="С", widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label="По", widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        data = super().clean()
        if "start" in data and "end" in data and data["end"] < data["start"]:
            self.add_error("end", "Дата окончания должна быть не раньше даты начала.")
        return data


class JournalAdminMixin:
    change_list_template = "admin/journal_change_list.html"

    def can_print_journal(self, request):
        return self.has_view_or_change_permission(request)

    def journal_url_name(self):
        return f"{self.opts.app_label}_{self.opts.model_name}_journal"

    def get_urls(self):
        return [path("journal/", self.admin_site.admin_view(self.journal), name=self.journal_url_name())] + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        context = dict(extra_context or {})
        if self.can_print_journal(request):
            context["journal_title"] = JOURNALS[self.journal_key][0]
        return super().changelist_view(request, extra_context=context)

    def journal(self, request):
        if not self.can_print_journal(request):
            raise PermissionDenied
        title, _, _, row_source = JOURNALS[self.journal_key]
        form = JournalPeriod(request.GET or None)
        if form.is_valid():
            start, end = form.cleaned_data["start"], form.cleaned_data["end"]
            rows = row_source(self.get_queryset(request), start, end)
            response = HttpResponse(render_journal(self.journal_key, start, end, rows), content_type="application/pdf")
            response["Content-Disposition"] = f'inline; filename="{self.journal_key}-{start}-{end}.pdf"'
            return response
        return TemplateResponse(request, "admin/journal_period.html", {
            **self.admin_site.each_context(request), "opts": self.opts, "title": title, "form": form,
        })
