from django.http import JsonResponse
from django.shortcuts import redirect


class HealthCheck:
    """Answer /healthz before host validation: platform health checks may not send our Host.
    The platform's probe gets an answer without touching the database: a busy database (a
    large dump, a slow query) must not get the web container restarted, which helps nothing.
    /healthz?db=1 also reads the scheduler's last tick."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/healthz":
            if request.GET.get("db") != "1":
                return JsonResponse({"ok": True})
            from . import conf
            return JsonResponse({"ok": True, "scheduler_tick": conf.get("scheduler_tick") or None})
        return self.get_response(request)


class HostRename:
    """A request to one of the app's old host names (settings.HOST_RENAMES) goes on to the same
    path on its new one, permanently. Webhooks are answered where they are (an email service
    doesn't follow redirects, and its settings may still name the old host)."""

    KEEP = ("/webhooks/",)

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        from django.http import HttpResponsePermanentRedirect
        renames = getattr(settings, "HOST_RENAMES", {})
        new = renames.get(request.get_host().split(":")[0].lower()) if renames else None
        if new and not request.path.startswith(self.KEEP):
            resp = HttpResponsePermanentRedirect(f"https://{new}{request.get_full_path()}")
            if request.method not in ("GET", "HEAD"):
                resp.status_code = 308  # the same request again, there
            return resp
        return self.get_response(request)


class SiteHost:
    """A scenario website on a host of its own (Site.host, one of settings.WEB_HOSTS): that host
    serves only the site (urls_site.py, request.web_site_key); /web/<key>/ on the other hosts sends
    a site that has one there."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        from . import website
        hosts = website.hosts() if settings.WEB_HOSTS else {}
        key = hosts.get(request.get_host().split(":")[0])
        request.web_site_key = key or ""
        if key:
            request.urlconf = "ops.urls_site"
        elif hosts and request.method in ("GET", "HEAD") and request.path.startswith("/web/"):
            parts = request.path.split("/", 3)  # ["", "web", key, rest]
            host = {k: h for h, k in hosts.items()}.get(parts[2] if len(parts) > 2 else "")
            if host:
                rest = parts[3] if len(parts) > 3 else ""
                qs = request.META.get("QUERY_STRING")
                return redirect(f"{'https' if request.is_secure() or settings.PRODUCTION else 'http'}://{host}/{rest}"
                                + (f"?{qs}" if qs else ""))
        return self.get_response(request)


class MailHost:
    """With MAIL_URL set, the participants' SIMEX Mail lives on its own host (mail.): that host
    serves only the mailbox, SIMEX Messenger (/chat/), the scenario websites (/web/), sign-in and static files, and sends anything else to PUBLIC_URL;
    PUBLIC_URL sends a participant's own mailbox pages to the mail host. ExCon's "view as team"
    (/inbox/as/) and attachment links (/inbox/file/) stay on PUBLIC_URL. Sessions are shared."""

    MAIL_PATHS = ("/inbox/", "/chat/", "/web/", "/login/", "/logout/", "/static/")
    EXCON_PATHS = ("/inbox/as/", "/inbox/file/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        if getattr(request, "web_site_key", ""):  # a scenario website's own host (SiteHost)
            request.mail_host = False
            return self.get_response(request)
        request.mail_host = bool(settings.MAIL_HOST) and request.get_host().split(":")[0] == settings.MAIL_HOST
        if settings.MAIL_HOST and request.method in ("GET", "HEAD"):
            path = request.path
            if request.mail_host:
                if path != "/" and (not path.startswith(self.MAIL_PATHS) or path.startswith("/inbox/as/")):
                    return redirect(settings.PUBLIC_URL.rstrip("/") + request.get_full_path())
            elif path.startswith(("/inbox/", "/chat/")) and not path.startswith(self.EXCON_PATHS):
                return redirect(settings.MAIL_URL + request.get_full_path())
        return self.get_response(request)


class LastSeen:
    """Stamp the signed-in person's Person.last_seen_at (ops/activity.py), at most once a minute."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        resp = self.get_response(request)
        if request.path.startswith("/static/"):
            return resp
        from . import activity
        activity.seen(request)
        return resp
