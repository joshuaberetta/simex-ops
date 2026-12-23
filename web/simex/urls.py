from django.contrib import admin
from django.urls import include, path, re_path
from django.views.generic import RedirectView



def admin_login(request):
    """Django admin has a sign-in of its own, with no limit on wrong passwords: it goes through
    the app's (views_inbox.ThrottledLogin, ops/throttle.py) instead. A login that is signed in
    but not staff goes home, not round in circles."""
    from urllib.parse import quote

    from django.shortcuts import redirect
    if request.user.is_authenticated:
        return redirect("/admin/" if request.user.is_staff and request.user.is_active else "/")
    nxt = request.GET.get("next") or "/admin/"
    if not nxt.startswith("/admin/") or "//" in nxt or "\\" in nxt:
        nxt = "/admin/"
    return redirect(f"/login/?next={quote(nxt)}")


urlpatterns = [
    path("admin/login/", admin_login),
    path("admin/", admin.site.urls),  # secondary tool; the custom tabs are the main UI
    re_path(r"^django-admin/(?P<rest>.*)$", RedirectView.as_view(url="/admin/%(rest)s", permanent=False)),
    path("", include("ops.urls")),
]
