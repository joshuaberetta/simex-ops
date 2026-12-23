"""Limits on guessing: wrong passwords at sign-in (views_inbox.ThrottledLogin, which Django
admin's sign-in goes through too), wrong website passwords (views_website._try) and app
registrations (oauth.register).

Counts live in the "shared" file cache, so every gunicorn worker of the container sees the same
ones (the default cache is each process's own: three workers gave three times the limit). The
client's address is the one the platform's proxy vouches for, never what the client claims:
DigitalOcean App Platform's do-connecting-ip, else the LAST X-Forwarded-For hop (the one our own
proxy added; the first is whatever the client sent), else the socket's.

A count is a few bytes in a small file; reading and adding one aren't atomic, so two requests at
the same instant may count as one: a limit here is "about", which is all guessing limits need."""

import hashlib

from django.core.cache import caches

WINDOW = 600  # seconds a count lasts from its first failure


def _cache():
    return caches["shared"]


def client_ip(request):
    """The client's address as the platform's proxy saw it ("" if unknown)."""
    meta = request.META
    ip = (meta.get("HTTP_DO_CONNECTING_IP") or "").strip()
    if not ip:
        hops = [h.strip() for h in (meta.get("HTTP_X_FORWARDED_FOR") or "").split(",") if h.strip()]
        ip = hops[-1] if hops else (meta.get("REMOTE_ADDR") or "")
    return ip[:60]


def _key(scope, who):
    # hashed: cache keys take no spaces or control characters, and a username is whatever was typed
    return f"throttle:{scope}:{hashlib.sha256(str(who).encode()).hexdigest()[:32]}"


def count(scope, who):
    v = _cache().get(_key(scope, who))
    return v[0] if isinstance(v, (list, tuple)) and v else 0


def blocked(scope, who, limit):
    return count(scope, who) >= limit


def hit(scope, who, window=WINDOW):
    """Count one more; the window runs from the first, so going on failing doesn't extend it
    (a locked username opens again `window` after its first wrong password). Returns the count."""
    import time
    c, key, now = _cache(), _key(scope, who), time.time()
    v = c.get(key)
    n, since = (v[0], v[1]) if isinstance(v, (list, tuple)) and len(v) == 2 else (0, now)
    left = window - (now - since)
    if left <= 0:
        n, since, left = 0, now, window
    c.set(key, [n + 1, since], max(1, int(left)))
    return n + 1


def clear(scope, who):
    _cache().delete(_key(scope, who))
