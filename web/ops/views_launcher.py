"""The SimexOS home-screen app (ops/launcher.py): its launcher, the setup after a QR sign-in, its
manifest, its counts and its devices' alerts. Every role that has apps in the drawer, each only its
own (views_inbox.apps); ExCon's logins have none and go to their own pages."""

from django.conf import settings
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from . import conf, launcher, push, signin, views_inbox
from .access import desk_of, leader_of, login_required_any, participant_of, rp_of, trainer_of
from .models import PushSubscription


def _person(user):
    return leader_of(user) or participant_of(user) or desk_of(user) or rp_of(user) or trainer_of(user)


def _start(request):
    """Where the home-screen app starts: the person's sign-in link (an iPhone's app has its own
    cookies), in the demo with the visitor's copy of the exercise too (ops/demo/views.app_start)."""
    if settings.DEMO_MODE:
        from .demo import views as demo
        link = demo.app_link(request)
        if link:
            return link
    return signin.path(request.user) + "?app=simexos" if signin.can_use(request.user) else launcher.HOME


@login_required_any
def home(request, setup=False):
    """The launcher; setup: the same page after a QR sign-in, with a welcome and the next step."""
    person = _person(request.user)
    if not launcher.on() or not person:
        return views_inbox.home(request)  # switched off since it was added, or ExCon: their own first page
    tiles = views_inbox.apps(None, request)
    member_or_lead = participant_of(request.user) or leader_of(request.user)
    tips = None
    if setup and member_or_lead:
        from . import practice
        tips = practice.tips(views_inbox.Viewer(request))
    cfg = {"uid": request.user.pk, "vapid": push.public_key(), "chat": launcher.has_chat(tiles), "start": _start(request),
           # Kept for offline where Mail is (views_inbox.offline_here): members, leaders and the desk.
           "offline": conf.flag("offline_mail") and bool(member_or_lead or desk_of(request.user))}
    return render(request, "ops/launcher.html", {"me": person, "team": person.team, "setup": setup, "cfg": cfg,
                                                 "practice_tips": tips})


@login_required_any
def counts(request):
    """The tiles' numbers and their sum, for the launcher and the service workers' icon badge."""
    if not launcher.on() or not _person(request.user):
        raise Http404
    tiles = views_inbox.apps(None, request)
    return JsonResponse({"tiles": {t["key"]: t["n"] for t in tiles}, "badge": launcher.badge(tiles)})


@login_required_any
@require_POST
def push_subscribe(request):
    """Save one of this device's two subscriptions: app "mail" (Mail's service worker: mail, the
    calendar, role plays, the desk) or "chat" (Messenger's)."""
    P, person = request.POST, _person(request.user)
    app = P.get("app")
    if not launcher.on() or not person:
        raise Http404
    if app not in ("mail", "chat") or (app == "chat" and not launcher.has_chat(views_inbox.apps(None, request))):
        return JsonResponse({"error": "Unknown app."}, status=400)
    endpoint = (P.get("endpoint") or "").strip()
    if not push.endpoint_ok(endpoint):
        return JsonResponse({"error": "Unknown push service."}, status=400)
    if not (P.get("p256dh") and P.get("auth")):
        return JsonResponse({"error": "Incomplete subscription."}, status=400)
    PushSubscription.objects.update_or_create(endpoint=endpoint, defaults={
        "person": person, "p256dh": P["p256dh"][:200], "auth": P["auth"][:100], "app": app,
        "user_agent": request.META.get("HTTP_USER_AGENT", "")[:400]})
    return JsonResponse({"ok": True})


def manifest(request):
    """SimexOS's own web app manifest, with an id of its own: the apps added before stay as they are."""
    from django.templatetags.static import static
    if not launcher.on():
        raise Http404
    icons = [{"src": static(f"ops/{name}-{n}.png"), "sizes": f"{n}x{n}", "type": "image/png", "purpose": purpose}
             for name, purpose in (("simexos", "any"), ("simexos-maskable", "maskable")) for n in (192, 512)]
    start = _start(request) if request.user.is_authenticated else launcher.HOME
    resp = JsonResponse({"name": "SimexOS", "short_name": "SimexOS", "id": launcher.HOME, "start_url": start,
                         "scope": "/", "display": "standalone", "background_color": "#f6f8fc",
                         "theme_color": "#f6f8fc", "icons": icons}, content_type="application/manifest+json")
    resp["Cache-Control"] = "private, no-cache"
    return resp
