"""Regressions from the December 2026 review of the calendar, role play, recordings, trainers and
learning code."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from ops import calendar, conf, learning, recordings, roleplay, simclock, transcribe
from ops.models import CalendarAttendee, CalendarEvent, Notice, Person, Recording, RolePlay, RolePlaySlot, Team
from ops.tests.test_trainers import trainer

MEL = [{"sheet": "MEL", "kind": "mel", "rows": [
    {"line": 2, "serial": "1-25", "time": "14:40 - A\n15:00 - B", "duration": "20 min", "title": "Immigration",
     "day": "Monday", "location": "Lagash airport", "documents": "Visa form", "method": "F2F", "script": "S",
     "outcomes": "O"}]}]
SCHEDULE = [{"sheet": "Sched", "kind": "schedule", "rows": [
    {"line": 2, "serial": "1-25", "time": "", "duration": "", "title": "", "day": "", "location": "",
     "documents": "", "role": "Officer", "players": "Pierre"}]}]
DAYS = {"monday": "2027-01-11"}


# --- role play: the import ---------------------------------------------------------------------------

def test_a_schedule_alone_never_blanks_what_the_mel_gave(db):
    roleplay.apply(roleplay.records(MEL), days=DAYS)
    rows, _missing, _names = roleplay.plan(roleplay.records(SCHEDULE))
    assert {c["field"] for c in rows[0]["changes"]} == {"role", "players_text"}
    roleplay.apply(roleplay.records(SCHEDULE), days=DAYS)
    p = RolePlay.objects.get(key="1-25")
    assert (p.title, p.location, p.documents, p.day) == ("Immigration", "Lagash airport", "Visa form", "Monday")
    assert p.time_text == "14:40 - A\n15:00 - B" and p.slots.count() == 2
    assert p.role == "Officer" and [x.name for x in p.players.all()] == ["Pierre"]


def test_delete_missing_leaves_role_plays_not_from_a_file(db):
    roleplay.apply(roleplay.records(MEL), days=DAYS)
    RolePlay.objects.create(key="RP-1", serial="RP-1", title="made by hand")
    other = [{**MEL[0], "rows": [{**MEL[0]["rows"][0], "serial": "1-26"}]}]
    _rows, missing, _names = roleplay.plan(roleplay.records(other))
    assert [m.key for m in missing] == ["1-25"]
    roleplay.apply(roleplay.records(other), delete_missing=True, days=DAYS)
    assert set(RolePlay.objects.values_list("key", flat=True)) == {"RP-1", "1-26"}


def test_sittings_made_before_the_day_had_a_date_get_one(db):
    roleplay.apply(roleplay.records(MEL))
    p = RolePlay.objects.get(key="1-25")
    assert list(p.slots.values_list("start", flat=True)) == [None, None]
    assert roleplay.redate(DAYS) == 2
    starts = [timezone.localtime(s).strftime("%Y-%m-%d %H:%M") for s in p.slots.order_by("start").values_list("start", flat=True)]
    assert starts == ["2027-01-11 14:40", "2027-01-11 15:00"]
    # ... and on the next import, when the dates come with it
    conf.put("rp_days", "{}")
    q = RolePlay.objects.create(key="1-30", serial="1-30", day="Monday", time_text="09:30", imported={"day": "Monday"})
    roleplay.build_slots(q, {}, [])
    roleplay.apply(roleplay.records(MEL), days=DAYS)
    assert q.slots.get().start is not None


def test_times_a_range_is_one_sitting_and_a_dot_is_a_time():
    assert roleplay.parse_slots("0930-1015", "") == [(9, 30, 45, [])]
    assert roleplay.parse_slots("09:30 - 10:15", "20 min") == [(9, 30, 45, [])]
    assert roleplay.parse_slots("14:00 – 15:00 A", "") == [(14, 0, 60, ["a"])]
    assert roleplay.parse_slots("9.30", "15 min") == [(9, 30, 15, [])]
    assert roleplay.parse_slots("2026-11-23", "15 min") == []
    # as before
    assert roleplay.parse_slots("14:40 - A\n15:00 - B", "20 min") == [(14, 40, 20, ["a"]), (15, 0, 20, ["b"])]
    assert roleplay.parse_slots("18:00 + 18:20", "20 min", "teams A & C") == [(18, 0, 20, ["a"]), (18, 20, 20, ["c"])]


def test_a_role_play_without_sittings_is_flagged(excon):
    p = RolePlay.objects.create(key="1-40", serial="1-40", title="Briefing", time_text="after lunch", day="Monday")
    roleplay.build_slots(p, DAYS, [])
    assert not p.slots.exists()
    assert [c["play"].id for c in roleplay.checks() if c["kind"] == "time"] == [p.id]
    assert b"after lunch" in excon.get("/roleplay/?day=all").content
    assert b"no sitting" in excon.get(f"/roleplay/{p.id}/").content


def test_a_desk_member_with_role_plays_opens_them(db):
    u = get_user_model().objects.create_user("deskie", password="pw")
    d = Person.objects.create(name="Desk D", role="desk", user=u)
    c = Client()
    c.force_login(u)
    assert c.get("/inbox/rp/").status_code == 403  # none to play
    p = RolePlay.objects.create(key="1-2", serial="1-2", title="Port authority", script="THE SCRIPT")
    p.players.add(d)
    assert c.get("/inbox/rp/").status_code == 200
    assert b"THE SCRIPT" in c.get(f"/inbox/rp/play/{p.id}/").content


def test_saving_sittings_leaves_one_not_on_the_form(excon):
    p = RolePlay.objects.create(key="1-3", serial="1-3", title="T")
    start = timezone.now().replace(microsecond=0) + timedelta(days=1, seconds=20)
    a = RolePlaySlot.objects.create(play=p, start=start, minutes=20)
    b = RolePlaySlot.objects.create(play=p, start=start, minutes=30)  # added in another tab
    shown = timezone.localtime(start).strftime("%Y-%m-%dT%H:%M")
    excon.post(f"/roleplay/{p.id}/slots/", {f"start-{a.id}": shown, f"minutes-{a.id}": "20"})
    a.refresh_from_db(), b.refresh_from_db()
    assert (b.start, b.minutes) == (start, 30)
    assert a.start == start and a.changed_at is None  # the same minute: not moved, nobody told


# --- calendar ----------------------------------------------------------------------------------------

def _event(team, minutes, **kw):
    now = timezone.now()
    ev = CalendarEvent.objects.create(team=team, owner=None, organiser_key=f"t:{team.id}", organiser_name=team.name,
                                      title="Quick", starts_at=now + timedelta(minutes=minutes),
                                      ends_at=now + timedelta(minutes=minutes + 30), **kw)
    row = CalendarAttendee.objects.create(event=ev, key=f"t:{team.id}", team=team, name=team.name, role="organiser",
                                          response="accepted")
    return ev, row


def test_a_meeting_made_at_short_notice_is_still_reminded(db):
    team = Team.objects.filter(is_test=False).first()
    _ev, row = _event(team, 4)  # lead 10: due six minutes ago
    assert calendar.tick() == 1
    _ev, late = _event(team, -20)  # started: stale, dropped
    assert calendar.tick() == 0
    late.refresh_from_db()
    assert late.reminded_at is not None


def test_no_notice_for_a_persona_entry_without_a_conversation(db):
    now = timezone.now()
    ev = CalendarEvent.objects.create(team=None, owner=None, organiser_key="p:governor", organiser_name="Governor",
                                      title="Lunch", starts_at=now + timedelta(minutes=5), ends_at=now + timedelta(minutes=60))
    CalendarAttendee.objects.create(event=ev, key="p:governor", persona="governor", name="Governor", role="organiser",
                                    response="accepted")
    calendar.tick()
    assert not Notice.objects.filter(key=f"cal-unstaffed:{ev.id}").exists()


def test_the_same_minute_is_not_a_new_time(db):
    simclock.set_clock(simclock.parse("2035-05-20T09:00"), 4)
    real = calendar.parse_shown("2035-05-20T10:00", "sim")
    conf.put("sim_anchor_real", (timezone.now() - timedelta(seconds=37.3)).isoformat())  # the clock was set again
    text = calendar.shown(real, "sim")
    assert calendar.parse_shown(text, "sim") != real  # what the form posts back is seconds off: save() keeps the stored time
    assert calendar.shown(calendar.parse_shown(text, "sim"), "sim") == text


def test_an_email_answer_counts_for_its_sender_only(db):
    from ops.models import Response
    team = Team.objects.filter(is_test=False).first()
    a = Person.objects.create(name="Ann", team=team, email="ann@undac.test")
    b = Person.objects.create(name="Bob", team=team, email="bob@undac.test")
    conf.put("personal_mailboxes", "1")
    now = timezone.now()
    ev = CalendarEvent.objects.create(team=None, owner=None, organiser_key="p:governor", organiser_name="Governor",
                                      title="Meet", starts_at=now + timedelta(hours=2), ends_at=now + timedelta(hours=3))
    rows = {p.id: CalendarAttendee.objects.create(event=ev, key=f"m:{p.id}", team=team, owner=p, person=p, name=p.name)
            for p in (a, b)}
    from django.conf import settings
    ics = ("BEGIN:VCALENDAR\r\nMETHOD:REPLY\r\nBEGIN:VEVENT\r\n"
           f"UID:{ev.uid}@{settings.MAIL_DOMAIN}\r\n"
           "ATTENDEE;PARTSTAT=ACCEPTED:mailto:ann@undac.test\r\n"
           "ATTENDEE;PARTSTAT=DECLINED:mailto:bob@undac.test\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    r = Response.objects.create(channel="email", from_addr="Ann <ann@undac.test>", subject="Accepted", text=ics, team=team)
    assert calendar.email_reply(r) == 1
    for row in rows.values():
        row.refresh_from_db()
    assert (rows[a.id].response, rows[b.id].response) == ("accepted", "needs_action")


# --- recordings ----------------------------------------------------------------------------------------

AUDIO = b"\x1aE\xdf\xa3" + b"0" * 2000


def test_a_transcription_cut_off_by_a_restart_is_queued_again(db):
    team = Team.objects.filter(is_test=False).first()
    transcribe.set_client(lambda data, name, ctype, lang: {"text": "Hello", "segments": [], "language": "en", "model": "fake"})
    try:
        rec = recordings.save(AUDIO, "a.webm", "audio/webm", team=team, consent=True)
        Recording.objects.filter(pk=rec.pk).update(status="transcribing")
        stop = {"now": False}

        def once(*a, **k):
            stop["now"] = True
            return 1
        real, recordings.transcribe_tick = recordings.transcribe_tick, once
        try:
            recordings.loop(stop, idle=0)
        finally:
            recordings.transcribe_tick = real
        rec.refresh_from_db()
        assert rec.status == "queued"
    finally:
        transcribe.set_client(None)


def test_a_recording_over_the_services_limit_fails_at_once(db, monkeypatch):
    team = Team.objects.filter(is_test=False).first()
    monkeypatch.setenv("TRANSCRIBE_URL", "https://transcribe.invalid/v1")
    monkeypatch.setattr(transcribe, "MAX_BYTES", 1000)
    rec = recordings.save(AUDIO, "a.webm", "audio/webm", team=team, consent=True)
    assert rec.status == "failed" and "Type or paste" in rec.error
    Recording.objects.filter(pk=rec.pk).update(status="queued")  # ExCon's "again"
    rec = recordings.transcribe_one(Recording.objects.get(pk=rec.pk))
    assert (rec.status, rec.attempts) == ("failed", 1)  # not three tries


def test_an_upload_too_large_is_refused_before_it_is_read(excon, monkeypatch):
    conf.put("recordings_enabled", "1")
    monkeypatch.setattr(recordings, "MAX_BYTES", 1000)
    tr = trainer()
    r = tr.post("/inbox/trainer/record/", {"audio": SimpleUploadedFile("a.webm", AUDIO, "audio/webm"), "consent": "1"})
    assert r.status_code == 400 and b"too large" in r.content
    assert not Recording.objects.exists()


def test_a_trainer_records_only_their_own_teams_meetings(excon):
    conf.put("recordings_enabled", "1")
    tr = trainer()
    other = Team.objects.filter(is_test=False).exclude(pk=tr.person.team_id).first()
    ev, _row = _event(other, 30)
    assert tr.get(f"/inbox/trainer/record/?event={ev.id}").status_code == 404
    assert tr.get("/inbox/trainer/record/?event=abc").status_code == 404
    assert tr.post("/inbox/trainer/attend/", {"event": "abc", "status": "attended"}).status_code == 404
    mine, _row = _event(tr.person.team, 30)
    assert tr.get(f"/inbox/trainer/record/?event={mine.id}").status_code == 200


# --- learning ----------------------------------------------------------------------------------------

def test_the_learning_import_takes_odd_cells_and_is_all_or_nothing(db, monkeypatch):
    n, warn = learning.apply_sheets({"Activities": [{"code": "A1", "title": "x", "day": 46034}]})
    assert n["activities"] == 1 and any("not a date" in w for w in warn)
    n, _warn = learning.apply_sheets({"Areas": [{"code": "C" * 60, "name": "N" * 300}]})
    assert n["areas"] == 1

    def boom(*a, **k):
        raise RuntimeError("no")
    monkeypatch.setattr(learning.LearningActivity, "save", boom)
    with pytest.raises(RuntimeError):
        learning.apply_sheets({"Areas": [{"code": "NEW", "name": "New area"}], "Activities": [{"code": "A2"}]})
    assert not learning.ThematicArea.objects.filter(code="NEW").exists()
