"""Inject pacing (ops/pacing.py): bursts of injects needing an answer, per team."""

from datetime import timedelta

from django.utils import timezone

from ops import conf, pacing
from ops.models import Inject, Team


def inj(n, minutes, reply=True, teams=None, status="scheduled", critical=False, delivery="each_team"):
    at = timezone.now() + timedelta(minutes=minutes)
    return Inject.objects.create(mel_id=f"P-{n:02d}", seq=n, send_at=at, status=status, expects_reply=reply,
                                 critical=critical, team_ids=teams, delivery=delivery, subject=f"Inject {n}",
                                 body="Hello", sender_local="someone")


def test_a_burst_is_more_than_the_limit_within_the_window(excon):
    a, b = Team.objects.get(code="a"), Team.objects.get(code="b")
    for n, m in enumerate((10, 20, 30, 40), 1):  # four needing an answer within the hour, to every team
        inj(n, m)
    inj(5, 35, reply=False)  # needs no answer: never part of a burst
    inj(6, 200, teams=[b.id])
    inj(7, 45, status="cancelled")
    inj(8, 50, delivery="custom")
    found = pacing.bursts()
    teams = {x["team"].code for x in found}
    assert {"a", "b"} <= teams and all(x["demanding"] == 4 for x in found)
    assert [i.mel_id for i in found[0]["injects"]] == ["P-01", "P-02", "P-03", "P-04"]

    conf.put("pace_max", "4")  # four is now allowed
    assert pacing.bursts() == []
    conf.put("pace_max", "3")
    conf.put("pace_window", "20")  # no four within 20 minutes
    assert pacing.bursts() == []
    conf.put("pace_window", "60")

    # the Injects list flags the ones still to send, naming the teams
    Inject.objects.filter(mel_id="P-01").update(status="sent", sent_at=timezone.now() + timedelta(minutes=10))
    r = excon.get("/injects/")
    assert r.status_code == 200 and b"busy: " in r.content
    flags = pacing.flags(list(Inject.objects.all()))
    p1, p2 = Inject.objects.get(mel_id="P-01"), Inject.objects.get(mel_id="P-02")
    assert p1.id not in flags and flags[p2.id][0][1].endswith(" teams") and len(flags[p2.id]) == 1
    assert a.name in flags[p2.id][0][2]

    r = excon.get("/injects/pacing/")
    assert r.status_code == 200 and b"Bursts" in r.content and b"P-04" in r.content
    r = excon.post("/injects/pacing/", {"pace_max": "5", "pace_window": "90"})
    assert r.status_code == 302 and pacing.settings() == (90, 5)

    conf.put("pace_max", "3")
    r = excon.get("/dashboard/")
    assert r.status_code == 200 and b"Coming up" in r.content and b"burst coming" in r.content


def test_the_grid_counts_per_hour():
    inj(1, 5)
    inj(2, 6, reply=False)
    g = pacing.strip()
    row = g["teams"][0]
    assert sum(c["n"] for c in row["cells"]) == 2 and sum(c["demanding"] for c in row["cells"]) == 1
    assert pacing.strip(start=timezone.now() - timedelta(days=30), hours=3)["teams"][0]["cells"][0]["n"] == 0
