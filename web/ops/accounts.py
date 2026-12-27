"""Several logins in one browser (PRODUCT-481): a team leader who is also on the persona desk,
ExCon staff with a desk login... Each login keeps its own Django session; this browser remembers
them in a signed cookie (COOKIE: per login its session key, user id and a stamp of its password,
never a password), and the account menu switches between them with one click.

- A login is remembered when it signs in here (password or QR code: Django's user_logged_in), so
  an ExCon login is only ever remembered after its own password was typed on this device.
- "Add another login" (detach) leaves the current session alive, remembered, and opens the
  sign-in page on a fresh one; signing in as someone else there does the same.
- Switching (switch) puts the remembered session back in the session cookie, after checking it
  still exists, is that login's, and that the login is active and its password unchanged (the
  stamp, and Django's own session hash): a password reset or a disabled login ends it. The login
  switched from gets a LoginEvent "signout", the one switched to "signin", both method "switch".
- Sign out forgets the current login (its session ends); "Sign out of all" ends every remembered
  session too and drops the cookie.
The browser's offline copies are per login (the service workers key them by simex_js.uid) and are
wiped on a switch as on sign-out (mail_offline.js); this device's push subscriptions move to the
login switched to, or are dropped when it has no Person (rebind_push)."""

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.signals import user_logged_in
from django.core import signing
from django.dispatch import receiver
from django.middleware.csrf import rotate_token
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.module_loading import import_string

COOKIE = settings.LOGINS_COOKIE  # COOKIE_PREFIX + "simex_logins"
SALT = "ops.accounts"
MAX = 6  # logins remembered in one browser


def _store(key=None):
    return import_string(settings.SESSION_ENGINE + ".SessionStore")(session_key=key)


def _stamp(user):
    # Changes when the password is reset or the login disabled: a remembered login stops working.
    return salted_hmac(SALT, f"{user.pk}:{user.password}:{user.is_active}").hexdigest()[:16]


def _read(request):
    if not hasattr(request, "_accounts"):
        raw = request.COOKIES.get(COOKIE)
        try:
            data = signing.loads(raw, salt=SALT, max_age=settings.SESSION_COOKIE_AGE) if raw else []
        except (signing.BadSignature, ValueError, TypeError):
            data = []
        request._accounts = [e for e in data if isinstance(e, list) and len(e) == 3
                             and isinstance(e[0], str) and isinstance(e[1], int)][:MAX]
    return request._accounts


def _write(request, items):
    request._accounts = items[:MAX]
    request._accounts_dirty = True


def remember(request, user=None, key=None):
    """Remember this login (by default the signed-in one, its current session) first in the list."""
    user = user or getattr(request, "user", None)
    session = getattr(request, "session", None)
    if key is None and session is not None and not session.session_key and user and user.is_authenticated:
        session.save()  # signing in over another login flushed the old session: the new one has no key yet
    key = key or (session.session_key if session is not None else None)
    if not user or not user.is_authenticated or not key:
        return
    _write(request, [[key, user.pk, _stamp(user)]] + [e for e in _read(request) if e[1] != user.pk])


def forget(request, pk):
    items = _read(request)
    if any(e[1] == pk for e in items):
        _write(request, [e for e in items if e[1] != pk])


def _valid(entry, user):
    """The remembered session still exists, is this login's, and the login is unchanged."""
    if not user or not user.is_active or not constant_time_compare(str(entry[2]), _stamp(user)):
        return None
    store = _store(entry[0])
    if str(store.get(SESSION_KEY)) != str(user.pk) or store.get(BACKEND_SESSION_KEY) not in settings.AUTHENTICATION_BACKENDS:
        return None
    if not constant_time_compare(store.get(HASH_SESSION_KEY) or "", user.get_session_auth_hash()):
        return None
    return store


def label(user, person=None):
    """How a login is shown in the account menu: a name and what it is."""
    from .access import is_excon
    from .models import ROLES
    if person is None:
        from .models import Person
        person = Person.objects.filter(user_id=user.pk).select_related("team").first()
    if person:
        what = ROLES.get(person.role, "")
        if person.role == "member":
            what = person.team.name if person.team_id else what
        elif person.team_id and person.role in ("tl", "trainer"):
            what = f"{what.replace(' (ExCon)', '')} · {person.team.name}"
        if is_excon(user):
            what = f"ExCon · {what}"
        return {"name": person.name, "what": what, "username": user.get_username()}
    return {"name": user.get_full_name() or user.get_username(), "what": "ExCon" if is_excon(user) else "",
            "username": user.get_username()}


def others(request):
    """The other logins remembered in this browser (not the signed-in one), for the account menu
    and the sign-in page: dicts of pk, name, what, username. Cheap (one query, none without the
    cookie); a session found ended only shows when switching to it fails."""
    items = _read(request)
    current = request.user.pk if request.user.is_authenticated else None
    pks = [e[1] for e in items if e[1] != current]
    if not pks:
        return []
    from .models import Person
    users = {u.pk: u for u in get_user_model().objects.filter(pk__in=pks, is_active=True)}
    people = {p.user_id: p for p in Person.objects.filter(user_id__in=pks).select_related("team")}
    out = []
    for e in items:
        u = users.get(e[1])
        if u and e[1] != current and constant_time_compare(str(e[2]), _stamp(u)):
            out.append({"pk": u.pk, **label(u, people.get(u.pk))})
    return out


def _log(request, user, kind):
    from . import activity
    ev = activity._log(request, kind, user, method="switch")
    if ev and kind == "signin":
        from .models import Person
        Person.objects.filter(pk=ev.person_id).update(last_seen_at=ev.at)


def detach(request):
    """Step out of the signed-in login without ending it ("Add another login"): it stays
    remembered, with its session, and this request goes on with a fresh, empty session."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return
    request._accounts_push = (_person_id(user), None)
    remember(request)
    _log(request, user, "signout")
    request.session = _store()
    request.user = AnonymousUser()


def switch(request, pk):
    """Sign this browser in as a remembered login: the user, or None (not remembered, its session
    ended, its password reset or the login disabled: then it is forgotten)."""
    entry = next((e for e in _read(request) if e[1] == pk), None)
    if not entry:
        return None
    user = get_user_model().objects.filter(pk=pk).first()
    store = _valid(entry, user)
    if store is None:
        forget(request, pk)
        return None
    current = request.user if request.user.is_authenticated else None
    if current and current.pk == user.pk:
        return user
    old_person = _person_id(current)
    if current:
        detach(request)
    request.session = store
    store.modified = True  # SessionMiddleware saves it and sets its key in the session cookie
    request.user = user
    rotate_token(request)
    _write(request, [entry] + [e for e in _read(request) if e[1] != pk])
    _log(request, user, "signin")
    request._accounts_push = (old_person, _person_id(user))
    return user


def _person_id(user):
    if not user:
        return None
    from .models import Person
    return Person.objects.filter(user_id=user.pk).values_list("id", flat=True).first()


def rebind_push(request, endpoints, old=None, new=None):
    """This device's push subscriptions (endpoints the page found) follow the switch: to the login
    switched to, or dropped when it has no Person (ExCon staff) or nobody is signed in yet ("Add
    another login": the next mail page subscribes again for whoever it is), so a device never
    alerts for a login nobody is using on it."""
    if old is None:
        old, new = getattr(request, "_accounts_push", (None, None))
    endpoints = [e for e in endpoints if e][:4]
    if not old or not endpoints:
        return
    from .models import PushSubscription
    subs = PushSubscription.objects.filter(endpoint__in=endpoints, person_id=old)
    if new:
        subs.update(person_id=new)
    else:
        subs.delete()


def sign_out_all(request):
    """End every remembered session of this browser (the signed-in one is ended by logout)."""
    from . import activity
    items = _read(request)
    current = request.user.pk if request.user.is_authenticated else None
    users = {u.pk: u for u in get_user_model().objects.filter(pk__in=[e[1] for e in items])}
    for e in items:
        u = users.get(e[1])
        if e[1] == current or not u:
            continue
        store = _valid(e, u)
        if store is not None:
            store.delete()
            activity._log(request, "signout", u)
    _write(request, [])


@receiver(user_logged_in)
def _signed_in(sender, request, user, **kw):
    # A sign-in on this device (password or QR code; switching sends no signal): remember it.
    if request is not None and getattr(request, "session", None) is not None:
        remember(request, user)


class Middleware:
    """Writes the remembered-logins cookie when this request changed it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        resp = self.get_response(request)
        if getattr(request, "_accounts_dirty", False):
            items = request._accounts
            if items:
                resp.set_cookie(COOKIE, signing.dumps(items, salt=SALT, compress=True), max_age=settings.SESSION_COOKIE_AGE,
                                domain=settings.SESSION_COOKIE_DOMAIN, secure=settings.SESSION_COOKIE_SECURE,
                                httponly=True, samesite="Lax")
            else:
                resp.delete_cookie(COOKIE, domain=settings.SESSION_COOKIE_DOMAIN)
        return resp
