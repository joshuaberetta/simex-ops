"""Recordings of calls, VTCs and meetings (ops/recordings.py, transcribe.py, views_recordings.py)."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from ops import ai, conf, recordings, report, reset, transcribe
from ops.models import Person, Recording, RolePlay, RolePlaySlot, Team
from ops.tests.test_ai import FakeClient
from ops.tests.test_ops import participant
from ops.tests.test_trainers import trainer

AUDIO = b"\x1aE\xdf\xa3" + b"0" * 2000  # a webm's first bytes


def reading(kw):
    return {"summary": "Team A asked the Governor for road access; he agreed to a convoy at noon.",
            "points": ["Road N1 closed"], "asks": ["Access to Marbel"], "commitments": ["Send a list of trucks"]}, "end_turn"


@pytest.fixture
def on():
    conf.put("recordings_enabled", "1")
    calls = []
    transcribe.set_client(lambda data, name, ctype, lang: calls.append(name) or {
        "text": "Good morning Governor. We need access to Marbel.", "segments": [{"start": 0, "end": 61.2, "text": "Good morning"}],
        "language": "en", "model": "fake"})
    ai.set_client(FakeClient(reading))
    conf.put("ai_enabled", "1")
    yield calls
    transcribe.set_client(None)


def role_player():
    u = get_user_model().objects.create_user("rp.one", password="pw")
    p = Person.objects.create(name="Ray Player", role="rp", user=u)
    c = Client()
    assert c.login(username="rp.one", password="pw")
    c.person = p
    return c


def sitting(player, team):
    play = RolePlay.objects.create(key="2-14", serial="2-14", title="Meeting the Governor", role="Governor", method="Phone",
                                   script="SECRET SCRIPT")
    play.players.add(player)
    s = RolePlaySlot.objects.create(play=play, start=timezone.now(), minutes=20)
    s.teams.add(team)
    return s


def test_a_role_player_records_a_sitting_and_excon_gets_the_transcript(excon, on):
    ta = Team.objects.get(code="a")
    rp = role_player()
    s = sitting(rp.person, ta)
    assert b"Record" in rp.get("/inbox/rp/").content
    page = rp.get(f"/inbox/rp/slot/{s.id}/record/")
    assert page.status_code == 200 and recordings.NOTICE.encode()[:30] in page.content
    url = f"/inbox/rp/slot/{s.id}/record/"
    # never without telling the team
    r = rp.post(url, {"team": ta.id, "audio": SimpleUploadedFile("a.webm", AUDIO, "audio/webm")})
    assert r.status_code == 400 and "told" in r.json()["error"]
    assert rp.post(url, {"team": ta.id, "consent": "1", "audio": SimpleUploadedFile("a.txt", b"x", "text/plain")}).status_code == 400
    r = rp.post(url, {"team": ta.id, "consent": "1", "title": "Governor call", "seconds": "61",
                      "audio": SimpleUploadedFile("a.webm", AUDIO, "audio/webm")})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    rec = Recording.objects.get()
    assert (rec.team, rec.slot, rec.kind, rec.person, rec.consent) == (ta, s, "call", rp.person, True)

    assert recordings.transcribe_tick() == 1 and on == ["a.webm"]
    rec.refresh_from_db()
    assert rec.status == "done" and "access to Marbel" in rec.transcript and rec.read_status == "queued"
    ai.tick()
    rec.refresh_from_db()
    assert rec.read_status == "done" and rec.commitments == ["Send a list of trucks"]

    # the recorder sees that it went, never what it says
    again = rp.get(url).content
    assert b"transcribed" in again and b"access to Marbel" not in again
    assert rp.get(f"/recordings/{rec.id}/").status_code in (302, 403)
    # ExCon reads, listens, corrects
    assert b"Governor call" in excon.get("/recordings/").content
    d = excon.get(f"/recordings/{rec.id}/")
    assert d.status_code == 200 and b"access to Marbel" in d.content and b"convoy at noon" in d.content
    a = excon.get(f"/recordings/{rec.id}/audio/")
    assert a.status_code == 200 and a.content == AUDIO and a["X-Content-Type-Options"] == "nosniff"
    excon.post(f"/recordings/{rec.id}/", {"act": "transcript", "transcript": "Corrected text."})
    rec.refresh_from_db()
    assert rec.transcript == "Corrected text."
    # the team's report: SimexOS AI's reading, never the script, the recorder or the title
    f = report.team_figures(ta, "live") if hasattr(report, "team_figures") else None
    calls = recordings.report_figures(ta)
    assert calls["count"] == 1 and "convoy" in calls["conversations"][0]["summary"]
    assert "SECRET" not in str(calls) and "Ray" not in str(calls) and "Governor call" not in str(calls)
    assert f is None or f.get("calls")
    # gone with the team's mailboxes
    reset.clear_team(ta)
    assert not Recording.objects.exists()


def test_a_trainer_records_a_meeting_and_without_a_service_excon_types_it(excon):
    conf.put("recordings_enabled", "1")
    tr = trainer("a")
    assert b"Record a meeting" in tr.get("/inbox/trainer/").content
    r = tr.post("/inbox/trainer/record/", {"consent": "1", "kind": "meeting", "audio": SimpleUploadedFile("m.m4a", AUDIO, "audio/mp4")})
    assert r.status_code == 200 and r.json()["status"] == "none"  # no transcription service set
    rec = Recording.objects.get()
    assert rec.team.code == "a" and rec.kind == "meeting"
    excon.post(f"/recordings/{rec.id}/", {"act": "transcript", "transcript": "We agreed the plan."})
    rec.refresh_from_db()
    assert rec.status == "manual" and rec.read_status == "queued"
    # notes of a call with no recording
    tb = Team.objects.get(code="b")
    r = excon.post("/recordings/", {"team": tb.id, "kind": "call", "transcript": "Phoned the mayor.", "minutes": "5"})
    assert r.status_code == 302 and Recording.objects.get(team=tb).seconds == 300


def test_off_by_default_and_never_for_participants():
    assert not recordings.enabled()
    tr = trainer("a")
    assert b"Record a meeting" not in tr.get("/inbox/trainer/").content
    r = tr.post("/inbox/trainer/record/", {"consent": "1", "audio": SimpleUploadedFile("m.webm", AUDIO, "audio/webm")})
    assert r.status_code == 403
    pa = participant("a")
    assert pa.get("/recordings/").status_code in (302, 403)
    assert pa.get("/inbox/trainer/record/").status_code in (302, 403)
    assert timedelta  # noqa
