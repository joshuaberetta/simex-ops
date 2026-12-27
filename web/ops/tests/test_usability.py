"""The usability round of December 2026: what a page promises, checked."""
import json
import re
from pathlib import Path

import pytest
from django.contrib.auth.models import Group, User

from ops import learning
from ops.models import DriveFile, DriveFolder, Inject, LearningActivity, LearningObjective, Sender, Team, ThematicArea

CONTENT = Path(__file__).resolve().parent.parent / "demo" / "content"


@pytest.fixture
def excon(client, db):
    u = User.objects.create_user("ex", password="x")
    u.groups.add(Group.objects.get_or_create(name="excon")[0])
    client.force_login(u)
    return client


def test_the_inject_page_saves_typed_text_before_it_schedules_or_sends(excon):
    """Schedule, Send test and Send to participants are forms of their own: the page marks them to
    save the main form first (app.js), and what they then act on is the text just saved."""
    Sender.objects.create(local_part="press", display_name="Press")
    inj = Inject.objects.create(mel_id="1-01", subject="Old subject", body="Old text", seq=1, status="draft")
    html = excon.get(f"/injects/{inj.id}/").content.decode()
    main = re.search(r'<form method="post" action="/injects/%d/"[^>]*>' % inj.id, html).group(0)
    assert "data-keep" in main
    for action in ("status", "test", "send"):
        tag = re.search(r'<form method="post" action="/injects/%d/%s/"[^>]*>' % (inj.id, action), html)
        if tag:  # Send is shown only when live is armed
            assert "data-saves-first" in tag.group(0), action
    js = (Path(__file__).resolve().parent.parent / "static" / "ops" / "app.js").read_text()
    assert "data-saves-first" in js and "beforeunload" in js


def test_frozen_notes_keep_to_the_rules():
    """The demo's ready-made readings: no note on a mail marks it down for its subject line or for a
    greeting it has, every copy of one mail has the same note, and no flag contradicts its summary."""
    d = json.loads((CONTENT / "ai.json").read_text())
    notes = [r["fields"] for r in d["rows"] if r["model"] == "ops.mailreview"]
    assert notes
    for f in notes:
        text = (f["assessment"] + " " + " ".join(f["issues"])).lower()
        assert "subject" not in text, f["assessment"]
        assert "greeting" not in text, f["assessment"]
    by_text = {}
    for f in notes:
        by_text.setdefault(f["assessment"], set()).add(f["verdict"])
    assert all(len(v) == 1 for v in by_text.values())
    for r in d["rows"]:
        if r["model"] != "ops.replyanalysis":
            continue
        f = r["fields"]
        s = f["summary"].lower()
        if "wrong_recipient" in f["flags"]:
            assert "has not requested" not in s and "not ours" not in s
        if "no_action" in f["flags"]:
            assert not re.search(r"\b(confirms|commits|refers|sends)\b", s), s
    whole = json.dumps(d)
    for jargon in ("FIGURES", "p90 ", "(R5)", "(R26)", "16:00 MECA"):
        assert jargon not in whole, jargon


def test_a_deliverable_in_the_drive_but_not_linked_is_said_so(db):
    team = Team.objects.filter(is_test=False).first()
    area = ThematicArea.objects.create(name="Information management", code="INF")
    o = LearningObjective.objects.create(code="O1", title="Keep a 3W", area=area)
    act = LearningActivity.objects.create(code="3W", title="Who does what where", area=area, outputs=["3W"])
    act.objectives.set([o])
    folder = DriveFolder.objects.create(team=team, name="IM")
    DriveFile.objects.create(team=team, folder=folder, name="3W Kestrel Province.xlsx")
    DriveFile.objects.create(team=team, folder=folder, name="Notes.docx")
    row = learning.by_objective(team)[0]["activities"][0]
    assert row["products"] == [] and row["in_drive_not_linked"] == ["3W Kestrel Province.xlsx"]


def test_the_demo_shows_its_own_help_not_the_operator_manual(excon, settings):
    assert "operator manual" in excon.get("/help/").content.decode()
    settings.DEMO_MODE = True
    html = excon.get("/help/").content.decode()
    assert "a short guide to the demo" in html and "operator manual" not in html
    for name in ("MANUAL.md", "../../docs/MANUAL.md"):
        text = (Path(__file__).resolve().parent.parent.parent / "docs" / name).resolve().read_text()
        assert "`undac`" not in text


def test_a_refused_save_gives_the_typed_text_back(excon):
    Inject.objects.create(mel_id="1-02", subject="Other", body="x", seq=2, status="draft")
    inj = Inject.objects.create(mel_id="1-01", subject="Old subject", body="Old text", seq=1, status="draft")
    post = {"mel_id": "1-02", "subject": "Typed subject", "body": "Typed text", "send_at": "", "delivery": inj.delivery,
            "channel": inj.channel, "footer_mode": inj.footer_mode, "sender_local": inj.sender_local or ""}
    r = excon.post(f"/injects/{inj.id}/", post, follow=True)
    html = r.content.decode()
    assert "already exists" in html and "Typed subject" in html and "Typed text" in html
    inj.refresh_from_db()
    assert inj.subject == "Old subject"
    assert "Typed subject" not in excon.get(f"/injects/{inj.id}/").content.decode()  # once only
    # the save app.js makes before Schedule, Send test or Send: refused in words, saved quietly
    r = excon.post(f"/injects/{inj.id}/", post, HTTP_X_REQUESTED_WITH="fetch")
    assert r.status_code == 409 and "already exists" in r.content.decode()
    r = excon.post(f"/injects/{inj.id}/", {**post, "mel_id": "1-01"}, HTTP_X_REQUESTED_WITH="fetch")
    assert r.status_code == 204
    inj.refresh_from_db()
    assert inj.subject == "Typed subject" and inj.body == "Typed text"
    r = excon.post(f"/injects/{inj.id}/test/", {"address": "someone@example.org"}, follow=True)
    from ops.models import Message
    m = Message.objects.filter(inject=inj).order_by("-id").first()
    assert m and "Typed subject" in m.subject


# --- the second round (27 December): what was left of the list ------------------------------------

def test_a_drive_file_can_be_attached_to_a_mail(excon):
    """The composer's "From the Drive": the team's files as a list, and a file's bytes from the app
    itself (attach=1: a MailAction of its own, never a redirect to the file store). Teams never cross."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from ops.models import DriveFile, MailAction
    from ops.tests.test_leaders import leader
    from ops.tests.test_ops import participant
    pa, pb = participant("a"), participant("b")
    pa.post("/inbox/drive/act/", {"op": "upload", "next": "/inbox/drive/",
                                  "files": [SimpleUploadedFile("3W.xlsx", b"three w", content_type="application/pdf")]})
    f = DriveFile.objects.get()
    vid = f.current().id
    page = pa.get("/inbox/").content.decode()
    assert "data-drive-pick" in page and '"drive": "/inbox/drive"' in page
    got = pa.get("/inbox/drive/pick/").json()["files"]
    assert got == [{"v": vid, "name": "3W.xlsx", "size": 7, "product": False, "where": ""}]
    r = pa.get(f"/inbox/drive/v/{vid}/?attach=1")
    assert r.status_code == 200 and b"".join(r) == b"three w" if r.streaming else r.content == b"three w"
    assert MailAction.objects.filter(action="drive_attach", person=pa.person).count() == 1
    assert not MailAction.objects.filter(action="drive_download").exists()
    assert pb.get("/inbox/drive/pick/").json()["files"] == []
    assert pb.get(f"/inbox/drive/v/{vid}/?attach=1").status_code == 404
    assert f'data-dr-mail="{vid}"' in pa.get("/inbox/drive/").content.decode()  # "Send by mail" in the file's menu
    assert f'data-dr-mail="{vid}"' in pa.get(f"/inbox/drive/f/{f.id}/").content.decode()
    lead = leader("a")
    assert lead.get("/inbox/drive/pick/").json()["files"][0]["name"] == "3W.xlsx"


def test_an_answered_inject_counts_as_read_on_the_replies_page(excon):
    """The Replies page's read table and the Dashboard's funnel use one rule: an inject a team
    answered was read, whatever recorded the opening."""
    from django.utils import timezone

    from ops.models import Message, Response
    t = Team.objects.filter(is_test=False).first() or Team.objects.create(code="q", name="Team Q")
    inj = Inject.objects.create(mel_id="2-01", subject="Water", body="x", seq=2, status="sent", expects_reply=True)
    Message.objects.create(inject=inj, team=t, kind="live", status="sent", channel="inapp", subject="Water",
                           sent_at=timezone.now(), idem_key="u-1", from_addr="p@example.org")
    html = excon.get("/replies/").content.decode()
    assert "0 / 1" in html and ">unread" in html.replace("\n", "").replace(" ", "")
    Response.objects.create(team=t, inject=inj, kind="live", subject="Re: Water", text="ok", received_at=timezone.now(),
                            from_addr="a@example.org")
    html = excon.get("/replies/").content.decode()
    assert "1 / 1" in html and "answered" in html


def test_the_busy_hint_is_one_sentence():
    import inspect

    from ops import pacing
    src = inspect.getsource(pacing.flags)
    assert "Spread them out" not in src and "names" not in src.split("for iid")[0]


def test_people_rows_have_labels_and_delete_stands_apart(excon):
    from ops.models import Person
    t = Team.objects.filter(is_test=False).first() or Team.objects.create(code="q", name="Team Q")
    Person.objects.create(name="Ana Ruiz", team=t, role="member")
    html = excon.get("/people/").content.decode()
    for label in ("<span>Name</span>", "<span>Personal email</span>", "<span>Team</span>", "<span>Role</span>", " Active</label>"):
        assert label in html, label
    assert 'class="inline del"' in html
    Sender.objects.create(local_part="press", display_name="Press")
    html = excon.get("/senders/").content.decode()
    assert "<span>Username</span>" in html and " Active</label>" in html and 'class="inline del"' in html


def test_the_injects_list_marks_the_next_to_send_and_the_page_offers_senders_by_name(excon):
    from datetime import timedelta

    from django.utils import timezone
    Sender.objects.create(local_part="meca", display_name="Dr Talia Wren")
    now = timezone.now()
    Inject.objects.create(mel_id="3-01", subject="Sent", seq=1, status="sent", send_at=now - timedelta(hours=1))
    nxt = Inject.objects.create(mel_id="3-02", subject="Next", seq=2, status="scheduled", send_at=now + timedelta(hours=1),
                                sender_local="meca")
    Inject.objects.create(mel_id="3-03", subject="Later", seq=3, status="scheduled", send_at=now + timedelta(hours=2))
    html = excon.get("/injects/").content.decode()
    assert html.count('id="next"') == 1 and "next to send" in html
    row = html[html.index('id="next"'):]
    assert "3-02" in row[:600]
    page = excon.get(f"/injects/{nxt.id}/").content.decode()
    assert re.search(r'<option value="meca"[^>]* selected>Dr Talia Wren \(meca\)</option>', page)


# --- the retest of 27 December (N1 to N5) ---------------------------------------------------------

def test_a_refused_save_marks_the_form_changed_so_send_saves_first(excon):
    """N1: the text given back after a refused Save was never saved: the form says so (data-dirty),
    and app.js counts it as changed, so Send saves it first (and stops when that is refused)."""
    Sender.objects.create(local_part="press", display_name="Press")
    Inject.objects.create(mel_id="1-01", subject="Other", body="x", seq=1, status="draft")
    inj = Inject.objects.create(mel_id="1-02", subject="Old subject", body="Old text", seq=2, status="draft")
    r = excon.post(f"/injects/{inj.id}/", {"mel_id": "1-01", "subject": "New subject", "body": "New text"})
    assert r.status_code == 302
    html = excon.get(f"/injects/{inj.id}/").content.decode()
    main = re.search(r'<form method="post" action="/injects/%d/"[^>]*>' % inj.id, html).group(0)
    assert "data-dirty" in main and "New subject" in html
    inj.refresh_from_db()
    assert inj.subject == "Old subject"
    assert "data-dirty" not in excon.get(f"/injects/{inj.id}/").content.decode().split("<main")[1].split("</form>")[0]
    js = (Path(__file__).resolve().parent.parent / "static" / "ops" / "app.js").read_text()
    assert 'hasAttribute("data-dirty")' in js and "simex-given-back" in js and "simex-typed" in js


def test_a_reopened_desk_draft_says_which_persona_was_written_to(excon):
    """N2: a draft's own From may already be another persona, so the draft carries the persona the
    mail it answers was written to, and mail.js asks before sending as another."""
    from ops.models import Mail
    from ops.tests.test_desk import desk_client, setup, team_writes
    from ops.tests.test_ops import deliver_now, participant
    setup(excon)
    d = desk_client()
    deliver_now("3-13")
    ta = Team.objects.get(code="a")
    team_writes(participant("a"), ta)
    box = Mail.objects.get(team=None, folder="inbox")
    r = d.post("/inbox/desk/draft/", {"from": "p:cnn", "to": f"t:{ta.id}", "subject": "Re: News", "body": "Soon.",
                                      "in_reply_to": box.id, "draft_key": "abcd1234efgh"})
    did = r.json()["id"]
    got = d.get(f"/inbox/desk/draft/{did}/").json()
    assert got["from"] == "p:cnn" and got["wrote_to"] == "p:donotreply"
    js = (Path(__file__).resolve().parent.parent / "static" / "ops" / "mail.js").read_text()
    assert "d.wrote_to" in js and "wrote_to: this.wroteTo" in js


def test_no_table_or_money_slips(excon):
    """C1: a table wider than its place gets its own scroll (app.js). C5: no money in the demo."""
    js = (Path(__file__).resolve().parent.parent / "static" / "ops" / "app.js").read_text()
    assert 'w.className = "scroll auto"' in js
    for name in ("documents", "dashboard", "reports", "drafts", "npc", "npcs", "assistants"):
        t = (Path(__file__).resolve().parent.parent / "templates" / "ops" / f"{name}.html").read_text()
        for m in re.finditer(r"\$\{\{", t):
            before = t[:m.start()]
            assert before.rfind("{% if not demo_mode %}") > before.rfind("{% endif %}") or "cfg.assistant_daily_usd }}\" min" in t[m.start():m.start() + 200] \
                or "assistant_daily_usd" in t[m.start() - 80:m.start() + 80] or "r.cost" in t[m.start():m.start() + 40], (name, t[m.start() - 60:m.start() + 60])


def test_codes_are_shown_as_words_and_names(excon):
    """The fourth list (C4): the Log and Compose name people, teams and personas, never their keys;
    a report for a team never gives a persona's username; one persona per team reads as such."""
    from ops.models import Person
    from ops.templatetags import ops as tags
    from ops.views_excon import _sender_choices
    team = Team.objects.create(code="zq", name="Team A")
    p = Person.objects.create(name="Amina Okello", email="amina@example.org", team=team)
    Sender.objects.create(local_part="courier-press", display_name="Nell Okafor")
    Sender.objects.create(local_part="tl-{team}", display_name="{team_name} Team Leader")
    assert tags.target_words(f"m:{p.id}, p:courier-press, t:{team.id}, g:teams") == "Amina Okello, Nell Okafor, Team A, All teams"
    assert tags.target_words("someone@example.org") == "someone@example.org"
    assert tags.kind_word("followup") == "Follow-up" and tags.channel_word("inapp") == "SimexOS Mail"
    assert tags.no_username("Dr Talia Wren (meca-director)") == "Dr Talia Wren"
    assert tags.no_username("Dr Talia Wren (the director)") == "Dr Talia Wren (the director)"
    assert tags.method_word("F2F") == "Face to face"
    choices = {x.local_part: x.choice for x in _sender_choices()}
    assert choices["tl-{team}"] == "Each team's Team Leader" and choices["courier-press"] == "Nell Okafor (courier-press)"
    assert excon.get("/log/").status_code == 200 and excon.get("/compose/").status_code == 200


def test_the_sender_list_and_the_username_box_say_the_same(excon):
    """P3: the list carries each persona's name and SimexOS Mail address, and app.js keeps it in step
    with the box (no inline handler that only copies one way)."""
    Sender.objects.create(local_part="courier-press", display_name="Nell Okafor")
    inj = Inject.objects.create(mel_id="D1-01", seq=1, subject="S", body="B", sender_local="courier-press")
    page = excon.get(f"/injects/{inj.id}/").content.decode()
    assert "data-sender-pick" in page and 'data-name="Nell Okafor"' in page and "onchange=" not in page.split("data-sender-pick")[1][:200]
    js = (Path(__file__).resolve().parent.parent / "static/ops/app.js").read_text()
    assert "[data-sender-pick]" in js and "simex-given-back" in js
