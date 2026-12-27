"""The demo's seed (ops/demo/seed.py, web/docs/DEMO_PLAN.md §4): the made-up exercise, built on
an empty database through the app's own code, with no model call."""

from datetime import timedelta

import pytest

from ops import ai
from ops.demo import seed

from .conftest import sqlite_only

pytestmark = sqlite_only  # on Postgres the seed runs only in a template schema: test_demo_pg.py builds one


class NoModel:
    """A client that fails the test if anything calls the model."""

    def __getattr__(self, name):
        raise AssertionError("the seed called the model")


@pytest.fixture
def built(settings):
    settings.DEMO_MODE = True
    ai.set_client(NoModel())
    out = seed.build()
    ai.set_client(None)
    return out


def test_refused_without_demo_mode():
    with pytest.raises(seed.Refused):
        seed.build()


def test_the_seed_builds_the_exercise_under_way(built):
    from collections import Counter
    from ops import conf
    from ops.models import (CalendarEvent, DeskConversation, DriveFile, Grade, Inject, KbDocument, Mail, NpcProfile,
                            Person, Post, Response, Room, RolePlaySlot, Sender, Team, WebPage)
    assert set(Team.objects.filter(is_test=False).values_list("code", flat=True)) == {"a", "b"}
    assert Team.objects.filter(is_test=True).exists()
    logins = set(Person.objects.exclude(user=None).values_list("user__username", flat=True))
    assert {"demo-a-amina", "demo-a-tl", "demo-desk", "demo-rp", "demo-trainer"} <= logins
    assert Sender.objects.filter(team_leader=True).count() == 1
    assert NpcProfile.objects.filter(enabled=True).count() >= 8 and conf.flag("npc_enabled")
    st = Counter(Inject.objects.values_list("status", flat=True))
    assert st["sent"] >= 15 and st["scheduled"] >= 8
    soon = Inject.objects.filter(status="scheduled").order_by("send_at").first()
    assert timedelta(0) < soon.send_at - built["t0"] < timedelta(minutes=10)  # the first falls due minutes after the claim
    boxes = Counter((m.team_id is None, m.owner_id is None, m.folder) for m in Mail.objects.all())
    assert boxes[(False, True, "inbox")] and boxes[(False, False, "inbox")] and boxes[(True, True, "inbox")]
    assert boxes[(False, False, "drafts")] and boxes[(False, False, "sent")]
    assert Response.objects.filter(inject__isnull=False).count() >= 20
    assert Response.objects.filter(channel="chat").exists()
    convs = DeskConversation.objects.all()
    assert convs.filter(done_upto__gt=0).exists() and convs.filter(follow_upto__gt=0).exists() and convs.exclude(owner=None).exists()
    # the Assign board has its people: three colleagues hold open conversations, one is the visitor's, some nobody's
    from ops import desk
    waiting = desk.attention_threads()
    owners = Counter(DeskConversation.objects.filter(thread__in=waiting).values_list("owner__username", flat=True))
    assert {"demo-desk-grace", "demo-desk-tomas", "demo-desk-marta", "demo-desk"} <= set(owners)
    assert len(waiting) - sum(owners.values()) + owners.get(None, 0) >= 1
    assert Room.objects.filter(kind="team").exists() and Room.objects.filter(kind="group").exists() and Post.objects.count() >= 10
    assert CalendarEvent.objects.count() >= 3
    assert DriveFile.objects.filter(product=True).exists()
    assert WebPage.objects.filter(release_serial="D1-23").exists() and KbDocument.objects.count() >= 2
    assert Grade.objects.count() >= 3 and RolePlaySlot.objects.count() == 1


def test_the_history_is_spread_over_the_afternoon(built):
    from ops.models import Mail
    times = sorted(Mail.objects.values_list("created_at", flat=True))
    assert built["t0"] - times[0] > timedelta(hours=3) and times[-1] <= built["t0"]
    assert all(t is not None for t in Mail.objects.values_list("sim_at", flat=True))  # members see only scenario time


def test_the_visitor_has_mail_waiting(built):
    from ops.models import Mail
    amina = Mail.objects.filter(owner__user__username="demo-a-amina")
    assert amina.filter(folder="inbox", read_at__isnull=True).exists()
    assert amina.filter(folder="inbox", read_at__isnull=False).exists()
    assert amina.filter(folder="drafts").exists()


def test_the_network_links_each_team_with_personas(built):
    from ops import network
    from ops.models import Team
    g = network.graph()
    for t in Team.objects.filter(is_test=False):
        team_nodes = {n["id"] for n in g["nodes"] if n.get("team") == f"t:{t.id}"}
        personas = {x for s in g["sends"] for x in [s["f"], *s["to"]] if x.startswith("p:")
                    and ({s["f"], *s["to"]} & team_nodes)}
        assert len(personas) >= 4, (t.name, personas)


ROLE_PAGES = {
    "demo-a-amina": ["/inbox/", "/inbox/me/", "/chat/", "/inbox/calendar/", "/inbox/me/calendar/",
                     "/inbox/drive/", "/inbox/help/", "/web/", "/web/meca/"],
    "demo-a-tl": ["/inbox/", "/inbox/team/", "/inbox/dashboard/", "/inbox/members/", "/inbox/personas/", "/chat/"],
    "demo-desk": ["/inbox/desk/", "/inbox/desk/dashboard/", "/inbox/desk/network/", "/inbox/desk/injects/",
                  "/inbox/desk/assign/", "/inbox/desk/calendar/", "/chat/desk/", "/inbox/desk/files/", "/inbox/desk/teams/"],
    "demo-excon": ["/injects/", "/dashboard/", "/dashboard/network/", "/replies/", "/log/", "/inboxes/", "/people/",
                   "/npcs/", "/roleplay/", "/learning/", "/drive/", "/chats/", "/meetings/", "/files/", "/websites/",
                   "/library/", "/settings/", "/injects/pacing/", "/reports/"],
    "demo-rp": ["/inbox/rp/"],
    "demo-trainer": ["/inbox/trainer/"],
}


def test_every_role_has_full_pages(built):
    from django.contrib.auth import get_user_model
    from django.test import Client
    for login, pages in ROLE_PAGES.items():
        c = Client()
        c.force_login(get_user_model().objects.get(username=login))
        for url in pages:
            r = c.get(url, follow=True)
            assert r.status_code == 200, (login, url, r.status_code)


def test_the_role_logins_stay_as_the_seed_made_them(built):
    from django.contrib.auth import get_user_model
    from django.test import Client
    from ops.models import Person, Team
    c = Client()
    c.force_login(get_user_model().objects.get(username="demo-excon"))
    amina = Person.objects.get(user__username="demo-a-amina")
    assert c.post(f"/people/{amina.id}/delete/").status_code == 403
    assert c.post(f"/people/{amina.id}/account/", {"action": "deactivate"}).status_code == 403
    assert c.post("/people/save/", {"id": amina.id, "name": amina.name, "role": "member", "active": "1",
                                    "team_id": Team.objects.get(code="b").id}).status_code == 403
    amina.refresh_from_db()
    assert amina.team.code == "a" and amina.user.is_active
    u = amina.user
    u.username = "someone-else"
    with pytest.raises(Exception):
        u.save()
    # the visitor's own additions are theirs to change
    assert c.post("/people/save/", {"name": "New Person", "role": "member", "team_id": amina.team_id, "account": "1"}).status_code == 302
    new = Person.objects.get(name="New Person")
    assert c.post(f"/people/{new.id}/delete/").status_code in (200, 302)
    assert not Person.objects.filter(pk=new.pk).exists()


# --- SimexOS AI's frozen readings (ops/demo/frozen.py) ------------------------------------------

def test_frozen_readings_come_back_on_another_build(built, tmp_path):
    from ops import conf
    from ops.demo import frozen
    from ops.models import DeskConversation, Mail, ReplyAnalysis, Response, ThreadReview
    r = Response.objects.filter(inject__isnull=False).order_by("id").first()
    ReplyAnalysis.objects.create(response=r, summary="Names a focal point.", tone="calm")
    mail = Mail.objects.filter(team=r.team, owner=None).order_by("id").first()
    tr = ThreadReview.objects.create(box=f"t{r.team_id}", team=r.team, thread=mail.thread, summary="So far.", status="done",
                                     read_at=built["t0"])
    desk = DeskConversation.objects.exclude(thread__startswith="chat:").first()
    DeskConversation.objects.filter(pk=desk.pk).update(ai_status="done", ai_need="reply", ai_ask="Figures", ai_at=built["t0"])
    path = tmp_path / "ai.json"
    assert frozen.freeze(path) >= 3
    assert "@mail:" in path.read_text() and mail.thread not in path.read_text()  # conversation ids by their first mail
    ReplyAnalysis.objects.all().delete()
    ThreadReview.objects.all().delete()
    DeskConversation.objects.filter(pk=desk.pk).update(ai_status="", ai_need="", ai_ask="", ai_at=None)
    later = built["t0"] + timedelta(hours=2)  # a later build: everything two hours on
    conf.put(frozen.T0_KEY, later.isoformat())
    assert frozen.load(path) >= 3
    assert ReplyAnalysis.objects.get(response=r).summary == "Names a focal point."
    back = ThreadReview.objects.get(pk=tr.pk)
    assert back.thread == mail.thread and back.read_at == later
    desk.refresh_from_db()
    assert desk.ai_need == "reply" and desk.ai_at == later
    # another story: never loaded
    ReplyAnalysis.objects.all().delete()
    conf.put(frozen.FINGERPRINT_KEY, "another")
    assert frozen.load(path) == 0 and not ReplyAnalysis.objects.exists()


@pytest.fixture
def fresh(settings):
    """The seed built as on a fresh database (the template, demo_seed --with-ai): seed_simex's rows
    gone and the ids starting again from 1, so the fingerprint is the one ai.json was made with."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.db import connection
    from ops.models import Audit, Person, Team
    settings.DEMO_MODE = True
    Audit.objects.all().delete()
    Person.objects.all().delete()
    Team.objects.all().delete()
    get_user_model().objects.all().delete()
    Group.objects.all().delete()
    if connection.vendor == "sqlite":
        with connection.cursor() as c:
            for t in ("ops_audit", "ops_person", "ops_team", "auth_user", "auth_group"):
                c.execute("DELETE FROM sqlite_sequence WHERE name = %s", [t])
    ai.set_client(NoModel())
    out = seed.build()
    ai.set_client(None)
    return out


def test_the_shipped_ai_json_matches_the_seed(fresh):
    from ops.demo import frozen
    if not frozen.PATH.exists():
        pytest.skip("no ai.json yet: DEMO_MODE=1 manage.py demo_seed --with-ai, then demo_freeze")
    assert frozen.matches() == "", "the story changed: re-run demo_seed --with-ai and demo_freeze"
    assert fresh["ai"].split()[0].isdigit()


# --- the way in (ops/demo/views.py, the bar) -----------------------------------------------------

def test_the_demo_pages_are_only_in_the_demo(client):
    assert client.get("/demo/").status_code == 404
    assert client.post("/demo/as/member/").status_code == 404


def test_start_choose_a_role_and_switch(built, client):
    from ops.models import LoginEvent
    assert b"Start the demo" in client.get("/demo/").content
    r = client.post("/demo/", {"action": "start"})
    assert r["Location"] == "/demo/roles/"
    page = client.get("/demo/roles/").content.decode()
    for label in ("Team member", "Team leader", "Persona desk", "Exercise control", "Role player", "Team trainer"):
        assert label in page
    r = client.post("/demo/as/member/")
    assert r.status_code == 302 and r["Location"].endswith("/inbox/")
    assert LoginEvent.objects.filter(username="demo-a-amina", method="demo").exists()
    inbox = client.get("/inbox/").content.decode()
    assert "data-demo-bar" in inbox and "AI answers left" in inbox and "Tour" in inbox
    r = client.post("/demo/as/excon/")
    assert r["Location"].endswith("/dashboard/") and client.get("/dashboard/").status_code == 200
    assert client.post("/demo/as/undac/").status_code == 404  # only the role logins, by their fixed usernames


def test_a_role_change_never_signs_the_visitor_out(built, client):
    """P1: signing in as another role ends the old session. A request still on its way from another
    tab arrives with the old key: its answer must not delete the session cookie (by then the new
    session's). The new login is remembered, and a signed-out visitor lands on the role picker."""
    from django.conf import settings
    from django.test import Client

    from ops import accounts
    name = settings.SESSION_COOKIE_NAME
    client.post("/demo/", {"action": "start"})
    client.post("/demo/as/leader/")
    old = client.cookies[name].value
    client.post("/demo/as/member/")
    new = client.cookies[name].value
    assert new and new != old
    late = Client()  # the other tab's poll, sent before the change
    for k, m in client.cookies.items():
        late.cookies[k] = old if k == name else m.value
    r = late.get("/inbox/poll/", headers={"x-requested-with": "fetch"})
    assert name not in r.cookies, "a dead session's request deleted the session cookie"
    assert client.get("/inbox/").status_code == 200
    # The new session is the one remembered for this login ("Continue as" would work).
    remembered = accounts._read(client.get("/inbox/").wsgi_request)
    assert any(e[0] == new for e in remembered)
    # Signing out still deletes the cookie; and the sign-in page sends a demo visitor to the roles.
    out = Client()
    r = out.get("/login/?next=/inbox/")
    assert r.status_code == 302 and r["Location"] == "/demo/roles/?m=out"
    assert b"You were signed out" in client.get("/demo/roles/?m=out").content


def test_the_bar_is_on_every_base_and_light(built, client):
    from pathlib import Path
    tpl = Path(__file__).resolve().parent.parent / "templates"
    for f in tpl.rglob("*.html"):
        text = f.read_text()
        if "ops/_whatsnew.html" in text and "{% include" in text and f.name != "_whatsnew.html":
            assert "ops/demo/_bar.html" in text, f"the demo bar is missing from {f.relative_to(tpl)}"
    client.post("/demo/as/member/")
    page = client.get("/inbox/").content.decode()
    bar = page[page.index("<details class=\"dm-bar\""):page.index("</div></details>", page.index("dm-bar"))]
    assert len(bar.encode()) < 4000  # within the low-bandwidth budget (test_bandwidth.py runs without the demo)


def test_the_phone_hand_off(built, client):
    import re
    client.post("/demo/as/desk/")
    page = client.get("/demo/phone/").content.decode()
    link = re.search(r"/demo/join/([^/\"]+)/", page).group(0)
    phone = type(client)()
    r = phone.get(link)
    assert r.status_code == 302 and r["Location"].endswith("/inbox/desk/")
    assert phone.get("/inbox/desk/").status_code == 200
    assert phone.get("/demo/join/forged/")["Location"].startswith("/demo/?m=link")


def test_the_operators_page_needs_its_password(built, client, settings):
    import base64
    assert client.get("/demo/admin/").status_code == 401
    settings.DEMO_ADMIN_PASSWORD = "op-pw"
    auth = "Basic " + base64.b64encode(b"op:op-pw").decode()
    assert client.get("/demo/admin/", HTTP_AUTHORIZATION=auth).status_code == 200
    assert client.get("/demo/admin/", HTTP_AUTHORIZATION="Basic " + base64.b64encode(b"op:no").decode()).status_code == 401


# --- the screenshots' list (ops/demo/shots.py; manage.py screenshots, no browser here) ------------

def test_every_shot_is_of_a_demo_role_and_a_picture_there_is():
    from ops.demo import shots, views
    from ops.demo.screenshots import STATIC
    roles = {r[0] for r in views.ROLES}
    for s in shots.SHOTS:
        for role in [s.role] if not s.phones else [p[0] for p in s.phones]:
            assert role in roles, (s.name, role)
        assert (STATIC / s.out).exists(), s.out


def test_landing_pictures_keep_the_size_landing_html_gives_them():
    import re
    from pathlib import Path
    from PIL import Image
    from ops.demo import shots
    from ops.demo.screenshots import STATIC
    html = (Path(__file__).resolve().parent.parent / "templates" / "ops" / "landing.html").read_text()
    sizes = {m[0]: (int(m[1]), int(m[2])) for m in
             re.findall(r"static 'ops/(landing/[a-z_]+\.webp)' %}\"[^>]*?width=\"(\d+)\" height=\"(\d+)\"", html)}
    for s in shots.SHOTS:
        if s.out.startswith("landing/"):
            assert sizes.get(s.out) == s.out_size, (s.out, sizes.get(s.out), s.out_size)
            assert Image.open(STATIC / s.out).size == s.out_size, s.out


# --- the demo's AI teammates in Messenger (ops/demo/teammates.py) and its fast personas ------------

def test_a_teammate_answers_in_a_chat_with_no_persona(built, django_capture_on_commit_callbacks):
    from ops import messenger as mx
    from ops.demo import teammates
    from ops.models import AiCall, Person, Post, Room
    from ops.tests.test_ai import FakeClient
    teammates.RUN_INLINE = True
    ai.set_client(FakeClient(lambda kw: ({"text": "On it, back in ten."}, "end_turn")))
    try:
        amina = Person.objects.get(user__username="demo-a-amina")
        v = mx.ChatViewer(amina.user, person=amina)
        room = mx.team_room(amina.team)
        with django_capture_on_commit_callbacks(execute=True):
            mx.post(v, room, "Hey everyone, who has the sat phone?")
        reply = Post.objects.filter(room=room).order_by("-id").first()
        assert reply.body == "On it, back in ten." and reply.author != amina and reply.author.team == amina.team
        assert reply.client_key.startswith(teammates.AI_KEY)
        assert AiCall.objects.filter(purpose="teammate").count() == 1  # and its own post set off nothing more
        # a chat with a persona: the persona answers, no teammate
        boats = Room.objects.get(kind="group", title="Dunmore Bay boats")
        with django_capture_on_commit_callbacks(execute=True):
            mx.post(v, boats, "hello")
        assert not Post.objects.filter(room=boats, client_key__startswith=teammates.AI_KEY).exists()
    finally:
        teammates.RUN_INLINE = False
        ai.set_client(None)


def test_outside_the_demo_no_teammate_answers(built, settings, django_capture_on_commit_callbacks):
    from ops import messenger as mx
    from ops.models import Person, Post
    settings.DEMO_MODE = False
    amina = Person.objects.get(user__username="demo-a-amina")
    room = mx.team_room(amina.team)
    n = Post.objects.filter(room=room).count()
    with django_capture_on_commit_callbacks(execute=True):
        mx.post(mx.ChatViewer(amina.user, person=amina), room, "Anyone?")
    assert Post.objects.filter(room=room).count() == n + 1


def test_personas_answer_within_seconds_in_the_demo(built, settings):
    from ops import npc
    from ops.models import NpcProfile
    assert npc.chat_minutes()[1] * 60 <= 10
    assert all(p.max_minutes <= 0.3 for p in NpcProfile.objects.all())
    settings.DEMO_MODE = False
    assert npc.chat_minutes() == npc.CHAT_MINUTES


def test_the_frozen_texts_dates_become_the_storys(db):
    """SimexOS AI's frozen readings named the real day of the freeze ("Tue 24 Nov 10:40"): at load
    those become the story's time, which is what every other date in the demo shows."""
    from datetime import datetime
    from django.utils import timezone
    from ops import conf, simclock
    from ops.demo import frozen
    tz = timezone.get_current_timezone()
    t0 = datetime(2026, 11, 24, 10, 40, tzinfo=tz)  # the freeze
    conf.put("sim_enabled", "1")
    simclock.set_clock(datetime(2031, 10, 14, 15, 30, 20, tzinfo=tz))  # the story is at 15:30 on Tuesday 14 October
    built = timezone.now()                          # this build: whenever the test runs
    data = {"rows": [{"fields": {"body": {"label": "delivered Tue 24 Nov 10:40", "n": 3},
                                 "told": ["visit tomorrow (Wed 25 Nov)", "on Tuesday 24 November", "at 16:00 today"]}}],
            "desk": [{"ai_reason": "asked on 24 Nov 06:40"}], "filled": {}}
    frozen._story_dates(data, t0, built - t0)
    f = data["rows"][0]["fields"]
    assert f["body"] == {"label": "delivered Tue 14 Oct 15:30", "n": 3}
    assert "Nov" not in str(data) and f["told"][2] == "at 16:00 today"
    assert "Tuesday 14 October" in f["told"][1] and "14 Oct" in data["desk"][0]["ai_reason"]
