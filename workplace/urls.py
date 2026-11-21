from django.contrib.auth import views as auth_views
from django.urls import path

from . import letter_views, views

app_name = "workplace"
urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("login/", auth_views.LoginView.as_view(template_name="workplace/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("objects/", views.objects, name="objects"),
    path("objects/new/", views.object_create, name="object_create"),
    path("objects/<int:pk>/", views.object_detail, name="object"),
    path("objects/<int:pk>/edit/", views.object_edit, name="object_edit"),
    path("objects/<int:pk>/permits/new/", views.permit_create, name="permit_create"),
    path("permits/<int:pk>/edit/", views.permit_edit, name="permit_edit"),
    path("objects/<int:pk>/inspections/new/", views.inspection_create, name="inspection_create"),
    path("inspections/", views.inspections, name="inspections"),
    path("inspections/<int:pk>/", views.inspection_detail, name="inspection"),
    path("inspections/<int:pk>/edit/", views.inspection_edit, name="inspection_edit"),
    path("inspections/<int:pk>/participants/new/", views.participant_create, name="participant_create"),
    path("participants/<int:pk>/edit/", views.participant_edit, name="participant_edit"),
    path("inspections/<int:pk>/violations/new/", views.violation_create, name="violation_create"),
    path("violations/", views.violations, name="violations"),
    path("violations/<int:pk>/edit/", views.violation_edit, name="violation_edit"),
    path("inspections/<int:pk>/print/<slug:variant>/<slug:party_key>.pdf", views.act_pdf, name="act_pdf"),
    path("inspections/<int:pk>/protocol.pdf", views.protocol_pdf, name="protocol_pdf"),
    path("journals/", views.journals, name="journals"),
    path("journals/<slug:key>/", views.journal, name="journal"),
    path("photos/<int:pk>/", views.photo_file, name="photo"),
    path("lookups/organizations/", views.organization_lookup, name="organization_lookup"),
    path("letters/incoming/", letter_views.incoming_list, name="incoming_list"),
    path("letters/incoming/new/", letter_views.incoming_create, name="incoming_create"),
    path("letters/incoming/<int:pk>/", letter_views.incoming_detail, name="incoming"),
    path("letters/incoming/<int:pk>/edit/", letter_views.incoming_edit, name="incoming_edit"),
    path("letters/outgoing/", letter_views.outgoing_list, name="outgoing_list"),
    path("letters/outgoing/new/", letter_views.outgoing_create, name="outgoing_create"),
    path("letters/outgoing/<int:pk>/", letter_views.outgoing_detail, name="outgoing"),
    path("letters/outgoing/<int:pk>/edit/", letter_views.outgoing_edit, name="outgoing_edit"),
    path("lookups/incoming/", letter_views.incoming_lookup, name="incoming_lookup"),
    path("lookups/objects/", letter_views.object_lookup, name="object_lookup"),
]
