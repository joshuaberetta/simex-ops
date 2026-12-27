"""Inject pacing (PRODUCT-478): how many injects reach each team in any stretch of `pace_window`
minutes, and the bursts where more than `pace_max` of those needing an answer (expects_reply or
critical) land together. Pressure may be meant; ExCon should still see it before it goes out.

Computed from the schedule, nothing stored: an inject counts at the time it went (sent_at) or is
due to go (send_at), for the exercise teams it reaches (render.scope_teams; "only the addresses
below" reaches no team); cancelled ones and those with no time never count. Shown as a flag on
the Injects list (checks.py's rules, for the injects still to send in a burst), on the Pacing page
(/injects/pacing/: a strip per team, hour by hour, with the bursts) and as the next hours' load on
the Dashboard."""

from datetime import timedelta

from django.utils import timezone

from . import conf

WINDOW_DEFAULT, MAX_DEFAULT = 60, 3
SENT = {"sent", "partial", "sending"}


def settings():
    """(window minutes, most injects needing an answer in one window before it is a burst)."""
    def num(key, default, lo, hi):
        try:
            return max(lo, min(int(conf.get(key) or default), hi))
        except (TypeError, ValueError):
            return default
    return num("pace_window", WINDOW_DEFAULT, 10, 24 * 60), num("pace_max", MAX_DEFAULT, 1, 50)


def demanding(inj):
    """An inject the team has to act on: it expects a reply, or it is critical."""
    return bool(inj.expects_reply or inj.critical)


def when(inj):
    if inj.status in SENT and inj.sent_at:
        return inj.sent_at
    return inj.send_at


def counted(injects):
    """The injects that count, with their time and teams: [(inj, at, [team ids])], by time."""
    from .models import Team
    teams = list(Team.objects.filter(active=True, is_test=False).order_by("name"))
    ids = [t.id for t in teams]
    out = []
    for inj in injects:
        at = when(inj)
        if at is None or inj.status in ("cancelled", "withdrawn") or inj.delivery == "custom":
            continue
        reach = [t for t in ids if not inj.team_ids or t in inj.team_ids]
        if reach:
            out.append((inj, at, reach))
    out.sort(key=lambda x: (x[1], x[0].seq))
    return out, teams


def bursts(injects=None):
    """Per team, the bursts: [{team, start, end, injects: [Inject], demanding: n}], each the
    longest run of injects needing an answer where every `window` holds more than `max`, merged
    when they overlap; by team then time."""
    from .models import Inject
    window, most = settings()
    rows, teams = counted(Inject.objects.all() if injects is None else injects)
    span = timedelta(minutes=window)
    out = []
    for t in teams:
        mine = [(inj, at) for inj, at, reach in rows if t.id in reach and demanding(inj)]
        found = []
        j = 0
        for i in range(len(mine)):  # windows starting at each inject
            while j < len(mine) and mine[j][1] < mine[i][1] + span:
                j += 1
            if j - i > most:
                group = mine[i:j]
                if found and group[0][1] <= found[-1]["end"]:
                    seen = {x.id for x in found[-1]["injects"]}
                    found[-1]["injects"] += [x for x, _ in group if x.id not in seen]
                    found[-1]["end"] = max(found[-1]["end"], group[-1][1])
                    if len(group) > found[-1]["peak"]:
                        found[-1]["peak"], found[-1]["peak_at"] = len(group), group[0][1]
                else:
                    found.append({"team": t, "start": group[0][1], "end": group[-1][1], "injects": [x for x, _ in group],
                                  "peak": len(group), "peak_at": group[0][1]})  # the busiest window, and when it starts
        for b in found:
            b["demanding"] = len(b["injects"])
            b["unsent"] = [x for x in b["injects"] if x.status not in SENT]
        out += found
    return out


def flags(injects, found=None):
    """inject id -> [("check", label, detail)] for the injects still to send in a burst (the Injects list)."""
    window, most = settings()
    found = bursts(injects) if found is None else found
    out = {}
    for b in found:
        names = ", ".join(x.mel_id for x in b["injects"])
        span = f"{timezone.localtime(b['start']):%a %H:%M}–{timezone.localtime(b['end']):%H:%M}"
        peak_end = b["peak_at"] + timedelta(minutes=window)
        busiest = f"{timezone.localtime(b['peak_at']):%H:%M}–{timezone.localtime(peak_end):%H:%M}"
        if b["peak"] == b["demanding"]:
            detail = (f"{b['team'].name} gets {b['demanding']} injects needing an answer within {window} minutes "
                      f"({span}: {names}); the pacing limit is {most}. Spread them out if the pressure isn't meant.")
        else:  # several busy windows run into one another: say how many at its busiest, not the whole stretch's
            detail = (f"{b['team'].name} gets up to {b['peak']} injects needing an answer within {window} minutes "
                      f"(busiest {busiest}), {b['demanding']} over {span} ({names}); the pacing limit is {most}. "
                      "Spread them out if the pressure isn't meant.")
        for x in b["unsent"]:
            mine = out.setdefault(x.id, [])
            if not any(d == detail for _, _, d in mine):
                mine.append(("check", "busy: " + b["team"].name, detail))
    for iid, fl in out.items():  # one flag per inject, naming the teams
        if len(fl) > 1:
            teams = sorted({label.split(": ", 1)[1] for _, label, _ in fl})
            out[iid] = [("check", f"busy: {len(teams)} teams", " ".join(d for _, _, d in fl))]
    return out


def strip(start=None, hours=None):
    """The Pacing page's grid: hours from the first counted inject's hour to the last's (or the
    `hours` from `start`), and per team per hour the injects and those needing an answer.
    {hours: [aware datetimes], teams: [{team, cells: [{n, demanding, injects, burst}]}], peak}."""
    from .models import Inject
    rows, teams = counted(Inject.objects.all())
    if not rows and start is None:
        return {"hours": [], "teams": [], "peak": 0}
    first = timezone.localtime(start or rows[0][1]).replace(minute=0, second=0, microsecond=0)
    last = first + timedelta(hours=hours - 1) if hours else \
        timezone.localtime(rows[-1][1]).replace(minute=0, second=0, microsecond=0)
    n = min(int((last - first).total_seconds() // 3600) + 1, 24 * 14)
    marks = [first + timedelta(hours=i) for i in range(n)]
    found = bursts()
    in_burst = {(b["team"].id, x.id) for b in found for x in b["injects"]}
    out, peak = [], 0
    for t in teams:
        cells = [{"n": 0, "demanding": 0, "injects": [], "burst": False} for _ in marks]
        for inj, at, reach in rows:
            if t.id not in reach:
                continue
            i = int((timezone.localtime(at) - first).total_seconds() // 3600)
            if 0 <= i < n:
                c = cells[i]
                c["n"] += 1
                c["demanding"] += demanding(inj)
                c["injects"].append(inj)
                c["burst"] = c["burst"] or (t.id, inj.id) in in_burst
                peak = max(peak, c["demanding"])
        out.append({"team": t, "cells": cells, "bursts": [b for b in found if b["team"].id == t.id]})
    return {"hours": marks, "teams": out, "peak": peak}


def ahead(hours=3):
    """The Dashboard's load: per team, the injects needing an answer due in each of the next
    hours (this hour first), and whether a burst is coming. [] while nothing is scheduled."""
    g = strip(start=timezone.now(), hours=hours)
    if not any(c["n"] for row in g["teams"] for c in row["cells"]):
        return []
    soon = timezone.now() + timedelta(hours=hours)
    return [{"team": row["team"], "cells": row["cells"],
             "burst": any(b["start"] <= soon and b["end"] >= timezone.now() for b in row["bursts"])}
            for row in g["teams"]]
