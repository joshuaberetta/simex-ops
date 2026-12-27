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
