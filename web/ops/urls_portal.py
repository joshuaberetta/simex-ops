"""The URLconf of the web's own host (middleware.SiteHost sets it for a host of WEB_HOSTS that no
site has for itself): the start page and search engine at the root, each site at /<key>/, nothing
of SIMEX ops (static files are served before any URLconf)."""

from .urls import portal_patterns

urlpatterns = portal_patterns
