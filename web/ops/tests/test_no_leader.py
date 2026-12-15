"""A course where the team leader and deputy are participants (PRODUCT-527, the UNDAC refresher):
no team has SimexOS's leader login (role tl). The TL and DTL are members with a team role; the
team trainer monitors. Everything that assumes a leader login per team still works."""

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from ops import delivery
from ops.models import Inject, Mail, Message, Person, Response, Team, TeamRole
from ops.tests.test_ops import SAMPLE, arm, deliver_now, do_import, participant

FETCH = {"HTTP_X_REQUESTED_WITH": "fetch"}


@pytest.fixture
def no_leaders(excon):
    Person.objects.filter(role="tl").delete()
    do_import(excon, SAMPLE)
    arm()
    Inject.objects.filter(mel_id="1-15").update(to_leaders=True)
    return excon


def test_injects_reach_the_teams_with_no_leader_login(no_leaders):
    deliver_now("1-15")  # from the team leader persona, and "also to team leaders"
    deliver_now("3-13")
    ta = Team.objects.get(code="a")
    assert Mail.objects.filter(team=ta, owner=None, folder="inbox").count() == 2
    assert not Message.objects.filter(status="failed").exists()


def test_a_participant_team_leader_is_a_member_with_a_team_role(no_leaders):
    deliver_now("3-13")
    ta = Team.objects.get(code="a")
    tl = participant("a", "Tina Lead")
    tl.person.team_role = TeamRole.objects.create(name="Team Leader")
    tl.person.save()
    got = Mail.objects.get(team=ta, owner=None, folder="inbox")
    r = tl.post("/inbox/send/", {"to": "p:donotreply", "subject": "Re: News", "body": "Noted, the TL.", "in_reply_to": got.id})
    assert r.status_code == 302 and Response.objects.filter(team=ta).exists()
    assert tl.get("/inbox/").status_code == 200 and tl.get("/inbox/me/").status_code == 200


def test_excon_desk_and_reports_without_leader_logins(no_leaders):
    deliver_now("1-15")
    pa = participant("a")
    got = Mail.objects.get(team__code="a", owner=None, folder="inbox")
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Update", "body": "Plan by 15:00", "in_reply_to": got.id})
    for url in ("/dashboard/", "/dashboard/network/", "/injects/", "/replies/", "/inboxes/", "/people/", "/learning/",
                f"/inbox/as/{Team.objects.get(code='a').id}/", "/reports/"):
        assert no_leaders.get(url).status_code == 200, url
    assert no_leaders.post("/reports/compile/", {"kind": "live"}).status_code in (200, 302)
    u = get_user_model().objects.create_user("desk.d", password="pw")
    Person.objects.create(name="Dee Desk", role="desk", user=u)
    d = Client()
    d.force_login(u)
    for url in ("/inbox/desk/", "/inbox/desk/dashboard/", "/inbox/desk/network/"):
        assert d.get(url).status_code == 200, url
