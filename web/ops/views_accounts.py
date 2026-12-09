"""Switching between the logins remembered in this browser (ops/accounts.py): the account menu
of SimexOS Mail and of ExCon, and the sign-in page's "Continue as". Under /login/, so the mail
host serves them too (middleware.MailHost)."""

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import accounts


def _next(request, default="/"):
    nxt = request.POST.get("next") or ""
    hosts = {request.get_host()} | {h for h in (settings.MAIL_HOST,) if h}
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts=hosts, require_https=request.is_secure()):
        return nxt
    return default


@require_POST
def switch(request):
    """Sign this browser in as another remembered login, one click (no password: it was given
    when that login signed in here)."""
    try:
        pk = int(request.POST.get("to") or 0)
    except ValueError:
        pk = 0
    user = accounts.switch(request, pk)
    if not user:
        messages.error(request, "That login is no longer signed in on this device. Sign in with its password.")
        return redirect("/login/")
    accounts.rebind_push(request, request.POST.getlist("endpoint"))
    from .views_inbox import SIGNED_OUT
    resp = redirect(_next(request))
    resp.delete_cookie(SIGNED_OUT, domain=settings.SESSION_COOKIE_DOMAIN)
    return resp


@require_POST
def add(request):
    """Add another login: the one signed in stays remembered (one click back) and the sign-in
    page opens for the other."""
    accounts.detach(request)
    accounts.rebind_push(request, request.POST.getlist("endpoint"))
    return redirect("/login/?add=1")
