"""Learning: objectives, activities, thematic areas and their focal points, and how each team is
doing (PRODUCT-498, PRODUCT-494; mentor feedback PRODUCT-493).

The faculty runs learning activities (LearningActivity): each is started by its prompting
inject(s), asks the teams for outputs (the names of the deliverables, e.g. "Situation report")
and serves one or more learning objectives (LearningObjective). Thematic areas (ThematicArea)
group activities, injects and personas, each with its focal points (ExCon or persona desk
logins). Nothing here is control-side: an objective is the faculty's wording of what the teams
learn, an output the name of what they hand in; expected outcomes stay out of the app.

A team's status on an activity is computed from what is kept (status_cells), unless ExCon set
it by hand (ActivityTeam): not started, prompted (a prompting inject was delivered to it live),
in progress (it answered one, or put a product for it on its Drive), output delivered (a Drive
product for each output, or an answer when the activity names none), assessed (a grade on one of
its injects, or mentor feedback). The board (board) is objectives × teams and activities × teams,
with the late ones (due, or their day over, and not delivered) highlighted.

Teams link a Drive product to an activity's output when they mark it (drive.set_product); ExCon
can link any Drive file from the activity's page.
"""
import io
from datetime import datetime

from django.db.models import Q
from django.utils import timezone

from .models import (ActivityTeam, DriveFile, Grade, Inject, LearningActivity, LearningFeedback, LearningObjective,
                     Message, Response, Sender, Team, ThematicArea)

STATUSES = [("not_started", "Not started"), ("prompted", "Prompted"), ("in_progress", "In progress"),
            ("delivered", "Output delivered"), ("assessed", "Assessed")]
STATUS_NAMES = dict(STATUSES)
RANK = {k: i for i, (k, _) in enumerate(STATUSES)}
RATINGS = [(1, "Not yet"), (2, "Partly"), (3, "Met"), (4, "Exceeded")]
RATING_NAMES = dict(RATINGS)
AREA_COLOURS = ["#1a73e8", "#e37400", "#188038", "#9334e6", "#d93025", "#007b83", "#b06000", "#c5221f"]


def teams(test=False):
    return list(Team.objects.filter(active=True, is_test=test).order_by("sort", "name"))


def activities(area=None, objective=None):
    qs = LearningActivity.objects.filter(active=True).select_related("area", "focal", "day").prefetch_related(
        "objectives", "injects", "roleplays")
    if area:
        qs = qs.filter(area=area)
    if objective:
        qs = qs.filter(objectives=objective)
    return list(qs)


def _due(a, st=None):
    """When an activity's outputs are due (for one team, st its ActivityTeam): the team's own due
    time or day, else the activity's due time, else the end of its day, else None."""
    from . import days
    if st is not None and st.due_at:
        return st.due_at
    if st is not None and st.day_id:
        return days.window(st.day)[1]
    if a.due_at:
        return a.due_at
    if a.day_id:
        return days.window(a.day)[1]
    return None


def _prompted_in_person(acts, tid, now):
    """{(activity id, team id)} whose prompting role play has a sitting for that team that has
    started (none skipped): an in-person briefing, an interception, a plenary. Only the sittings'
    times and teams are read, never the role plays' material."""
    from .models import RolePlaySlot
    of = {}
    for a in acts:
        for rp in a.roleplays.all():
            of.setdefault(rp.id, []).append(a.id)
    out = set()
    if not of:
        return out
    for s in (RolePlaySlot.objects.filter(play_id__in=list(of), start__lte=now).exclude(status="skipped")
              .prefetch_related("teams")):
        teams = [t.id for t in s.teams.all()] or tid  # no team: every team
        for a in of.get(s.play_id, []):
            for t in teams:
                if t in tid:
                    out.add((a, t))
    return out


def status_cells(acts, team_list, now=None):
    """{(activity id, team id): cell} for every activity and team: status (computed or set),
    auto (the computed one), set (ExCon's), products, outputs done of all, late, ratings."""
    now = now or timezone.now()
    acts, team_list = list(acts), list(team_list)
    aid = [a.id for a in acts]
    tid = [t.id for t in team_list]
    inj_of = {}  # inject id -> [activity ids]
    for a in acts:
        for i in a.injects.all():
            inj_of.setdefault(i.id, []).append(a.id)
    prompted, answered, graded = set(), {}, set()
    for iid, t1, t2 in (Message.objects.filter(kind="live", status="sent", inject_id__in=list(inj_of))
                        .values_list("inject_id", "team_id", "inbox_team_id")):
        for a in inj_of.get(iid, []):
            for t in {t1, t2} - {None}:
                prompted.add((a, t))
            if t1 is None and t2 is None:  # one email to every team
                for t in tid:
                    prompted.add((a, t))
    prompted |= _prompted_in_person(acts, tid, now)
    from .models import CardUse
    for a, t in CardUse.objects.filter(card__activity_id__in=aid, team_id__in=tid, at__lte=now).values_list(
            "card__activity_id", "team_id"):
        prompted.add((a, t))  # a challenge card for it, sent or on paper (ops/cards.py)
    for iid, t in Response.objects.filter(kind="live", inject_id__in=list(inj_of), team_id__in=tid).values_list("inject_id", "team_id"):
        for a in inj_of.get(iid, []):
            answered[(a, t)] = answered.get((a, t), 0) + 1
    for iid, t in Grade.objects.filter(inject_id__in=list(inj_of), team_id__in=tid).values_list("inject_id", "team_id"):
        for a in inj_of.get(iid, []):
            graded.add((a, t))
    products = {}
    for f in (DriveFile.objects.filter(activity_id__in=aid, team_id__in=tid, deleted_at__isnull=True)
              .only("id", "name", "team_id", "activity_id", "output", "product", "updated_at")):
        products.setdefault((f.activity_id, f.team_id), []).append(f)
    ratings = {}
    for a, t, r in LearningFeedback.objects.filter(activity_id__in=aid, team_id__in=tid, person__isnull=True).values_list(
            "activity_id", "team_id", "rating"):
        ratings.setdefault((a, t), []).append(r)
    sets = {(s.activity_id, s.team_id): s for s in ActivityTeam.objects.filter(activity_id__in=aid, team_id__in=tid)}
    out = {}
    for a in acts:
        outs = [o for o in (a.outputs or []) if o]
        for t in team_list:
            key = (a.id, t.id)
            due = _due(a, sets.get(key))
            prods = products.get(key, [])
            done = {p.output for p in prods if p.output} if outs else set()
            if outs and len(outs) == 1 and prods and not done:
                done = {outs[0]}  # one output: any product for the activity is it
            if key in graded or ratings.get(key):
                auto = "assessed"
            elif (outs and all(o in done for o in outs)) or (not outs and answered.get(key)):
                auto = "delivered"
            elif answered.get(key) or prods:
                auto = "in_progress"
            elif key in prompted:
                auto = "prompted"
            else:
                auto = "not_started"
            st = sets.get(key)
            status = st.status if st and st.status in STATUS_NAMES else auto
            rs = [r for r in ratings.get(key, []) if r]
            out[key] = {"status": status, "name": STATUS_NAMES[status], "auto": auto, "set": st.status if st else "",
                        "note": st.note if st else "", "products": prods, "outputs": outs,
                        "done": [o for o in outs if o in done], "answers": answered.get(key, 0),
                        "late": bool(due and due < now and RANK[status] < RANK["delivered"]),
                        "due": due, "ratings": rs, "rating": round(sum(rs) / len(rs), 1) if rs else None}
    return out


def board(area=None, test=False, now=None):
    """The board: the objectives (each with its activities) by team, and the activities without an
    objective, every cell's status; and the counts of late cells."""
    team_list = teams(test)
    acts = activities(area)
    cells = status_cells(acts, team_list, now)
    objs = LearningObjective.objects.filter(active=True).select_related("area")
    if area:
        objs = objs.filter(Q(area=area) | Q(activities__area=area)).distinct()
    rows = []
    for o in objs:
        mine = [a for a in acts if o in a.objectives.all()]
        per_team = []
        for t in team_list:
            cs = [cells[(a.id, t.id)] for a in mine]
            low = min((RANK[c["status"]] for c in cs), default=None)
            rs = [r for c in cs for r in c["ratings"]]
            per_team.append({"team": t, "status": STATUSES[low][0] if low is not None else "",
                             "name": STATUSES[low][1] if low is not None else "no activity",
                             "late": any(c["late"] for c in cs),
                             "done": sum(1 for c in cs if RANK[c["status"]] >= RANK["delivered"]), "of": len(cs),
                             "rating": round(sum(rs) / len(rs), 1) if rs else None})
        rows.append({"objective": o, "activities": [{"a": a, "cells": [cells[(a.id, t.id)] for t in team_list]} for a in mine],
                     "teams": per_team})
    loose = [{"a": a, "cells": [cells[(a.id, t.id)] for t in team_list]} for a in acts if not a.objectives.all()]
    late = sum(1 for c in cells.values() if c["late"])
    every = [{"a": a, "cells": [cells[(a.id, t.id)] for t in team_list]} for a in acts]
    return {"teams": team_list, "objectives": rows, "loose": loose, "late": late, "cells": cells, "acts": acts, "rows": every}


def team_view(team, now=None):
    """One team's activities with their cells, in order (the trainer's view, the team's report)."""
    acts = activities()
    cells = status_cells(acts, [team], now)
    return [{"a": a, **cells[(a.id, team.id)]} for a in acts]


def set_timing(activity, team, day=None, due_at=None, user=""):
    """When this team plays the activity, if not when the activity says (None: as the activity)."""
    st, _ = ActivityTeam.objects.get_or_create(activity=activity, team=team)
    st.day, st.due_at = day, due_at
    st.updated_by = str(user or "")[:150]
    st.save()
    return st


def set_status(activity, team, status, note=None, user=""):
    st, _ = ActivityTeam.objects.get_or_create(activity=activity, team=team)
    st.status = status if status in STATUS_NAMES else ""
    if note is not None:
        st.note = note.strip()[:4000]
    st.updated_by = str(user or "")[:150]
    st.save()
    return st


def choices_for(team):
    """What a team may link a Drive product to: [(value "activity id:output", label)], the
    activities prompted for it (or with no prompting inject), each output on its own."""
    acts = activities()
    cells = status_cells(acts, [team])
    out = []
    for a in acts:
        if not a.injects.all() or cells[(a.id, team.id)]["status"] != "not_started":
            for o in (a.outputs or [""]):
                out.append((f"{a.id}:{o}", f"{a.title}" + (f": {o}" if o else "")))
    return out


def link_product(f, value):
    """Set a Drive file's activity and output from a choices_for value ("" clears it)."""
    aid, _, output = (value or "").partition(":")
    a = LearningActivity.objects.filter(pk=int(aid)).first() if aid.isdigit() else None
    f.activity, f.output = a, (output[:200] if a else "")
    f.save(update_fields=["activity", "output"])
    return f


# --- feedback (PRODUCT-493) ------------------------------------------------------------------------

def add_feedback(team, user, rating=None, comment="", activity=None, objective=None, drive_file=None, person=None):
    try:
        rating = int(rating) if rating not in (None, "") else None
    except (TypeError, ValueError):
        rating = None
    if rating is not None and rating not in RATING_NAMES:
        rating = None
    comment = (comment or "").strip()[:4000]
    if rating is None and not comment:
        raise ValueError("Give a rating or a comment.")
    name = ""
    if user is not None:
        p = getattr(user, "person", None)
        name = (p.name if p else "") or user.get_full_name() or user.get_username()
    return LearningFeedback.objects.create(team=team, activity=activity, objective=objective, drive_file=drive_file,
                                           person=person, rating=rating, comment=comment, user=user,
                                           author_name=name[:150])


def by_objective(team, include_people=False):
    """For a team's learning report: per objective, its activities' statuses for the team, the
    products, the human grades' share of points on their injects, and the mentors' feedback
    (ratings and comments; members' own only with include_people)."""
    from .models import RubricCriterion
    acts = activities()
    cells = status_cells(acts, [team])
    out = []
    for o in LearningObjective.objects.filter(active=True):
        mine = [a for a in acts if o in a.objectives.all()]
        fb = LearningFeedback.objects.filter(team=team).filter(Q(objective=o) | Q(activity__in=mine))
        if not include_people:
            fb = fb.filter(person__isnull=True)
        inj = {i.id for a in mine for i in a.injects.all()}
        got = top = 0
        for g in Grade.objects.filter(team=team, inject_id__in=inj):
            crit = {str(c.id): c.max_points for c in RubricCriterion.objects.filter(inject_id=g.inject_id)}
            for cid, pts in (g.scores or {}).items():
                if cid in crit and pts not in (None, ""):  # as Grade.total: an empty score is no score
                    try:
                        got += float(pts)
                    except (TypeError, ValueError):
                        continue
                    top += crit[cid]
        rs = [f.rating for f in fb if f.rating]
        out.append({"code": o.code, "objective": o.title, "area": o.area.name if o.area else None,
                    "activities": [{"code": a.code, "title": a.title, "status": cells[(a.id, team.id)]["name"],
                                    "outputs": a.outputs, "late": cells[(a.id, team.id)]["late"],
                                    "products": [p.name for p in cells[(a.id, team.id)]["products"]]} for a in mine],
                    "grade_share": round(100 * got / top) if top else None,
                    "mentor_rating": round(sum(rs) / len(rs), 1) if rs else None,
                    "mentor_ratings": [RATING_NAMES[r] for r in rs],
                    "mentor_comments": [f.comment for f in fb if f.comment][:30]})
    return out


# --- thematic areas (PRODUCT-494) ------------------------------------------------------------------

def areas_of(user):
    """The thematic areas a login is a focal point of."""
    return list(ThematicArea.objects.filter(focal_points=user)) if user and user.is_authenticated else []


def area_view(area):
    """A focal point's view of an area: its activities' board, its injects (sent or to send), the
    products delivered that nobody gave feedback on yet, and its personas (with their desk lists)."""
    b = board(area)
    injects = list(Inject.objects.filter(Q(area=area) | Q(activities__area=area)).distinct().order_by("send_at", "seq"))
    to_assess = []
    for (aid, tid), c in b["cells"].items():
        if c["status"] == "delivered":
            a = next(x for x in b["acts"] if x.id == aid)
            t = next(x for x in b["teams"] if x.id == tid)
            to_assess.append({"a": a, "team": t, "cell": c})
    personas = list(Sender.objects.filter(area=area, active=True))
    return {"board": b, "injects": injects, "to_assess": to_assess, "personas": personas}


def by_area(team=None):
    """Figures by thematic area (Dashboard, reports): activities, cells delivered or assessed, late,
    the mean mentor rating; for one team or all live teams."""
    team_list = [team] if team else teams()
    out = []
    for area in list(ThematicArea.objects.all()) + [None]:
        acts = [a for a in activities() if a.area_id == (area.id if area else None)]
        if not acts:
            continue
        cells = status_cells(acts, team_list)
        rs = [r for c in cells.values() for r in c["ratings"]]
        out.append({"area": area.name if area else "No area", "activities": len(acts), "cells": len(cells),
                    "delivered": sum(1 for c in cells.values() if RANK[c["status"]] >= RANK["delivered"]),
                    "late": sum(1 for c in cells.values() if c["late"]),
                    "rating": round(sum(rs) / len(rs), 1) if rs else None})
    return out


# --- the spreadsheet (import / export) -------------------------------------------------------------

SHEETS = {
    "Areas": ["code", "name", "focal points", "colour"],
    "Objectives": ["code", "title", "description", "area"],
    "Activities": ["code", "title", "description", "area", "objectives", "injects", "outputs", "focal point", "day", "due",
                   "expected outcomes"],
    "Cards": ["code", "title", "text", "area", "activity", "profiles"],  # challenge cards (ops/cards.py)
}
# Besides SHEETS' columns, an Activities sheet may have "day <team>" and "due <team>" columns
# ("due A", "due Team B"): when that team plays the activity (ActivityTeam.day / due_at).
# Its injects column names prompting injects (MEL ids) or role plays (their serials).


def _split(v, seps=",;\n"):
    text = str(v or "")
    for s in seps[1:]:
        text = text.replace(s, seps[0])
    return [x.strip() for x in text.split(seps[0]) if x.strip()]


def export_xlsx():
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    ws = wb.create_sheet("Areas")
    ws.append(SHEETS["Areas"])
    for a in ThematicArea.objects.prefetch_related("focal_points"):
        ws.append([a.code, a.name, ", ".join(u.get_username() for u in a.focal_points.all()), a.colour])
    ws = wb.create_sheet("Objectives")
    ws.append(SHEETS["Objectives"])
    for o in LearningObjective.objects.select_related("area"):
        ws.append([o.code, o.title, o.description, o.area.code or o.area.name if o.area else ""])
    ws = wb.create_sheet("Activities")
    team_list = teams()
    ws.append(SHEETS["Activities"] + [f"{k} {t.code.upper()}" for t in team_list for k in ("day", "due")])
    timing = {(s.activity_id, s.team_id): s for s in ActivityTeam.objects.select_related("day")}
    for a in LearningActivity.objects.select_related("area", "focal", "day").prefetch_related("objectives", "injects",
                                                                                                "roleplays"):
        per_team = []
        for t in team_list:
            s = timing.get((a.id, t.id))
            per_team += [s.day.date.isoformat() if s and s.day else "",
                         timezone.localtime(s.due_at).strftime("%Y-%m-%d %H:%M") if s and s.due_at else ""]
        ws.append([a.code, a.title, a.description, (a.area.code or a.area.name) if a.area else "",
                   ", ".join(o.code for o in a.objectives.all()),
                   ", ".join([i.mel_id for i in a.injects.all()] + [r.key for r in a.roleplays.all()]),
                   "; ".join(a.outputs or []), a.focal.get_username() if a.focal else "",
                   a.day.date.isoformat() if a.day else "",
                   timezone.localtime(a.due_at).strftime("%Y-%m-%d %H:%M") if a.due_at else "", a.expected_outcomes]
                  + per_team)
    from .models import ChallengeCard
    ws = wb.create_sheet("Cards")
    ws.append(SHEETS["Cards"])
    for c in ChallengeCard.objects.select_related("area", "activity"):
        ws.append([c.code, c.title, c.text, (c.area.code or c.area.name) if c.area else "",
                   c.activity.code if c.activity else "", ", ".join(c.team_roles or [])])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def read_xlsx(data):
    """{sheet: [row dicts]} from an uploaded workbook (sheets matched by name, headers by name)."""
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = {}
    for ws in wb.worksheets:
        name = next((k for k in SHEETS if k.lower() == ws.title.strip().lower()), None)
        if not name:
            continue
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        head = [str(h or "").strip().lower() for h in rows[0]]
        out[name] = [{h: ("" if v is None else v) for h, v in zip(head, r) if h} for r in rows[1:]
                     if any(v not in (None, "") for v in r)]
    return out


def _area(ref, areas):
    ref = str(ref or "").strip().lower()
    return areas.get(ref) if ref else None


def _when(v):
    """A sheet cell -> (date or None, aware datetime or None, error)."""
    if v in (None, ""):
        return None, None, ""
    if isinstance(v, datetime):
        dt = v
    else:
        s = str(v).strip()
        try:
            dt = datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            try:
                return datetime.strptime(s[:10], "%Y-%m-%d").date(), None, ""
            except ValueError:
                return None, None, f"{s} is not like 2027-01-19 or 2027-01-19 15:00"
    dt = timezone.make_aware(dt, timezone.get_current_timezone()) if timezone.is_naive(dt) else dt
    return None, dt, ""


def _team_timing(a, r, code):
    """The row's "day <team>" / "due <team>" columns into the activity's ActivityTeam rows."""
    from .models import ExerciseDay
    from .importer import team_lookup
    lookup, warn, got = team_lookup(), [], {}
    for k, v in r.items():
        kind, _, name = str(k).partition(" ")
        if kind not in ("day", "due") or not name.strip() or v in (None, ""):
            continue
        tid = lookup.get(name.strip().lower())
        if not tid:
            warn.append(f"Activity {code}: no team {name.strip()} (column {k})")
            continue
        d, dt, err = _when(v.date() if kind == "day" and isinstance(v, datetime) else v)
        if err:
            warn.append(f"Activity {code}, {k}: {err}")
            continue
        slot = got.setdefault(tid, {})
        if kind == "day":
            day = ExerciseDay.objects.filter(date=d or (dt.date() if dt else None)).first()
            if not day:
                warn.append(f"Activity {code}, {k}: not an exercise day (Dashboard → Exercise days)")
                continue
            slot["day"] = day
        else:
            slot["due_at"] = dt or (timezone.make_aware(datetime.combine(d, datetime.max.time().replace(microsecond=0)))
                                    if d else None)
    for tid, vals in got.items():
        st, _ = ActivityTeam.objects.get_or_create(activity=a, team_id=tid)
        for f, v in vals.items():
            setattr(st, f, v)
        st.save()
    return warn


def apply_sheets(sheets):
    """Create or update areas, objectives and activities by code (nothing is deleted; an empty
    cell leaves a value as it is). Returns (counts, warnings)."""
    from django.contrib.auth import get_user_model
    from .models import ExerciseDay
    User = get_user_model()
    n = {"areas": 0, "objectives": 0, "activities": 0, "cards": 0}
    warn = []
    for r in sheets.get("Areas", []):
        code, name = str(r.get("code") or "").strip(), str(r.get("name") or "").strip()
        if not (code or name):
            continue
        a = ThematicArea.objects.filter(Q(code__iexact=code) if code else Q(name__iexact=name)).first() or ThematicArea(code=code)
        if name:
            a.name = name
        if not a.name:
            a.name = code
        if r.get("colour"):
            a.colour = str(r["colour"]).strip()[:20]
        a.save()
        if str(r.get("focal points") or "").strip():
            users = []
            for u in _split(r.get("focal points")):
                x = User.objects.filter(username__iexact=u).first()
                if x:
                    users.append(x)
                else:
                    warn.append(f"Area {a.name}: no login {u}")
            a.focal_points.set(users)
        n["areas"] += 1
    areas = {}
    for a in ThematicArea.objects.all():
        areas[a.name.lower()] = a
        if a.code:
            areas[a.code.lower()] = a
    for r in sheets.get("Objectives", []):
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        o = LearningObjective.objects.filter(code__iexact=code).first() or LearningObjective(code=code, sort=n["objectives"])
        for f in ("title", "description"):
            if str(r.get(f) or "").strip():
                setattr(o, f, str(r[f]).strip())
        if not o.title:
            o.title = code
        if str(r.get("area") or "").strip():
            o.area = _area(r.get("area"), areas)
            if not o.area:
                warn.append(f"Objective {code}: no area {r.get('area')}")
        o.save()
        n["objectives"] += 1
    for i, r in enumerate(sheets.get("Activities", [])):
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        a = LearningActivity.objects.filter(code__iexact=code).first() or LearningActivity(code=code, sort=i)
        if str(r.get("expected outcomes") or "").strip():
            a.expected_outcomes = str(r["expected outcomes"]).strip()
        for f in ("title", "description"):
            if str(r.get(f) or "").strip():
                setattr(a, f, str(r[f]).strip())
        if not a.title:
            a.title = code
        if str(r.get("area") or "").strip():
            a.area = _area(r.get("area"), areas)
            if not a.area:
                warn.append(f"Activity {code}: no area {r.get('area')}")
        if str(r.get("outputs") or "").strip():
            a.outputs = _split(r.get("outputs"), ";\n")
        if str(r.get("focal point") or "").strip():
            a.focal = User.objects.filter(username__iexact=str(r["focal point"]).strip()).first()
            if not a.focal:
                warn.append(f"Activity {code}: no login {r['focal point']}")
        if r.get("day"):
            d = r["day"]
            d = d.date() if isinstance(d, datetime) else d
            try:
                d = d if not isinstance(d, str) else datetime.strptime(d.strip()[:10], "%Y-%m-%d").date()
                a.day = ExerciseDay.objects.filter(date=d).first()
                if not a.day:
                    warn.append(f"Activity {code}: {d} is not an exercise day (Dashboard → Exercise days)")
            except ValueError:
                warn.append(f"Activity {code}: day {r['day']} is not a date")
        if r.get("due"):
            v = r["due"]
            try:
                dt = v if isinstance(v, datetime) else datetime.strptime(str(v).strip()[:16], "%Y-%m-%d %H:%M")
                a.due_at = timezone.make_aware(dt, timezone.get_current_timezone()) if timezone.is_naive(dt) else dt
            except ValueError:
                warn.append(f"Activity {code}: due {v} is not like 2027-01-12 15:00")
        a.save()
        if str(r.get("objectives") or "").strip():
            objs = []
            for c in _split(r.get("objectives")):
                o = LearningObjective.objects.filter(code__iexact=c).first()
                if o:
                    objs.append(o)
                else:
                    warn.append(f"Activity {code}: no objective {c}")
            a.objectives.set(objs)
        if str(r.get("injects") or "").strip():
            from .models import RolePlay
            injs, plays = [], []
            for c in _split(r.get("injects")):
                x = Inject.objects.filter(mel_id__iexact=c).first()
                rp = None if x else (RolePlay.objects.filter(key__iexact=c).first()
                                     or RolePlay.objects.filter(serial__iexact=c).first())
                if x:
                    injs.append(x)
                elif rp:
                    plays.append(rp)
                else:
                    warn.append(f"Activity {code}: no inject or role play {c}")
            a.injects.set(injs)
            a.roleplays.set(plays)
        warn += _team_timing(a, r, code)
        n["activities"] += 1
    from .importer import role_lookup
    roles = role_lookup()
    for i, r in enumerate(sheets.get("Cards", [])):
        from .models import ChallengeCard
        code = str(r.get("code") or "").strip()[:40]
        if not code:
            continue
        c = ChallengeCard.objects.filter(code__iexact=code).first() or ChallengeCard(code=code, sort=i)
        for f in ("title", "text"):
            if str(r.get(f) or "").strip():
                setattr(c, f, str(r[f]).strip())
        if not c.title:
            c.title = code
        if str(r.get("area") or "").strip():
            c.area = _area(r.get("area"), areas)
            if not c.area:
                warn.append(f"Card {code}: no area {r.get('area')}")
        if str(r.get("activity") or "").strip():
            c.activity = LearningActivity.objects.filter(code__iexact=str(r["activity"]).strip()).first()
            if not c.activity:
                warn.append(f"Card {code}: no activity {r['activity']}")
        if str(r.get("profiles") or "").strip():
            names = _split(r.get("profiles"), ",;/\n")
            c.team_roles = sorted({roles[x.lower()] for x in names if x.lower() in roles})
            for x in names:
                if x.lower() not in roles:
                    warn.append(f"Card {code}: no team role {x} (People & logins → Team roles)")
        c.save()
        n["cards"] += 1
    return n, warn


def clear():
    """Start afresh: the teams' progress (ExCon's statuses and notes, feedback, attendance); the
    objectives, activities and areas themselves are setup and stay."""
    from .models import Attendance
    ActivityTeam.objects.all().delete()
    LearningFeedback.objects.all().delete()
    Attendance.objects.all().delete()


def defaults_from_area(area, set_by=""):
    """The persona desk's default assignments follow the area: each of its personas' conversations
    (all teams) go by default to the area's first focal point who can be given conversations (a
    desk or ExCon login). Returns how many personas were set; existing all-team rules are replaced."""
    from . import desk
    from .models import DeskDefault
    ok = {u.id for u in desk.assignee_users()}
    to = next((u for u in area.focal_points.all() if u.id in ok), None)
    if not to:
        return 0
    n = 0
    for s in Sender.objects.filter(area=area, active=True):
        DeskDefault.objects.update_or_create(sender=s, team=None, defaults={"user": to, "set_by": str(set_by)[:150]})
        n += 1
    return n
