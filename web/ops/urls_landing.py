"""The public landing page's host (settings.LANDING_HOSTS, middleware.Landing): the page only."""

from django.urls import path

from . import views_landing

urlpatterns = [
    path("", views_landing.landing),
    path("privacy/", views_landing.privacy),
]
