"""Several logins in one browser (ops/accounts.py, PRODUCT-481): add another login, switch with
one click, a reset password or disabled login ends it, sign out of one or all, push follows."""
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core import signing
from django.test import Client

from ops import accounts, signin
from ops.models import LoginEvent, Person, PushSubscription, Team

User = get_user_model()
EP = "https://fcm.googleapis.com/fcm/send/abc"


def _person(name, role="member", code=None):
    team = Team.objects.get(code=code) if code else Team.objects.filter(is_test=False).first()
    u = User.objects.create_user(name.lower().replace(" ", "."), password="pw")
    return Person.objects.create(name=name, team=team, role=role, user=u)


def _signin(c, person, password="pw"):
    r = c.post("/login/", {"username": person.user.username, "password": password})
    assert r.status_code == 302, r


def _me(c):
    return c.get("/inbox/").wsgi_request.user


def _two(n=""):
    """A browser signed in as a member, then (Add another login) as a team leader."""
    a, b = _person(f"Jane Doe{n}"), _person(f"Lee Leader{n}", role="tl")
    c = Client()
    _signin(c, a)
    r = c.post("/login/add/")
    assert r.status_code == 302 and r["Location"] == "/login/?add=1"
    page = c.get("/login/?add=1")
    assert page.status_code == 200 and "Jane Doe" in page.content.decode()  # one click back
    _signin(c, b)
    return c, a, b


def test_add_another_login_and_switch_back_and_forth():
    c, a, b = _two()
    assert _me(c) == b.user
    page = c.get("/inbox/").content.decode()
    assert 'action="/login/switch/"' in page and "Jane Doe" in page and "Sign out of all logins" in page
    r = c.post("/login/switch/", {"to": a.user.pk})
    assert r.status_code == 302 and _me(c) == a.user
    assert "Lee Leader" in c.get("/inbox/").content.decode()
    c.post("/login/switch/", {"to": b.user.pk})
    assert _me(c) == b.user
    # Each switch: the one left "Switched to another login", the one reached a sign-in by switching
    assert LoginEvent.objects.filter(person=a, kind="signin", method="password").count() == 1
    assert LoginEvent.objects.filter(person=a, kind="signout", method="switch").count() == 2
    assert LoginEvent.objects.filter(person=a, kind="signin", method="switch").count() == 1
    assert LoginEvent.objects.filter(person=b, kind="signin", method="switch").count() == 1
    from ops import activity
    assert activity.summary([a])[a.id]["signins"] == 1  # a switch is not a new sign-in
    texts = [i["text"] for i in activity.timeline(a, group="signin")]
    assert "Switched to another login" in texts and any(t.startswith("Switched to this login") for t in texts)


def test_a_reset_password_or_disabled_login_stops_working():
    c, a, b = _two()
    a.user.set_password("new")
    a.user.save()
    r = c.post("/login/switch/", {"to": a.user.pk})
    assert r["Location"] == "/login/"
    assert _me(c) == b.user  # still the one in use
    assert "/login/switch/" not in c.get("/inbox/").content.decode()  # forgotten
    c.post("/logout/")
    assert "Jane Doe" not in c.get("/login/").content.decode()
    c2, a2, b2 = _two("2")
    User.objects.filter(pk=a2.user.pk).update(is_active=False)
    assert c2.post("/login/switch/", {"to": a2.user.pk})["Location"] == "/login/"


def test_a_login_never_signed_in_here_cannot_be_reached():
    c, a, b = _two()
    excon = User.objects.get(username="undac")
    # A forged list: not signed, so nothing is remembered; signed but with someone else's session: refused.
    c.cookies[accounts.COOKIE] = "x"
    assert c.post("/login/switch/", {"to": excon.pk})["Location"] == "/login/"
    key = c.cookies["sessionid"].value
    c.cookies[accounts.COOKIE] = signing.dumps([[key, excon.pk, accounts._stamp(excon)]], salt=accounts.SALT, compress=True)
    assert c.post("/login/switch/", {"to": excon.pk})["Location"] == "/login/"
    assert not _me(c).is_superuser and _me(c) != excon


def test_excon_is_remembered_only_after_its_password_here():
    m = _person("Jane Doe")
    c = Client()
    c.get(f"/inbox/go/{signin.token(m.user)}/")  # the QR code (never ExCon's)
    c.post("/login/add/")
    c.post("/login/", {"username": "undac", "password": "nairobi2026"})
    page = c.get("/injects/").content.decode()
    assert "Jane Doe" in page and 'action="/login/switch/"' in page  # ExCon's own menu
    c.post("/login/switch/", {"to": m.user.pk})
    assert _me(c) == m.user
    excon = User.objects.get(username="undac")
    assert "undac" in c.get("/inbox/").content.decode()
    c.post("/login/switch/", {"to": excon.pk})
    assert c.get("/injects/").status_code == 200


def test_sign_out_forgets_one_and_sign_out_of_all_ends_every_session():
    c, a, b = _two()
    c.post("/logout/")
    page = c.get("/login/").content.decode()
    assert "Jane Doe" in page and "Lee Leader" not in page
    c.post("/login/switch/", {"to": a.user.pk})
    assert _me(c) == a.user
    c.post("/login/add/")
    _signin(c, b)
    sessions = Session.objects.count()
    c.post("/logout/", {"all": "1"})
    assert Session.objects.count() <= sessions - 2  # both ended on the server
    assert accounts.COOKIE not in c.cookies or not c.cookies[accounts.COOKIE].value
    assert "Jane Doe" not in c.get("/login/").content.decode()
    assert LoginEvent.objects.filter(person=a, kind="signout", method="").exists()


def test_push_follows_the_switch():
    c, a, b = _two()
    PushSubscription.objects.create(person=b, endpoint=EP, p256dh="k", auth="a")
    c.post("/login/switch/", {"to": a.user.pk, "endpoint": EP})
    assert PushSubscription.objects.get(endpoint=EP).person == a
    # Someone else's device subscription is never touched
    other = _person("Other One")
    PushSubscription.objects.create(person=other, endpoint=EP + "2", p256dh="k", auth="a")
    c.post("/login/switch/", {"to": b.user.pk, "endpoint": [EP, EP + "2"]})
    assert PushSubscription.objects.get(endpoint=EP).person == b
    assert PushSubscription.objects.get(endpoint=EP + "2").person == other
    # Add another login: this device stops alerting for the one stepped out of
    c.post("/login/add/", {"endpoint": EP})
    assert not PushSubscription.objects.filter(endpoint=EP).exists()


def test_routes_are_post_only():
    c = Client()
    assert c.get("/login/switch/").status_code == 405 and c.get("/login/add/").status_code == 405
    r = c.post("/login/switch/", {"to": "x"})
    assert r.status_code == 302 and r["Location"] == "/login/"
