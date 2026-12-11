"""What the public demo switches off or locks (web/docs/DEMO_PLAN.md §9), in one list, enforced
in one place: the Middleware below refuses the views and paths (a 404, as if they weren't
there), conf.get / conf.put hold the locked settings, and the templates hide the buttons
(context `demo_mode`, ops.context.demo). Only with DEMO_MODE; tests/test_demo.py walks it.

The demo sends nothing out (no email of any kind: mailer.get() too, whatever is configured),
can't break the instance and can't reach beyond the visitor's sandbox."""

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

# Paths refused, by prefix: Django's admin, OAuth sign-in for the MCP server.
PATHS = ("/admin/", "/django-admin/", "/oauth/", "/.well-known/oauth-", "/.well-known/openid-")


def locked():
    """Settings (ops.conf) held at these values: conf.get reads them, conf.put leaves them."""
    return {
        "channel_mode": "inapp",
        "live_armed": "1",
        "paused": "0",
        "recordings_enabled": "0",
        "ai_daily_usd": f"{settings.DEMO_AI_DAILY_USD:g}",
        "max_upload_mb": str(settings.DEMO_MAX_UPLOAD_MB),
    }


def on():
    return bool(settings.DEMO_MODE)


def view_name(view_func):
    return f"{getattr(view_func, '__module__', '')}.{getattr(view_func, '__name__', '')}"


def refused(path, view_func=None):
    """Why the demo refuses this request ("" if it doesn't)."""
    if not on():
        return ""
    if path.startswith(PATHS):
        return "not in the demo"
    return VIEWS.get(view_name(view_func), "") if view_func else ""


class Middleware:
    """A refused view or path is a 404 in the demo; nothing at all outside it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if on() and request.path.startswith(PATHS):
            raise Http404("Not in the demo.")
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if on() and refused(request.path, view_func):
            raise Http404("Not in the demo.")
        return None
