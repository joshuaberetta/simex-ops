"""The visitor's sandbox for each request (web/docs/DEMO_PLAN.md §8): the signed cookie
settings.DEMO_COOKIE ("<id>.<secret>") names it; checked against the registry, it becomes
demo.current and the connection's search_path for the request, and is put back after it (the
connection is reused). Placed right after HealthCheck, before the session middleware, so the
session is read from the sandbox's own django_session.

Without a valid sandbox only the demo's own pages (/demo/), static files and the apps' service
workers are served; anything else goes to /demo/. Only on Postgres: on SQLite (a local demo,
the tests, the screenshots) there are no sandboxes and DEMO_MODE is a single locked-down exercise."""

import time

from django.conf import settings
from django.core import signing
from django.db import connection
from django.shortcuts import redirect

from . import _schema, active, apply, current, registry

SALT = "simex-demo-sandbox"
OPEN = ("/demo/", "/static/", "/favicon.ico", "/inbox/sw.js", "/chat/sw.js", "/assistant/sw.js", "/robots.txt")
SEEN_EVERY = 60  # seconds: last_seen_at stamped at most once a minute per process
_seen = {}


def cookie_value(sid, secret):
    return signing.Signer(salt=SALT).sign(f"{sid}.{secret}")


def read_cookie(request):
    """(id, secret) from the request's cookie, or (None, None)."""
    raw = request.COOKIES.get(settings.DEMO_COOKIE)
    if not raw:
        return None, None
    try:
        sid, _, secret = signing.Signer(salt=SALT).unsign(raw).partition(".")
    except signing.BadSignature:
        return None, None
    return (sid, secret) if sid and secret else (None, None)


def sandbox_of(request):
    """The live sandbox this request belongs to, or None."""
    sid, secret = read_cookie(request)
    if not sid:
        return None
    try:
        return sid if registry.live(sid, secret) else None
    except Exception:  # no registry yet
        return None


def _stamp(sid):
    now = time.monotonic()
    if now - _seen.get(sid, 0) > SEEN_EVERY:
        _seen[sid] = now
        registry.seen(sid)


class DemoSandbox:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not active() or connection.vendor != "postgresql" or _schema.get():
            return self.get_response(request)  # no sandboxes, or the seed building a template
        apply()  # public, until the sandbox is known
        sid = sandbox_of(request)
        request.demo_sandbox = sid
        if sid is None:
            # No sandbox (none yet, or it ended: a deploy, End demo, expiry): a session or logins
            # cookie left from it names a session public hasn't got; read it and the page is a 500.
            stale = [c for c in (settings.SESSION_COOKIE_NAME, settings.LOGINS_COOKIE) if c in request.COOKIES]
            for c in stale:
                request.COOKIES.pop(c, None)
            if request.path.startswith(OPEN) or request.path == "/demo":
                resp = self.get_response(request)
            else:
                resp = redirect(settings.PUBLIC_URL.rstrip("/") + "/demo/")
            for c in stale:  # and the browser forgets them
                resp.delete_cookie(c, domain=settings.SESSION_COOKIE_DOMAIN)
            return resp
        token = current.set(sid)
        try:
            apply()
            _stamp(sid)
            return self.get_response(request)
        finally:
            current.reset(token)
            apply()
