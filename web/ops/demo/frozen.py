"""The seed's AI output, written once and frozen (web/docs/DEMO_PLAN.md §4): the Dashboard, the
notes panel, the reports, the persona memories and the desk's readings are full from the first
click, without the demo calling the model for the seed's own history.

    DEMO_MODE=1 manage.py demo_seed --with-ai    # a developer, locally, with a real key
    DEMO_MODE=1 manage.py demo_freeze            # writes ops/demo/content/ai.json

`demo_seed` without --with-ai (what the template build runs) loads ai.json and makes no model
call. The seed is deterministic: built into an empty database, every row gets the same id on
every build, and the generated documents the same bytes (files.steady_zip). So the frozen rows
keep their ids, as do the ids inside them (ThreadReview.upto, AiGrade.scores' criterion ids,
PersonaMemory.upto_*...). Two things aren't the same from build to build and are translated:
conversation ids (Mail.thread, random) are written as the id of the conversation's first Mail,
and times move by the difference between the two builds' T0.

The `fingerprint` (the content files, VERSION, and per model how many rows the seed made and its
highest id) is stored by every build and in ai.json: ai.json is loaded only into a build with the
same fingerprint, so a changed story never gets readings of another one's mail. Re-run
--with-ai and demo_freeze when it changes (tests/test_demo_seed.py fails until then)."""

import hashlib
import json
import logging
from datetime import datetime, timedelta

from django.apps import apps
from django.core import serializers
from django.db import connection, models, transaction

from . import seed

log = logging.getLogger(__name__)
PATH = seed.CONTENT / "ai.json"
FINGERPRINT_KEY = "demo_seed_fingerprint"
T0_KEY = "demo_seed_t0"


def ai_models():
    from .. import models as m
    return [m.ReplyAnalysis, m.AiGrade, m.InjectReview, m.DocumentAnalysis, m.ThreadReview, m.MailReview,
            m.PersonaMemory, m.AiReport, m.ExerciseReport, m.Report, m.ReplySuggestion, m.AssistantChat,
            m.AssistantTurn]


# Left out of the fingerprint: rows the AI runs make besides their readings (it is taken before),
# and the blob store's own (BLOB_STORE local or s3 has them, db none; no reading points at one).
NOT_COUNTED = {"ops.blob", "ops.aicall", "ops.notice", "ops.noticestate", "ops.filetext", "ops.desknotice", "sessions.session"}
DESK_AI = ("ai_upto", "ai_status", "ai_need", "ai_urgency", "ai_ask", "ai_reason", "ai_at")
THREADED = {"ops.threadreview": "thread", "ops.replysuggestion": "thread"}  # fields holding a conversation id
# Seed rows the AI fills in: only these fields are frozen, by id (the seed's ids are steady).
FILLED = {"ops.recording": ("read_status", "summary", "points", "asks", "commitments", "read_model")}


def counts():
    """Per model (but the AI's): how many rows and the highest id, as "n:top"."""
    skip = {m._meta.label_lower for m in ai_models()} | NOT_COUNTED
    out = {}
    for model in sorted(apps.get_models(), key=lambda m: m._meta.label_lower):
        label = model._meta.label_lower
        if label in skip or not isinstance(model._meta.pk, models.AutoField):
            continue
        agg = model._base_manager.aggregate(n=models.Count("pk"), top=models.Max("pk"))
        if agg["n"]:
            out[label] = f"{agg['n']}:{agg['top']}"
    return out


def fingerprint():
    h = hashlib.sha256(f"v{seed.VERSION}".encode())
    for p in sorted(seed.CONTENT.iterdir()):
        if p.is_file() and p.name != PATH.name:
            h.update(p.name.encode() + p.read_bytes())
    h.update(json.dumps(counts(), sort_keys=True).encode())
    return h.hexdigest()


def stamp(t0):
    """At the end of every build, before any AI: what this build is."""
    from .. import conf
    conf.put(FINGERPRINT_KEY, fingerprint())
    conf.put(T0_KEY, t0.isoformat())


# --- conversation ids ---------------------------------------------------------------------------

def _thread_ref(thread):
    from ..models import Mail
    if not thread or thread.startswith("chat:"):
        return thread
    first = Mail.objects.filter(thread=thread).order_by("id").values_list("id", flat=True).first()
    return f"@mail:{first}" if first else thread


def _thread_of(ref):
    from ..models import Mail
    if not (ref or "").startswith("@mail:"):
        return ref
    return Mail.objects.filter(pk=int(ref[6:])).values_list("thread", flat=True).first() or ""


# --- freeze -------------------------------------------------------------------------------------

def freeze(path=PATH):
    """Write what the AI made for this build to path. Returns the number of rows."""
    from .. import conf
    from ..models import DeskConversation
    rows = []
    for model in ai_models():
        data = serializers.serialize("python", model._base_manager.order_by("pk"))
        field = THREADED.get(model._meta.label_lower)
        for r in data:
            if field:
                r["fields"][field] = _thread_ref(r["fields"][field])
        rows += data
    desk = [{"thread": _thread_ref(d.thread), **{k: getattr(d, k) for k in DESK_AI}}
            for d in DeskConversation.objects.exclude(ai_status="").order_by("id")]
    filled = {label: [{"id": pk, **vals} for pk, *rest in apps.get_model(label)._base_manager.order_by("pk")
                      .values_list("pk", *fields) for vals in [dict(zip(fields, rest))]]
              for label, fields in FILLED.items()}
    out = {"_doc": "Made by manage.py demo_freeze (ops/demo/frozen.py): SimexOS AI's readings of the demo's seed. "
                   "Never edit by hand; re-run demo_seed --with-ai and demo_freeze when the story changes.",
           "version": seed.VERSION, "fingerprint": conf.get(FINGERPRINT_KEY), "t0": conf.get(T0_KEY),
           "rows": rows, "desk": desk, "filled": filled}
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str, sort_keys=True) + "\n")
    return len(rows) + len(desk)


# --- load ---------------------------------------------------------------------------------------

from .rebase import SCENARIO_FIELDS  # noqa: E402


def _current_reviews():
    """The frozen reviews of the unsent injects are this build's: marked as read from the inject
    as it is now, so a visitor's sandbox doesn't spend its first model calls reading them again
    (the hash also covers the instructions and the model, which move on between freezes)."""
    from .. import ai, checks
    from ..models import InjectReview, Sender
    files, senders = checks.files_by_inject(), {s.local_part: s for s in Sender.objects.all()}
    prompt = ai.system("inject")
    for rv in InjectReview.objects.filter(status="done").select_related("inject"):
        h = ai.review_hash(rv.inject, files.get(rv.inject_id, []), senders, prompt)
        if h != rv.input_hash:
            InjectReview.objects.filter(pk=rv.pk).update(input_hash=h)


def _shift(model, fields, delta):
    for f in model._meta.concrete_fields:
        if isinstance(f, models.DateTimeField) and fields.get(f.name) and f.name not in SCENARIO_FIELDS:
            v = fields[f.name]
            v = datetime.fromisoformat(v) if isinstance(v, str) else v
            fields[f.name] = (v + delta).isoformat()


def _story_dates(data, t0, delta):
    """The frozen texts name the real day they were written on ("Tue 24 Nov 10:59", from the labels
    SimexOS AI was given): in a sandbox, weeks later, those read as dates from nowhere. Each is
    rewritten as the story's time of that moment (the simulation clock's), which never moves."""
    import re
    from django.utils import timezone
    from .. import simclock
    tz = timezone.get_current_timezone()
    months = {(t0 + timedelta(days=d)).strftime("%b") for d in (-3, 0, 3)}
    full = {(t0 + timedelta(days=d)).strftime("%B") for d in (-3, 0, 3)}
    rx = re.compile(r"(?P<wd>(?:Mon|Tues?|Wed(?:nes)?|Thu(?:rs)?|Fri|Sat(?:ur)?|Sun)(?:day)?,? )?(?P<d>\d{1,2}) "
                    r"(?P<m>" + "|".join(sorted(full | months, key=len, reverse=True)) + r")\b"
                    r"(?P<y>,? " + str(t0.year) + r")?(?P<sep>,? (?:at )?)?(?P<t>(?<= )\d{1,2}:\d{2})?")

    def one(m):
        month = next(i for i in range(1, 13) if datetime(2000, i, 1).strftime("%B").startswith(m["m"][:3]))
        hh, mm = (int(x) for x in m["t"].split(":")) if m["t"] else (12, 0)
        try:
            real = datetime(t0.year, month, int(m["d"]), hh, mm, tzinfo=tz) + delta
        except ValueError:
            return m[0]
        sim = simclock.at(real)
        if not sim:
            return m[0]
        sim = timezone.localtime(sim)
        long = len(m["m"]) > 3
        out = (sim.strftime("%A " if m["wd"] and "day" in m["wd"] else "%a ") if m["wd"] else "") \
            + f"{sim.day:02d} " + sim.strftime("%B" if long else "%b")
        if m["y"]:
            out += f" {sim.year}"
        if m["t"]:
            out += (m["sep"] or " ") + sim.strftime("%H:%M")
        elif m["sep"]:
            out += m["sep"]
        return out

    def walk(v):
        if isinstance(v, str):
            return rx.sub(one, v) if any(k in v for k in months) else v
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v

    for r in data["rows"]:
        r["fields"] = walk(r["fields"])
    data["desk"] = walk(data["desk"])
    data["filled"] = walk(data.get("filled", {}))


def matches(path=PATH):
    """Whether ai.json was made from a build like this one ("" if so, else why not)."""
    from .. import conf
    if not path.exists():
        return "no ai.json yet"
    data = json.loads(path.read_text())
    if data.get("fingerprint") != conf.get(FINGERPRINT_KEY):
        return "ai.json was made from another version of the seed: re-run demo_seed --with-ai and demo_freeze"
    return ""


@transaction.atomic
def load(path=PATH):
    """Put the frozen readings into this build (after stamp()). Returns the number of rows, or
    0 (logged) when ai.json doesn't match this build."""
    from .. import conf
    from ..models import DeskConversation
    why = matches(path)
    if why:
        log.warning("Demo seed: no frozen AI readings loaded: %s.", why)
        return 0
    data = json.loads(path.read_text())
    delta = datetime.fromisoformat(conf.get(T0_KEY)) - datetime.fromisoformat(data["t0"])
    by_label = {m._meta.label_lower: m for m in ai_models()}
    n = 0
    _story_dates(data, datetime.fromisoformat(data["t0"]), delta)
    for r in data["rows"]:
        model = by_label[r["model"]]
        field = THREADED.get(r["model"])
        if field:
            r["fields"][field] = _thread_of(r["fields"][field])
        _shift(model, r["fields"], delta)
    for obj in serializers.deserialize("python", data["rows"]):
        obj.save()  # its own id: the seed's ids are the same on every build
        n += 1
    for d in data["desk"]:
        thread = _thread_of(d.pop("thread"))
        if d.get("ai_at"):
            d["ai_at"] = datetime.fromisoformat(d["ai_at"]) + delta
        DeskConversation.objects.update_or_create(thread=thread, defaults=d)
        n += 1
    for label, rows in data.get("filled", {}).items():
        model = apps.get_model(label)
        for r in rows:
            n += model._base_manager.filter(pk=r.pop("id")).update(**r)
    _reset_sequences()
    _current_reviews()
    _example_use()
    return n


def _example_use():
    """What the story's people did with the Assistant's answers (ops/assistant_use.py), so ExCon's
    "How it is used" isn't empty: made here, after the fingerprint, from the frozen chats."""
    from ..models import AssistantTurn, MailAction
    if MailAction.objects.filter(action__startswith="asst_").exists():
        return
    turns = AssistantTurn.objects.filter(status="done").select_related("chat__person", "chat__team").order_by("id")
    for i, t in enumerate(turns):
        p, at = t.chat.person, (t.finished_at or t.created_at) + timedelta(minutes=1)
        web = next((x for x in t.sources or [] if x.get("url")), None)
        todo = []
        if web and i % 2 == 0:
            todo.append(("source", {"url": web["url"], "title": web.get("title", ""), "where": "chip"}))
        if i % 3 != 1:
            todo.append(("copy", {"what": "answer", "doc": ""}))
        if t.documents and i % 2 == 0:
            todo.append(("download", {"doc": t.documents[0]["id"], "format": "docx"}))
        if i % 3 == 0:
            todo.append(("rate", {"value": 1}))
        elif i % 5 == 4:
            todo.append(("rate", {"value": -1}))
        for k, (kind, detail) in enumerate(todo):
            MailAction.objects.create(team=t.chat.team, owner=p, person=p, action="asst_" + kind,
                                      detail=dict(detail, turn=t.id), at=at + timedelta(seconds=20 * k))


def _reset_sequences():
    """Explicit ids were written: the next row of each table must come after them (Postgres)."""
    if connection.vendor != "postgresql":
        return
    from django.core.management.color import no_style
    with connection.cursor() as c:
        for sql in connection.ops.sequence_reset_sql(no_style(), ai_models()):
            c.execute(sql)


# --- running the AI over the seed (demo_seed --with-ai) -----------------------------------------

def run_ai(max_rounds=400, out=print):
    """Every AI reading of the seed, until nothing is left: replies, rubric suggestions, documents,
    the desk's readings, conversations' notes, persona memories, inject reviews; then the exercise
    summary and the reports. Uses the real model (ai.enabled() must be true)."""
    from .. import ai, conf, mail_notes, report
    if not ai.enabled():
        raise seed.Refused("--with-ai needs SimexOS AI: set ANTHROPIC_API_KEY (or AI_PROVIDER=bedrock).")
    from .. import assistant, suggest
    assistant.RUN_INLINE = suggest.RUN_INLINE = True
    saved = {k: conf.get(k) for k in ("mail_review", "ai_memory", "desk_triage")}
    for k in ("mail_review", "ai_memory", "desk_triage"):
        conf.put(k, "1")
    ai.RUN_INLINE = True
    try:
        mail_notes.discover()
        for i in range(max_rounds):
            n = ai.tick()
            out(f"AI round {i + 1}: {n} reading(s)")
            if not n:
                break
        _ask_the_assistant()
        _suggest_a_reply()
        ai.start_summary("live", user="seed")
        report.start("live", user="seed")
    finally:
        for k, v in saved.items():
            conf.put(k, v)


def _ask_the_assistant():
    """The visitor's Assistant has a chat already: road access, and a situation report drafted."""
    from .. import assistant
    from ..models import AssistantChat, Person
    spec = seed.content("extras.json")["assistant"]
    p = Person.objects.get(user__username=spec["login"])
    assistant.start(AssistantChat.objects.create(person=p, team=p.team), spec["question"])


def _suggest_a_reply():
    """A suggested answer waiting on the persona desk, for a team's message still unanswered."""
    from .. import suggest
    from ..models import Mail, Response
    spec = seed.content("extras.json")["suggest"]
    r = (Response.objects.filter(inject__mel_id=spec["inject"], team__code=spec["team"]).order_by("-id").first())
    desk = Mail.objects.filter(team=None, owner=None, folder="inbox", desk_response=r).first() if r else None
    if desk:
        suggest.start(r, desk.thread, "", spec["user"])
