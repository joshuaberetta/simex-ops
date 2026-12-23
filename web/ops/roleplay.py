"""Role-player coordination: the role-play schedule (RolePlay, one per MEL serial played face
to face, by phone or VTC, with its sittings, RolePlaySlot), imported from the MEL-MIL and a
role-player schedule sheet, run from ExCon's Role play tab (views_roleplay.py) and followed by
the role players on their phones (/inbox/rp/, views_rp.py), who are reminded by push (and
email) before each sitting.

Control-side by nature: scripts and expected outcomes live here and in the RolePlay models only,
read by ExCon and the role players assigned, and by Suggest a reply (ops/suggest.py), whose
notes go to the persona desk and ExCon only; never by the participants' or leaders' mail views,
the other AI readings, the AI personas or the reports.

A role-play scripts document (the role players' scripts in Word, or its markdown) can be
imported too (read_scripts): it sets each event's script, and adds the events not here yet.

Times: a slot's start is a timezone-aware datetime. The sheets only name the day ("Monday"):
conf rp_days maps day names to dates, guessed from the MEL's email rows (Day + Send date) and
corrected by ExCon on the import plan."""

import datetime
import io
import json
import logging
import re
import uuid
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import conf
from .models import Person, PushSubscription, RolePlay, RolePlaySlot, Team, audit

log = logging.getLogger(__name__)

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
RP_METHODS = re.compile(r"^\s*(f2f|face|phone|vtc|ms ?teams|teams|signal|whatsapp|call|meeting)", re.I)
# Fields an import sets; their last imported values are kept in RolePlay.imported.
FIELDS = ["serial", "seq", "day", "time_text", "duration", "title", "role", "players_text", "location", "method",
          "script", "outcomes", "documents", "optional"]
MEL_ONLY = {"method", "script", "outcomes"}  # only the MEL-MIL has them
SCHEDULE_ONLY = {"role", "players_text"}  # only a role-player schedule has them
SCRIPTS_LACK = {"duration", "location"}  # a scripts document alone leaves them as they are
SHARED = ("day", "time_text", "duration", "title", "location", "documents")  # either kind of sheet may give them
NONE_WORDS = {"", "none", "n/a", "na", "-", "tbc", "tbd"}
DEFAULT_LEAD = 15  # minutes before a slot its players are reminded


# Word's Symbol-font bullets pasted into the sheet (private-use characters), shown as boxes otherwise.
WORD_BULLETS = str.maketrans({"\uf0b7": "•", "\uf0a7": "▪", "\uf0d8": "➢", "\uf0fc": "✓", "\uf076": "❖",
                              "\uf0a8": "□", "\uf0e8": "➔", "\uf02d": "–"})


class RolePlayImportError(ValueError):
    pass


# --- small text helpers --------------------------------------------------------------------------

def _text(v):
    if v is None:
        return ""
    if isinstance(v, datetime.time):
        return v.strftime("%H:%M")
    if isinstance(v, datetime.datetime):
        return v.strftime("%H:%M") if v.year < 1950 else v.date().isoformat()
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).translate(WORD_BULLETS).strip()


def _head(v):
    return " ".join(_text(v).lower().split())


def _none(s):
    return (s or "").strip().lower() in NONE_WORDS


def weekday(s):
    """"Monday", "Monday \n27 Sep" -> "monday", else None."""
    m = re.match(r"\s*([a-z]+)", (s or "").lower())
    return m.group(1) if m and m.group(1) in WEEKDAYS else None


# --- times -> slots --------------------------------------------------------------------------------

TIME = r"(?:[01]?\d|2[0-3])[:.][0-5]\d(?::\d\d)?|(?:[01]\d|2[0-3])[0-5]\d"
TEAMS = r"[A-Z](?:\s*(?:-|–|&|,|\+|/|and)\s*[A-Z])*"
TEAM_LINE = re.compile(rf"^\s*({TIME})\s*(?:[-–:]\s*)?({TEAMS})\s*$")
ANY_TIME = re.compile(rf"(?<![\d:.])({TIME})(?![\d])")
# "09:30-10:15", "0930 – 1015 A": one sitting from the first time to the second (teams optional).
RANGE_LINE = re.compile(rf"^\s*({TIME})\s*(?:-|–|—|to|until)\s*({TIME})\s*(?:[-–:]\s*)?({TEAMS})?\s*$")
ISO_DATE = re.compile(r"\b\d{4}-\d\d-\d\d\b")  # a date in the cell is no time ("2026" is not 20:26)
ROLE_TEAMS = re.compile(rf"\bteams?\s+({TEAMS})\b")
ORDER = re.compile(r"(?:\(|^)\s*([A-Z](?:[\s,]+[A-Z])+)\s*(?:\)|$)", re.M)
COUNT = re.compile(r"(\d+)\s*x\s*(\d+)\s*min", re.I)
MINUTES = re.compile(r"(\d+)\s*min", re.I)


def _hm(token):
    token = token.strip()
    if ":" in token or "." in token:
        h, m = re.split(r"[:.]", token)[:2]
    else:
        h, m = token[:-2], token[-2:]
    return int(h), int(m)


def _letters(s):
    return [c.lower() for c in re.findall(r"[A-Z]", s or "")]


def minutes_of(duration):
    """Minutes of one sitting: "4 x 5 min" -> 5, "60 min max" -> 60, else None."""
    m = COUNT.search(duration or "")
    if m:
        return int(m.group(2))
    m = MINUTES.search(duration or "")
    return int(m.group(1)) if m else None


def parse_slots(time_text, duration="", role="", team_order=()):
    """The sittings a schedule row describes: [(hour, minute, minutes, [team codes])], team
    codes lower case ([] = every team together). team_order: the teams' codes in order, for
    "4 x 5 min" without an order of its own."""
    minutes = minutes_of(duration)
    time_text = ISO_DATE.sub(" ", time_text or "")
    lines = [ln.strip() for ln in time_text.splitlines() if ln.strip()]
    ranges = [RANGE_LINE.match(ln) for ln in lines]
    if lines and all(ranges):  # "09:30-10:15": one sitting per line, as long as the range says
        out = []
        for r in ranges:
            (h, m), (h2, m2) = _hm(r.group(1)), _hm(r.group(2))
            span = (h2 * 60 + m2) - (h * 60 + m)
            out.append((h, m, span if span > 0 else minutes, _letters(r.group(3))))
        return out
    per_line = [TEAM_LINE.match(ln) for ln in lines]
    found = [m for m in per_line if m]
    count = COUNT.search(duration or "")
    if len(found) == 1 and count and int(count.group(1)) > 1 and len(_letters(found[0].group(2))) == 1:
        # "15:35 - A" for "4 x 5 min": four sittings, from team A on in the teams' order.
        first, order = _letters(found[0].group(2))[0], list(team_order)
        if first in order and int(count.group(1)) == len(order):
            order = order[order.index(first):] + order[:order.index(first)]
            return _series(*_hm(found[0].group(1)), int(count.group(1)), int(count.group(2)), order)
    if found:
        return [(*_hm(m.group(1)), minutes, _letters(m.group(2))) for m in found]
    times = [_hm(t) for t in ANY_TIME.findall(time_text or "")]
    if not times:
        return []
    role_teams = ROLE_TEAMS.search(role or "")
    role_teams = _letters(role_teams.group(1)) if role_teams else []
    if len(times) > 1:
        if len(role_teams) == len(times):
            return [(h, m, minutes, [t]) for (h, m), t in zip(times, role_teams)]
        return [(h, m, minutes, list(role_teams)) for h, m in times]
    h, m = times[0]
    if count and int(count.group(1)) > 1:
        n, step = int(count.group(1)), int(count.group(2))
        order = ORDER.search(duration or "")
        order = _letters(order.group(1)) if order else role_teams or list(team_order)
        return _series(h, m, n, step, order if len(order) == n else [])
    return [(h, m, minutes, role_teams)]


def _series(h, m, n, step, order):
    """n sittings of step minutes from h:m, one team each in order (if given)."""
    start = h * 60 + m
    return [((start + i * step) // 60 % 24, (start + i * step) % 60, step, [order[i]] if order else [])
            for i in range(n)]


def team_order():
    return [t.code.lower() for t in Team.objects.filter(active=True, is_test=False).order_by("sort", "name")]


def days_map():
    """conf rp_days: {"monday": "2026-11-23", ...}."""
    try:
        d = json.loads(conf.get("rp_days") or "{}")
        return {k.lower(): v for k, v in d.items() if weekday(k)} if isinstance(d, dict) else {}
    except ValueError:
        return {}


def at(day_name, h, m, days=None):
    """A slot's start (aware) for day "Monday" at h:m, or None when the day has no date."""
    date = (days if days is not None else days_map()).get(weekday(day_name) or "")
    if not date:
        return None
    try:
        d = datetime.date.fromisoformat(date)
    except ValueError:
        return None
    return datetime.datetime.combine(d, datetime.time(h, m), tzinfo=ZoneInfo(settings.TIME_ZONE))


# --- reading the sheets ----------------------------------------------------------------------------

MEL_HEADS = {"serial": ("inject #", "serial", "ser"), "time": ("time", "dtg (all times gmt+2) i.e. local"),
             "duration": ("duration of event (min)", "duration"), "title": ("description",),
             "method": ("inject method", "method"), "script": ("content",),
             "outcomes": ("expected outcomes",), "documents": ("supporting documents", "documents to be printed"),
             "day": ("day",), "location": ("location",)}
SCHEDULE_HEADS = {"serial": ("serial", "ser", "inject #"), "time": ("time", "dtg (all times gmt+2) i.e. local"),
                  "duration": ("duration", "duration of event (min)"), "role": ("role", "role players/character"),
                  "players": ("role player", "role player name", "role players"), "title": ("event", "description"),
                  "location": ("location",), "day": ("day",), "documents": ("documents", "documents to be printed")}


def _columns(row, heads):
    cells = [_head(c) for c in row]
    found = {}
    for field, names in heads.items():
        for n in names:
            for i, c in enumerate(cells):
                if field not in found and i not in found.values() and (c == n or c.startswith(n + " (")):
                    found[field] = i
    return found


def read_workbook(data):
    """Every sheet that reads as a role-play source: [{"sheet", "kind" (mel | schedule), "rows"}],
    each row a dict of the fields above plus "line". Raises RolePlayImportError."""
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:
        raise RolePlayImportError(f"Not a readable .xlsx workbook ({e}).") from e
    out = []
    for ws in wb.worksheets:
        grid = list(ws.iter_rows(values_only=True))
        for i, row in enumerate(grid[:15]):
            sched = _columns(row, SCHEDULE_HEADS)
            mel = _columns(row, MEL_HEADS)
            kind = ("schedule" if "players" in sched and "serial" in sched else
                    "mel" if {"serial", "method", "script"} <= set(mel) else None)
            if kind:
                cols = sched if kind == "schedule" else mel
                rows = _rows(grid[i + 1:], cols, kind, i + 2)
                if rows:
                    out.append({"sheet": ws.title, "kind": kind, "rows": rows})
                break
    if not out:
        raise RolePlayImportError("No role-play rows found: expected a MEL-MIL sheet (Serial, Inject method, "
                                  "Content) or a role-player schedule (Serial, Time, Role, Role player).")
    return out


def _rows(grid, cols, kind, first_line):
    rows, day = [], ""
    for n, row in enumerate(grid, first_line):
        def cell(f):
            j = cols.get(f)
            return _text(row[j]) if j is not None and j < len(row) else ""
        # The day: its own column, or a (merged) cell holding just a weekday name, carried forward.
        for c in row:
            if isinstance(c, str) and weekday(c) and len(c.strip()) < 30 and weekday(c) == c.strip().split()[0].lower():
                day = c.strip().split()[0].capitalize()
                break
        serial = re.match(r"[A-Za-z]?\d[\w.-]*", cell("serial"))  # "1-38a New" -> 1-38a
        if not serial:
            continue
        serial = serial.group()
        if kind == "mel" and not RP_METHODS.match(cell("method")):
            continue
        r = {"line": n, "serial": serial[:40], "time": cell("time"), "duration": cell("duration"),
             "title": cell("title"), "day": (weekday(cell("day")) or "").capitalize() or day,
             "location": cell("location"), "documents": cell("documents")}
        if kind == "mel":
            r.update(method=cell("method"), script=cell("script"), outcomes=cell("outcomes"))
        else:
            r.update(role=cell("role"), players=cell("players"))
        rows.append(r)
    return rows


# --- a role-play scripts document (Word, or its markdown) ---------------------------------------------

SCRIPT_HEAD = re.compile(r"^(\d{1,2}-\d{1,3}[a-z]?(?:-\d+)?[a-z]?)(?:\s+(.*))?$")


def _docx_lines(data):
    """A .docx as markdown-like lines: a paragraph all in bold as **text**, all in italics as *text*."""
    import zipfile
    from xml.etree import ElementTree as ET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ET.fromstring(z.read("word/document.xml"))
    except Exception as e:
        raise RolePlayImportError(f"Not a readable Word document ({e}).") from e

    def on(rpr, tag):
        el = rpr.find(W + tag) if rpr is not None else None
        return el is not None and el.get(W + "val") not in ("0", "false")

    out = []
    for p in root.iter(W + "p"):
        runs, bold, italic = [], True, True
        for r in p.iter(W + "r"):
            t = "".join((x.text or "") if x.tag == W + "t" else "\n" if x.tag in (W + "br", W + "cr") else "\t" if x.tag == W + "tab" else ""
                        for x in r)
            if not t:
                continue
            rpr = r.find(W + "rPr")
            if t.strip():
                bold, italic = bold and on(rpr, "b"), italic and on(rpr, "i")
            runs.append(t)
        text = "".join(runs)
        for ln in text.split("\n"):
            ln = ln.strip()
            if not ln:
                out.append("")
            elif bold:
                out.append(f"**{ln}**")
            elif italic:
                out.append(f"*{ln}*")
            else:
                out.append(ln)
    return out


def _md(s):
    """Markdown escapes and emphasis out: "1430 \\- A" -> "1430 - A"."""
    s = re.sub(r"\\([\\`*_{}\[\]()#+\-.!&<>|~])", r"\1", s)
    return s.replace("**", "").strip()


def read_scripts(data, name=""):
    """A role-play scripts document (the role players' scripts, one event after another: a bold
    "1-45   Oxfam visit the OSOCC" line, the day, the bold time(s), the documents in italics, then
    the script) -> [{"sheet": name, "kind": "scripts", "rows"}]. .docx, .md or .txt."""
    if name.lower().endswith(".docx") or data[:2] == b"PK":
        lines = _docx_lines(data)
    else:
        try:
            lines = data.decode("utf-8-sig").splitlines()
        except UnicodeDecodeError:
            lines = data.decode("latin-1").splitlines()
    rows, cur, stage = [], None, ""
    for n, raw in enumerate(lines, 1):
        ln = raw.rstrip()
        bold = ln.strip().startswith("**") and ln.strip().endswith("**") and len(ln.strip()) > 4
        italic = not bold and re.fullmatch(r"\s*\*[^*].*\*\s*", ln or "") is not None
        text = _md(ln.strip().strip("*")) if (bold or italic) else _md(ln)
        head = SCRIPT_HEAD.match(text) if bold else None
        if head:
            if cur:
                rows.append(cur)
            cur = {"line": n, "serial": head.group(1)[:40], "title": head.group(2) or "", "day": "", "time": "",
                   "duration": "", "location": "", "documents": "", "script": ""}
            stage = "title"
            continue
        if cur is None:
            continue
        if stage in ("title", "day") and weekday(text) and len(text) < 30:
            cur["day"], stage = weekday(text).capitalize(), "time"
            continue
        if stage == "title" and bold:  # "Task: draft initial PoA": the script's first line
            if cur["title"]:
                cur["script"] += ("\n" if cur["script"] else "") + text
            else:
                cur["title"] = text
            continue
        if stage == "time" and bold:
            cur["time"] = (cur["time"] + "\n" + text).strip()
            continue
        if stage in ("time", "docs") and italic:
            if not _none(text):
                cur["documents"] = (cur["documents"] + "\n" + text).strip()
            stage = "docs"
            continue
        if not text and stage != "script":
            continue
        if stage != "script":
            stage = "script"
            text = re.sub(r"^SCRIPT:\s*", "", text)
            if not text:
                continue
        cur["script"] += ("\n" if cur["script"] else "") + (_md(re.sub(r"^\s*\*\*|\*\*\s*$", "", ln)) if bold else text)
    if cur:
        rows.append(cur)
    for r in rows:
        r["script"] = re.sub(r"\n{3,}", "\n\n", r["script"]).strip()
        r["title"] = " ".join(r["title"].split())[:500]
    if not rows:
        raise RolePlayImportError("No role-play scripts found: expected a bold line with the serial and title "
                                  "(1-45   Oxfam visit the OSOCC), the day, the time and the script.")
    return [{"sheet": name or "Scripts", "kind": "scripts", "rows": rows}]


def default_sheets(sources):
    """The sheets an import reads unless ExCon says otherwise: the MEL-MIL, and the schedule
    sheets whose serials are mostly the MEL's (a workbook keeps old schedules from past
    exercises); without a MEL-MIL, every schedule sheet."""
    mel = {r["serial"] for s in sources if s["kind"] == "mel" for r in s["rows"]}
    out = set()
    for s in sources:
        serials = {r["serial"] for r in s["rows"]}
        if s["kind"] == "mel" or not mel or len(serials & mel) >= len(serials) / 2:
            out.add(s["sheet"])
    return out


def guess_days(data):
    """{"monday": "2026-11-23"} from the MEL-MIL rows with both a Day and a Send date."""
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return {}
    votes = defaultdict(Counter)
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        cols = None
        for i, row in enumerate(rows):
            if cols is None:
                heads = [_head(c) for c in row]
                if "day" in heads and "send date" in heads:
                    cols = heads.index("day"), heads.index("send date")
                if i > 15 and cols is None:
                    break
                continue
            d, s = (row[cols[0]] if cols[0] < len(row) else None), (row[cols[1]] if cols[1] < len(row) else None)
            name = weekday(_text(d))
            if name and isinstance(s, (datetime.date, datetime.datetime)):
                date = s.date() if isinstance(s, datetime.datetime) else s
                if WEEKDAYS[date.weekday()] == name:
                    votes[name][date.isoformat()] += 1
    return {k: c.most_common(1)[0][0] for k, c in votes.items()}


def documents_lines(s):
    lines = [ln.strip() for ln in (s or "").splitlines()]
    return "\n".join(ln for ln in lines if not _none(ln))


def records(sources, sheets=None):
    """Import records from the sheets read (only those named in sheets, if given): one per
    event, keyed by serial (-b, -c... for more rows of one serial in the schedule)."""
    chosen = [s for s in sources if sheets is None or s["sheet"] in sheets]
    mel = {}
    order = []
    for s in chosen:
        if s["kind"] != "mel":
            continue
        for r in s["rows"]:
            if r["serial"] not in mel:
                mel[r["serial"]] = r
                order.append(r["serial"])
    # A role-play scripts document (read_scripts): its script wins over the MEL's; on its own it
    # also gives the title, day, time and documents of the events.
    for s in chosen:
        if s["kind"] != "scripts":
            continue
        for r in s["rows"]:
            if r["serial"] in mel:
                mel[r["serial"]] = {**mel[r["serial"]], "script": r["script"] or mel[r["serial"]].get("script", "")}
            else:
                mel[r["serial"]] = r
                order.append(r["serial"])
    sched = defaultdict(list)
    for s in chosen:
        if s["kind"] != "schedule":
            continue
        for r in s["rows"]:
            if r["serial"] not in sched and r["serial"] not in mel:
                order.append(r["serial"])
            sched[r["serial"]].append(r)
    # A file with only one kind of sheet leaves the other kind's fields alone (the MEL and the
    # schedule may come in separate uploads).
    drop = set()
    partial = not (any(s["kind"] == "mel" for s in chosen) and any(s["kind"] == "schedule" for s in chosen))
    scripts_only = all(s["kind"] == "scripts" for s in chosen) and bool(chosen)
    if not any(s["kind"] == "mel" for s in chosen):
        drop |= MEL_ONLY - {"script"} if any(s["kind"] == "scripts" for s in chosen) else MEL_ONLY
        if any(s["kind"] == "scripts" for s in chosen):
            drop |= SCRIPTS_LACK
    if not any(s["kind"] == "schedule" for s in chosen):
        drop |= SCHEDULE_ONLY
    out = []
    for seq, serial in enumerate(order):
        m = mel.get(serial, {})
        for n, s in enumerate(sched.get(serial) or [{}]):
            title = s.get("title") or m.get("title") or ""
            time, duration = s.get("time") or m.get("time"), s.get("duration") or m.get("duration")
            if s.get("time") and m.get("time"):
                # The schedule's own time, unless it is one plain time where the MEL has per-team ones
                # ("15:25" against "15:25 - A / 15:45 - B..."); the schedule's pairs ("18:00 + 18:20",
                # teams A&C) are its own.
                ours = parse_slots(s["time"], s.get("duration") or "", s.get("role") or "")
                mels = parse_slots(m["time"], m.get("duration") or "")
                if len(ours) == 1 and not ours[0][3] and any(x[3] for x in mels):
                    time, duration = m["time"], m.get("duration") or duration
            out.append({
                "key": (serial if n == 0 else f"{serial}-{chr(ord('a') + n)}")[:40],
                "serial": serial, "seq": seq * 10 + n,
                "day": (s.get("day") or m.get("day") or "")[:40],
                "time_text": (time or "")[:200], "duration": (duration or "")[:120],
                "title": title, "role": (s.get("role") or "")[:200],
                "players_text": (s.get("players") or "")[:300],
                "location": (s.get("location") or m.get("location") or "")[:200],
                "method": (m.get("method") or "")[:60],
                "script": m.get("script") or "", "outcomes": m.get("outcomes") or "",
                "documents": documents_lines(s.get("documents") or m.get("documents")),
                "optional": title.strip().lower().startswith("optional"),
            })
            for f in drop:
                out[-1].pop(f, None)
            if partial:  # an empty cell of a file that is half the picture never blanks the other half's value
                for f in SHARED:
                    if not out[-1].get(f):
                        out[-1].pop(f, None)
                if "title" not in out[-1]:
                    out[-1].pop("optional", None)
    if scripts_only:  # an event already here takes only its script from the document
        known = set(RolePlay.objects.filter(key__in=[r["key"] for r in out]).values_list("key", flat=True))
        for r in out:
            if r["key"] in known:
                for f in ("seq", "day", "time_text", "title", "documents", "optional"):
                    r.pop(f, None)
    return out


# --- role players ----------------------------------------------------------------------------------

SPLIT = re.compile(r"\s*(?:\+|,|&|/|;|\n|\s[-–]\s|\band\b)\s*")


def split_players(text):
    """"Kenyan RP 1 + Pierre" -> ["Kenyan RP 1", "Pierre"]; "n/a ..." and blanks -> []."""
    t = (text or "").strip()
    if _none(t) or t.lower().startswith(("n/a", "na ", "tbc", "tbd")):
        return []
    return [p for p in (" ".join(x.split()) for x in SPLIT.split(t)) if p and not _none(p)]


def candidates():
    """Who may be assigned a role play: role players, team leaders and the persona desk (never
    participants)."""
    return list(Person.objects.filter(role__in=("rp", "tl", "desk"), active=True).select_related("team"))


def match_player(name, people):
    """The Person a name in the sheet is (same name, else the only one with that first name), or None."""
    from .roster import key
    k = key(name)
    same = [p for p in people if key(p.name) == k]
    if len(same) == 1:
        return same[0]
    first = [p for p in people if key(p.name).split()[:1] == k.split()[:1]] if len(k.split()) == 1 else []
    return first[0] if len(first) == 1 else None


def resolve_players(text, people):
    """[(name, Person or None)] for a sheet's Role player cell."""
    return [(n, match_player(n, people)) for n in split_players(text)]


# --- plan and apply --------------------------------------------------------------------------------

def plan(recs):
    """Per record: new / unchanged / update / conflict (an ExCon edit the file would overwrite),
    and the events no longer in the file."""
    existing = {p.key: p for p in RolePlay.objects.all()}
    people = candidates()
    rows, new_names = [], set()
    for r in recs:
        play = existing.pop(r["key"], None)
        players = resolve_players(r["players_text"], people) if "players_text" in r else \
            [(p.name, p) for p in play.players.all()] if play else []
        new_names.update(n for n, p in players if not p)
        if not play:
            rows.append({"rec": r, "action": "new", "changes": [], "players": players})
            continue
        snap = play.imported or {}
        changes = []
        for f in FIELDS:
            if f not in r:
                continue  # not in this file's sheets
            new, cur = r.get(f), getattr(play, f)
            if f == "seq" or (f in snap and new == snap.get(f)) or new == cur:
                continue
            changes.append({"field": f, "current": cur, "new": new, "local_edit": f in snap and cur != snap.get(f)})
        action = "unchanged" if not changes else "conflict" if any(c["local_edit"] for c in changes) else "update"
        rows.append({"rec": r, "play": play, "action": action, "changes": changes, "players": players})
    missing = [p for p in existing.values() if _from_file(p)]
    return rows, missing, sorted(new_names)


def _from_file(play):
    """Whether a role play came from an import (not made by hand, RP-n, or from a meeting, CAL-n):
    only those are "no longer in the file"."""
    return bool(play.imported) and not play.event_id


def _started(play):
    return play.slots.exclude(status="pending").exists()


def build_slots(play, days=None, order=None):
    """(Re)create a role play's slots from its time text, duration and role. Never when one has
    started (in position, done or skipped): those stay as they are."""
    if _started(play):
        return False
    order = team_order() if order is None else order
    teams = {t.code.lower(): t for t in Team.objects.all()}
    play.slots.all().delete()
    for h, m, minutes, codes in parse_slots(play.time_text, play.duration, play.role, order):
        start = at(play.day, h, m, days)
        s = RolePlaySlot.objects.create(play=play, start=start, minutes=minutes, imported_start=start)
        s.teams.set([teams[c] for c in codes if c in teams])
    return True


@transaction.atomic
def apply(recs, overwrite_local=False, delete_missing=False, days=None, user=""):
    if days:  # added to the days known (a schedule sheet alone names no dates)
        conf.put("rp_days", json.dumps({**days_map(), **{k.lower(): v for k, v in days.items()}}))
    days = days_map()
    order = team_order()
    existing = {p.key: p for p in RolePlay.objects.all()}
    people = candidates()
    counts = {"new": 0, "updated": 0, "kept_local": 0, "players_added": 0, "deleted": 0}
    by_serial = {}
    for p in existing.values():
        by_serial.setdefault(p.serial, p)
    for r in recs:
        play = existing.pop(r["key"], None)
        is_new = play is None
        if is_new:
            play = RolePlay(key=r["key"])
            sibling = by_serial.get(r["serial"])  # 1-41-b from the schedule: 1-41's script, from the MEL
            for f in FIELDS:
                if f not in r and sibling is not None:
                    setattr(play, f, getattr(sibling, f))
        snap = play.imported or {}
        changed = set()
        for f in FIELDS:
            if f not in r:
                continue  # not in this file's sheets: left as it is
            new = r.get(f)
            if not is_new and f in snap and new == snap.get(f):
                continue  # not changed in the file since the last import: ExCon's edit (if any) stays
            if not is_new and f in snap and getattr(play, f) != snap.get(f) and not overwrite_local:
                counts["kept_local"] += 1
                continue
            if getattr(play, f) != new:
                setattr(play, f, new)
                changed.add(f)
        play.imported = {**snap, **{f: r[f] for f in FIELDS if f in r}}
        play.save()
        by_serial.setdefault(play.serial, play)
        if is_new or "players_text" in changed:
            assigned = []
            for name, p in resolve_players(play.players_text, people):
                if not p:
                    p = Person.objects.create(name=name[:200], role="rp")
                    people.append(p)
                    counts["players_added"] += 1
                assigned.append(p)
            play.players.set(assigned)
        if is_new or changed & {"day", "time_text", "duration", "role"} or not play.slots.exists():
            build_slots(play, days, order)
        counts["new" if is_new else "updated"] += bool(is_new or changed)
    _date_undated(days, order)
    if delete_missing:
        for play in existing.values():
            if _from_file(play) and not _started(play):
                play.delete()
                counts["deleted"] += 1
    audit("roleplay_import", json.dumps(counts), user)
    return counts


def _date_undated(days, order=None):
    """Sittings made before their day had a date have no start: once it has one, they are rebuilt
    from the time text (only role plays with no timed or started sitting). Returns how many got a start."""
    n = 0
    for play in RolePlay.objects.filter(slots__start__isnull=True).distinct():
        if not days.get(weekday(play.day) or "") or play.slots.filter(start__isnull=False).exists():
            continue
        if build_slots(play, days, order):
            n += play.slots.filter(start__isnull=False).count()
    return n


def redate(days, user=""):
    """New dates for the days (conf rp_days): every pending slot moves to its day's new date."""
    conf.put("rp_days", json.dumps(days))
    n = 0
    tz = ZoneInfo(settings.TIME_ZONE)
    for s in RolePlaySlot.objects.filter(status="pending").select_related("play"):
        if not s.start:
            continue
        local = s.start.astimezone(tz)
        new = at(s.play.day, local.hour, local.minute, days)
        if new and new != s.start:
            s.start = new
            s.save(update_fields=["start"])
            n += 1
    n += _date_undated(days)
    audit("roleplay_days", json.dumps(days), user)
    return n


# --- running the schedule --------------------------------------------------------------------------

def slots_for(person):
    """A person's slots: every slot of the role plays they play; a team leader's only where their
    team is (or all teams are) in it."""
    qs = (RolePlaySlot.objects.filter(play__players=person).select_related("play")
          .prefetch_related("teams", "play__players").order_by("start", "id"))
    if person.role == "tl":
        return [s for s in qs if not s.teams.all() or any(t.id == person.team_id for t in s.teams.all())]
    return list(qs)


def players_of(slot):
    """Who plays a slot (as slots_for)."""
    teams = {t.id for t in slot.teams.all()}
    return [p for p in slot.play.players.all() if p.active and (p.role != "tl" or not teams or p.team_id in teams)]


def has_role_plays(person):
    return bool(person) and RolePlay.objects.filter(players=person).exists()


def set_status(slot, status, by=""):
    if status not in ("pending", "ready", "done", "skipped"):
        raise ValueError(status)
    RolePlaySlot.objects.filter(pk=slot.pk).update(status=status, status_at=timezone.now(), status_by=by[:200])
    slot.status = status
    bump()


def slip(after, minutes, day=None, only=None, user=""):
    """Move every pending slot starting at or after `after` (aware) on that day by `minutes`
    (negative: earlier). only: a RolePlay to limit it to. Returns the slots moved; their players
    are told (tick sends the change)."""
    tz = ZoneInfo(settings.TIME_ZONE)
    qs = RolePlaySlot.objects.filter(status="pending", start__gte=after)
    if day is None:
        local = after.astimezone(tz)
        end = datetime.datetime.combine(local.date() + datetime.timedelta(days=1), datetime.time(0), tzinfo=tz)
        qs = qs.filter(start__lt=end)
    if only is not None:
        qs = qs.filter(play=only)
    moved = []
    now = timezone.now()
    for s in qs.select_related("play"):
        s.was_start = s.start
        s.start = s.start + datetime.timedelta(minutes=minutes)
        s.changed_at, s.reminded = now, ""
        s.save(update_fields=["start", "was_start", "changed_at", "reminded"])
        moved.append(s)
    if moved:
        audit("roleplay_slip", f"{len(moved)} slot(s) {minutes:+d} min from {after.astimezone(tz):%a %H:%M}", user)
        bump()
    return moved


# --- from SimexOS Calendar: a persona's meeting played as a role play ---------------------------------
# The bridge lives here, on the role-play side of the wall: the calendar (ops/calendar.py) only calls
# event_changed and for_event, and never reads a role play's script, outcomes or notes.

METHOD_OF_MODE = {"in_person": "F2F", "phone": "Phone", "vtc": "VTC"}


def _event_teams(ev):
    """The teams a meeting is for: its guests' teams, the organiser's if a team organised it."""
    return list(Team.objects.filter(pk__in=[a.team_id for a in ev.attendees.all() if a.team_id]).distinct())


def from_event(ev, user=""):
    """Make (or return) the role play of a persona's meeting: key CAL-<event id>, its title, method,
    place and length from the event, one sitting for its teams at its start. Returns the RolePlay."""
    rp = RolePlay.objects.filter(event=ev).first()
    if rp:
        return rp
    minutes = max(1, round((ev.ends_at - ev.starts_at).total_seconds() / 60))
    personas = [a.name or a.persona for a in ev.attendees.all() if a.persona]
    with transaction.atomic():
        rp = RolePlay.objects.create(key=f"CAL-{ev.id}", serial=f"CAL-{ev.id}", seq=100000 + ev.id, title=ev.title,
                                     role=", ".join(personas)[:200], location=ev.location[:200],
                                     method=METHOD_OF_MODE.get(ev.mode, "Other"), duration=f"{minutes} min", event=ev,
                                     time_text=timezone.localtime(ev.starts_at).strftime("%H:%M"),
                                     day=timezone.localtime(ev.starts_at).strftime("%A"))
        slot = RolePlaySlot.objects.create(play=rp, start=ev.starts_at, minutes=minutes, imported_start=ev.starts_at,
                                           status="skipped" if ev.status == "cancelled" else "pending")
        slot.teams.set(_event_teams(ev))
    audit("roleplay_from_event", f"{rp.key}: {ev.title[:80]}", user)
    bump()
    return rp


def event_changed(ev):
    """A meeting with a role play was moved, changed or cancelled: its sittings follow (moved: the
    players told, as after a slip; cancelled: skipped)."""
    plays = list(RolePlay.objects.filter(event_id=ev.id))
    if not plays:
        return
    now = timezone.now()
    minutes = max(1, round((ev.ends_at - ev.starts_at).total_seconds() / 60))
    for rp in plays:
        for s in rp.slots.all():
            if ev.status == "cancelled":
                if s.status != "skipped":
                    s.status, s.status_at, s.status_by = "skipped", now, "SimexOS Calendar (the meeting was cancelled)"
                    s.save(update_fields=["status", "status_at", "status_by"])
            elif s.start != ev.starts_at or s.minutes != minutes:
                s.was_start, s.start, s.minutes, s.changed_at, s.reminded = s.start, ev.starts_at, minutes, now, ""
                s.save(update_fields=["was_start", "start", "minutes", "changed_at", "reminded"])
            if ev.status != "cancelled":
                s.teams.set(_event_teams(ev))
        RolePlay.objects.filter(pk=rp.pk).update(title=ev.title, location=ev.location[:200],
                                                 method=METHOD_OF_MODE.get(ev.mode, "Other"), duration=f"{minutes} min")
    bump()


def for_event(ev):
    """The role play made from a meeting, for ExCon's and the desk's eyes: {"key", "title", "url"},
    or None. Never its script, outcomes or notes."""
    rp = RolePlay.objects.filter(event_id=ev.id).only("id", "key", "title").first()
    return {"key": rp.key, "title": rp.title, "url": f"/roleplay/{rp.id}/"} if rp else None


# --- the characters personas play ----------------------------------------------------------------

# Words too common in persona names and roles to tell one character from another.
CHAR_STOP = {"team", "undac", "simex", "office", "officer", "officers", "with", "from", "that", "this", "ministry",
             "department", "national", "director", "head", "manager", "coordinator", "representative", "general",
             "deputy", "chief", "senior", "local", "government", "public", "news", "media", "community", "leader",
             "agency", "services", "service", "affairs", "relief", "emergency", "humanitarian", "disaster", "management",
             "authority", "international", "organisation", "organization", "unit", "staff", "member", "contact",
             "assistant", "advisor", "adviser", "focal", "point", "desk", "minister", "secretary"}
CHAR_MAX = 4  # role plays per persona
EXCERPT = 2500  # characters of script per role play


def persona_list(text):
    """The usernames in RolePlay.personas ("dr-amani, moh-press"; an address is cut at @)."""
    return [w.split("@")[0].lower() for w in re.split(r"[\s,;]+", text or "") if w.strip()]


def _char_words(text):
    return {w for w in re.findall(r"[a-zà-ÿ]+", (text or "").lower()) if len(w) >= 4} - CHAR_STOP


def _play_words(p):
    """(the words of a role play's title and role, of its script), read once per RolePlay object."""
    if not hasattr(p, "_char_words"):
        p._char_words = _char_words(f"{p.title} {p.role}"), _char_words(p.script)
    return p._char_words


def characters(sender, ctx=None, local=None, plays=None, profiles=None):
    """The role plays that play this persona's character, best first: [(play, why)], why "linked"
    (ExCon named the persona on the role play) or "name" (the persona's name in its role, title or
    script). Whoever plays it, or whether anyone is assigned, doesn't matter: the desk answers as
    the persona and should sound like the character met face to face."""
    from .models import NpcProfile
    from .render import fill
    ctx = ctx or {}
    names = {x.lower() for x in (sender.local_part, local, fill(sender.local_part or "", ctx)) if x}
    plays = list(RolePlay.objects.all()) if plays is None else plays  # (personas_of passes them, read once)
    linked = [p for p in plays if names & set(persona_list(p.personas))]
    name = _char_words(fill(sender.display_name or "", ctx)) | _char_words((sender.local_part or "").replace("-", " "))
    prof = NpcProfile.objects.filter(sender=sender).first() if profiles is None else profiles.get(sender.id)
    role = (_char_words(f"{prof.role} {prof.organisation}") if prof else set()) - name
    # a word found in many role plays tells none apart
    seen = Counter(w for p in plays for w in (name | role) & (_play_words(p)[0] | _play_words(p)[1]))
    common = {w for w, n in seen.items() if n > max(2, len(plays) * 0.4)}
    name, role = name - common, role - common
    scored = []
    for p in plays:
        if p in linked or not (name or role):
            continue
        head, body = _play_words(p)
        score = 4 * len(name & head) + 2 * len(name & body) + 2 * len(role & head)
        if score >= 4:
            scored.append((-score, p.seq, p.id, p))
    scored.sort(key=lambda x: x[:3])
    return ([(p, "linked") for p in linked] + [(x[3], "name") for x in scored])[:CHAR_MAX]


def personas_of(play):
    """For the role play's page: (the personas ExCon linked, those found by name, the linked
    usernames that are no persona)."""
    from .models import Sender
    senders = list(Sender.objects.filter(team_leader=False).order_by("display_name", "local_part"))
    wanted = set(persona_list(play.personas))
    linked = [s for s in senders if s.local_part.lower() in wanted]
    unknown = sorted(wanted - {s.local_part.lower() for s in linked})
    from .models import NpcProfile
    plays = list(RolePlay.objects.all())
    profiles = {p.sender_id: p for p in NpcProfile.objects.filter(sender__in=senders)}
    by_name = [s for s in senders if s not in linked
               and any(p.id == play.id for p, _ in characters(s, plays=plays, profiles=profiles))]
    return linked, by_name, unknown


def character_excerpt(play, sender, ctx=None, limit=EXCERPT):
    """What a role play's script (and ExCon's notes) show of the character: all of a short script,
    else its start and the passages naming the persona."""
    from . import kb
    from .render import fill
    script = (play.script or "").strip()
    if len(script) > limit:
        words = sorted(_char_words(fill(sender.display_name or "", ctx or {})))
        parts = [script[:limit // 2].rstrip() + " …"]
        parts += ["… " + snip + " …" for _s, start, snip in kb.passages(script, words, width=limit // 4, limit=2)
                  if start > limit // 2]
        script = "\n".join(parts)
    out = script or "(no script)"
    if (play.notes or "").strip():
        out += "\nExCon's notes for the role players: " + play.notes.strip()[:800]
    return out


def bump():
    """Something on the board changed: open boards and phones reload (poll)."""
    conf.put("rp_v", uuid.uuid4().hex[:10])


def version():
    return conf.get("rp_v") or "0"


# --- checks ------------------------------------------------------------------------------------

CHECKS = {"double": "Role player double-booked", "time": "No time", "unassigned": "No role player",
          "location": "No location", "team": "Team in two places at once (fine if it splits up)"}


def _short(play):
    return f"{play.serial} {(play.title.splitlines() or [''])[0][:50]}".strip()


def grouped_checks(slots=None, plays=None):
    """checks() by kind, worst first: [{"kind", "label", "items"}]."""
    found = checks(slots, plays)
    return [{"kind": k, "label": label, "items": [c for c in found if c["kind"] == k]}
            for k, label in CHECKS.items() if any(c["kind"] == k for c in found)]


def checks(slots=None, plays=None):
    """What looks wrong on the schedule: [{"kind", "text", "play"}]. plays: role plays to flag when
    they have no sitting at all (their time couldn't be read); with slots None, every such one."""
    if slots is None:
        slots = list(RolePlaySlot.objects.select_related("play").prefetch_related("teams", "play__players"))
        plays = RolePlay.objects.filter(slots__isnull=True) if plays is None else plays
    out = []
    have = {s.play_id for s in slots}
    for p in plays or []:
        if p.id not in have:
            out.append({"kind": "time", "play": p, "text": f"{_short(p)} (no sitting: \"{p.time_text}\", "
                                                           f"{p.day or 'no day'})"})
    seen_plays = set()
    for s in slots:
        p = s.play
        if p.id in seen_plays:
            continue
        seen_plays.add(p.id)
        if not p.players.all() and not p.optional:
            out.append({"kind": "unassigned", "play": p, "text": _short(p)})
        if not p.location and p.method.lower().startswith("f2f"):
            out.append({"kind": "location", "play": p, "text": _short(p)})
    for s in slots:
        if not s.start:
            out.append({"kind": "time", "play": s.play, "text": f"{_short(s.play)} (\"{s.play.time_text}\", "
                                                                f"{s.play.day or 'no day'})"})
    timed = [s for s in slots if s.start and s.status != "skipped"]
    by_person = defaultdict(list)
    by_team = defaultdict(list)
    for s in timed:
        for person in players_of(s):
            by_person[person].append(s)
        for t in s.teams.all():
            by_team[t].append(s)
    for person, ss in by_person.items():
        for a, b in _overlaps(ss):
            out.append({"kind": "double", "play": b.play, "text": f"{person.name} is in {a.play.serial} "
                        f"({_hhmm(a)}) and {b.play.serial} ({_hhmm(b)}) at once"})
    for team, ss in by_team.items():
        for a, b in _overlaps(ss):
            if a.play_id != b.play_id:
                out.append({"kind": "team", "play": b.play, "text": f"{team.name} is in {a.play.serial} "
                            f"({_hhmm(a)}) and {b.play.serial} ({_hhmm(b)}) at once"})
    return out


def _hhmm(s):
    return timezone.localtime(s.start).strftime("%a %H:%M") if s.start else "?"


def _overlaps(slots):
    ss = sorted(slots, key=lambda s: s.start)
    out = []
    for i, a in enumerate(ss):
        a_end = a.start + datetime.timedelta(minutes=a.minutes or 1)
        for b in ss[i + 1:]:
            if b.start >= a_end:
                break
            if a.id != b.id:
                out.append((a, b))
    return out


# --- reminders (scheduler) ---------------------------------------------------------------------------

def lead():
    try:
        return max(0, int(conf.get("rp_lead") or DEFAULT_LEAD))
    except ValueError:
        return DEFAULT_LEAD


def describe(slot):
    """One line for a slot: "14:40 · 1-25 Immigration · Team A · Lagash airport"."""
    teams = ", ".join(t.name for t in slot.teams.all()) or "all teams"
    bits = [timezone.localtime(slot.start).strftime("%H:%M") if slot.start else "no time",
            f"{slot.play.serial} {slot.play.title.splitlines()[0][:60] if slot.play.title else ''}".strip(), teams]
    if slot.play.location:
        bits.append(slot.play.location)
    return " · ".join(bits)


def tick(now=None):
    """Remind each pending slot's players lead() minutes before it and at its start, tell them
    of changed slots, and tell ExCon of slots that started with nobody in position. Returns how
    many reminders went out. None outside the exercise day's hours (ops/days.py)."""
    now = now or timezone.now()
    from . import days
    if days.closed(now):
        return 0
    sent = 0
    soon = now + datetime.timedelta(minutes=lead())
    qs = (RolePlaySlot.objects.filter(status__in=("pending", "ready"), start__isnull=False,
                                      start__gte=now - datetime.timedelta(minutes=60), start__lte=soon)
          .select_related("play").prefetch_related("teams", "play__players"))
    for s in qs:
        stage = "start" if s.start <= now else "soon"
        if s.reminded == "start" or (stage == "soon" and s.reminded == "soon"):
            pass
        elif stage == "start" and (s.status == "ready" or s.start < now - datetime.timedelta(minutes=10)):
            RolePlaySlot.objects.filter(pk=s.pk).update(reminded="start")  # in position, or long past: no alert
        elif RolePlaySlot.objects.filter(pk=s.pk, reminded=s.reminded).update(reminded=stage):  # claimed
            when = "Now" if stage == "start" else f"In {max(1, round((s.start - now).total_seconds() / 60))} min"
            sent += remind(s, f"{when}: {s.play.serial} {s.play.role or s.play.title[:40]}".strip(), describe(s),
                           f"rp-{s.id}-{stage}")
        if s.status == "pending" and s.start <= now - datetime.timedelta(minutes=2):
            from . import notices
            who = ", ".join(p.name for p in players_of(s)) or "no role player assigned"
            notices.add(f"rp-late:{s.id}", "system", f"Role play {s.play.serial}: nobody in position",
                        describe(s), who, f"/roleplay/{s.play_id}/")
    changed = (RolePlaySlot.objects.filter(changed_at__isnull=False, status="pending")
               .select_related("play").prefetch_related("teams", "play__players"))
    for s in changed:
        if RolePlaySlot.objects.filter(pk=s.pk, changed_at=s.changed_at).update(changed_at=None):
            was = f" (was {timezone.localtime(s.was_start):%H:%M})" if s.was_start else ""
            sent += remind(s, f"Changed: {s.play.serial} now "
                              f"{timezone.localtime(s.start):%H:%M}{was}" if s.start else f"Changed: {s.play.serial}",
                           describe(s), f"rp-{s.id}-chg-{int(s.start.timestamp()) if s.start else 0}")
    return sent


def remind(slot, title, body, key, people=None):
    """Push title/body to the slot's players' devices; email those without one (conf rp_email)."""
    from . import push
    people = players_of(slot) if people is None else people
    if not people:
        return 0
    data = {"title": title[:120], "body": body[:200], "url": f"/inbox/rp/#slot-{slot.id}", "tag": f"rp-{slot.id}"}
    push.notify_people([p.id for p in people], data)
    if conf.flag("rp_email"):
        with_push = set(PushSubscription.objects.filter(person__in=people).values_list("person_id", flat=True))
        for p in people:
            if p.id not in with_push:
                email_reminder(p, title, body, f"{key}-{p.id}")
    return len(people)


def email_reminder(person, title, body, key):
    """A reminder by email (a Message of kind rp, written before the send)."""
    from . import logins, mailer, render
    from .models import Message
    addr = (person.personal_email or person.email or "").strip()
    if not addr or not render.EMAIL.match(addr) or render.PLACEHOLDER_DOMAIN.search(addr):
        return False
    link = (settings.MAIL_URL or settings.PUBLIC_URL).rstrip("/") + "/inbox/rp/"
    text = f"{body}\n\nYour role-play schedule: {link}\n"
    try:
        m = Message.objects.create(kind="rp", channel="email", target=f"{person.name} · role play", person=person,
                                   from_addr=logins.from_addr(), to=[addr], subject=title, text=text, idem_key=key[:200])
    except IntegrityError:
        return False  # already sent
    try:
        rid = mailer.get().send({"from": m.from_addr, "to": m.to, "subject": m.subject, "text": text}, m.idem_key)
    except Exception as e:
        Message.objects.filter(pk=m.pk).update(status="failed", error=str(e)[:500])
        return False
    Message.objects.filter(pk=m.pk).update(status="sent", sent_at=timezone.now(), resend_id=rid)
    return True


def reset():
    """Start afresh (ops/reset.py): every slot pending again at its imported time (slips
    undone), no reminders sent."""
    from django.db.models import F
    from django.db.models.functions import Coalesce
    RolePlaySlot.objects.update(status="pending", status_at=None, status_by="", reminded="", changed_at=None,
                                was_start=None, start=Coalesce(F("imported_start"), F("start")))
    from .models import RolePlaySeen
    RolePlaySeen.objects.all().delete()
    bump()
