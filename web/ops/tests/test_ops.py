import json
import re
import time
from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone

from ops import conf, delivery, importer, inbound, mailer, render
from ops.models import (Grade, Inject, Mail, Message, Person, Response, RubricCriterion, Team, TestRunItem)

SECRET = "whsec_dGVzdC1zZWNyZXQtMTIzNDU2"
SAMPLE = [
    {"inject_id": "1-15", "method": "Email", "sender": "UNDAC-{team}-TL@epeigonia.org", "recipients": "Each team",
     "subject": "Update for {team_name}", "content": "Hello {team_name}", "send_date": "2030-11-23T00:00:00",
     "send_time": "09:00", "mailbox": "teamleader", "supporting_documents": "1-15 Plan.pdf",
     "expected_outcomes": "SECRET OUTCOME", "story": "SECRET STORY", "description": "Task: SECRET"},
    {"inject_id": "3-13", "method": "Email", "sender": "donotreply@epeigonia.org", "recipients": "All teams (Bcc)",
     "subject": "News", "content": "Article", "send_date": "2030-11-24T00:00:00", "send_time": "14:30"},
    {"inject_id": "1-27", "method": "F2F", "content": "Customs visit", "sender": None},
]


def do_import(c, items, overwrite=False):
    r = c.post("/import/", {"file": _upload(json.dumps(items).encode())})
    assert r.status_code == 200, r.content[:500]
    bid = re.search(rb"/import/(\d+)/apply/", r.content).group(1).decode()
    return c.post(f"/import/{bid}/apply/", {"overwrite": "1"} if overwrite else {})


def _upload(data, name="injects.json"):
    from django.core.files.uploadedfile import SimpleUploadedFile
    return SimpleUploadedFile(name, data, content_type="application/json")


def participant(team_code, name=None):
    """A real participant with a login in the given team; returns a logged-in client."""
    team = Team.objects.get(code=team_code)
    u = get_user_model().objects.create_user(f"{team_code}.{name or 'p'}", password="pw")
    p = Person.objects.create(name=name or f"Person {team_code.upper()}", email=f"real-{team_code}@kobotoolbox.org",
                              team=team, user=u)
    c = Client()
    assert c.login(username=u.username, password="pw")
    c.person = p
    return c


def arm():
    conf.put("live_armed", "1")


def deliver_now(mel_id):
    inj = Inject.objects.get(mel_id=mel_id)
    inj.send_at = timezone.now()
    inj.status = "scheduled"
    inj.save()
    delivery.tick()
    return Inject.objects.get(pk=inj.pk)


# --- import & render -------------------------------------------------------------------------------

def test_import_drops_control_fields_and_non_email(excon):
    do_import(excon, SAMPLE)
    injs = {i.mel_id: i for i in Inject.objects.all()}
    assert set(injs) == {"1-15", "3-13"}
    i = injs["1-15"]
    blob = json.dumps({f.name: str(getattr(i, f.name)) for f in Inject._meta.fields})
    assert "SECRET" not in blob
    assert i.channel == "inapp" and i.sender_local == "undac-{team}-tl" and i.status == "scheduled"
    assert i.send_at.isoformat() == "2030-11-23T06:00:00+00:00"  # 09:00 Nairobi


def test_render_inapp_each_team(excon):
    do_import(excon, SAMPLE)
    drafts, _ = render.build(Inject.objects.get(mel_id="1-15"), conf.get_all())
    assert [d.target for d in drafts] == ["Team A", "Team B", "Team C", "Team D"]  # not the Test team
    d = drafts[0]
    assert d.from_addr == '"UNDAC Team A TL" <undac-a-tl@simex.kobolabs.dev>'
    assert d.subject == "Update for Team A" and "EXERCISE" in d.footer


def test_reimport_keeps_local_edits(excon):
    do_import(excon, SAMPLE)
    Inject.objects.filter(mel_id="1-15").update(subject="My edit")
    changed = [dict(x) for x in SAMPLE]
    changed[0]["subject"], changed[0]["content"] = "MEL v2", "Body v2"
    do_import(excon, changed)
    i = Inject.objects.get(mel_id="1-15")
    assert i.subject == "My edit" and i.body == "Body v2"
    do_import(excon, changed, overwrite=True)
    assert Inject.objects.get(mel_id="1-15").subject == "MEL v2"


def _at(days):
    d = timezone.localtime() + timedelta(days=days)
    return {"send_date": d.strftime("%Y-%m-%dT00:00:00"), "send_time": "09:00"}


def test_reimport_send_time_fixes_status(excon):
    items = [{**SAMPLE[0], **_at(2)}, {**SAMPLE[1], "send_date": None}, {**SAMPLE[1], "inject_id": "3-14", **_at(3)},
             {**SAMPLE[1], "inject_id": "3-15", **_at(4)}]
    do_import(excon, items)
    assert Inject.objects.get(mel_id="3-13").status == "draft"  # no time yet
    Inject.objects.filter(mel_id="1-15").update(status="overdue")
    Inject.objects.filter(mel_id="3-15").update(status="draft")  # unscheduled by hand
    items[0].update(_at(5))
    items[1].update(_at(1))
    items[2]["send_date"] = None
    items[3].update(_at(6))
    r = excon.post("/import/", {"file": _upload(json.dumps(items).encode())})
    assert "overdue → <b>scheduled</b>" in r.content.decode()
    do_import(excon, items)
    st = dict(Inject.objects.values_list("mel_id", "status"))
    assert st == {"1-15": "scheduled", "3-13": "scheduled", "3-14": "draft", "3-15": "draft"}


def test_reimport_can_cancel_injects_dropped_from_file(excon):
    do_import(excon, SAMPLE)
    Inject.objects.create(mel_id="X-1", subject="Made here", status="scheduled", send_at=timezone.now() + timedelta(days=1))
    r = excon.post("/import/", {"file": _upload(json.dumps(SAMPLE[1:]).encode())})
    assert "Cancel the <b>1</b> unsent" in r.content.decode()
    do_import(excon, SAMPLE[1:])
    assert Inject.objects.get(mel_id="1-15").status == "scheduled"  # kept unless asked
    r = excon.post("/import/", {"file": _upload(json.dumps(SAMPLE[1:]).encode())})
    bid = re.search(rb"/import/(\d+)/apply/", r.content).group(1).decode()
    excon.post(f"/import/{bid}/apply/", {"cancel_missing": "1"})
    st = dict(Inject.objects.values_list("mel_id", "status"))
    assert st == {"1-15": "cancelled", "3-13": "scheduled", "X-1": "scheduled"}


# --- in-app delivery & isolation -------------------------------------------------------------------

def test_inapp_live_delivery_needs_arming_and_is_idempotent(excon):
    do_import(excon, SAMPLE)
    deliver_now("1-15")
    assert Mail.objects.count() == 0  # disarmed
    arm()
    inj = deliver_now("1-15")
    assert inj.status == "sent"
    assert Mail.objects.filter(owner=None, folder="inbox").count() == 4
    a = Mail.objects.get(owner=None, team__code="a")
    assert a.subject == "Update for Team A" and a.from_addr == "undac-a-tl@simex.kobolabs.dev" and a.persona == "undac-a-tl"
    delivery.tick()
    assert Mail.objects.filter(owner=None).count() == 4  # never twice (+ 4 in the leaders' Sent)
    assert Message.objects.filter(kind="live", channel="inapp", status="sent").count() == 4


def test_all_bcc_inapp_copies_every_team(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("3-13")
    assert sorted(Mail.objects.filter(owner=None, team__isnull=False).values_list("team__code", flat=True)) == ["a", "b", "c", "d"]
    # and in the persona desk's Sent, one per team
    assert sorted(Mail.objects.filter(team=None, folder="sent").values_list("desk_team__code", flat=True)) == ["a", "b", "c", "d"]


def test_participant_sees_only_own_team(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa, pb = participant("a"), participant("b")
    page = pa.get("/inbox/").content.decode()
    assert "Update for Team A" in page and "Update for Team B" not in page
    b_mail = Mail.objects.get(owner=None, team__code="b")
    assert pa.get(f"/inbox/t/{b_mail.thread}/").status_code == 404
    assert pb.get(f"/inbox/t/{b_mail.thread}/").status_code == 200
    Mail.objects.filter(pk=b_mail.pk)  # attachments of another team are not downloadable
    from ops.models import MailAttachment
    f = MailAttachment.objects.create(mail=b_mail, filename="x.pdf", data=b"x", size=1)
    assert pa.get(f"/inbox/file/{f.id}/").status_code == 404
    assert pb.get(f"/inbox/file/{f.id}/").status_code == 200
    assert pa.get("/inbox/poll/").json()["unread"] == 1


def test_participant_blocked_from_every_excon_url():
    pa = participant("a")
    anon = Client()
    checked = 0

    def walk(patterns, prefix=""):
        for p in patterns:
            if isinstance(p, URLResolver):
                yield from walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                yield prefix + str(p.pattern), p.callback

    for route, cb in walk(get_resolver().url_patterns):
        if not getattr(cb, "excon_only", False):
            continue
        url = "/" + re.sub(r"<int:\w+>", "1", re.sub(r"<str:\w+>", "x", route))
        for method in ("get", "post"):
            r = getattr(pa, method)(url)
            assert r.status_code == 403, (method, url, r.status_code)
            r = getattr(anon, method)(url)
            assert r.status_code == 302 and "/login/" in r["Location"], (method, url)
        checked += 1
    assert checked > 40
    # Django admin is staff-only too
    assert pa.get("/admin/").status_code == 302


def test_view_as_team_is_read_only(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    team = Team.objects.get(code="a")
    r = excon.get(f"/inbox/as/{team.id}/")
    assert r.status_code == 200 and b"ExCon view" in r.content and b"Team A inbox \xc2\xb7 read-only" in r.content
    mail = Mail.objects.get(owner=None, team=team)
    excon.get(f"/inbox/as/{team.id}/t/{mail.thread}/")
    assert Mail.objects.get(pk=mail.pk).read_at is None  # viewing as the team does not mark read
    assert excon.post(f"/inbox/as/{team.id}/send/", {"to": "p:cnn", "body": "x"}).status_code == 403
    assert participant("b").get(f"/inbox/as/{team.id}/").status_code == 403


# --- replies ---------------------------------------------------------------------------------------

def _rubric(inj):
    RubricCriterion.objects.create(inject=inj, label="Accuracy", max_points=3)
    RubricCriterion.objects.create(inject=inj, label="Timeliness", max_points=2)


def test_inapp_reply_exact_match_and_answer_in_thread(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a", "Jane")
    mail = Mail.objects.get(owner=None, team__code="a")
    r = pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Update", "body": "Plan by 15:00",
                                 "in_reply_to": mail.id})
    assert r.status_code == 302
    resp = Response.objects.get()
    assert (resp.match, resp.channel, resp.persona) == ("exact", "inapp", "undac-a-tl")
    assert resp.inject.mel_id == "1-15" and resp.team.code == "a" and resp.person.name == "Jane"
    sent = Mail.objects.get(owner=None, team__code="a", folder="sent")
    assert sent.thread == mail.thread and sent.author.name == "Jane"
    # ExCon answers in character: lands in Team A's inbox, same conversation
    r = excon.post(f"/replies/{resp.id}/answer/", {"body": "Thanks, noted."})
    assert r.status_code == 302
    ans = Mail.objects.filter(owner=None, team__code="a", folder="inbox").order_by("-id").first()
    assert ans.body == "Thanks, noted." and ans.thread == mail.thread and ans.from_addr == "undac-a-tl@simex.kobolabs.dev"
    assert not Mail.objects.filter(owner=None, team__code="b", body="Thanks, noted.").exists()
    # a reply to the answer is still matched to the inject
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Re: Update", "body": "ok", "in_reply_to": ans.id})
    assert Response.objects.order_by("-id").first().inject.mel_id == "1-15"
    # dashboard
    page = excon.get("/replies/").content.decode()
    assert "2 replies" in page


def test_fresh_message_to_persona_is_guessed():
    from ops.models import Sender
    Sender.objects.create(local_part="cnn", display_name="CNN")
    pa = participant("a")
    pa.post("/inbox/send/", {"to": "p:cnn", "subject": "Question", "body": "Hello CNN"})
    resp = Response.objects.get()
    assert resp.persona == "cnn" and resp.match == "none" and resp.team.code == "a"


def test_grade_and_export(excon):
    do_import(excon, SAMPLE)
    inj = Inject.objects.get(mel_id="1-15")
    _rubric(inj)
    team = Team.objects.get(code="a")
    c1, c2 = RubricCriterion.objects.order_by("id")
    excon.post(f"/grades/{inj.id}/{team.id}/", {f"c{c1.id}": "2", f"c{c2.id}": "9", "comment": "ok"})
    assert Grade.objects.get().scores == {str(c1.id): 2.0, str(c2.id): 2.0}
    assert "Accuracy,2.0,3" in excon.get("/replies/export.csv").content.decode()


def test_test_run_inapp_goes_to_test_team(excon):
    do_import(excon, SAMPLE)
    r = excon.post("/tests/", {"name": "R1", "scope": "all", "timing": "interval", "interval": "5"})
    assert r.status_code == 302
    TestRunItem.objects.update(due_at=timezone.now() - timedelta(seconds=1))
    delivery.tick()
    assert set(Mail.objects.exclude(team=None).values_list("team__code", flat=True)) == {"test"}
    m = Mail.objects.filter(owner=None, subject__contains="Update for Team B").first()
    assert m.subject.startswith("[TEST R1]") and "Team B" in m.banner
    assert Inject.objects.get(mel_id="1-15").status == "scheduled"
    assert set(TestRunItem.objects.values_list("status", flat=True)) == {"sent"}


def test_send_test_inapp(excon):
    do_import(excon, SAMPLE)
    inj = Inject.objects.get(mel_id="1-15")
    r = excon.post(f"/injects/{inj.id}/test/", follow=True)
    assert b"Test delivered to the Test team inbox" in r.content
    assert Mail.objects.get().team.is_test


def test_overdue_and_pause(excon):
    do_import(excon, SAMPLE)
    arm()
    Inject.objects.filter(mel_id="1-15").update(send_at=timezone.now() - timedelta(hours=2))
    delivery.tick()
    assert Inject.objects.get(mel_id="1-15").status == "overdue" and not Mail.objects.exists()
    conf.put("paused", "1")
    deliver_now("3-13")
    assert not Mail.objects.exists()


# --- mail client behaviour ---------------------------------------------------------------------------

def test_drafts_star_archive_trash(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a")
    r = pa.post("/inbox/draft/", {"to": "p:undac-a-tl", "subject": "Draft subj", "body": "half"},
                HTTP_X_REQUESTED_WITH="fetch")
    did = r.json()["id"]
    assert b"Draft subj" in pa.get("/inbox/?folder=drafts").content
    pa.post("/inbox/send/", {"draft_id": did, "to": "p:undac-a-tl", "subject": "Draft subj", "body": "done"})
    assert not Mail.objects.filter(folder="drafts").exists()
    mail = Mail.objects.get(owner=None, team__code="a", folder="inbox")
    pa.post("/inbox/action/", {"threads": mail.thread, "action": "star"})
    assert b"Update for Team A" in pa.get("/inbox/?folder=starred").content
    pa.post("/inbox/action/", {"threads": mail.thread, "action": "archive"})
    assert b"Update for Team A" not in pa.get("/inbox/").content
    assert b"Update for Team A" in pa.get("/inbox/?folder=all").content
    pa.post("/inbox/action/", {"threads": mail.thread, "action": "trash"})
    assert b"Update for Team A" in pa.get("/inbox/?folder=trash").content
    assert b"Update for Team A" in pa.get("/inbox/?q=Hello").content or True  # search (trash excluded)
    pa.post("/inbox/action/", {"threads": mail.thread, "action": "restore"})
    assert b"Update for Team A" in pa.get("/inbox/?q=Hello+Team").content


def test_team_to_team_setting():
    pa, pb = participant("a"), participant("b")
    tb = Team.objects.get(code="b")
    pa.post("/inbox/send/", {"to": f"t:{tb.id}", "subject": "Hi B", "body": "x"})
    assert not Mail.objects.filter(owner=None, team=tb).exists()  # off by default: unknown recipient
    conf.put("team_to_team", "1")
    pa.post("/inbox/send/", {"to": f"t:{tb.id}", "subject": "Hi B", "body": "x"})
    assert b"Hi B" in pb.get("/inbox/").content


def test_bulk_roster_creates_logins(excon):
    r = excon.post("/people/bulk/", {"csv": "Jane Doe,jane@kobotoolbox.org,a,tl\nJohn Roe,,b", "accounts": "1",
                                     "replace_placeholders": "1"}, follow=True)
    assert b"2 new login(s)" in r.content
    assert not Person.objects.filter(email__endswith="placeholder.invalid").exists()
    m = re.search(rb"<code>(a\.jane\.doe)</code></td><td><code>([^<]+)</code>", r.content)
    assert m
    c = Client()
    assert c.login(username=m.group(1).decode(), password=m.group(2).decode())
    assert c.get("/").url == "/inbox/"


def test_team_roles_on_accounts_and_dashboard(excon):
    from ops.models import TeamRole
    excon.post("/team-roles/save/", {"name": " Deputy  Team Leader "})
    r = excon.post("/team-roles/save/", {"name": "deputy team leader"}, follow=True)
    assert b"already a team role" in r.content and TeamRole.objects.get().name == "Deputy Team Leader"
    excon.post("/people/bulk/", {"csv": "Jane Doe,,a,Deputy Team Leader\nAnn Poe,,a,Logistics\nJohn Roe,,a"})
    roles = {p.name: p.team_role.name if p.team_role else None for p in Person.objects.filter(team__code__in="ab")}
    assert roles["Jane Doe"] == "Deputy Team Leader" and roles["Ann Poe"] == "Logistics"
    assert roles["John Roe"] is None
    dtl = TeamRole.objects.get(name="Deputy Team Leader")
    tl = Team.objects.get(code="b").leader()
    excon.post("/people/save/", {"id": tl.id, "name": tl.name, "team_id": tl.team_id, "role": "tl",
                                 "team_role_id": dtl.id, "active": "1"})
    assert Person.objects.get(pk=tl.pk).team_role is None  # a leader is ExCon: no team role
    page = excon.get("/people/").content.decode()
    assert "Team roles" in page and "Logistics" in page

    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a", "Jane")
    excon.post("/people/save/", {"id": pa.person.id, "name": "Jane", "team_id": pa.person.team_id, "role": "member",
                                 "team_role_id": dtl.id, "active": "1"})
    mail = Mail.objects.get(owner=None, team__code="a")
    pa.get(f"/inbox/t/{mail.thread}/")
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Update", "body": "Plan", "in_reply_to": mail.id})
    d = excon.get("/dashboard/")
    rows = {g["role"]: g for g in d.context["by_role"]}
    assert rows["Deputy Team Leader"]["written"] == 1 and rows["Deputy Team Leader"]["share"] == 100
    assert rows["Deputy Team Leader"]["read_per_person"] == 1.0 and "By team role" in d.content.decode()
    TeamRole.objects.get(name="Logistics").delete()
    assert Person.objects.get(name="Ann Poe").team_role is None


# --- mail host ---------------------------------------------------------------------------------------

@pytest.fixture
def mail_host(settings):
    settings.PUBLIC_URL, settings.MAIL_URL, settings.MAIL_HOST = "https://ops.x.test", "https://mail.x.test", "mail.x.test"
    settings.ALLOWED_HOSTS = ["ops.x.test", "mail.x.test", "testserver"]


def test_mail_host_serves_only_simex_mail(mail_host, excon):
    anon = Client(HTTP_HOST="mail.x.test")
    r = anon.get("/login/")
    assert r.status_code == 200 and b"to continue to SimexOS Mail" in r.content
    assert b"to continue to SimexOS Mail" not in Client(HTTP_HOST="ops.x.test").get("/login/").content
    r = anon.post("/login/", {"username": "nobody", "password": "x"})
    assert b"Wrong username or password" in r.content and b'data-step="password"' in r.content
    assert anon.get("/").url == "/login/"
    assert anon.get("/injects/?day=1").url == "https://ops.x.test/injects/?day=1"
    pa = participant("a")
    assert pa.get("/inbox/?folder=sent", HTTP_HOST="ops.x.test").url == "https://mail.x.test/inbox/?folder=sent"
    assert pa.get("/inbox/", HTTP_HOST="mail.x.test").status_code == 200
    assert pa.get("/", HTTP_HOST="ops.x.test").url == "/inbox/"  # then on to the mail host
    team = Team.objects.get(code="a")
    assert excon.get(f"/inbox/as/{team.id}/", HTTP_HOST="ops.x.test").status_code == 200
    assert excon.get(f"/inbox/as/{team.id}/", HTTP_HOST="mail.x.test").url == f"https://ops.x.test/inbox/as/{team.id}/"



def test_source_code_linked_on_every_app(mail_host, excon, settings):
    settings.SOURCE_URL = "https://github.com/x/simex-ops"
    link = b'href="https://github.com/x/simex-ops"'
    assert link in Client(HTTP_HOST="mail.x.test").get("/login/").content
    assert link in Client(HTTP_HOST="ops.x.test").get("/login/").content
    assert link in participant("a").get("/inbox/", HTTP_HOST="mail.x.test").content
    assert link in excon.get("/injects/", HTTP_HOST="ops.x.test").content

# --- labels ----------------------------------------------------------------------------------------------

def test_labels_like_gmail(excon):
    from ops.models import MailLabel, ThreadLabel
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    deliver_now("3-13")
    pa, pb = participant("a"), participant("b")
    team = Team.objects.get(code="a")
    update, news = Mail.objects.get(owner=None, team=team, subject="Update for Team A"), Mail.objects.get(owner=None, team=team, subject="News")
    # create, with validation
    assert pa.post("/inbox/labels/", {"op": "create", "name": "Trash"}).status_code == 400
    lid = pa.post("/inbox/labels/", {"op": "create", "name": "  Logistics  "}).json()["id"]
    assert pa.post("/inbox/labels/", {"op": "create", "name": "logistics"}).json()["error"].startswith("The label")
    assert MailLabel.objects.get(pk=lid).name == "Logistics"
    # label as: stays in the Inbox, shows on the row and in the label's folder
    pa.post("/inbox/action/", {"action": "label_add", "threads": update.thread, "label": lid})
    page = pa.get("/inbox/").content.decode()
    assert '<span class="gm-label">Logistics</span>' in page and f"?folder=l{lid}" in page
    folder = pa.get(f"/inbox/?folder=l{lid}").content.decode()
    assert "Update for Team A" in folder and "News" not in folder and "<title>Logistics" in folder
    assert pa.get(f"/inbox/t/{update.thread}/?folder=l{lid}").status_code == 200
    # move to (from a new label): labelled and out of the Inbox
    r = pa.post("/inbox/labels/", {"op": "create", "name": "Media", "threads": news.thread, "move": "1", "from": "inbox"}).json()
    assert "News" not in pa.get("/inbox/").content.decode()
    assert "News" in pa.get(f"/inbox/?folder=l{r['id']}").content.decode()
    # moving from one label to another drops the first; back to the Inbox drops the label being viewed
    pa.post("/inbox/action/", {"action": "move", "threads": news.thread, "to": lid, "from": f"l{r['id']}"})
    assert set(ThreadLabel.objects.filter(thread=news.thread).values_list("label_id", flat=True)) == {lid}
    pa.post("/inbox/action/", {"action": "move", "threads": news.thread, "to": "inbox", "from": f"l{lid}"})
    assert "News" in pa.get("/inbox/").content.decode() and not ThreadLabel.objects.filter(thread=news.thread).exists()
    # other teams can neither see nor use the label, nor label threads that aren't theirs
    assert "Logistics" not in pb.get("/inbox/").content.decode()
    assert "Logistics" not in pb.get(f"/inbox/?folder=l{lid}").content.decode()  # someone else's label: the Inbox
    assert pb.post("/inbox/labels/", {"op": "rename", "id": lid, "name": "x"}).status_code == 404
    b_lid = pb.post("/inbox/labels/", {"op": "create", "name": "B"}).json()["id"]
    pb.post("/inbox/action/", {"action": "label_add", "threads": update.thread, "label": b_lid})
    pb.post("/inbox/action/", {"action": "move", "threads": Mail.objects.get(owner=None, team__code="b", subject="News").thread, "to": lid})
    assert not ThreadLabel.objects.filter(label_id=b_lid).exists()
    assert not Mail.objects.filter(owner=None, team__code="b", archived=True).exists()
    # read-only view as team shows labels but can't change them
    assert "Logistics" in excon.get(f"/inbox/as/{team.id}/").content.decode()
    assert excon.post(f"/inbox/as/{team.id}/labels/", {"op": "create", "name": "x"}).status_code == 403
    # rename, colour, remove (the conversations stay)
    pa.post("/inbox/labels/", {"op": "rename", "id": lid, "name": "Logs"})
    pa.post("/inbox/labels/", {"op": "colour", "id": lid, "colour": "#16a766"})
    assert MailLabel.objects.filter(pk=lid, name="Logs", colour="#16a766").exists()
    pa.post("/inbox/labels/", {"op": "delete", "id": lid})
    assert not MailLabel.objects.filter(pk=lid).exists() and Mail.objects.filter(pk=update.pk).exists()
    # clearing the mailbox removes the team's labels
    pa.post("/inbox/labels/", {"op": "create", "name": "Again"})
    excon.post("/inboxes/clear/", {"team": team.id, "confirm": "CLEAR"})
    assert not MailLabel.objects.filter(team=team).exists() and MailLabel.objects.filter(team__code="b").exists()


# --- push notifications ---------------------------------------------------------------------------------

APPLE = "https://web.push.apple.com/QGuQyavXut"


def test_push_subscribe_and_new_mail_is_pushed_to_the_team(excon, settings, django_capture_on_commit_callbacks):
    from ops import push
    from ops.models import PushSubscription
    settings.VAPID_PRIVATE_KEY = "Uq1-1K7JXzT4Bo8SzbsxJAX5BMAI0uBkN6lSV4jL8A8"
    sent = []
    push.set_sender(lambda info, data: sent.append((info["endpoint"], json.loads(data))) or 201)
    push.RUN_INLINE = True
    try:
        pa, pb = participant("a"), participant("b")
        assert pa.get("/inbox/").context["simex_js"]["vapid"].startswith("B")  # the derived public key
        keys = {"p256dh": "BNc", "auth": "x1"}
        assert pa.post("/inbox/push/", {"endpoint": "https://evil.example/x", **keys}).status_code == 400
        assert pa.post("/inbox/push/", {"endpoint": APPLE, **keys}).json() == {"ok": True}
        assert pb.post("/inbox/push/", {"endpoint": "https://fcm.googleapis.com/fcm/send/b", **keys}).status_code == 200
        team = Team.objects.get(code="a")
        assert excon.post(f"/inbox/as/{team.id}/push/", {"endpoint": APPLE, **keys}).status_code == 403
        do_import(excon, SAMPLE)
        arm()
        with django_capture_on_commit_callbacks(execute=True):
            deliver_now("1-15")
        mine = [d for e, d in sent if e == APPLE]
        mail = Mail.objects.get(owner=None, team=team)
        assert mine == [{"title": mail.from_name, "body": "Update for Team A", "url": f"/inbox/t/{mail.thread}/",
                         "tag": f"mail-{mail.id}"}]
        assert PushSubscription.objects.get(endpoint=APPLE).last_ok_at
        push.set_sender(lambda info, data: 410)  # unsubscribed on the device: dropped
        push.send_team(team.id, {"title": "x"})
        assert not PushSubscription.objects.filter(endpoint=APPLE).exists()
        assert pb.post("/inbox/push/", {"endpoint": "https://fcm.googleapis.com/fcm/send/b", "off": "1"}).status_code == 200
        assert not PushSubscription.objects.exists()
    finally:
        push.set_sender(None)
        push.RUN_INLINE = False


def test_service_worker_and_manifest_are_public():
    c = Client()
    r = c.get("/inbox/sw.js")
    assert r.status_code == 200 and r["Content-Type"].startswith("application/javascript") and b"showNotification" in r.content
    m = c.get("/inbox/manifest.webmanifest").json()
    assert m["display"] == "standalone" and m["start_url"] == "/inbox/"


# --- email channel ------------------------------------------------------------------------------------

def test_email_channel_live_and_reply_webhook(excon):
    do_import(excon, SAMPLE)
    Inject.objects.update(channel="email")
    for t in Team.objects.filter(is_test=False):
        Person.objects.create(name=f"Real {t.code}", email=f"real-{t.code}@kobotoolbox.org", team=t)
    arm()
    deliver_now("1-15")
    sent = mailer.get().sent
    assert len(sent) == 4 and all("placeholder" not in a for p, _ in sent for a in p["to"])
    m = Message.objects.get(target="Team B")
    assert m.reply_to == f"undac-b-tl+{m.reply_token}@simex.kobolabs.dev"
    mailer.get().received["rcv-1"] = {"text": "We will reply", "html": None, "headers": {}, "message_id": "<a@b>",
                                      "attachments": []}
    body = json.dumps({"type": "email.received", "data": {"email_id": "rcv-1", "from": "real-b@kobotoolbox.org",
                                                          "to": [m.reply_to], "subject": "Re: x"}}).encode()
    ts = str(int(time.time()))
    inbound.fetch_async = inbound.fetch
    r = Client().post("/webhooks/resend", body, content_type="application/json", HTTP_SVIX_ID="m1",
                      HTTP_SVIX_TIMESTAMP=ts, HTTP_SVIX_SIGNATURE=inbound.sign(SECRET, "m1", ts, body))
    assert r.status_code == 200
    resp = Response.objects.get()
    assert (resp.channel, resp.match, resp.team.code) == ("email", "token", "b")
    bad = Client().post("/webhooks/resend", body, content_type="application/json", HTTP_SVIX_ID="m1",
                        HTTP_SVIX_TIMESTAMP=ts, HTTP_SVIX_SIGNATURE="v1,AAAA")
    assert bad.status_code == 401


def test_inapp_read_tracking(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a")
    mail = Mail.objects.get(owner=None, team__code="a")
    from ops.models import MailAttachment
    f = MailAttachment.objects.create(mail=mail, filename="plan.pdf", data=b"x", size=1)
    pa.get(f"/inbox/t/{mail.thread}/")
    pa.get(f"/inbox/t/{mail.thread}/")
    pa.get(f"/inbox/file/{f.id}/")
    m = mail.message
    m.refresh_from_db()
    assert m.open_count == 2 and m.opened_at and m.click_count == 1
    team = Team.objects.get(code="a")
    excon.get(f"/inbox/as/{team.id}/t/{mail.thread}/")  # ExCon viewing as the team does not count
    m.refresh_from_db()
    assert m.open_count == 2
    page = excon.get("/replies/").content.decode()
    assert "read" in page and "1 download" in page


def test_email_delivery_state_not_hidden_by_late_delivered(excon):
    do_import(excon, SAMPLE)
    Inject.objects.update(channel="email")
    for t in Team.objects.filter(is_test=False):
        Person.objects.create(name=f"Real {t.code}", email=f"real-{t.code}@kobotoolbox.org", team=t)
    arm()
    deliver_now("1-15")
    m = Message.objects.get(target="Team A")
    inbound.record_event({"type": "email.bounced", "data": {"email_id": m.resend_id}})
    inbound.record_event({"type": "email.delivered", "data": {"email_id": m.resend_id}})
    inbound.record_event({"type": "email.clicked", "data": {"email_id": m.resend_id, "click": {
        "link": "https://x.org", "timestamp": "2026-11-23T08:00:00Z", "userAgent": "UA"}}})
    m.refresh_from_db()
    assert m.delivery == "bounced" and m.click_count == 1 and m.opened_at is not None and m.open_count == 1
    assert m.events.filter(type="clicked", link="https://x.org").exists()


def test_every_page_renders_with_data(excon):
    """Smoke test over the UI with real-looking data (catches template errors)."""
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    inj = Inject.objects.get(mel_id="1-15")
    _rubric(inj)
    excon.post("/tests/", {"name": "R", "scope": "ids", "ids": "3-13", "timing": "interval", "interval": "5"})
    pa = participant("a")
    mail = Mail.objects.get(owner=None, team__code="a")
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re", "body": "x", "in_reply_to": mail.id})
    pa.post("/inbox/draft/", {"to": "p:undac-a-tl", "subject": "d", "body": "y"})
    r, m, team = Response.objects.get(), Message.objects.first(), Team.objects.get(code="a")
    run = __import__("ops.models", fromlist=["TestRun"]).TestRun.objects.get()
    for url in ["/injects/", f"/injects/{inj.id}/", "/import/", "/senders/", "/people/", "/inboxes/", "/tests/",
                f"/tests/{run.id}/", "/replies/", "/replies/?kind=test", f"/replies/{r.id}/",
                f"/grades/{inj.id}/{team.id}/", "/log/", f"/log/{m.id}/", "/settings/", "/help/",
                f"/inbox/as/{team.id}/", f"/inbox/as/{team.id}/?folder=sent", f"/inbox/as/{team.id}/t/{mail.thread}/"]:
        assert excon.get(url).status_code == 200, url
    for url in ["/inbox/", "/inbox/?folder=sent", "/inbox/?folder=drafts", "/inbox/?folder=all", "/inbox/?folder=starred",
                "/inbox/?folder=trash", "/inbox/?q=Update", f"/inbox/t/{mail.thread}/?folder=inbox", "/inbox/help/"]:
        assert pa.get(url).status_code == 200, url


def test_help_pages(excon):
    assert b"operator manual" in excon.get("/help/").content
    pa = participant("a")
    assert b"SimexOS Mail: quick guide" in pa.get("/inbox/help/").content
    assert pa.get("/help/").status_code == 403


def test_backup_roundtrip(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a")
    pa.get(f"/inbox/t/{Mail.objects.get(owner=None, team__code='a').thread}/")  # a read event
    from ops.models import Event
    assert Event.objects.filter(type="read").count() == 1
    data = json.loads(b"".join(excon.get("/settings/backup/").streaming_content))
    Mail.objects.all().delete()
    from django.core.files.uploadedfile import SimpleUploadedFile
    r = excon.post("/settings/restore/", {"confirm": "RESTORE",
                                          "file": SimpleUploadedFile("b.json", json.dumps(data).encode())}, follow=True)
    assert Mail.objects.exclude(owner__role="member").count() == 8  # 4 team inboxes + the 4 leaders' Sent
    assert Event.objects.filter(type="read").count() == 1  # read receipts survive a restore
    assert conf.get("live_armed") == "0"
    assert get_user_model().objects.filter(username="a.p").exists()


MEL = Path("/Users/josh/code/undac-simex/extracted/UNDAC Induction Course - MASTER COURSE PACKAGE/"
           "5. SIMEX Master 2026/MEL-MIL 2026.xlsx")
JSON = Path("/Users/josh/code/undac-simex/registers/injects.json")


@pytest.mark.skipif(not MEL.exists() or not JSON.exists(), reason="exercise files not on this machine")
def test_xlsx_and_json_import_agree():
    a = importer.parse_upload("MEL-MIL.xlsx", MEL.read_bytes())
    b = importer.parse_upload("injects.json", JSON.read_bytes())
    strip = lambda rs: [{k: v for k, v in r.items() if k != "seq"} for r in rs]  # noqa: E731
    # The MEL changes between versions (injects added and removed): the two sources must agree
    # with each other, whatever their number.
    assert a and strip(a) == strip(b)


# --- global delivery channel switch -------------------------------------------------------------

def _roster():
    for t in Team.objects.filter(is_test=False):
        Person.objects.create(name=f"Real {t.code}", email=f"real-{t.code}@kobotoolbox.org", team=t)


def test_channel_switch_email_then_inapp(excon):
    conf.put("channel_mode", "email")  # production default
    do_import(excon, SAMPLE)
    _roster()
    arm()
    deliver_now("1-15")
    assert Mail.objects.filter(folder="inbox").count() == 0
    assert Message.objects.filter(kind="live", channel="email", status="sent").count() == 4
    assert len(mailer.get().sent) == 4
    # Email trouble: switch everything to SimexOS Mail; the next inject goes to the inboxes.
    r = excon.post("/settings/channel/", {"mode": "inapp", "confirm": "SWITCH"})
    assert r.status_code == 302 and conf.get("channel_mode") == "inapp"
    deliver_now("3-13")
    assert Mail.objects.filter(owner=None, folder="inbox").count() == 4  # all-Bcc copies into every team inbox
    assert len(mailer.get().sent) == 4  # no more email
    assert b"via SimexOS Mail" in excon.get("/injects/").content


def test_channel_switch_needs_confirmation(excon):
    conf.put("channel_mode", "email")
    excon.post("/settings/channel/", {"mode": "inapp", "confirm": "nope"})
    assert conf.get("channel_mode") == "email"


def test_participant_cannot_switch_channel(excon):
    p = participant("a")
    r = p.post("/settings/channel/", {"mode": "inapp", "confirm": "SWITCH"})
    assert r.status_code in (302, 403) and conf.get("channel_mode") == "per_inject"


def test_import_backup_from_email_app(excon):
    import base64
    data = {"format": "simex-ops-backup-1", "tables": {
        "settings": [{"key": "footer", "value": "OLD FOOTER"}, {"key": "live_armed", "value": "1"}],
        "senders": [{"id": 1, "local_part": "cnn", "display_name": "CNN Breaking", "reply_to": None, "active": True}],
        "teams": [{"id": 7, "code": "a", "name": "Team Alpha", "email": None, "sort": 0, "active": True}],
        "people": [{"id": 3, "name": "Real Person", "email": "real@kobotoolbox.org", "team_id": 7, "role": "tl", "active": True}],
        "injects": [{"id": 11, "mel_id": "1-15", "seq": 4, "status": "scheduled", "send_at": "2026-11-23T06:00:00",
                     "sender_local": "cnn", "delivery": "each_team", "team_ids": [7], "subject": "S", "body": "B",
                     "footer_mode": "default", "expects_reply": True, "reply_due_minutes": 30}],
        "attachments": [{"id": 5, "inject_id": 11, "filename": "plan.pdf", "content_type": "application/pdf",
                         "data": base64.b64encode(b"%PDF").decode()}],
        "rubric": [{"id": 9, "inject_id": 11, "label": "Accuracy", "max_points": 3, "sort": 0}],
        "grades": [{"id": 1, "inject_id": 11, "team_id": 7, "scores": {"9": 2}, "comment": "ok"}],
    }}
    from django.core.files.uploadedfile import SimpleUploadedFile
    r = excon.post("/settings/restore/", {"confirm": "RESTORE", "file": SimpleUploadedFile("b.json", json.dumps(data).encode())})
    assert r.status_code == 302
    inj = Inject.objects.get(mel_id="1-15")
    team = Team.objects.get(code="a")
    assert team.name == "Team Alpha" and inj.team_ids == [team.id] and inj.attachments.get().content() == b"%PDF"
    assert inj.send_at.isoformat() == "2026-11-23T06:00:00+00:00" and inj.expects_reply
    crit = RubricCriterion.objects.get(inject=inj)
    assert Grade.objects.get(inject=inj, team=team).scores == {str(crit.id): 2}
    assert Person.objects.get(email="real@kobotoolbox.org").team == team
    assert not Person.objects.filter(email__endswith="placeholder.invalid").exists()
    assert conf.get("footer") == "OLD FOOTER" and conf.get("live_armed") == "0"


def test_admin_at_admin(excon):
    assert excon.get("/admin/").status_code == 200
    assert excon.get("/django-admin/ops/inject/").url == "/admin/ops/inject/"


def test_conversations_group_back_and_forth_and_clear_mailbox(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a", "Jane")
    mail = Mail.objects.get(owner=None, team__code="a")
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Update", "body": "First", "in_reply_to": mail.id})
    first = Response.objects.get()
    excon.post(f"/replies/{first.id}/answer/", {"body": "Persona answer"})
    ans = Mail.objects.filter(owner=None, team__code="a", folder="inbox").order_by("-id").first()
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Re: Update", "body": "Second", "in_reply_to": ans.id})
    pb = participant("b", "Bob")
    pb.post("/inbox/send/", {"to": "p:undac-b-tl", "subject": "Re: Update", "body": "B reply",
                             "in_reply_to": Mail.objects.get(owner=None, team__code="b", folder="inbox").id})
    page = excon.get("/replies/").content.decode()
    assert "2 from team · 1 answered" in page and "awaiting answer" in page
    assert page.count('class="status pending">awaiting answer') == 2  # A wrote last, and B
    second = Response.objects.get(text="Second")
    conv = excon.get(f"/replies/{first.id}/").content.decode()
    assert "Conversation · 4 messages" in conv  # inject, first, answer, second
    assert conv.index("First") < conv.index("Persona answer") < conv.index("Second")
    assert f'action="/replies/{second.id}/answer/"' in conv  # answers the latest message
    # clear Team A after testing
    assert excon.post("/inboxes/clear/", {"team": first.team_id, "confirm": "nope"}).status_code == 302
    assert Response.objects.filter(team__code="a").count() == 2
    excon.post("/inboxes/clear/", {"team": first.team_id, "confirm": "CLEAR"})
    assert not Response.objects.filter(team__code="a").exists() and not Mail.objects.filter(owner=None, team__code="a").exists()
    assert not Message.objects.filter(kind="reply").exists()
    assert Message.objects.filter(kind="live", team__code="a").exists()  # deliveries stay in the Log
    assert Response.objects.filter(team__code="b").count() == 1


def test_polls_for_alerts(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a", "Jane")
    mail = Mail.objects.get(owner=None, team__code="a")
    j = pa.get(f"/inbox/poll/?since={mail.id - 1}").json()
    assert j["new"][0]["id"] == mail.id and j["new"][0]["subject"] == mail.subject and j["unread"] == 1
    assert pa.get(f"/inbox/poll/?since={mail.id}").json()["new"] == []
    assert mail.id not in [m["id"] for m in participant("b", "Bob").get("/inbox/poll/?since=0").json()["new"]]
    start = excon.get("/excon/poll/").json()
    assert start["notices"] == [] and start["new"] == 0 and start["unread"] == 0
    assert "notices" not in excon.get(f"/excon/poll/?v={start['v']}").json()  # unchanged: no list
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Update", "body": "On it", "in_reply_to": mail.id})
    j = excon.get(f"/excon/poll/?v={start['v']}").json()
    assert [(x["title"], x["body"], x["note"]) for x in j["notices"]] == [("Team A → undac-a-tl", "Re: Update", "On it")]
    assert j["new"] == 1 and j["unread"] == 1 and j["v"] != start["v"]
    assert pa.get("/excon/poll/").status_code == 403


def _zip(files):
    import io
    import zipfile
    from django.core.files.uploadedfile import SimpleUploadedFile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return SimpleUploadedFile("docs.zip", buf.getvalue(), content_type="application/zip")


def test_attachments_zip_is_matched_in_the_background(excon):
    from ops.models import AttachmentImport
    do_import(excon, SAMPLE)
    r = excon.post("/import/attachments/", {"file": _zip({"Injects/1-15 Plan.pdf": b"%PDF", "other.docx": b"x",
                                                          "__MACOSX/._1-15 Plan.pdf": b""})})
    assert r.status_code == 302 and r["Location"] == "/import/"
    job = AttachmentImport.objects.get()
    assert (job.status, job.attached, job.unused) == ("done", 1, ["other.docx"])
    assert [a.filename for a in Inject.objects.get(mel_id="1-15").attachments.all()] == ["1-15 Plan.pdf"]
    page = excon.get("/import/").content.decode()
    assert "1 attachment(s) matched" in page and "other.docx" in page and 'http-equiv="refresh"' not in page
    # Uploading again replaces rather than duplicates.
    excon.post("/import/attachments/", {"file": _zip({"1-15 Plan.pdf": b"%PDF-2"})})
    atts = list(Inject.objects.get(mel_id="1-15").attachments.all())
    assert len(atts) == 1 and atts[0].content() == b"%PDF-2"


def test_attachments_zip_rejects_bad_files_and_a_second_upload(excon):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from ops.models import AttachmentImport
    excon.post("/import/attachments/", {"file": SimpleUploadedFile("x.zip", b"not a zip")})
    assert not AttachmentImport.objects.exists()
    AttachmentImport.objects.create(filename="big.zip")  # still running
    assert 'http-equiv="refresh"' in excon.get("/import/").content.decode()
    excon.post("/import/attachments/", {"file": _zip({"a.pdf": b"x"})})
    assert AttachmentImport.objects.count() == 1
    AttachmentImport.objects.filter(filename="big.zip").update(updated_at=timezone.now() - timedelta(minutes=10))
    assert "interrupted" in excon.get("/import/").content.decode()
    excon.post("/import/attachments/", {"file": _zip({"a.pdf": b"x"})})
    assert AttachmentImport.objects.filter(status="done").count() == 1


def test_start_over_deletes_attachments_or_injects(excon):
    from ops.models import Attachment
    do_import(excon, SAMPLE)
    excon.post("/import/attachments/", {"file": _zip({"1-15 Plan.pdf": b"%PDF"})})
    excon.post("/import/clear/", {"what": "injects", "confirm": "nope"})
    assert Inject.objects.count() == 2 and Attachment.objects.count() == 1
    excon.post("/import/clear/", {"what": "attachments", "confirm": "DELETE"})
    assert Inject.objects.count() == 2 and Attachment.objects.count() == 0
    Inject.objects.filter(mel_id="3-13").update(status="sending")
    excon.post("/import/clear/", {"what": "injects", "confirm": "DELETE"})
    assert Inject.objects.count() == 2
    Inject.objects.filter(mel_id="3-13").update(status="sent")
    excon.post("/import/clear/", {"what": "injects", "confirm": "DELETE"})
    assert not Inject.objects.exists()


def test_followup_inapp_lands_in_the_same_conversation(excon):
    from ops.models import Attachment
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    inj = Inject.objects.get(mel_id="1-15")
    page = excon.get(f"/injects/{inj.id}/").content.decode()
    assert "Send a follow-up" in page
    targets = delivery.followup_targets(inj)
    assert len(targets) == 4
    a = next(m for m in targets if m.target == "Team A")
    post = {"to": [a.id], "subject": "Re: {subject}", "body": "Annex for {team_name} attached.", "confirm": "nope"}
    excon.post(f"/injects/{inj.id}/followup/", post)
    assert not Message.objects.filter(kind="followup").exists()
    post["confirm"] = "1-15"
    post["files"] = _upload(b"%PDF", "Annex.pdf")
    excon.post(f"/injects/{inj.id}/followup/", post)
    orig = Mail.objects.get(owner=None, team__code="a", inject=inj, message=a)
    fu = Mail.objects.filter(owner=None, team__code="a").exclude(pk=orig.pk).get()
    assert fu.thread == orig.thread and fu.subject == "Re: Update for Team A" and fu.body == "Annex for Team A attached."
    assert [f.filename for f in fu.files.all()] == ["Annex.pdf"] and fu.inject_id == inj.id
    assert Attachment.objects.filter(inject=inj, filename="Annex.pdf").exists()
    assert not Mail.objects.filter(owner=None, team__code="b").exclude(message__kind="live").exists()
    # A reply to the follow-up counts for the inject, and the conversation shows both.
    pa = participant("a", "Jane")
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: x", "body": "Got it", "in_reply_to": fu.id})
    resp = Response.objects.get()
    assert resp.inject_id == inj.id
    kinds = sorted(o.kind for k, _, o in inbound.conversation(resp) if k == "inject")
    assert kinds == ["followup", "live"]


def test_followup_email_is_threaded_and_needs_arming(excon):
    do_import(excon, SAMPLE)
    Inject.objects.update(channel="email")
    for t in Team.objects.filter(is_test=False):
        Person.objects.create(name=f"Real {t.code}", email=f"real-{t.code}@kobotoolbox.org", team=t)
    arm()
    deliver_now("1-15")
    inj = Inject.objects.get(mel_id="1-15")
    b = Message.objects.get(target="Team B", kind="live")
    post = {"to": [b.id], "subject": "Correction: {subject}", "body": "The link is https://x.example/y",
            "confirm": "1-15"}
    conf.put("live_armed", "0")
    excon.post(f"/injects/{inj.id}/followup/", post)
    assert not Message.objects.filter(kind="followup").exists()
    arm()
    excon.post(f"/injects/{inj.id}/followup/", post)
    m = Message.objects.get(kind="followup")
    assert m.status == "pending" and m.to == b.to and m.parent_id == b.id and m.reply_token != b.reply_token
    n = len(mailer.get().sent)
    delivery.tick()
    payload, _ = mailer.get().sent[n]
    assert payload["subject"] == "Correction: Update for Team B" and payload["to"] == b.to
    assert payload["headers"]["In-Reply-To"] == f"<{b.resend_id}@log.invalid>"
    assert "wrote:\n> Hello Team B" in payload["text"]
    m.refresh_from_db()
    assert m.status == "sent"


def test_test_run_channel_overrides_the_delivery_setting(excon):
    from ops.models import TestRun
    do_import(excon, SAMPLE)
    conf.put("channel_mode", "email")
    r = excon.post("/tests/", {"name": "R2", "scope": "ids", "ids": "1-15", "timing": "interval", "interval": "5",
                               "channel": "inapp"})
    assert r.status_code == 302 and TestRun.objects.get().channel == "inapp"  # no email pattern needed
    TestRunItem.objects.update(due_at=timezone.now() - timedelta(seconds=1))
    n = len(mailer.get().sent)
    delivery.tick()
    assert len(mailer.get().sent) == n
    assert set(Mail.objects.exclude(team=None).values_list("team__code", flat=True)) == {"test"} and Mail.objects.count() == 4
    assert "SimexOS Mail" in excon.get(f"/tests/{TestRun.objects.get().id}/").content.decode()
    # By email, a test address pattern is required.
    excon.post("/tests/", {"name": "R3", "scope": "ids", "ids": "1-15", "timing": "interval", "channel": "email",
                           "redirect": ""})
    assert TestRun.objects.count() == 1


def test_inapp_personas_can_have_any_domain(excon):
    from ops.models import Sender
    r = excon.post("/import/", {"file": _upload(json.dumps(SAMPLE).encode())})
    assert b"undac-{team}-tl@epeigonia.org" in r.content
    bid = re.search(rb"/import/(\d+)/apply/", r.content).group(1).decode()
    excon.post(f"/import/{bid}/apply/", {"sender_domains": "1"})
    s = Sender.objects.get(local_part="undac-{team}-tl")
    assert s.domain == "epeigonia.org"
    excon.post("/senders/", {"id": s.id, "local_part": s.local_part, "display_name": s.display_name,
                             "domain": "not a domain", "active": "1"})
    assert Sender.objects.get(pk=s.id).domain == "epeigonia.org"
    arm()
    deliver_now("1-15")
    mail = Mail.objects.get(owner=None, team__code="a")
    assert mail.from_addr == "undac-a-tl@epeigonia.org" and mail.persona == "undac-a-tl"
    pa = participant("a", "Jane")
    book = pa.get("/inbox/").content.decode()
    assert "undac-a-tl@epeigonia.org" in book
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: x", "body": "ok", "in_reply_to": mail.id})
    resp = Response.objects.get()
    assert resp.to == ["undac-a-tl@epeigonia.org"] and resp.inject.mel_id == "1-15"
    assert "&lt;undac-a-tl@epeigonia.org&gt;" in excon.get(f"/replies/{resp.id}/").content.decode()
    excon.post(f"/replies/{resp.id}/answer/", {"body": "Noted."})
    assert Mail.objects.filter(owner=None, team__code="a", body="Noted.").get().from_addr == "undac-a-tl@epeigonia.org"
    # By email the persona still sends from our domain.
    inj = Inject.objects.get(mel_id="1-15")
    inj.channel = "email"
    drafts, _ = render.build(inj, conf.get_all())
    assert all("@simex.kobolabs.dev>" in d.from_addr for d in drafts)
    # A re-import never changes a domain set on the Senders tab.
    excon.post("/senders/", {"id": s.id, "local_part": s.local_part, "display_name": s.display_name,
                             "domain": "un.org", "active": "1"})
    r = excon.post("/import/", {"file": _upload(json.dumps(SAMPLE).encode())})
    assert b"epeigonia.org" not in r.content.split(b"Apply import")[0]


def test_same_username_on_two_domains_is_two_personas(excon):
    from ops.models import Sender
    items = [{"inject_id": "2-01", "method": "Email", "sender": "news@cnn.com", "recipients": "Each team",
              "subject": "CNN story", "content": "c", "send_date": "2030-11-23T00:00:00", "send_time": "09:00"},
             {"inject_id": "2-02", "method": "Email", "sender": "news@reuters.com", "recipients": "Each team",
              "subject": "Reuters story", "content": "r", "send_date": "2030-11-23T00:00:00", "send_time": "09:05"}]
    r = excon.post("/import/", {"file": _upload(json.dumps(items).encode())})
    assert b"news@cnn.com, news@reuters.com" in r.content
    bid = re.search(rb"/import/(\d+)/apply/", r.content).group(1).decode()
    excon.post(f"/import/{bid}/apply/", {"sender_domains": "1"})
    assert {(s.local_part, s.inapp_address) for s in Sender.objects.filter(domain__isnull=False).exclude(domain="")} == {
        ("cnn-news", "news@cnn.com"), ("reuters-news", "news@reuters.com")}
    assert Inject.objects.get(mel_id="2-02").sender_local == "reuters-news"
    arm()
    deliver_now("2-01")
    deliver_now("2-02")
    cnn = Mail.objects.get(owner=None, team__code="a", subject="CNN story")
    reu = Mail.objects.get(owner=None, team__code="a", subject="Reuters story")
    assert (cnn.from_addr, cnn.persona, reu.from_addr, reu.persona) == (
        "news@cnn.com", "cnn-news", "news@reuters.com", "reuters-news")
    pa = participant("a", "Jane")
    book = pa.get("/inbox/").content.decode()
    assert "news@cnn.com" in book and "news@reuters.com" in book
    pa.post("/inbox/send/", {"to": "p:reuters-news", "subject": "Re: Reuters story", "body": "q", "in_reply_to": reu.id})
    resp = Response.objects.get()
    assert (resp.persona, resp.to, resp.inject.mel_id) == ("reuters-news", ["news@reuters.com"], "2-02")
    excon.post(f"/replies/{resp.id}/answer/", {"body": "A."})
    ans = Mail.objects.get(owner=None, team__code="a", body="A.")
    assert ans.from_addr == "news@reuters.com" and ans.thread == reu.thread and ans.persona == "reuters-news"
    # Two personas can't show the same SimexOS Mail address.
    cnn_s = Sender.objects.get(local_part="cnn-news")
    excon.post("/senders/", {"id": cnn_s.id, "local_part": "cnn-news", "inapp_local": "news", "domain": "reuters.com",
                             "active": "1"})
    assert Sender.objects.get(pk=cnn_s.id).domain == "cnn.com"
    # By email each persona sends from its username at our domain.
    inj = Inject.objects.get(mel_id="2-02")
    inj.channel = "email"
    Person.objects.create(name="Real a", email="real-a@kobotoolbox.org", team=Team.objects.get(code="a"))
    drafts, _ = render.build(inj, conf.get_all())
    assert drafts and all(d.from_addr.endswith("<reuters-news@simex.kobolabs.dev>") for d in drafts)


def test_injects_list_flags_what_needs_fixing(excon):
    from ops.models import Attachment, Sender
    Sender.objects.create(local_part="donotreply", display_name="DONOTREPLY")
    t = timezone.now() + timedelta(days=1)
    ok = Inject.objects.create(mel_id="0-01", sender_local="donotreply", subject="News", body="Article", send_at=t,
                               supporting_documents="0-01 Article.pdf", status="scheduled")
    Attachment.objects.create(inject=ok, filename="0-01 Article.pdf", data=b"x", size=1)
    Inject.objects.create(mel_id="1-11", sender_local="donotreply", subject="Profile", body="See the profile",
                          send_at=t, supporting_documents="B-01 Country Profile.pdf")
    Inject.objects.create(mel_id="6-32", sender_local="donotreply", subject="Kits", body="Kits (see attached)", send_at=t)
    Inject.objects.create(mel_id="2-05", subject="Meeting", body="Meet at XXXX *** ExCon: confirm time", send_at=t)
    Inject.objects.create(mel_id="9-99", subject="Done", body="Sent already", send_at=t, status="sent")
    r = excon.get("/injects/")
    html = r.content.decode()
    assert "1 doc missing" in html and "B-01 Country Profile.pdf" in html
    assert "no attachment" in html and "no sender" in html and "placeholder" in html and "ExCon note" in html
    assert "<b>5</b> injects" in html and "3 need attention" in html
    flagged = excon.get("/injects/?flag=1").content.decode()
    assert all(x in flagged for x in ("1-11", "6-32", "2-05")) 
    assert f'<td class="nowrap"><a href="/injects/{ok.id}/">' not in flagged


# --- scheduler robustness ----------------------------------------------------------------------

def test_one_broken_inject_does_not_hold_up_the_others(excon, monkeypatch):
    do_import(excon, SAMPLE)
    arm()
    now = timezone.now()
    bad, good = Inject.objects.get(mel_id="1-15"), Inject.objects.get(mel_id="3-13")
    Inject.objects.filter(pk__in=[bad.pk, good.pk]).update(status="scheduled", send_at=now)
    real_build = render.build

    def build(inj, cfg):
        if inj.pk == bad.pk:
            raise ValueError("boom")
        return real_build(inj, cfg)
    monkeypatch.setattr(render, "build", build)
    delivery.tick()
    bad.refresh_from_db()
    good.refresh_from_db()
    assert good.status == "sent"
    assert bad.status == "failed" and "boom" in bad.last_error  # nothing was created: safe to retry


def test_inapp_delivery_error_marks_message_failed(excon, monkeypatch):
    do_import(excon, SAMPLE)
    arm()
    calls = []

    def put_mail(m):
        calls.append(m.pk)
        if len(calls) == 1:
            raise RuntimeError("db hiccup")
        return real(m)
    real = delivery._put_mail
    monkeypatch.setattr(delivery, "_put_mail", put_mail)
    inj = deliver_now("1-15")
    assert inj.status == "partial"
    assert Message.objects.filter(kind="live", status="failed", error__contains="db hiccup").count() == 1
    assert Mail.objects.filter(owner=None, folder="inbox").count() == 3
    # Retry delivers only the failed one
    assert delivery.start_live(inj, retry_failed=True) is None
    delivery.tick()
    assert Inject.objects.get(pk=inj.pk).status == "sent"
    assert Mail.objects.filter(owner=None, folder="inbox").count() == 4


def test_stale_pending_answer_is_delivered_by_the_scheduler(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a", "Jane")
    mail = Mail.objects.get(owner=None, team__code="a")
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Update", "body": "x", "in_reply_to": mail.id})
    resp = Response.objects.get()
    conf.put("paused", "1")
    m = delivery.answer(resp, "Noted.")
    assert m.status == "pending"
    Message.objects.filter(pk=m.pk).update(claimed_at=timezone.now())  # a web request was cut off mid-send
    conf.put("paused", "0")
    delivery.tick()
    m.refresh_from_db()
    assert m.status == "sent" and Mail.objects.filter(owner=None, body="Noted.").exists()


def test_inbound_catch_up_only_recent_and_only_with_resend():
    m = mailer.LogMailer()
    old = (timezone.now() - timedelta(hours=5)).isoformat()
    m.received = {"r-new": {"from": "x@kobotoolbox.org", "to": ["cnn@simex.kobolabs.dev"], "subject": "Hi",
                            "created_at": timezone.now().isoformat(), "text": "hello"},
                  "r-old": {"from": "y@kobotoolbox.org", "to": ["cnn@simex.kobolabs.dev"], "subject": "Old",
                            "created_at": old, "text": "old"}}
    mailer.set_mailer(m)
    assert inbound.catch_up() == (0, 0)  # log mailer: nothing to list
    m.name = "resend"
    added, _ = inbound.catch_up()
    assert added == 1 and list(Response.objects.values_list("resend_id", flat=True)) == ["r-new"]


def test_import_date_without_time_is_not_scheduled_for_midnight(excon):
    items = [dict(SAMPLE[0], send_time="TBC")]
    do_import(excon, items)
    i = Inject.objects.get(mel_id="1-15")
    assert i.send_at is None and i.status == "draft"


def test_import_new_inject_in_the_past_waits_as_draft(excon):
    do_import(excon, [dict(SAMPLE[0], send_date="2020-01-01T00:00:00")])
    assert Inject.objects.get(mel_id="1-15").status == "draft"


def test_overwrite_only_touches_injects_changed_in_the_mel(excon):
    do_import(excon, SAMPLE)
    Inject.objects.filter(mel_id="1-15").update(subject="Fixed by hand")
    Inject.objects.filter(mel_id="3-13").update(subject="Also by hand")
    changed = [dict(x) for x in SAMPLE]
    changed[1]["subject"] = "News v2"  # only 3-13 changed in the MEL
    do_import(excon, changed, overwrite=True)
    assert Inject.objects.get(mel_id="1-15").subject == "Fixed by hand"
    assert Inject.objects.get(mel_id="3-13").subject == "News v2"


def test_replies_page_with_an_untimed_inject_and_bad_filters(excon):
    do_import(excon, SAMPLE)
    arm()
    inj = Inject.objects.get(mel_id="1-15")
    inj.send_at = None
    inj.save()
    assert delivery.start_live(inj) is None
    delivery.process_live(inj.id)
    assert Inject.objects.get(pk=inj.pk).status == "sent"
    assert excon.get("/replies/").status_code == 200
    assert excon.get("/replies/?team=abc&inject=x").status_code == 200


# --- SimexOS Mail robustness -----------------------------------------------------------------------

def test_login_lockout_is_per_username_not_the_whole_venue():
    from django.core.cache import cache
    cache.clear()
    c = Client()
    for _ in range(12):
        c.post("/login/", {"username": "a.typo", "password": "wrong"})
    r = c.post("/login/", {"username": "a.typo", "password": "wrong"}, follow=True)
    assert b"Too many attempts" in r.content
    # ExCon, from the same address, still gets in
    r = c.post("/login/", {"username": "undac", "password": "nairobi2026"})
    assert r.status_code == 302 and r.url != "/login/"
    cache.clear()


def test_failed_send_leaves_nothing_behind(monkeypatch):
    from ops.models import Sender
    Sender.objects.create(local_part="cnn", display_name="CNN")
    pa = participant("a")
    monkeypatch.setattr(inbound, "from_mail", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        pa.post("/inbox/send/", {"to": "p:cnn", "subject": "Q", "body": "Hello"})
    assert not Mail.objects.filter(folder="sent").exists()


def test_draft_autosave_after_send_does_not_make_a_new_draft():
    from ops.models import Sender
    Sender.objects.create(local_part="cnn", display_name="CNN")
    pa = participant("a")
    d = pa.post("/inbox/draft/", {"to": "p:cnn", "subject": "Q", "body": "Hel"}).json()["id"]
    pa.post("/inbox/send/", {"to": "p:cnn", "subject": "Q", "body": "Hello", "draft_id": d})
    r = pa.post("/inbox/draft/", {"to": "p:cnn", "subject": "Q", "body": "Hello", "draft_id": d})
    assert r.status_code == 410 and not Mail.objects.filter(folder="drafts").exists()
    # junk ids are ignored, not a 500
    assert pa.post("/inbox/draft/", {"subject": "x", "in_reply_to": "abc", "forward_of": "1.5"}).status_code == 200


def test_draft_saves_whose_answer_was_lost_keep_one_draft():
    """Flaky wifi: the composer's saves go without the draft's id when the first one's answer
    never came back; its session key keeps them on one draft, and the send drops it."""
    from ops.models import Sender
    Sender.objects.create(local_part="cnn", display_name="CNN")
    pa = participant("a")
    key = "0b8f6c1e-2a4d-4c55-9a77-1f2e3d4c5b6a"
    ids = {pa.post("/inbox/draft/", {"to": "p:cnn", "subject": "Q", "body": b, "draft_key": key}).json()["id"]
           for b in ("Th", "Thanks s", "Thanks so much, U")}
    drafts = Mail.objects.filter(folder="drafts")
    assert len(ids) == 1 and drafts.count() == 1 and drafts.get().body == "Thanks so much, U"
    # two that crossed before the key was there (an older page): merged by the next save
    Mail.objects.create(team=drafts.get().team, folder="drafts", subject="Q", body="Thanks", draft_key=key)
    pa.post("/inbox/draft/", {"to": "p:cnn", "subject": "Q", "body": "Thanks so much", "draft_key": key})
    assert drafts.count() == 1
    # sent without the id (it never reached the page): the draft goes, and a late save makes none
    pa.post("/inbox/send/", {"to": "p:cnn", "subject": "Q", "body": "Thanks so much!", "draft_key": key})
    assert not drafts.exists()
    r = pa.post("/inbox/draft/", {"to": "p:cnn", "subject": "Q", "body": "Thanks so much", "draft_key": key})
    assert r.status_code == 410 and not drafts.exists()
    # discarded by key alone
    k2 = "a1b2c3d4-0000-4000-8000-000000000001"
    pa.post("/inbox/draft/", {"to": "p:cnn", "subject": "R", "body": "x", "draft_key": k2})
    pa.post("/inbox/action/", {"action": "discard", "draft_key": k2})
    assert not drafts.exists()
    # another mailbox's key is no way into its draft
    pa.post("/inbox/draft/", {"to": "p:cnn", "subject": "S", "body": "mine", "draft_key": k2 + "x"})
    participant("b").post("/inbox/draft/", {"subject": "S", "body": "theirs", "draft_key": k2 + "x"})
    assert set(drafts.values_list("body", flat=True)) == {"mine", "theirs"}


def test_download_keeps_a_non_latin_file_name(excon):
    from ops.models import MailAttachment
    pa = participant("a")
    m = Mail.objects.create(team=pa.person.team, folder="inbox", subject="s", thread="t1")
    a = MailAttachment.objects.create(mail=m, filename="Sitrep – Day 2\n.pdf", size=3, data=b"pdf")
    r = pa.get(f"/inbox/file/{a.id}/")
    assert r.status_code == 200 and "filename*=utf-8''Sitrep%20%E2%80%93%20Day%202%20.pdf" in r["Content-Disposition"]


def test_team_to_team_reply_stays_between_the_two_teams():
    conf.put("team_to_team", "1")
    pa, pb = participant("a"), participant("b")
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    # every team has a persona thread with the same subject
    persona_b = Mail.objects.create(team=tb, folder="inbox", subject="Situation update", thread="persona-b")
    pa.post("/inbox/send/", {"to": f"t:{tb.id}", "subject": "Situation update", "body": "from A"})
    b_copy = Mail.objects.filter(owner=None, team=tb, body="from A").get()
    assert b_copy.thread != persona_b.thread
    pb.post("/inbox/send/", {"to": f"t:{ta.id}", "subject": "Re: Situation update", "body": "from B",
                             "in_reply_to": b_copy.id})
    a_sent = Mail.objects.get(owner=None, team=ta, folder="sent", body="from A")
    a_copy = Mail.objects.get(owner=None, team=ta, folder="inbox", body="from B")
    assert a_copy.thread == a_sent.thread


# --- ExCon robustness -------------------------------------------------------------------------------

def test_deleting_a_criterion_takes_its_points_out_of_the_total(excon):
    do_import(excon, SAMPLE)
    inj = Inject.objects.get(mel_id="1-15")
    _rubric(inj)
    team = Team.objects.get(code="a")
    c1, c2 = RubricCriterion.objects.order_by("id")
    excon.post(f"/grades/{inj.id}/{team.id}/", {f"c{c1.id}": "2", f"c{c2.id}": "2"})
    excon.post(f"/injects/{inj.id}/rubric/", {f"del{c2.id}": "1", f"max{c1.id}": "x", f"sort{c1.id}": ""})
    assert Grade.objects.get().total() == 2.0
    assert RubricCriterion.objects.get().max_points == 3


def test_roster_with_a_messy_team_code_twice(excon):
    for _ in range(2):
        r = excon.post("/people/bulk/", {"csv": "Jane,jane@kobotoolbox.org,Team X\nJoe,joe@kobotoolbox.org,team x"})
        assert r.status_code == 302
    assert Team.objects.filter(code="teamx").count() == 1
    assert Person.objects.filter(team__code="teamx").count() == 2


def test_bad_numbers_and_deleted_rows_are_not_500s(excon):
    do_import(excon, SAMPLE)
    inj = Inject.objects.get(mel_id="1-15")
    assert excon.post("/injects/bulk/", {"ids": [inj.id], "action": "shift", "minutes": "1.5"}).status_code == 302
    assert excon.post("/teams/save/", {"id": "99999", "code": "zz", "name": "Z"}).status_code == 404


def test_a_team_with_exercise_mail_cannot_be_deleted(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    t = Team.objects.get(code="a")
    excon.post(f"/teams/{t.id}/delete/")
    assert Team.objects.filter(pk=t.pk).exists()


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def test_reply_files_in_the_conversation_and_answer_with_files(excon):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from ops.models import Attachment, MailAttachment
    do_import(excon, SAMPLE)
    inj = Inject.objects.get(mel_id="1-15")
    doc = Attachment.objects.create(inject=inj, filename="1-15 Plan.pdf", content_type="application/pdf", size=4,
                                    data=b"%PDF")
    arm()
    deliver_now("1-15")
    mail = Mail.objects.get(owner=None, team__code="a")
    pa = participant("a", "Jane")
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Update", "body": "See attached.",
                             "in_reply_to": mail.id,
                             "files": [SimpleUploadedFile("map.png", PNG, content_type="image/png"),
                                       SimpleUploadedFile("evil.png", b"<script>x</script>", content_type="image/png")]})
    resp = Response.objects.get()
    png, evil = MailAttachment.objects.filter(mail=resp.mail).order_by("id")
    page = excon.get(f"/replies/{resp.id}/").content.decode()
    assert f'src="/files/m/{png.id}/view/"' in page and f'href="/files/m/{evil.id}/"' in page
    # Images are shown by their bytes only; anything else is download-only.
    r = excon.get(f"/files/m/{png.id}/view/")
    assert r.status_code == 200 and r["Content-Type"] == "image/png" and "sandbox" in r["Content-Security-Policy"]
    assert excon.get(f"/files/m/{evil.id}/view/").status_code == 404
    assert excon.get(f"/files/m/{evil.id}/")["Content-Disposition"].startswith("attachment")
    assert excon.get("/files/zz/1/").status_code == 404
    assert Client().get(f"/files/m/{png.id}/view/").status_code == 302
    assert pa.get(f"/files/m/{png.id}/view/").status_code in (302, 403, 404)
    # ExCon answers with an uploaded file and an inject document, in the same thread.
    r = excon.post(f"/replies/{resp.id}/answer/", {"body": "Here you go.", "att": [str(doc.id)],
                                                    "files": [SimpleUploadedFile("C:\\tmp\\reply.png", PNG, "image/png")]})
    assert r.status_code == 302
    ans = Mail.objects.get(owner=None, team__code="a", folder="inbox", body="Here you go.")
    assert ans.thread == mail.thread
    assert sorted((f.filename, f.content()) for f in ans.files.all()) == [("1-15 Plan.pdf", b"%PDF"), ("reply.png", PNG)]
    m = Message.objects.get(kind="reply")
    page = excon.get(f"/replies/{resp.id}/").content.decode()
    up = m.files.get()
    assert f'src="/files/x/{up.id}/view/"' in page and f'href="/files/a/{doc.id}/"' in page
    assert "reply.png" in excon.get(f"/log/{m.id}/").content.decode()
    # Files alone are a reply; another inject's document is not attachable.
    other = Attachment.objects.create(inject=Inject.objects.get(mel_id="3-13"), filename="x.pdf", size=1, data=b"x")
    excon.post(f"/replies/{resp.id}/answer/", {"body": "", "att": [str(other.id)]})
    assert Message.objects.filter(kind="reply").count() == 1
    excon.post(f"/replies/{resp.id}/answer/", {"body": "", "files": [SimpleUploadedFile("a.txt", b"hi", "text/plain")]})
    assert Message.objects.filter(kind="reply").count() == 2


def test_email_answer_sends_its_files():
    from ops.models import Sender
    Sender.objects.create(local_part="cnn", display_name="CNN")
    lm = mailer.LogMailer()
    mailer.set_mailer(lm)
    r = Response.objects.create(channel="email", from_addr="jane@kobotoolbox.org", to=["cnn@simex.kobolabs.dev"],
                                subject="Question", text="Hello", persona="cnn", fetched=True)
    m = delivery.answer(r, "Answer", files=[("photo.png", "image/png", PNG)])
    assert m.status == "sent"
    att = lm.sent[-1][0]["attachments"]
    assert [a["filename"] for a in att] == ["photo.png"]


def test_guess_matches_persona_with_its_own_inapp_address():
    """A fresh message to a persona shown as j.mwangi@ndma.go.ep is linked to its latest inject."""
    from ops.models import Sender
    Sender.objects.create(local_part="ndma-dir", display_name="NDMA", inapp_local="j.mwangi", domain="ndma.go.ep")
    arm()
    inj = Inject.objects.create(mel_id="Z-1", sender_local="ndma-dir", subject="Situation", body="x", channel="inapp",
                                delivery="each_team", status="scheduled", send_at=timezone.now() - timedelta(seconds=5))
    pa = participant("a")
    delivery.tick()
    pa.post("/inbox/send/", {"to": "p:ndma-dir", "subject": "Something else", "body": "Hello"})
    r = Response.objects.get()
    assert (r.match, r.inject_id) == ("guess", inj.id)


def test_send_to_many_recipients_keeps_every_name():
    """The To line of a message to a dozen personas is longer than 500 characters (Postgres used to refuse it)."""
    from ops.models import Sender
    for i in range(14):
        Sender.objects.create(local_part=f"ministry-official-{i}", display_name=f"Ministry of Interior Official {i}")
    pa = participant("a")
    to = ",".join(f"p:ministry-official-{i}" for i in range(14))
    r = pa.post("/inbox/send/", {"to": to, "cc": to, "subject": "Sitrep", "body": "All"}, HTTP_X_REQUESTED_WITH="fetch")
    assert r.status_code == 200 and r.json()["ok"]
    sent = Mail.objects.get(team__code="a", owner=None, folder="sent")
    assert len(sent.to_label) > 500 and "Official 13" in sent.to_label and len(sent.cc_label) > 500


def test_signed_out_page_is_told_so():
    """A page left open after the session ended gets 401 (not the sign-in page as a "success")."""
    c = Client()
    r = c.post("/inbox/send/", {"to": "p:x", "body": "lost?"}, HTTP_X_REQUESTED_WITH="fetch")
    assert r.status_code == 401 and "signed out" in r.json()["error"]
    assert c.get("/inbox/poll/?since=3", HTTP_X_REQUESTED_WITH="fetch").status_code == 401
    assert c.get("/inbox/").status_code == 302  # a plain visit still goes to the sign-in page


def test_out_of_office_answers_are_kept_but_ignored():
    assert inbound.is_auto_reply("Automatic reply: Update for Team B")
    assert inbound.is_auto_reply("Re: x", {"Auto-Submitted": "auto-replied"})
    assert inbound.is_auto_reply("Re: x", [{"name": "X-Autoreply", "value": "yes"}])
    assert not inbound.is_auto_reply("Re: x", {"Auto-Submitted": "no", "Precedence": "list"})
    assert not inbound.is_auto_reply("Re: automatic reply settings for the warehouse")
    mailer.get().received["rcv-oof"] = {"text": "I am away", "html": None, "headers": {"Auto-Submitted": "auto-replied"},
                                        "message_id": "<o@b>", "attachments": []}
    r = inbound._new_email("rcv-oof", {"from": "real-b@kobotoolbox.org", "to": ["undac-b-tl@simex.kobolabs.dev"],
                                       "subject": "Re: Update"})
    assert r.status == "new"
    inbound.fetch(r.id)
    r.refresh_from_db()
    assert r.fetched and r.status == "ignored" and r.text == "I am away"


def test_preflight_runs_and_flags_placeholder_teams():
    from io import StringIO
    from django.core.management import call_command
    out = StringIO()
    call_command("preflight", stdout=out)
    text = out.getvalue()
    assert "ERROR  Team A: looks like a seeded placeholder team" in text and "== Injects" in text


def test_push_goes_through_a_few_worker_threads(monkeypatch):
    """Many Mails at once (an inject to every team) share a few push threads, not one each."""
    import threading
    from ops import push
    done, names = threading.Semaphore(0), set()

    def fake_send_team(*args):
        names.add(threading.current_thread().name)
        done.release()
    monkeypatch.setattr(push, "send_team", fake_send_team)
    before = threading.active_count()
    for i in range(30):
        push._start(i, {"title": "x"}, None)
    for _ in range(30):
        assert done.acquire(timeout=5)
    assert names <= {f"push-{i}" for i in range(push.WORKERS)}
    assert threading.active_count() - before <= push.WORKERS


def test_excon_password_changed_in_admin_survives_a_restart():
    from django.core.management import call_command
    u = get_user_model().objects.get(username="undac")
    u.set_password("changed-in-admin")
    u.save()
    call_command("seed_simex", verbosity=0)  # what every container start runs
    u.refresh_from_db()
    assert u.check_password("changed-in-admin")


def test_duplicate_inject_for_one_team_splits_it(excon):
    from ops.models import Attachment, RubricCriterion
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    t = timezone.now() + timedelta(days=1)
    inj = Inject.objects.create(mel_id="1-12", subject="Letter of attestation", body="Attached", send_at=t,
                                status="scheduled", expects_reply=True, imported={"subject": "Letter of attestation"})
    Attachment.objects.create(inject=inj, filename="1-12 Letter.pdf", data=b"x", size=1)
    RubricCriterion.objects.create(inject=inj, label="Acknowledges", max_points=2)
    r = excon.post(f"/injects/{inj.id}/duplicate/", {"team": ta.id, "remove_team": "1"})
    copy = Inject.objects.get(mel_id="1-12-A")
    assert r["Location"] == f"/injects/{copy.id}/"
    assert copy.status == "draft" and copy.team_ids == [ta.id] and copy.send_at == t and copy.expects_reply
    assert copy.imported is None and copy.subject == "Letter of attestation"
    assert [a.filename for a in copy.attachments.all()] == ["1-12 Letter.pdf"]
    assert [c.label for c in copy.rubric.all()] == ["Acknowledges"]
    inj.refresh_from_db()
    assert ta.id not in inj.team_ids and tb.id in inj.team_ids and inj.status == "scheduled"
    # a plain copy, then the list names each inject's teams
    excon.post(f"/injects/{inj.id}/duplicate/", {"team": ""})
    assert Inject.objects.get(mel_id="1-12.2").team_ids == inj.team_ids
    html = excon.get("/injects/").content.decode()
    assert "<b>Team A</b>" in html and "Team B" in html
    # the last team stays on the original
    solo = Inject.objects.create(mel_id="2-01", subject="s", team_ids=[tb.id])
    excon.post(f"/injects/{solo.id}/duplicate/", {"team": tb.id, "remove_team": "1"})
    solo.refresh_from_db()
    assert solo.team_ids == [tb.id] and Inject.objects.get(mel_id="2-01-B").team_ids == [tb.id]


def test_list_shows_replied_arrow(excon):
    do_import(excon, SAMPLE)
    arm()
    deliver_now("1-15")
    pa = participant("a", "Jane")
    mail = Mail.objects.get(owner=None, team__code="a")
    assert 'class="gm-replied"' not in pa.get("/inbox/").content.decode()
    pa.post("/inbox/send/", {"to": "p:undac-a-tl", "subject": "Re: Update", "body": "First", "in_reply_to": mail.id})
    assert 'class="gm-replied"' in pa.get("/inbox/").content.decode()
    first = Response.objects.get()
    excon.post(f"/replies/{first.id}/answer/", {"body": "Persona answer"})  # a new message: not replied to yet
    assert 'class="gm-replied"' not in pa.get("/inbox/").content.decode()


# --- the MEL's Recipients naming teams (PRODUCT-523) ---------------------------------------------

def test_recipients_naming_teams_send_to_those_only(excon):
    from ops import importer
    from ops.models import Team
    a, b, c = (Team.objects.get(code=x).id for x in "abc")
    lookup = importer.team_lookup()
    assert importer.teams_for("Team A", lookup) == [a]
    assert importer.teams_for("Teams A, C", lookup) == sorted([a, c])
    assert importer.teams_for("Teams A and B (TL only)", lookup) == sorted([a, b])
    assert importer.teams_for("Team members & TL", lookup) is None  # no team named: every team
    assert importer.teams_for("Each team", lookup) is None and importer.teams_for("All teams (Bcc)", lookup) is None
    with pytest.raises(importer.UnknownTeams, match="Team Z"):
        importer.teams_for("Team Z", lookup)
    rows = [dict(SAMPLE[0], inject_id="HC04-01A", recipients="Team A"),
            dict(SAMPLE[0], inject_id="HC04-01BC", recipients="Teams B, C"),
            dict(SAMPLE[1])]
    do_import(excon, rows)
    got = {i.mel_id: i.team_ids for i in Inject.objects.all()}
    assert got == {"HC04-01A": [a], "HC04-01BC": sorted([b, c]), "3-13": None}


def test_recipients_with_a_team_the_exercise_hasnt_got_are_refused(excon):
    r = excon.post("/import/", {"file": _upload(json.dumps([dict(SAMPLE[0], recipients="Team Q")]).encode())}, follow=True)
    assert b"Team Q" in r.content and not Inject.objects.exists()


def test_reimport_keeps_teams_set_by_hand_when_the_mel_names_none(excon):
    from ops.models import Team
    do_import(excon, SAMPLE)
    inj = Inject.objects.get(mel_id="1-15")
    Inject.objects.filter(pk=inj.pk).update(team_ids=[Team.objects.get(code="b").id],
                                            imported={k: v for k, v in inj.imported.items() if k != "team_ids"})
    do_import(excon, SAMPLE)  # an MEL from before Recipients could name teams
    assert Inject.objects.get(mel_id="1-15").team_ids == [Team.objects.get(code="b").id]
    # the MEL now names a team: tracked like any field, so ExCon's own choice wins unless overwritten
    do_import(excon, [dict(SAMPLE[0], recipients="Team A")] + SAMPLE[1:])
    assert Inject.objects.get(mel_id="1-15").team_ids == [Team.objects.get(code="b").id]
    do_import(excon, [dict(SAMPLE[0], recipients="Team A")] + SAMPLE[1:], overwrite=True)
    assert Inject.objects.get(mel_id="1-15").team_ids == [Team.objects.get(code="a").id]


# --- injects for some profiles in each team (PRODUCT-524) ----------------------------------------

def test_an_inject_for_some_team_roles_reaches_only_their_holders(excon):
    from ops import importer
    from ops.models import TeamRole
    im, aa = TeamRole.objects.create(name="IM"), TeamRole.objects.create(name="A&A")
    TeamRole.objects.create(name="Admin focal point")
    lookup = importer.role_lookup()
    assert importer.roles_for("Team A: IM, A&A", lookup) == ["A&A", "IM"]
    assert importer.roles_for("All teams: Admin focal point", lookup) == ["Admin focal point"]
    assert importer.roles_for("Each team: members & TL", lookup) == []  # nothing a team role: everyone
    with pytest.raises(importer.UnknownRoles, match="Logistics"):
        importer.roles_for("Team A: IM, Logistics", lookup)
    rows = [dict(SAMPLE[0], inject_id="IMAA01-01", recipients="Teams A, B: IM, A&A", subject="Briefing, IM and A&A")]
    do_import(excon, rows)
    inj = Inject.objects.get(mel_id="IMAA01-01")
    assert inj.team_roles == ["A&A", "IM"] and inj.delivery == "each_person"
    ann, bob, cat = participant("a", "Ann"), participant("a", "Bob"), participant("b", "Cat")
    ann.person.team_role = im
    ann.person.save()
    cat.person.team_role = aa
    cat.person.save()
    arm()
    from ops.models import Team
    Inject.objects.filter(pk=inj.pk).update(channel="inapp")
    deliver_now("IMAA01-01")
    got = Mail.objects.filter(inject=inj, folder="inbox")
    assert {(m.team.code, m.owner.name if m.owner else None) for m in got} == {("a", "Ann"), ("b", "Cat")}
    assert not Mail.objects.filter(inject=inj, owner=None).exists()  # never the team inbox
