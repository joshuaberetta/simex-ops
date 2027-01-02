"""One SimexOS app on the home screen (ops/launcher.py): the switch, each role's tiles, alerts from
every app without doubles, the mail host and the QR sign-in."""
import json
import re

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from ops import conf, launcher, messenger, push, signin
from ops.models import Mail, Person, PushSubscription, Setting, Team
from ops.tests.test_desk import desk_client
from ops.tests.test_leaders import leader
from ops.tests.test_ops import participant
from ops.tests.test_trainers import trainer

MAIL_MANIFEST = b'href="/inbox/manifest.webmanifest"'
ONE_MANIFEST = b'href="/inbox/apps/manifest.webmanifest"'


@pytest.fixture
def one(db):
    conf.put("one_app", "1")
    conf.put("chat_enabled", "1")


def role_player():
    u = get_user_model().objects.create_user("rp.nadia", password="pw")
    p = Person.objects.create(name="Nadia", role="rp", user=u)
    c = Client()
    assert c.login(username="rp.nadia", password="pw")
    c.person = p
    return c


def tiles(page):
    return re.findall(r'class="sx-app" data-app="(\w+)"', re.sub(r"\s+", " ", page.content.decode()))


def test_on_until_excon_switches_it_off():
    Setting.objects.filter(key="one_app").delete()  # a site nobody has set it on
    assert launcher.on()


def test_off_everything_is_as_before():
    conf.put("one_app", "0")
    conf.put("chat_enabled", "1")
    pa = participant("a", "Amina")
    assert conf.get("one_app") == "0"
    for url, manifest in (("/inbox/", MAIL_MANIFEST), ("/chat/", b'href="/chat/manifest.webmanifest"')):
        html = pa.get(url).content
        assert manifest in html and ONE_MANIFEST not in html and b"/inbox/apps/" not in html
    assert b'content="SimexOS Mail"' in pa.get("/inbox/").content
    assert Client().get(signin.path(pa.person.user))["Location"] == "/inbox/setup/"
    assert pa.get("/inbox/setup/").status_code == 200
    for sw in ("/inbox/sw.js", "/chat/sw.js"):
        assert b"const ONE_APP = false;" in pa.get(sw).content
    assert pa.get("/inbox/apps/manifest.webmanifest").status_code == 404
    assert pa.get("/inbox/apps/counts/").status_code == 404
    assert pa.post("/inbox/apps/push/", {"app": "mail"}).status_code == 404


def test_an_icon_added_before_the_switch_went_off_still_opens(one):
    pa, la = participant("a", "Amina"), leader("b")
    dk, rp, tr = desk_client("Anna Desk"), role_player(), trainer("a")
    conf.put("one_app", "0")
    for c, where in ((pa, "/inbox/"), (la, "/inbox/"), (dk, "/inbox/desk/"), (rp, "/inbox/rp/"), (tr, "/inbox/trainer/")):
        r = Client().get(signin.path(c.person.user) + "?app=simexos", follow=True)  # a phone never signed in
        assert r.status_code == 200 and r.redirect_chain[-1][0] == where, c.person.role
        assert c.get("/inbox/apps/")["Location"] == where


def test_each_role_gets_its_own_apps_and_no_others(one):
    pa, la = participant("a", "Amina"), leader("b")
    dk, rp, tr = desk_client("Anna Desk"), role_player(), trainer("a")
    conf.put("drive_enabled", "1")
    got = {}
    for name, c in (("member", pa), ("leader", la), ("desk", dk), ("rp", rp), ("trainer", tr)):
        page = c.get("/inbox/apps/")
        assert page.status_code == 200, name
        got[name] = tiles(page)
        # The same as the app drawer in their own first page.
        first = c.get("/", follow=True).content.decode()
        drawer = re.findall(r'data-app="(\w+)"', first[first.index("data-apps-panel"):])
        assert got[name] == drawer, name
    assert {"mail", "chat", "calendar", "drive"} <= set(got["member"])
    assert "dashboard" in got["leader"] and "members" in got["leader"]
    assert got["rp"] == ["rp", "help"]
    assert "desk" in got["desk"] and "desk" not in got["member"] + got["leader"] + got["trainer"]
    assert got["trainer"][0] == "trainer" and "chat" not in got["trainer"]


def test_signed_out_and_excon(one, excon):
    assert Client().get("/inbox/apps/")["Location"] == "/login/?next=/inbox/apps/"
    assert excon.get("/inbox/apps/")["Location"] == "/injects/"
    assert excon.get("/inbox/apps/counts/").status_code == 404


def test_the_qr_code_leads_to_the_one_app(one):
    for c in (participant("a", "Amina"), leader("b"), desk_client("Anna Desk"), role_player(), trainer("a")):
        phone = Client()
        assert phone.get(signin.path(c.person.user))["Location"] == "/inbox/apps/setup/"
        page = phone.get("/inbox/apps/setup/")
        html = page.content.decode()
        assert page.status_code == 200 and f"Welcome, {c.person.name}" in html and "data-alerts-on" in html
        m = phone.get("/inbox/apps/manifest.webmanifest").json()
        assert m["name"] == m["short_name"] == "SimexOS" and m["id"] == "/inbox/apps/"
        assert {(i["sizes"], i["purpose"]) for i in m["icons"]} == {(s, p) for s in ("192x192", "512x512") for p in ("any", "maskable")}
        # The installed app on an iPhone: no cookies of its own, signed in by its start link.
        r = Client().get(m["start_url"])
        assert r["Location"] == "/inbox/apps/"
        assert phone.get(m["start_url"])["Location"] == "/inbox/apps/"
    # The old setup pages lead there too; the apps added before keep their own start.
    pa = participant("a")
    assert pa.get("/inbox/setup/")["Location"] == "/inbox/apps/setup/"
    assert pa.get(signin.path(pa.person.user) + "?app=1")["Location"] == "/inbox/"
    assert pa.get(signin.path(pa.person.user) + "?app=chat")["Location"] == "/chat/"
    for app, where in (("1", "/inbox/"), ("chat", "/chat/")):  # signed in anew by their own icon
        assert Client().get(signin.path(pa.person.user) + "?app=" + app)["Location"] == where
    assert pa.get("/inbox/manifest.webmanifest").json()["id"] == "/inbox/"


def test_practice_steps_are_on_its_setup_page(one):
    pa = participant("a", "Amina")
    assert pa.get("/inbox/apps/setup/").context["practice_tips"] is None
    conf.put("practice_mode", "1")
    page = pa.get("/inbox/apps/setup/")
    assert page.context["practice_tips"]["steps"] and b"ractice" in page.content


def test_every_app_offers_the_one_app_and_a_way_back(one):
    pa = participant("a", "Amina")
    for url in ("/inbox/", "/inbox/calendar/", "/inbox/drive/", "/chat/"):
        html = pa.get(url).content
        assert ONE_MANIFEST in html and MAIL_MANIFEST not in html and b"/chat/manifest.webmanifest" not in html, url
        assert b'data-home="/inbox/apps/"' in html, url
    for c in (role_player(), trainer("a")):
        html = c.get("/", follow=True).content
        assert ONE_MANIFEST in html and b'data-home="/inbox/apps/"' in html


def _subscribe(c, app, endpoint):
    return c.post("/inbox/apps/push/", {"app": app, "endpoint": endpoint, "p256dh": "k", "auth": "a"})


def test_one_install_hears_every_app_once(one, django_capture_on_commit_callbacks):
    pa, other = participant("a", "Amina"), participant("a", "Ben")
    sent = []
    push.set_sender(lambda info, body: sent.append((info["endpoint"], json.loads(body))) or 201)
    push.RUN_INLINE = True
    mail_ep, chat_ep = "https://fcm.googleapis.com/fcm/send/mail1", "https://fcm.googleapis.com/fcm/send/chat1"
    try:
        assert _subscribe(pa, "mail", mail_ep).json() == {"ok": True}
        assert _subscribe(pa, "chat", chat_ep).json() == {"ok": True}
        # Mail's and Messenger's own pages say it again when opened: still one subscription each.
        pa.post("/inbox/push/", {"endpoint": mail_ep, "p256dh": "k", "auth": "a"})
        pa.post("/chat/push/", {"endpoint": chat_ep, "p256dh": "k", "auth": "a"})
        assert sorted(PushSubscription.objects.values_list("endpoint", "app")) == [(chat_ep, "chat"), (mail_ep, "mail")]
        with django_capture_on_commit_callbacks(execute=True):
            push.notify_mail(Mail.objects.create(team=Team.objects.get(code="a"), folder="inbox", from_name="P", subject="Hello", body="x"))
        assert [e for e, _ in sent] == [mail_ep] and sent[0][1]["url"].startswith("/inbox/t/")
        sent.clear()
        room = messenger.team_room(Team.objects.get(code="a"))
        with django_capture_on_commit_callbacks(execute=True):
            r = other.post(f"/chat/r/{room.id}/send/", {"body": "Secret words", "client_key": "k1"})
        assert r.status_code == 200, r.content
        assert [e for e, _ in sent] == [chat_ep] and sent[0][1]["url"] == f"/chat/r/{room.id}/"
        assert "Secret words" not in json.dumps(sent)  # chat_push_preview is off: who and where only
    finally:
        push.set_sender(None)
        push.RUN_INLINE = False


def test_push_endpoint_refuses_what_isnt_theirs(one):
    rp = role_player()
    ep = "https://fcm.googleapis.com/fcm/send/x"
    assert _subscribe(rp, "chat", ep).status_code == 400  # a role player has no Messenger
    assert _subscribe(rp, "mail", "https://evil.example/x").status_code == 400
    assert _subscribe(rp, "other", ep).status_code == 400
    assert _subscribe(rp, "mail", ep).status_code == 200
    assert PushSubscription.objects.get().person == rp.person


def test_counts_add_up(one):
    pa = participant("a", "Amina")
    for i in range(3):
        Mail.objects.create(team=Team.objects.get(code="a"), folder="inbox", from_name="P", subject=f"M{i}", body="x", thread=f"th{i}")
    j = pa.get("/inbox/apps/counts/").json()
    assert j["tiles"]["mail"] == 3 and j["badge"] == sum(j["tiles"].values())


def test_the_mail_host_serves_the_launcher_and_what_it_opens(one, settings):
    settings.PUBLIC_URL, settings.MAIL_URL, settings.MAIL_HOST = "https://ops.x.test", "https://mail.x.test", "mail.x.test"
    settings.ALLOWED_HOSTS = ["*"]
    pa, tr = participant("a", "Amina"), trainer("a")
    mail = {"HTTP_HOST": "mail.x.test"}
    assert pa.get("/inbox/apps/", HTTP_HOST="ops.x.test")["Location"] == "https://mail.x.test/inbox/apps/"
    assert pa.get("/inbox/apps/", **mail).status_code == 200
    assert pa.get("/inbox/apps/manifest.webmanifest", **mail).status_code == 200
    # A trainer's tiles open their team's mailboxes, read-only: on the same host, inside the app.
    url = f"/inbox/as/{tr.person.team_id}/"
    assert tr.get(url, **mail).status_code == 200
    assert pa.get(url, **mail).status_code == 403
    conf.put("one_app", "0")
    assert tr.get(url, **mail)["Location"] == "https://ops.x.test" + url


def test_the_switch_on_the_settings_page(excon):
    conf.put("one_app", "0")
    html = excon.get("/settings/").content.decode()
    box = re.search(r'<input type="checkbox" name="one_app"[^>]*>', html).group(0)
    assert "checked" not in box
    was = re.search(r'name="was" value="([^"]*)"', html).group(1)
    form = {"footer": "", "one_app": "1", "was": was}
    assert excon.post("/settings/", form).status_code == 302 and launcher.on()
    html = excon.get("/settings/").content.decode()
    assert "checked" in re.search(r'<input type="checkbox" name="one_app"[^>]*>', html).group(0)
    was = re.search(r'name="was" value="([^"]*)"', html).group(1)
    excon.post("/settings/", {"footer": "", "was": was})
    assert not launcher.on()


def test_the_switch_works_in_the_demo(settings, excon):
    settings.DEMO_MODE = True
    conf.put("one_app", "1")
    assert launcher.on()
    assert b'name="one_app"' in excon.get("/settings/").content
