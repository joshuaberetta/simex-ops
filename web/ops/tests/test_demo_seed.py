"""The demo's seed (ops/demo/seed.py, web/docs/DEMO_PLAN.md §4): the made-up exercise, built on
an empty database through the app's own code, with no model call."""

from datetime import timedelta

import pytest
from django.test import override_settings

from ops import ai
from ops.demo import seed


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
