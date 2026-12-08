"""Exercise days (ops/days.py, PRODUCT-492): working hours, what stops outside them, the
simulation clock that pauses, and each day's wrap-up report."""
from datetime import date, datetime, time, timedelta

import pytest
from django.utils import timezone

from ops import ai, conf, days, delivery, simclock
from ops.models import DayReport, ExerciseDay, Inject, Notice
from ops.tests.test_ops import participant


def at(d, hh, mm=0):
    return timezone.make_aware(datetime.combine(d, time(hh, mm)), timezone.get_current_timezone())


D1, D2 = date(2027, 1, 12), date(2027, 1, 13)


@pytest.fixture
def two_days(db):
    ExerciseDay.objects.create(date=D1, start=time(8, 30), end=time(17, 0), title="Day 1")
    ExerciseDay.objects.create(date=D2, start=time(8, 30), end=time(17, 0), title="Day 2")
    conf.put("days_enabled", "1")


def test_open_and_closed(two_days):
    assert days.is_open(at(D1, 9)) and days.closed(at(D1, 18)) and days.closed(at(D2, 7))
    assert days.is_open(at(D1, 7) - timedelta(days=3))  # before the exercise: as always
    assert days.is_open(at(D2, 18))  # after the last day
    assert days.current(at(D1, 10)).title == "Day 1" and days.current(at(D1, 20)) is None
    assert days.number(days.day_of(at(D2, 7))) == 2
    assert days.next_opening(at(D1, 18)) == at(D2, 8, 30)
    # Working time: 16:30 → 09:00 next day is 30 + 30 minutes.
    assert days.open_between(at(D1, 16, 30), at(D2, 9)) == 3600
    assert days.add_open(at(D1, 16, 30), 3600) == at(D2, 9)
    assert days.add_open(at(D1, 20), 600) == at(D2, 8, 40)  # from a closed stretch: from the opening
    assert days.add_open(at(D2, 9), -3600) == at(D1, 16, 30)
    conf.put("days_enabled", "0")
    assert days.is_open(at(D1, 23)) and days.add_open(at(D1, 16, 30), 3600) == at(D1, 17, 30)


def test_lines_round_trip(two_days):
    assert days.as_lines() == "2027-01-12 08:30-17:00 Day 1\n2027-01-13 08:30-17:00 Day 2"
    rows, errors = days.parse_lines("2027-01-12 08:30-17:00 Day 1\nnonsense\n2027-01-14 09:00–12:00")
    assert len(rows) == 2 and len(errors) == 1
    assert days.save_lines("nonsense") and ExerciseDay.objects.count() == 2  # nothing saved
    assert days.save_lines("2027-01-13 09:00-18:00 Day 2b\n2027-01-14 09:00-12:00") == []
    assert list(ExerciseDay.objects.values_list("date", "title")) == [(D2, "Day 2b"), (date(2027, 1, 14), "")]


def test_scheduled_inject_waits_for_the_opening(two_days, monkeypatch, excon):
    from ops.tests.test_leaders import setup_exercise
    setup_exercise(excon)
    inj = Inject.objects.get(mel_id="1-15")
    Inject.objects.filter(pk=inj.pk).update(status="scheduled", send_at=at(D1, 19))
    monkeypatch.setattr(timezone, "now", lambda: at(D1, 21))
    delivery.tick()
    assert Inject.objects.get(pk=inj.pk).status == "scheduled"  # neither sent nor overdue at night
    monkeypatch.setattr(timezone, "now", lambda: at(D2, 8, 31))
    delivery.tick()
    assert Inject.objects.get(pk=inj.pk).status == "sent"
    # Due in the hours and missed by more than the grace period: overdue, as always.
    Inject.objects.filter(pk=inj.pk).update(status="scheduled", send_at=at(D2, 9))
    monkeypatch.setattr(timezone, "now", lambda: at(D2, 10))
    delivery.tick()
    assert Inject.objects.get(pk=inj.pk).status == "overdue"


def test_simulation_clock_stops_at_night(two_days, monkeypatch):
    monkeypatch.setattr(timezone, "now", lambda: at(D1, 16))
    simclock.set_clock(at(D1, 16), speed=1)
    conf.put("sim_pause_closed", "1")
    assert simclock.now(at(D2, 9)) == at(D1, 17, 30)  # 1 h before 17:00, 30 min after 08:30
    assert simclock.real_at(at(D1, 17, 30)) == at(D2, 9)
    monkeypatch.setattr(timezone, "now", lambda: at(D1, 20))
    assert simclock.js()["rate"] == 0
    conf.put("sim_pause_closed", "0")
    assert simclock.now(at(D2, 9)) == at(D2, 9)  # the night passes


def test_mail_says_the_day_is_over(two_days, monkeypatch, excon):
    monkeypatch.setattr(timezone, "now", lambda: at(D1, 18))
    pa = participant("a")
    page = pa.get("/inbox/").content.decode()
    assert "The exercise day is over" in page and "08:30" in page and "2027" not in page.split("gm-dayover")[1][:300]
    monkeypatch.setattr(timezone, "now", lambda: at(D1, 10))
    assert "The exercise day is over" not in pa.get("/inbox/").content.decode()


def test_days_pages_and_wrap_up(two_days, excon, monkeypatch):
    assert excon.get("/days/").status_code == 200
    r = excon.post("/days/", {"days": "2027-01-12 08:30-17:00 Day 1\n2027-01-13 08:30-17:00 Day 2", "days_enabled": "1",
                              "sim_pause_closed": "1"})
    assert r.status_code == 302 and conf.flag("sim_pause_closed")
    d1 = ExerciseDay.objects.get(date=D1)
    assert excon.get(f"/days/{d1.id}/").status_code == 200
    excon.post(f"/days/{d1.id}/act/", {"op": "instructions", "instructions": "## Team summaries\n## For tomorrow"})
    assert ExerciseDay.objects.get(pk=d1.pk).report_instructions.startswith("## Team summaries")

    class Fake:
        def __init__(self):
            self.seen = None

        def __call__(self, purpose, ref, kind, system, content, schema, effort, max_tokens):
            self.seen = content[0]["text"]
            return {"report": "## Team summaries\nAll quiet."}, "fake-model"
    fake = Fake()
    monkeypatch.setattr(ai, "call", fake)
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(days, "RUN_INLINE", True)
    r = excon.post(f"/days/{d1.id}/act/", {"op": "write"})
    rep = DayReport.objects.get()
    assert rep.status == "done" and rep.text.startswith("## Team summaries") and "For tomorrow" in fake.seen
    assert Notice.objects.filter(key=f"day-report:{rep.id}").exists()
    assert excon.get(f"/days/{d1.id}/print/{rep.id}/").status_code == 200
    excon.post(f"/days/{d1.id}/act/", {"op": "edit", "rid": rep.id, "text": "Mine."})
    rep.refresh_from_db()
    assert rep.text == "Mine." and rep.edited
    pa = participant("a")
    assert pa.get("/days/").status_code in (302, 403)


def test_ai_persona_answers_wait_for_the_opening(two_days, monkeypatch):
    from ops import npc
    from ops.models import NpcReply
    monkeypatch.setattr(timezone, "now", lambda: at(D1, 16, 50))
    # Its delay counts working time: 20 minutes from 16:50 is 08:40 the next day.
    assert days.add_open(timezone.now(), 20 * 60) == at(D2, 8, 40)
    monkeypatch.setattr(npc, "active", lambda: True)
    released = []
    monkeypatch.setattr(npc, "release", lambda jid: released.append(jid))
    monkeypatch.setattr(NpcReply.objects, "filter", NpcReply.objects.filter)  # (no jobs: just the gate)
    monkeypatch.setattr(timezone, "now", lambda: at(D1, 20))
    assert npc.tick() == 0 and not released
