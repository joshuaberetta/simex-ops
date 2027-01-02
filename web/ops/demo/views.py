"""The way into the public demo (web/docs/DEMO_PLAN.md §5, §10): the start page, the role picker,
switching roles, the phone hand-off, ending it, and the operator's page. Served only with
DEMO_MODE (a 404 otherwise).

On Postgres each visitor gets a sandbox (ops/demo/sandbox.py) named by the signed cookie
settings.DEMO_COOKIE. On SQLite (a local demo, the tests) there are none: the start page goes
straight to the role picker of the one exercise."""

import base64
import hashlib
import logging
import secrets
from datetime import timedelta
from functools import wraps

from django.conf import settings
from django.contrib.auth import get_user_model, login, logout
from django.core import signing
from django.db import connection
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import middleware, registry, sandbox

# The roles a visitor can be: (key, label, username, landing path, what it does, what to try first)
ROLES = [
    ("member", "Team member", "demo-a-amina", "/inbox/",
     "Reads and answers the personas in SimexOS Mail, chats with the team in Messenger, plans in the Calendar and the Drive, asks the Assistant.",
     "Open the newest message from a persona and reply to it."),
    ("leader", "Team leader", "demo-a-tl", "/inbox/",
     "Writes to the team, reads its inbox with SimexOS AI's reading of the replies (in the demo, of the ready-made mail), follows the team's Dashboard.",
     "Open the team's inbox and look at SimexOS AI's notes."),
    ("desk", "Persona desk", "demo-desk", "/inbox/desk/",
     "Answers the teams as any of the personas: the government, the clusters, the press. The AI personas answer by themselves too.",
     "Find your reply in the Inbox: under Later while an AI persona is about to answer it, else under Needs attention. Answer it yourself, or let the AI persona; once answered, it is under Answered or nothing to answer."),
    ("excon", "Exercise control", "demo-excon", "/dashboard/",
     "Runs the exercise: the injects and their schedule, the Dashboard, the Network of who writes to whom, the reports.",
     "Open Dashboard → Network and find your message."),
    ("rp", "Role player", "demo-rp", "/inbox/rp/",
     "Plays a character face to face with a team: the sittings, the script, the briefing.",
     "Read the script of the next sitting."),
    ("trainer", "Team trainer", "demo-trainer", "/inbox/trainer/",
     "Follows the team's learning activities and its meetings, and gives feedback.",
     "Look at Team A's activities and leave feedback."),
]
# Who each role signs in as, and where they sit, for the role picker.
PEOPLE = {"member": ("Amina Okello", "Team A"), "leader": ("Samuel Adeyemi", "Team A"),
          "trainer": ("Elena Rossi", "Team A's trainer"), "desk": ("Jordan Pike", "Exercise control's persona desk"),
          "excon": ("Exercise control", "the people running the exercise"), "rp": ("Nadia Petrov", "plays the Mayor of Dunmore Bay")}
GROUPS = [("In Team A", ("member", "leader", "trainer")), ("Behind the scenes", ("desk", "excon", "rp"))]
BY_KEY = {r[0]: r for r in ROLES}
JOIN_SALT = "simex-demo-join"
JOIN_MINUTES = 10

log = logging.getLogger(__name__)


def demo_only(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not settings.DEMO_MODE:
            raise Http404()
        return view(request, *args, **kwargs)
    return wrapper


def sandboxes_on():
    return connection.vendor == "postgresql"


def role_url(key):
    """Where a role lands: SimexOS Mail's paths on the mail host, ExCon's on PUBLIC_URL."""
    path = BY_KEY[key][3]
    host = settings.MAIL_URL if settings.MAIL_URL and path.startswith(("/inbox/", "/chat/", "/assistant/")) else ""
    return (host or "") + path


def _ip_hash(request):
    ip = (request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or "").split(",")[0].strip()
    salt = f"{settings.SECRET_KEY}:{timezone.localdate()}"  # a daily salt: no address is ever kept
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()


def _set_cookie(resp, sid, secret, hours):
    resp.set_cookie(settings.DEMO_COOKIE, middleware.cookie_value(sid, secret), max_age=int(hours * 3600),
                    domain=settings.SESSION_COOKIE_DOMAIN, secure=settings.SESSION_COOKIE_SECURE,
                    httponly=True, samesite="Lax")
    return resp


def _clear_cookie(resp):
    resp.delete_cookie(settings.DEMO_COOKIE, domain=settings.SESSION_COOKIE_DOMAIN)
    return resp


def current_row(request):
    sid = getattr(request, "demo_sandbox", None)
    return registry.get(sid) if sid else None


# --- the start page -----------------------------------------------------------------------------

@demo_only
def start(request):
    """What the demo is, Start (a sandbox of one's own), Continue or Start over."""
    row = current_row(request) if sandboxes_on() else None
    had_cookie = bool(middleware.read_cookie(request)[0]) and not row
    if request.method == "POST":
        return _start(request, row)
    return render(request, "ops/demo/start.html", {
        "row": row, "single": not sandboxes_on(), "updated": had_cookie,
        "hours": settings.DEMO_MAX_HOURS, "idle": settings.DEMO_IDLE_MINUTES, "message": request.GET.get("m", "")})


def _start(request, row):
    if not sandboxes_on():
        return redirect("/demo/roles/")
    if row and request.POST.get("action") == "continue":
        return redirect("/demo/roles/")
    ip = _ip_hash(request)
    if registry.claims_since(ip) >= settings.DEMO_PER_IP_HOUR:
        return redirect("/demo/?m=limit")
    counts = registry.counts()
    if counts.get("live", 0) >= settings.DEMO_MAX_SANDBOXES:
        return redirect("/demo/?m=full")
    secret = secrets.token_urlsafe(24)
    sid = sandbox.claim(secret, ip, settings.DEMO_MAX_HOURS)
    if sid is None:  # the pool is empty: make one now (a copy takes a second or two)
        try:
            sandbox.build()
        except Exception:
            return redirect("/demo/?m=full")
        sid = sandbox.claim(secret, ip, settings.DEMO_MAX_HOURS)
        if sid is None:
            return redirect("/demo/?m=full")
    logout(request)  # first: it reads the old sandbox's session, which is gone once the sandbox is
    if row:  # Start over: the old one goes at once
        try:
            sandbox.drop(row["id"])
        except Exception:  # the worker's housekeeping takes it later; the visitor has their new one
            log.exception("demo sandbox %s: drop at start over failed", row["id"])
    return _set_cookie(redirect("/demo/roles/?m=again" if row else "/demo/roles/"), sid, secret, settings.DEMO_MAX_HOURS)


# --- choosing who to be -------------------------------------------------------------------------

def _needs_sandbox(request):
    return sandboxes_on() and not getattr(request, "demo_sandbox", None)


@demo_only
def roles(request):
    if _needs_sandbox(request):
        return redirect("/demo/")
    groups = [(title, [{"key": k, "label": BY_KEY[k][1], "what": BY_KEY[k][4], "try": BY_KEY[k][5],
                        "name": PEOPLE[k][0], "where": PEOPLE[k][1]} for k in keys]) for title, keys in GROUPS]
    return render(request, "ops/demo/roles.html", {"groups": groups, "roles": ROLES, "again": request.GET.get("m") == "again", "out": request.GET.get("m") == "out",
                                                   "row": current_row(request) if sandboxes_on() else None})


APP_SALT = "simex-demo-app"


def app_link(request):
    """Where the SimexOS home-screen app starts in the demo (ops/launcher.py): an iPhone's app has
    its own cookies, so the link carries the visitor's sandbox (their own secret, good only while it
    lives) and role. "" without sandboxes."""
    sid, secret = middleware.read_cookie(request)
    if _needs_sandbox(request) or not sandboxes_on() or not sid:
        return ""
    role = next((k for k, *_r in ROLES if _r[1] == request.user.username), "")
    return f"/demo/app/{signing.dumps({'s': sid, 'k': secret, 'r': role}, salt=APP_SALT, compress=True)}/" if role else ""


@demo_only
def app_start(request, token):
    """The home-screen app starting: whoever is signed in on it goes on; else (its first start) its
    sandbox's cookie is set and the role signed in. A sandbox that ended: the demo's first page."""
    from .. import launcher
    try:
        data = signing.loads(token, salt=APP_SALT, max_age=timedelta(hours=settings.DEMO_MAX_HOURS))
    except signing.BadSignature:
        return redirect("/demo/?m=link")
    row = registry.live(data.get("s") or "", data.get("k") or "") if sandboxes_on() else None
    if not row or data.get("r") not in BY_KEY:
        return redirect("/demo/")
    if getattr(request, "demo_sandbox", None) == row["id"] and request.user.is_authenticated:
        return redirect((settings.MAIL_URL or "") + launcher.HOME)
    resp = redirect(f"/demo/join-as/{data['r']}/")
    return _set_cookie(resp, row["id"], data["k"], max(0.1, (row["expires_at"] - timezone.now()).total_seconds() / 3600))


def _sign_in(request, key):
    user = get_user_model().objects.filter(username=BY_KEY[key][2], is_active=True).first()
    if user is None:
        raise Http404("That role isn't in this demo.")
    request.signin_method = "demo"  # its LoginEvent (ops/activity.py)
    login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
    if sandboxes_on() and getattr(request, "demo_sandbox", None):
        registry._rows("UPDATE public.demo_sandbox SET role = %s WHERE id = %s", [key, request.demo_sandbox])
    return redirect(role_url(key))


@demo_only
@require_POST
def as_role(request, role):
    """Sign in as one of the seed's role logins (by its fixed username, never an id from a form)."""
    if role not in BY_KEY:
        raise Http404()
    if _needs_sandbox(request):
        return redirect("/demo/")
    return _sign_in(request, role)


@demo_only
@require_POST
def end(request):
    """End the demo now: the sandbox is deleted, the cookie cleared."""
    row = current_row(request) if sandboxes_on() else None
    logout(request)
    if row:
        sandbox.drop(row["id"])
    return _clear_cookie(redirect("/demo/?m=ended"))


# --- the phone hand-off -------------------------------------------------------------------------

def join_token(request, role):
    """A link for the visitor's phone: this sandbox, this role, valid JOIN_MINUTES and once."""
    sid = getattr(request, "demo_sandbox", None) or ""
    nonce = secrets.token_urlsafe(12)
    if sid:
        registry._rows("UPDATE public.demo_sandbox SET join_hash = %s WHERE id = %s",
                       [registry.hash_secret(nonce), sid])
    return signing.dumps({"s": sid, "r": role, "n": nonce}, salt=JOIN_SALT, compress=True)


@demo_only
def phone(request):
    """The QR code of a hand-off link (an SVG, for the bar's Open on your phone)."""
    if _needs_sandbox(request) or not request.user.is_authenticated:
        raise Http404()
    role = next((k for k, *_r in ROLES if _r[1] == request.user.username), "member")
    url = settings.PUBLIC_URL.rstrip("/") + f"/demo/join/{join_token(request, role)}/"
    import io
    import segno
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=5, border=2)
    return render(request, "ops/demo/phone.html", {"url": url, "svg": base64.b64encode(buf.getvalue()).decode(),
                                                   "minutes": JOIN_MINUTES})


@demo_only
def join(request, token):
    try:
        data = signing.loads(token, salt=JOIN_SALT, max_age=timedelta(minutes=JOIN_MINUTES))
    except signing.BadSignature:
        return redirect("/demo/?m=link")
    role = data.get("r")
    if role not in BY_KEY:
        return redirect("/demo/?m=link")
    if not sandboxes_on():
        return _sign_in(request, role)
    row = registry.get(data.get("s") or "")
    if not row or row["state"] != "live" or not row["join_hash"] \
            or not secrets.compare_digest(row["join_hash"], registry.hash_secret(data.get("n", ""))):
        return redirect("/demo/?m=link")
    # once; the phone gets a secret of its own beside the computer's (both stay signed in)
    secret = secrets.token_urlsafe(24)
    registry._rows("UPDATE public.demo_sandbox SET join_hash = '', secret_hash = secret_hash || ',' || %s WHERE id = %s",
                   [registry.hash_secret(secret), row["id"]])
    resp = redirect(f"/demo/join-as/{role}/")
    return _set_cookie(resp, row["id"], secret, max(0.1, (row["expires_at"] - timezone.now()).total_seconds() / 3600))


@demo_only
def join_as(request, role):
    """The phone, its sandbox cookie set by join: signed in as the role on the computer."""
    if role not in BY_KEY or _needs_sandbox(request):
        return redirect("/demo/")
    resp = _sign_in(request, role)
    from .. import launcher
    if launcher.on() and role != "excon":  # one SimexOS app (Settings): its setup, then its launcher
        return redirect((settings.MAIL_URL or "") + launcher.SETUP)
    return resp


# --- the operator's page (§10) --------------------------------------------------------------------

def _operator(request):
    pw = settings.DEMO_ADMIN_PASSWORD
    auth = request.META.get("HTTP_AUTHORIZATION", "")
    if not pw or not auth.startswith("Basic "):
        return False
    try:
        _, _, given = base64.b64decode(auth[6:]).decode().partition(":")
    except Exception:
        return False
    return secrets.compare_digest(given.encode(), pw.encode())


@demo_only
def admin(request):
    """The registry, never a sandbox's content: live, in the pool, today's AI, the template."""
    from .. import throttle
    ip = throttle.client_ip(request)
    if throttle.blocked("demo-admin", ip, 10):
        return HttpResponse("Too many attempts. Try again in a few minutes.", status=429)
    if not _operator(request):
        if request.META.get("HTTP_AUTHORIZATION"):
            throttle.hit("demo-admin", ip)
        resp = HttpResponse("The demo's operator only.", status=401)
        resp["WWW-Authenticate"] = 'Basic realm="SimexOS demo"'
        return resp
    if not sandboxes_on():
        return HttpResponse("No sandboxes on this database (SQLite: one exercise).", content_type="text/plain")
    if request.method == "POST":
        act = request.POST.get("act")
        if act == "expire" and request.POST.get("id"):
            sandbox.drop(request.POST["id"])
        elif act == "expire_all":
            for r in registry.sandboxes():
                sandbox.drop(r["id"])
        elif act == "rebuild":
            from .. import threads
            for r in registry.sandboxes("ready"):  # copies of the old build: their clock would be its, not the new one's
                sandbox.drop(r["id"])
            registry.forget_template(sandbox.version())
            threads.start(sandbox.build_template, close_db=True)
        return redirect("/demo/admin/")
    rows = registry.sandboxes()
    today = timezone.localdate()
    return render(request, "ops/demo/admin.html", {
        "rows": rows, "counts": registry.counts(), "template": registry.current_template(),
        "version": sandbox.version(), "spent": registry.spent(today),
        "created_today": sum(1 for r in rows if r["claimed_at"] and timezone.localdate(r["claimed_at"]) == today),
        "cap": settings.DEMO_AI_DAILY_USD})