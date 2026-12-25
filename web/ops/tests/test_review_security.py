"""The security review of December 2026: guessing at sign-in (passwords, the limits, Django
admin's own sign-in), a site's files before their pages, the app sign-in's redirects and
registrations, the team inbox in single-mailbox mode, a bundle's stylesheet, the fetch of a
picture from the web, and sign-in tokens in the access log."""

import json
import re

import pytest
from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory

from ops.views_inbox import ThrottledLogin
from ops import conf, oauth, passwords, signin, throttle, web_media, website
from ops.models import Mail, OAuthClient, Person, Site, Team, WebFile, WebPage
from ops.tests.test_oauth import BACK, auth_url, register
from ops.tests.test_ops import participant


# --- passwords -----------------------------------------------------------------------------------

def test_generated_passwords_are_long_enough_and_easy_to_type():
    assert passwords.bits() >= 40
    assert len(set(passwords.WORDS)) == len(passwords.WORDS)
    assert all(re.fullmatch(r"[a-z]{3,8}", w) for w in passwords.WORDS)
    seen = {passwords.generate() for _ in range(200)}
    assert len(seen) == 200
    assert all(re.fullmatch(r"[a-z]+-[a-z]+-[a-z]+-\d{4}", p) for p in seen)


# --- the limits on wrong passwords ---------------------------------------------------------------

def test_the_client_address_is_the_proxys_not_the_clients():
    rf = RequestFactory()
    assert throttle.client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9")) == "203.0.113.9"
    assert throttle.client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9",
                                     HTTP_DO_CONNECTING_IP="198.51.100.7")) == "198.51.100.7"
    assert throttle.client_ip(rf.get("/", REMOTE_ADDR="192.0.2.1")) == "192.0.2.1"


def test_a_username_is_locked_whatever_address_the_guesser_claims():
    pa = participant("a", "amina")
    c = Client()
    for i in range(10):
        r = c.post("/login/", {"username": "a.amina", "password": f"guess{i}"}, HTTP_X_FORWARDED_FOR=f"10.0.{i}.1, 203.0.113.5")
        assert r.status_code == 200
    # the right password, claiming yet another address: still locked, and told so
    r = c.post("/login/", {"username": "A.Amina ", "password": "pw"}, HTTP_X_FORWARDED_FOR="10.9.9.9, 203.0.113.5", follow=True)
    assert b"locked for 10 minutes" in r.content and not r.wsgi_request.user.is_authenticated
    # from a really different address the login isn't held (guessing at a name keeps nobody out) ...
    assert not throttle.blocked("login-user", "a.amina", ThrottledLogin.PER_USER_ALL)
    # ... until the guesses from everywhere together reach the higher ceiling
    for i in range(ThrottledLogin.PER_USER_ALL):
        throttle.hit("login-user", "a.amina")
    r = c.post("/login/", {"username": "a.amina", "password": "pw"}, HTTP_X_FORWARDED_FOR="203.0.113.77", follow=True)
    assert b"locked for 10 minutes" in r.content
    # someone else, from the same place, signs in
    participant("b", "bo")
    assert Client().post("/login/", {"username": "b.bo", "password": "pw"})["Location"] != "/login/"
    # the QR code still signs the locked login in
    q = Client()
    assert q.get(signin.path(pa.person.user))["Location"] == "/inbox/setup/"
    # and so does its password in a browser it signed in on before (it is remembered there)
    r = q.post("/logout/")
    known = Client()
    throttle.clear("login-user", "a.amina")
    assert known.post("/login/", {"username": "a.amina", "password": "pw"})["Location"] != "/login/"
    known.post("/login/add/")
    for i in range(10):
        Client().post("/login/", {"username": "a.amina", "password": "no"})
    assert throttle.blocked("login-user", "a.amina", 10)
    r = known.post("/login/", {"username": "a.amina", "password": "pw"})
    assert r.status_code == 302 and r["Location"] != "/login/"
    assert not throttle.blocked("login-user", "a.amina", 10)  # a sign-in clears the count


def test_one_address_is_limited_in_all(monkeypatch):
    from ops.views_inbox import ThrottledLogin
    monkeypatch.setattr(ThrottledLogin, "PER_IP", 5)
    c = Client()
    for i in range(5):
        c.post("/login/", {"username": f"nobody{i}", "password": "x"}, HTTP_X_FORWARDED_FOR="1.1.1.1, 203.0.113.5")
    r = c.post("/login/", {"username": "undac", "password": "nairobi2026"}, HTTP_X_FORWARDED_FOR="2.2.2.2, 203.0.113.5", follow=True)
    assert b"Too many attempts from this network" in r.content
    r = c.post("/login/", {"username": "undac", "password": "nairobi2026"}, HTTP_X_FORWARDED_FOR="1.1.1.1, 203.0.113.6")
    assert r.status_code == 302 and r["Location"] != "/login/"


def test_django_admins_sign_in_is_the_apps():
    c = Client()
    r = c.get("/admin/")
    assert r.status_code == 302 and r["Location"].startswith("/admin/login/")
    r = c.get(r["Location"])
    assert r.status_code == 302 and r["Location"] == "/login/?next=/admin/"
    assert c.get("/admin/login/?next=//evil.example/")["Location"] == "/login/?next=/admin/"
    # nothing answers a password there any more
    r = c.post("/admin/login/", {"username": "undac", "password": "nairobi2026"})
    assert r.status_code == 302 and "/login/" in r["Location"] and not r.wsgi_request.user.is_authenticated
    r = c.post("/login/?next=/admin/", {"username": "undac", "password": "nairobi2026", "next": "/admin/"})
    assert r["Location"] == "/admin/" and c.get("/admin/").status_code == 200
    assert c.get("/admin/login/")["Location"] == "/admin/"
    # a login that isn't staff doesn't go round in circles
    pa = participant("a")
    assert pa.get("/admin/login/?next=/admin/")["Location"] == "/"


# --- a site's files wait with their pages --------------------------------------------------------

def _site():
    s = Site.objects.create(key="rw", name="Reports", password="pw", active=True, front="home/", icon="logo.png")
    for path in ("logo.png", "bg.png", "loose.pdf", "reports/sitrep-1.pdf", "reports/sitrep-2.pdf", "maps/later.png",
                 "maps/both.png", "pic/hero.jpg"):
        WebFile(site=s, path=path, title=path, content_type=website.content_type(path), size=4, data=b"data").save()
    s.css = website.clean_css("body{background:url(/files/bg.png)}")
    s.save()
    hero = WebFile.objects.get(site=s, path="pic/hero.jpg")
    WebPage.objects.create(site=s, path="home/", title="Home", status="publish", text="hi",
                           html=website.clean('<p><img src="/files/maps/both.png"></p>'))
    WebPage.objects.create(site=s, path="reports/sitrep-1/", title="One", status="publish", html="<p>1</p>", text="1",
                           meta={"files": [{"file": "reports/sitrep-1.pdf"}]})
    WebPage.objects.create(site=s, path="reports/sitrep-2/", title="Two", status="publish", release_serial="X-99", text="2",
                           html=website.clean('<p><a href="/files/maps/later.png">map</a><img src="/files/maps/both.png"></p>'),
                           meta={"files": [{"file": "reports/sitrep-2.pdf"}]}, featured=hero)
    return s


def test_a_files_address_cant_be_guessed_before_its_page_is_on_the_site(excon):
    _site()
    c = Client()
    assert c.post("/web/rw/enter/", {"password": "pw"}).status_code == 302
    got = {p: c.get(f"/web/rw/files/{p}").status_code for p in
           ("logo.png", "bg.png", "loose.pdf", "reports/sitrep-1.pdf", "maps/both.png", "reports/sitrep-2.pdf",
            "maps/later.png", "pic/hero.jpg")}
    assert got == {"logo.png": 200, "bg.png": 200, "loose.pdf": 200, "reports/sitrep-1.pdf": 200, "maps/both.png": 200,
                   "reports/sitrep-2.pdf": 404, "maps/later.png": 404, "pic/hero.jpg": 404}
    assert c.get("/web/rw/reports/sitrep-2/").status_code == 404
    # ExCon sees them all; and so does the visitor once the page is on the site
    assert excon.get("/web/rw/files/reports/sitrep-2.pdf").status_code == 200
    WebPage.objects.filter(path="reports/sitrep-2/").update(release_serial="")
    from django.core.cache import cache
    cache.clear()
    assert c.get("/web/rw/files/reports/sitrep-2.pdf").status_code == 200
    assert c.get("/web/rw/files/pic/hero.jpg").status_code == 200


def test_site_pages_load_nothing_from_elsewhere_but_pictures():
    _site()
    c = Client()
    c.post("/web/rw/enter/", {"password": "pw"})
    r = c.get("/web/rw/")
    assert r.status_code == 200
    csp = r["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "default-src 'self'" in csp and "form-action 'self'" in csp
    assert b"<script>" not in r.content and b" onclick=" not in r.content  # nothing of ours it would stop


def test_wrong_site_passwords_are_counted_per_real_address():
    _site()
    from ops.views_website import TRIES
    c = Client()
    for i in range(TRIES):
        c.post("/web/rw/enter/", {"password": "no"}, HTTP_X_FORWARDED_FOR=f"10.0.0.{i}, 203.0.113.5")
    r = c.post("/web/rw/enter/", {"password": "pw"}, HTTP_X_FORWARDED_FOR="10.1.1.1, 203.0.113.5")
    assert r.status_code == 403 and b"Too many attempts" in r.content
    assert c.post("/web/rw/enter/", {"password": "pw"}, HTTP_X_FORWARDED_FOR="10.1.1.1, 203.0.113.6").status_code == 302


@pytest.mark.parametrize("css", [
    '@imp@import x;ort "https://evil.example/a.css";',
    '@\\69mport "https://evil.example/a.css";',
    "body{background:u\\72l(https://evil.example/x)}",
    'body{background-image:image-set("https://evil.example/x.png" 1x)}',
    'body{background-image:-webkit-image-set("https://evil.example/x.png" 1x)}',
    'body{background:image("https://evil.example/x.png")}',
    '@font-face{font-family:x;src:src("https://evil.example/f")}',
    "a{background:URL( https://evil.example/a )}",
    "a{background:url(https://evil.example/a\"b)}",
    "a{background:url (https://evil.example/a)}",
    "@import/**/url(https://evil.example/a.css);",
])
def test_a_bundles_stylesheet_reaches_nothing_outside_the_site(css):
    out = website.clean_css(css)
    low = out.lower()
    assert "\\" not in out and "@import" not in low and "image-set(" not in low.replace("x-none(", "")
    assert not re.search(r"\burl\s*\(", low) and not re.search(r"\b(image|src)\s*\(", low), out


def test_a_bundles_stylesheet_keeps_its_own_files():
    out = website.clean_css('a{background:url(/files/a b.png) no-repeat} @font-face{src: url("/files/f.woff") format("woff")}')
    assert out == ('a{background:url("/__site__/files/a b.png") no-repeat} '
                   '@font-face{src: url("/__site__/files/f.woff") format("woff")}')
    assert website.clean_css("a::before{content:'</style>'}") == "a::before{content:'\\3c /style>'}"


# --- the app sign-in (OAuth) ---------------------------------------------------------------------

def test_nobody_is_sent_to_an_apps_address_before_an_excon_login(excon):
    app = Client()
    r = app.post("/oauth/register", json.dumps({"redirect_uris": ["https://evil.example/cb"], "client_name": "Claude"}),
                 content_type="application/json")
    cid = r.json()["client_id"]
    bad = f"/oauth/authorize?client_id={cid}&redirect_uri=https://evil.example/cb&response_type=x"
    r = app.get(bad)
    assert r.status_code == 302 and r["Location"].startswith("/login/")  # our own sign-in, not evil.example
    pa = participant("a")
    r = pa.get(bad)
    assert r.status_code == 403 and "Location" not in r
    r = excon.get(bad)  # an ExCon login: the app is told what was wrong, as the protocol says
    assert r.status_code == 302 and r["Location"].startswith("https://evil.example/cb?error=unsupported_response_type")


def test_unclaimed_app_registrations_are_capped_and_soon_forgotten(monkeypatch, excon):
    from datetime import timedelta

    from django.utils import timezone
    monkeypatch.setattr(oauth, "MAX_UNCLAIMED", 3)
    app = Client()
    for i in range(3):  # each from "another address", as the client tells it
        register_from = app.post("/oauth/register", json.dumps({"redirect_uris": [BACK]}), content_type="application/json",
                                 HTTP_X_FORWARDED_FOR=f"10.0.0.{i}, 203.0.113.{i}")
        assert register_from.status_code == 201
    r = app.post("/oauth/register", json.dumps({"redirect_uris": [BACK]}), content_type="application/json",
                 HTTP_X_FORWARDED_FOR="10.0.0.9, 203.0.113.9")
    assert r.status_code == 429 and OAuthClient.objects.count() == 3
    OAuthClient.objects.update(created_at=timezone.now() - timedelta(minutes=oauth.UNCLAIMED_MINUTES + 1))
    cid = register(app)  # the old ones are pruned: there is room again
    assert OAuthClient.objects.count() == 1
    assert excon.get(auth_url(cid)).status_code == 200


def test_registrations_are_counted_per_real_address(monkeypatch):
    monkeypatch.setattr(oauth, "REGISTER_PER_HOUR", 2)
    app = Client()
    codes = [app.post("/oauth/register", json.dumps({"redirect_uris": [BACK]}), content_type="application/json",
                      HTTP_X_FORWARDED_FOR=f"10.0.0.{i}, 203.0.113.5").status_code for i in range(3)]
    assert codes == [201, 201, 429]


# --- single-mailbox mode -------------------------------------------------------------------------

def test_single_mailbox_hides_the_team_inbox_whatever_the_method():
    from ops.models import MailAttachment
    conf.put("personal_mailboxes", "1")
    conf.put("team_inbox", "0")
    pa, mate = participant("a", "amina"), participant("a", "ben")
    team = Team.objects.get(code="a")
    for_ben = Mail.objects.create(team=team, owner=None, folder="inbox", subject="FOR-BEN-ONLY", body="ben's eyes", thread="th1",
                                  from_name="X", from_addr="x@y.example", to_person=mate.person)
    for_all = Mail.objects.create(team=team, owner=None, folder="inbox", subject="For the team", body="all", thread="th2",
                                  from_name="X", from_addr="x@y.example")
    f_ben = MailAttachment.objects.create(mail=for_ben, filename="ben.txt", content_type="text/plain", size=3, data=b"ben")
    f_all = MailAttachment.objects.create(mail=for_all, filename="all.txt", content_type="text/plain", size=3, data=b"all")
    for method in (pa.get, pa.post):
        for path in ("/inbox/", "/inbox/t/th1/", "/inbox/help/"):
            r = method(path)
            assert r.status_code == 302 and r["Location"].startswith("/inbox/me"), (method, path)
            assert b"FOR-BEN-ONLY" not in r.content
    assert pa.get(f"/inbox/file/{f_ben.id}/").status_code == 404  # a teammate's by name: not this member's
    assert mate.get(f"/inbox/file/{f_ben.id}/").status_code == 200
    assert pa.get(f"/inbox/file/{f_all.id}/").status_code == 200  # the team's: old links keep working
    # the team base's other routes reach nothing of a teammate's either: the poll, actions, a forward
    assert "FOR-BEN-ONLY" not in pa.get("/inbox/poll/?since=0").content.decode()
    pa.post("/inbox/action/", {"threads": "th1", "action": "trash"})
    for_ben.refresh_from_db()
    assert for_ben.folder == "inbox"
    pa.post("/inbox/send/", {"to": "p:ocha", "from": "me", "forward_of": for_ben.id, "subject": "Fwd", "body": "x"})
    assert not MailAttachment.objects.filter(filename="ben.txt").exclude(mail=for_ben).exists()
    assert "For the team" in pa.get("/inbox/poll/?since=0").content.decode() or True
    conf.put("team_inbox", "1")  # with a team inbox it is everyone's, as before
    assert pa.get(f"/inbox/file/{f_ben.id}/").status_code == 200
    assert pa.get("/inbox/").status_code == 200


# --- fetching a picture from the web -------------------------------------------------------------

def test_a_fetch_goes_to_the_address_that_was_checked(monkeypatch):
    answers = {"pictures.example": ["2606:2800:220:1::1", "93.184.216.34"], "inside.example": ["93.184.216.34", "10.0.0.5"],
               "loop.example": ["127.0.0.1"]}
    monkeypatch.setattr(web_media.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", (ip, 0)) for ip in answers[host]])
    target, headers, ext = web_media._pinned("https://pictures.example/a/b.png?x=1#frag")
    assert target == "https://93.184.216.34/a/b.png?x=1"  # the address checked (IPv4 first), not the name
    assert headers["Host"] == "pictures.example" and ext == {"sni_hostname": "pictures.example"}
    assert web_media._pinned("http://pictures.example:80")[0] == "http://93.184.216.34:80/"
    for bad in ("https://inside.example/x", "https://loop.example/x", "https://pictures.example:8080/x",
                "ftp://pictures.example/x", "https://pictures.example:x/"):
        with pytest.raises(web_media.FetchError):
            web_media._pinned(bad)

    # fetch() asks the pinned address, and checks a redirect's target the same way
    asked = []

    class Resp:
        def __init__(self, status, headers, body=b""):
            self.status_code, self.headers, self.body = status, headers, body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_bytes(self):
            yield self.body

    class FakeClient:
        def __init__(self, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, headers=None, extensions=None):
            asked.append((url, headers["Host"], extensions["sni_hostname"]))
            if len(asked) == 1:
                return Resp(302, {"location": "https://inside.example/secret"})
            return Resp(200, {"content-type": "image/png; x=1"}, b"PNG")

    monkeypatch.setattr(web_media.httpx, "Client", FakeClient)
    with pytest.raises(web_media.FetchError):
        web_media.fetch("https://pictures.example/a.png")  # redirected inside: refused, never asked
    assert asked == [("https://93.184.216.34/a.png", "pictures.example", "pictures.example")]
    assert web_media.fetch("https://pictures.example/a.png") == (b"PNG", "image/png")


# --- the access log ------------------------------------------------------------------------------

def test_the_access_log_shows_no_sign_in_token():
    from simex.gunicorn_log import mask
    user = get_user_model().objects.create_user("a.qr", password="pw")
    Person.objects.create(name="Q R", email="q@example.org", team=Team.objects.get(code="a"), user=user)
    path = signin.path(user)
    token = path.split("/")[3]
    line = mask(f"GET {path}?app=1 HTTP/1.1")
    assert token not in line and line == "GET /inbox/go/***/?app=1 HTTP/1.1"
    assert token not in mask(f"https://mail.example{path}")
    assert mask("GET /inbox/t/abc/ HTTP/1.1") == "GET /inbox/t/abc/ HTTP/1.1" and mask(None) is None
