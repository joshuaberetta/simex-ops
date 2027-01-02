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


class Crawlers:
    """What crawlers and the filters of corporate networks see. Only the landing page is meant to
    be found: every other host and page answers robots.txt with Disallow and carries
    X-Robots-Tag: noindex (sign-in pages and the scenario websites, which look like real mail and
    real sites, are what gets a new domain flagged as phishing). /.well-known/security.txt names a
    contact on every host."""

    ROBOTS_OPEN = "User-agent: *\nAllow: /\nDisallow: /login/\n"
    ROBOTS_SHUT = "User-agent: *\nDisallow: /\n"

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def security_txt():
        from datetime import date, timedelta
        from django.conf import settings
        expires = (date.today() + timedelta(days=180)).isoformat()
        lines = [f"Contact: {settings.SECURITY_CONTACT}", f"Expires: {expires}T00:00:00Z",
                 "Preferred-Languages: en", f"Policy: {settings.SOURCE_URL}"]
        return "\n".join(lines) + "\n"

    def __call__(self, request):
        from django.conf import settings
        from django.http import HttpResponse
        hosts = getattr(settings, "LANDING_HOSTS", [])
        landing = bool(hosts) and request.get_host().split(":")[0].lower() in hosts
        if request.path == "/robots.txt":
            resp = HttpResponse(self.ROBOTS_OPEN if landing else self.ROBOTS_SHUT, content_type="text/plain")
        elif request.path in ("/.well-known/security.txt", "/security.txt"):
            resp = HttpResponse(self.security_txt(), content_type="text/plain; charset=utf-8")
        else:
            resp = self.get_response(request)
        if not landing:
            resp.setdefault("X-Robots-Tag", "noindex, nofollow")
        return resp


class Landing:
    """The public landing page's hosts (settings.LANDING_HOSTS): the first serves only the page
    (urls_landing.py) and static files; the others are sent to it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        from django.http import HttpResponsePermanentRedirect
        hosts = getattr(settings, "LANDING_HOSTS", [])
        here = request.get_host().split(":")[0].lower() if hosts else ""
        if here and here in hosts:
            if here != hosts[0]:
                scheme = "https" if request.is_secure() or settings.PRODUCTION else "http"
                return HttpResponsePermanentRedirect(f"{scheme}://{hosts[0]}{request.get_full_path()}")
            request.urlconf = "ops.urls_landing"
            request.landing = True
        return self.get_response(request)


class SiteHost:
    """The scenario websites' hosts (settings.WEB_HOSTS). A host a site has for itself (Site.host)
    serves only that site (urls_site.py, request.web_site_key); the first one no site has is the
    web's own (request.web_portal, urls_portal.py: the start page, the search engine, each site at
    /<key>/). Elsewhere, /web/... is sent to the web's host, or to the site's own."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        from . import website
        request.web_site_key, request.web_portal = "", False
        # the demo without a sandbox (its start page, static files): no Site table to read
        if not settings.WEB_HOSTS or getattr(request, "demo_sandbox", "") is None:
            return self.get_response(request)
        hosts, here = website.hosts(), request.get_host().split(":")[0]
        portal = website.portal_host()
        if here in hosts:
            request.web_site_key = hosts[here]
            request.urlconf = "ops.urls_site"
        elif here == portal:
            request.web_portal = True
            request.urlconf = "ops.urls_portal"
        elif request.method in ("GET", "HEAD") and (request.path == "/web" or request.path.startswith("/web/")):
            parts = request.path.split("/", 3)  # ["", "web", key, rest]
            key = parts[2] if len(parts) > 2 else ""
            own = {k: h for h, k in hosts.items()}.get(key)
            qs = request.META.get("QUERY_STRING")
            scheme = "https" if request.is_secure() or settings.PRODUCTION else "http"
            if own:
                url = f"{scheme}://{own}/{parts[3] if len(parts) > 3 else ''}"
            elif portal:
                url = f"{scheme}://{portal}/{request.path[len('/web/'):]}"
            else:
                return self.get_response(request)
            return redirect(url + (f"?{qs}" if qs else ""))
        return self.get_response(request)


class MailHost:
    """With MAIL_URL set, the participants' SimexOS Mail lives on its own host (mail.): that host
    serves only the mailbox, SimexOS Messenger (/chat/), the Assistant (/assistant/), the scenario websites (/web/), sign-in and static files, and sends anything else to PUBLIC_URL;
    PUBLIC_URL sends a participant's own mailbox pages to the mail host. ExCon's "view as team"
    (/inbox/as/) and attachment links (/inbox/file/) stay on PUBLIC_URL. Sessions are shared."""

    MAIL_PATHS = ("/inbox/", "/chat/", "/assistant/", "/web/", "/login/", "/logout/", "/static/", "/privacy/")
    EXCON_PATHS = ("/inbox/as/", "/inbox/file/")

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _one_app():
        """One SimexOS app on the home screen (ops/launcher.py): a trainer's or the desk's read-only
        views of a team stay on this host, as another one would leave the installed app."""
        from . import launcher
        return launcher.on()

    def __call__(self, request):
        from django.conf import settings
        if getattr(request, "web_site_key", "") or getattr(request, "web_portal", False):  # the websites' hosts (SiteHost)
            request.mail_host = False
            return self.get_response(request)
        request.mail_host = bool(settings.MAIL_HOST) and request.get_host().split(":")[0] == settings.MAIL_HOST
        if settings.MAIL_HOST and request.method in ("GET", "HEAD"):
            path = request.path
            if request.mail_host:
                if path != "/" and (not path.startswith(self.MAIL_PATHS)
                                    or path.startswith("/inbox/as/") and not self._one_app()):
                    return redirect(settings.PUBLIC_URL.rstrip("/") + request.get_full_path())
            elif path.startswith(("/inbox/", "/chat/", "/assistant/")) and not path.startswith(self.EXCON_PATHS):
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



class PrivatePages:
    """Whatever a signed-in person is sent and says nothing itself about caching is theirs alone
    and checked again each time: not kept by a proxy, nor shown from a shared laptop's cache after
    sign-out. (The service workers keep their copies through the Cache API, untouched by this.)"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        resp = self.get_response(request)
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not resp.has_header("Cache-Control"):
            resp["Cache-Control"] = "private, no-cache"
        return resp


class UploadCap:
    """A POST too large to be anything the app takes is answered 413 before its body is read:
    an upload is kept in the container's memory while it arrives, so a video dropped on the
    Drive by mistake could otherwise take the web container down. The views check each file
    against their own limits (conf.upload_limit()); this is the ceiling over all of them: ten
    files of the participants' limit, the Assistant's six files, a role player's or trainer's
    recording. ExCon's own uploads (imports, a restore, the Library) are not capped here."""

    FLOOR = 130 * 1024 * 1024
    DEMO_FLOOR = 1024 * 1024  # the public demo: every POST over a megabyte is looked at

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            try:
                size = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                size = 0
            from django.conf import settings as _s
            if size > (self.DEMO_FLOOR if _s.DEMO_MODE else self.FLOOR):
                from . import conf
                from .access import is_excon
                from django.conf import settings
                # In the public demo ExCon is any visitor: no upload there is beyond the demo's own limit.
                demo = settings.DEMO_MODE and size > (10 * settings.DEMO_MAX_UPLOAD_MB + 1) * 1024 * 1024
                if demo or (size > max(self.FLOOR, 10 * conf.upload_limit()) and not is_excon(request.user)):
                    from django.http import HttpResponse
                    msg = "That upload is too large."
                    if request.headers.get("x-requested-with"):
                        return JsonResponse({"error": msg}, status=413)
                    return HttpResponse(msg, status=413, content_type="text/plain; charset=utf-8")
        return self.get_response(request)


from django.conf import settings as _settings  # noqa: E402
from django.contrib.sessions.middleware import SessionMiddleware  # noqa: E402
from django.utils.cache import patch_vary_headers  # noqa: E402


class Sessions(SessionMiddleware):
    """Django's session middleware, but a request that arrived with an already ended session never
    deletes the session cookie. Signing in as another login ends the old session (a role change in
    the demo, a switch of logins): a request still on its way from another tab (mail.js polls) then
    arrives with the old key, finds nothing, and Django's answer would delete the cookie, which by
    then is the new session's, signing the person out. Signing out still deletes it (that request
    changed the session itself)."""

    def process_response(self, request, response):
        s = getattr(request, "session", None)
        if s is not None and _settings.SESSION_COOKIE_NAME in request.COOKIES and s.accessed and not s.modified and s.is_empty():
            patch_vary_headers(response, ("Cookie",))
            return response
        return super().process_response(request, response)
