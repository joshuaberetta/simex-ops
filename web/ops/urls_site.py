"""The URLconf of a scenario website's own host (middleware.SiteHost sets it for that host): the
site's pages at the root, nothing of SIMEX ops (static files are served before any URLconf)."""

from .urls import site_patterns

urlpatterns = site_patterns
