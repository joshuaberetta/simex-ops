"""Who in the team answered (ops/answered.py, PRODUCT-489) and the single-mailbox mode
(Settings: one mailbox per member, PRODUCT-490)."""

from ops import answered, conf
from ops.models import Mail, Response, Team
from ops.tests.test_leaders import leader, setup_exercise
from ops.tests.test_ops import deliver_now, participant
from ops.tests.test_personal import send


def _team_mail(pa):
    deliver_now("1-15")
    return Mail.objects.get(owner=pa.person, folder="inbox")


def test_teammates_see_who_answered_and_from_where(excon):
    setup_exercise(excon)
    pa, po = participant("a", "Jane"), participant("a", "Omar")
    mine = _team_mail(pa)
    # Nobody answered yet: Omar's own mailbox says so, and filters by it.
    page = po.get("/inbox/me/")
    row = page.context["rows"][0]
    assert row["team_mail"] and row["team_answer"]["state"] == "waiting"
    assert [r["thread"] for r in po.get("/inbox/me/?f=nobody").context["rows"]] == [mine.thread]
    assert po.get("/inbox/me/?f=answered").context["rows"] == []
    # Jane answers from her own mailbox: the team inbox's Sent has it, so Omar sees it on the row,
    # above the conversation and in it (read-only, with its file link on the team inbox).
    send(pa, to="p:undac-a-tl", subject="Re: Update", body="Plan by 15:00", in_reply_to=mine.id)
    row = po.get("/inbox/me/").context["rows"][0]
    a = row["team_answer"]
    assert a["state"] == "answered" and a["by"] == "Jane" and a["own"] and not a["you"]
    assert [r["thread"] for r in po.get("/inbox/me/?f=answered").context["rows"]] == [mine.thread]
    page = po.get(f"/inbox/me/t/{mine.thread}/")
    assert page.context["team_answer"]["by"] == "Jane" and page.context["team_mail"]
    copies = [m for m in page.context["mails"] if getattr(m, "team_copy", False)]
    assert [m.body for m in copies] == ["Plan by 15:00"] and copies[0].file_base == "/inbox"
    assert b"Answered by <b>Jane</b> from their own address" in page.content
    # Jane herself: answered by you, and her own copy is not shown twice.
    page = pa.get(f"/inbox/me/t/{mine.thread}/")
    assert page.context["team_answer"]["you"] and not [m for m in page.context["mails"] if getattr(m, "team_copy", False)]
    # The team inbox shows who too.
    row = po.get("/inbox/").context["rows"][0]
    assert row["team_answer"]["by"] == "Jane" and not row["team_mail"]
    assert Response.objects.count() == 1
    # The persona writes back to Jane alone: Omar's own mailbox has no copy of that, so it still
    # says Jane answered; Jane's own, and the team inbox, which have it, wait for an answer again.
    team = Team.objects.get(code="a")
    Mail.objects.create(team=team, owner=None, folder="inbox", thread=mine.thread, to_person=pa.person,
                        subject="Re: Update", body="Received.", from_addr="x@example.org", from_name="X")
    assert po.get(f"/inbox/me/t/{mine.thread}/").context["team_answer"]["state"] == "answered"
    assert po.get("/inbox/me/").context["rows"][0]["team_answer"]["state"] == "answered"
    assert pa.get(f"/inbox/me/t/{mine.thread}/").context["team_answer"]["state"] == "waiting"
    assert po.get(f"/inbox/t/{mine.thread}/").context["team_answer"]["state"] == "waiting"


def test_who_answered_never_crosses_teams_or_shows_on_the_desk(excon):
    setup_exercise(excon)
    pa, pb = participant("a", "Jane"), participant("b", "Bea")
    mine = _team_mail(pa)
    send(pa, to="p:undac-a-tl", subject="Re: Update", body="Plan by 15:00", in_reply_to=mine.id)
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    assert answered.for_threads(tb, [mine.thread]).get(mine.thread, {}).get("state") != "answered"
    assert answered.for_threads(ta, [mine.thread])[mine.thread]["state"] == "answered"
    row = pb.get("/inbox/").context["rows"][0]
    assert row["team_answer"]["state"] == "waiting"


def test_someone_is_writing(excon):
    setup_exercise(excon)
    pa, po = participant("a", "Jane"), participant("a", "Omar")
    mine = _team_mail(pa)
    url = f"/inbox/me/t/{mine.thread}/writing/"
    assert pa.post(url, {"on": "1"}).json() == {"writers": []}
    assert po.get(url).json() == {"writers": ["Jane"]}
    assert po.get(f"/inbox/t/{mine.thread}/writing/").json() == {"writers": ["Jane"]}  # the same team, either box
    assert po.get(f"/inbox/me/t/{mine.thread}/").context["writers"] == ["Jane"]
    pb = participant("b", "Bea")
    assert pb.get(f"/inbox/t/{mine.thread}/writing/").json() == {"writers": []}  # teams never cross
    pa.post(url, {"on": "0"})
    assert po.get(url).json() == {"writers": []}


def test_single_mailbox_mode(excon):
    setup_exercise(excon)
    pa, po = participant("a", "Jane"), participant("a", "Omar")
    la = leader("a")
    mine = _team_mail(pa)
    conf.put("team_inbox", "0")
    # The team inbox's pages go to the member's own mailbox, same conversation; no tabs, one Mail app.
    r = pa.get("/inbox/")
    assert r.status_code == 302 and r["Location"] == "/inbox/me/"
    r = pa.get(f"/inbox/t/{mine.thread}/?folder=inbox")
    assert r["Location"] == f"/inbox/me/t/{mine.thread}/?folder=inbox"
    assert pa.get("/")["Location"] == "/inbox/me/"
    page = pa.get("/inbox/me/")
    assert page.context.get("member_tabs") is None and page.context["rows"][0]["team_mail"]
    tiles = [t["key"] for t in page.context["apps"]] if "apps" in page.context else None
    if tiles is not None:
        assert "mail" not in tiles and "me" in tiles
    # The team inbox still gets everything: the answer, the Response, the leader's view.
    send(pa, to="p:undac-a-tl", subject="Re: Update", body="Plan by 15:00", in_reply_to=mine.id)
    assert Response.objects.get().mail.owner is None
    assert la.get("/inbox/team/").status_code == 200
    assert la.get("/inbox/").status_code == 200  # the leader's own mailbox stays
    # Sends and files on the team base keep working (an Outbox queued before the switch).
    assert pa.post("/inbox/action/", {"threads": mine.thread, "action": "read"}).status_code in (200, 302)
    from ops import push
    team_copy = Mail.objects.get(owner=None, folder="inbox", thread=mine.thread)
    assert push.payload(team_copy)["url"] == f"/inbox/me/t/{mine.thread}/"
    conf.put("team_inbox", "1")
    assert pa.get("/inbox/").status_code == 200
    assert push.payload(team_copy)["url"] == f"/inbox/t/{mine.thread}/"
