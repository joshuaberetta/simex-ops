"""What the public demo switches off or locks (web/docs/DEMO_PLAN.md §9), in one list, enforced
in one place: the Middleware below refuses the views and paths (a 404, as if they weren't
there), conf.get / conf.put hold the locked settings, and the templates hide the buttons
(context `demo_mode`, ops.context.demo). Only with DEMO_MODE; tests/test_demo.py walks it.

The demo sends nothing out (no email of any kind: mailer.get() too, whatever is configured),
can't break the instance and can't reach beyond the visitor's sandbox."""

from functools import lru_cache

from django.conf import settings
from django.http import Http404

# Views refused, by module and name (decorators keep both: functools.wraps).
VIEWS = {
    # nothing leaves the box: no email, no inbound email
    "ops.views_inbox.resend_webhook": "inbound email",
    "ops.views_excon.replies_sync": "inbound email",
    "ops.views_excon.people_login_email": "login emails",
    "ops.views_excon.settings_channel": "the delivery channel is SimexOS Mail",
    "ops.views_excon.settings_domain": "no email domain",
    # can't break the instance
    "ops.views_excon.settings_backup": "backups",
    "ops.views_excon.settings_restore": "restore",
    "ops.views_excon.settings_dump": "database dump",
    "ops.views_excon.settings_new_exercise": "new exercise",
    "ops.views_excon.settings_afresh": "Start afresh (the demo's Start over gives a new sandbox)",
    "ops.views_excon.settings_arm": "live sending stays armed",
    "ops.views_excon.settings_pause": "the demo never pauses",
    # nothing reaches beyond the sandbox
    "ops.mcp.endpoint": "the MCP server",
    "ops.views_website.admin_bundle": "site bundles",
    "ops.views_recordings.page": "recordings",
    "ops.views_recordings.detail": "recordings",
    "ops.views_recordings.audio": "recordings",
}

# What people write, capped in the demo (the app's own caps are far higher).
TEXT_VIEWS = {"ops.views_inbox.send", "ops.views_inbox.draft_save", "ops.views_messenger.send",
              "ops.views_messenger.desk_send", "ops.views_assistant.ask"}
MAX_TEXT = 20_000
TOO_LONG = "In the demo, a message can be up to 20,000 characters."
TOO_BIG = "In the demo, files are capped: {mb} MB each and {total} MB in all for your copy."

# Paths refused, by prefix: Django's admin, OAuth sign-in for the MCP server.
PATHS = ("/admin/", "/django-admin/", "/oauth/", "/.well-known/oauth-", "/.well-known/openid-")


def locked():
    """Settings (ops.conf) held at these values: conf.get reads them, conf.put leaves them."""
    return {
        "channel_mode": "inapp",
        "live_armed": "1",
        "paused": "0",
        **({} if shooting() else {"recordings_enabled": "0"}),
        "ai_daily_usd": f"{settings.DEMO_AI_DAILY_USD:g}",
        "max_upload_mb": str(settings.DEMO_MAX_UPLOAD_MB),
    }


def on():
    return bool(settings.DEMO_MODE)


def shooting():
    """The screenshots' own server (ops/demo/screenshots.py): recordings are shown there, as the
    landing page and the manual have pictures of them; never on the demo instance."""
    import os
    return bool(os.environ.get("SIMEX_SHOT_NOW"))


def view_name(view_func):
    return f"{getattr(view_func, '__module__', '')}.{getattr(view_func, '__name__', '')}"


def refused(path, view_func=None):
    """Why the demo refuses this request ("" if it doesn't)."""
    if not on():
        return ""
    if path.startswith(PATHS):
        return "not in the demo"
    why = VIEWS.get(view_name(view_func), "") if view_func else ""
    return "" if why == "recordings" and shooting() else why


class Middleware:
    """A refused view or path is a 404 in the demo; nothing at all outside it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if on() and request.path.startswith(PATHS):
            raise Http404("Not in the demo.")
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not on():
            return None
        if refused(request.path, view_func):
            raise Http404("Not in the demo.")
        if request.method == "POST" and view_name(view_func) in TEXT_VIEWS:
            n = sum(len(request.POST.get(k, "")) for k in ("body", "html", "question"))
            if n > MAX_TEXT:
                from django.http import JsonResponse
                return JsonResponse({"ok": False, "error": TOO_LONG}, status=400)
        if request.method == "POST" and view_name(view_func) in ROLE_VIEWS and _changes_role_login(
                request, view_name(view_func), view_kwargs):
            from django.contrib import messages
            from django.http import HttpResponseForbidden
            if request.headers.get("x-requested-with") != "fetch":
                messages.error(request, REFUSED_ROLE)
            return HttpResponseForbidden(REFUSED_ROLE)
        return None


# --- the role logins (§5): the role picker signs in by these usernames, so in the demo they stay
# as the seed made them: never renamed, deactivated, deleted, or moved to another role or team.

@lru_cache(maxsize=1)
def role_logins():
    from . import seed
    spec = seed.content("people.json")
    return frozenset([p["login"] for t in spec["teams"] for p in t["people"]]
                     + [p["login"] for p in spec["others"]] + [spec["excon"]["login"]])


ROLE_VIEWS = {"ops.views_excon.person_delete", "ops.views_excon.person_account", "ops.views_excon.person_save"}


def _changes_role_login(request, name, kwargs):
    """Whether this People & logins request would delete, deactivate or move a role login."""
    from ..models import Person
    pid = kwargs.get("pid") or request.POST.get("id")
    p = Person.objects.filter(pk=pid).select_related("user").first() if str(pid or "").isdigit() else None
    if not p or not p.user or p.user.username not in role_logins():
        return False
    P = request.POST
    if name.endswith("person_delete"):
        return True
    if name.endswith("person_account"):
        return P.get("action") == "deactivate"
    team_changed = p.role in ("member", "tl", "trainer") and str(P.get("team_id") or "") != str(p.team_id or "")
    return P.get("role", p.role) != p.role or team_changed or P.get("active") != "1"


REFUSED_ROLE = "In the demo, the role logins stay as they are (the role picker signs in with them)."


def _user_pre_save(sender, instance, **kwargs):
    from django.core.exceptions import PermissionDenied
    if not on() or not instance.pk:
        return
    old = sender.objects.filter(pk=instance.pk).values("username", "is_active").first()
    if old and old["username"] in role_logins() and (old["username"] != instance.username
                                                     or old["is_active"] and not instance.is_active):
        raise PermissionDenied(REFUSED_ROLE)


def _user_pre_delete(sender, instance, **kwargs):
    from django.core.exceptions import PermissionDenied
    if on() and instance.username in role_logins():
        raise PermissionDenied(REFUSED_ROLE)


def _person_pre_save(sender, instance, **kwargs):
    from django.core.exceptions import PermissionDenied
    if not on() or not instance.pk:
        return
    old = sender.objects.filter(pk=instance.pk).values("user__username", "user_id", "role", "team_id", "active").first()
    if old and old["user__username"] in role_logins() and any(
            old[k] != getattr(instance, k) for k in ("user_id", "role", "team_id", "active")):
        raise PermissionDenied(REFUSED_ROLE)


def _person_pre_delete(sender, instance, **kwargs):
    from django.core.exceptions import PermissionDenied
    if on() and instance.user_id and instance.user.username in role_logins():
        raise PermissionDenied(REFUSED_ROLE)


def connect():
    """apps.ready: the role logins' guard (a no-op outside the demo)."""
    from django.contrib.auth import get_user_model
    from django.db.models.signals import pre_delete, pre_save
    from ..models import Person
    User = get_user_model()
    pre_save.connect(_user_pre_save, sender=User, dispatch_uid="demo-role-user-save")
    pre_delete.connect(_user_pre_delete, sender=User, dispatch_uid="demo-role-user-delete")
    pre_save.connect(_person_pre_save, sender=Person, dispatch_uid="demo-role-person-save")
    pre_delete.connect(_person_pre_delete, sender=Person, dispatch_uid="demo-role-person-delete")



# --- files (§8): one upload at most DEMO_MAX_UPLOAD_MB, a sandbox's files DEMO_SANDBOX_MB in all

def stored_bytes():
    """The bytes of every file kept in this database (BLOB_STORE=db: in their rows)."""
    from django.db import connection
    from ..blobstore import file_models
    total = 0
    with connection.cursor() as c:
        for m in file_models():
            c.execute(f"SELECT COALESCE(SUM(LENGTH(data)), 0) FROM {m._meta.db_table}")
            total += int(c.fetchone()[0] or 0)
    return total


def check_file(size):
    """Before a new file is kept: refuse one too big, or one too many for this sandbox."""
    from django.core.exceptions import PermissionDenied
    if not on():
        return
    mb, total = settings.DEMO_MAX_UPLOAD_MB, settings.DEMO_SANDBOX_MB
    if size > mb * 1024 * 1024 or stored_bytes() + size > total * 1024 * 1024:
        raise PermissionDenied(TOO_BIG.format(mb=mb, total=total))
