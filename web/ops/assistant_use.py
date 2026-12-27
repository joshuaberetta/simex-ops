"""How participants use the Assistant (ExCon's /assistants/, "How it is used"): what they do with its
answers, computed from the chats and from AssistantEvents, nothing else stored.

A MailAction `asst_<kind>` (team and owner the person's, detail `turn` and the rest) is written when a person opens a source of an answer (a chip under it or a link
in its text), copies the answer or a document, downloads a document or rates the answer
(views_assistant.event / document; kinds source: url, title, where chip | text; copy: what answer |
doc; download: doc, format; rate: value 1 | -1 | 0, the latest counts). They are MailActions, like the
websites' reads, so no table of their own; left out of the inbox figures by their prefix. From those and the chats, `figures()` gives per person and in
all: answers with links and how many had one opened, answers copied, documents downloaded and saved,
ratings, follow-up questions, short questions, and how close each message a person sent to a persona
within `assistant.BEFORE` of asking is to what the Assistant wrote for them (`overlap`: the share of
the message's runs of five words found in those answers). `signs` lists patterns worth a look.

They are signs, not proof: someone who opens no link here may have read the page in another tab
(the websites' own reads are ops/web_reads.py), and the events exist only from the day this was
added. No model is called. ExCon's only: no participant, leader or desk page reads this."""

import re
from datetime import timedelta
from statistics import median

from django.utils import timezone

from . import assistant
from .models import AssistantTurn, DriveVersion, MailAction, Response

KINDS = ("source", "copy", "download", "rate")
PREFIX = "asst_"  # MailAction.action = PREFIX + kind
SAME = timedelta(seconds=20)  # the same thing done again within this is one event (a double click)
SHORT = 8  # words: a question shorter than this, with no file, is "short"
RUN = 5  # words in a run compared between a message and the Assistant's text
MIN_WORDS = 12  # a message shorter than this is not compared
MOSTLY, ADAPTED = 0.5, 0.15  # shares of a message found in the Assistant's text
MAX_TEXT = 60000  # characters of one text compared


def record(turn, person, kind, detail):
    """One MailAction `asst_<kind>`, unless the same was recorded a moment ago. Returns it or None."""
    if kind not in KINDS:
        return None
    detail = dict(detail, turn=turn.id)
    if kind != "rate":
        last = MailAction.objects.filter(person=person, action=PREFIX + kind).order_by("-id").first()
        if last and last.detail == detail and timezone.now() - last.at < SAME:
            return None
    return MailAction.objects.create(team=person.team, owner=person, person=person, action=PREFIX + kind, detail=detail)


def events(team=None, person=None):
    """{turn id: [(kind, detail), ...]} in the order they happened."""
    qs = MailAction.objects.filter(action__startswith=PREFIX)
    if team is not None:
        qs = qs.filter(team=team)
    if person is not None:
        qs = qs.filter(person=person)
    out = {}
    for action, detail in qs.order_by("id").values_list("action", "detail"):
        out.setdefault((detail or {}).get("turn"), []).append((action[len(PREFIX):], detail or {}))
    return out


def did(done):
    """What its person did with an answer, from its events [(kind, detail)]."""
    out = {"opened": [], "copied": 0, "downloaded": 0, "rating": 0}
    for kind, d in done:
        if kind == "source":
            title = d.get("title") or d.get("url") or "a source"
            if title not in out["opened"]:
                out["opened"].append(title)
        elif kind == "copy":
            out["copied"] += 1
        elif kind == "download":
            out["downloaded"] += 1
        elif kind == "rate":
            out["rating"] = d.get("value", 0)
    return out


def _words(text):
    return re.findall(r"[\w'’-]+", (text or "")[:MAX_TEXT].lower())


def _runs(words):
    return {" ".join(words[i:i + RUN]) for i in range(len(words) - RUN + 1)}


def overlap(message, written):
    """The share (0..1) of the message's runs of RUN words that are in `written` (texts the
    Assistant wrote); None when the message is too short to say."""
    words = _words(message)
    if len(words) < MIN_WORDS:
        return None
    mine = _runs(words)
    theirs = set()
    for text in written:
        theirs |= _runs(_words(text))
    return len(mine & theirs) / len(mine) if mine else None


def for_response(r):
    """What the record says of one message to a persona: {"kind": mostly | adapted, "share", "chat"}
    when its writer asked the Assistant within assistant.BEFORE and the message holds its text,
    else None (own words, too short to say, or no question asked). The same rule as figures()."""
    if not r.person_id or not r.received_at:
        return None
    near = list(AssistantTurn.objects.filter(chat__person_id=r.person_id, created_at__gte=r.received_at - assistant.BEFORE,
                                             created_at__lte=r.received_at).exclude(status="failed").order_by("id"))
    if not near:
        return None
    share = overlap(r.text or "", [t.answer or "" for t in near] + [d.get("body", "") for t in near for d in t.documents or []])
    if share is None or share < ADAPTED:
        return None
    return {"kind": "mostly" if share >= MOSTLY else "adapted", "share": round(share * 100), "chat": near[-1].chat_id}


NOTE = "Drafted with the Assistant"  # views_assistant's note on the Drive version it saves


def made_document(d, read=False):
    """Whether a team's file (a DocumentAnalysis) is one the Assistant wrote: the Drive version it
    saved (its note), or, with read (one file's own page), a Word file whose properties name the
    Assistant as its creator (docx_out.build), so one downloaded and then mailed counts too. Such a
    file shows "Made with the Assistant" where the AI-written estimate would be."""
    v = getattr(d, "drive_version", None)
    if v is not None and v.note == NOTE:
        return True
    if not read or not (d.filename or "").lower().endswith(".docx"):
        return False
    try:
        import io
        import zipfile
        f = v or d.file()
        if not f or (f.size or 0) > 5_000_000:
            return False
        with zipfile.ZipFile(io.BytesIO(f.content())) as z:
            info = z.getinfo("docProps/core.xml")
            if info.file_size > 20_000:
                return False
            return b"<dc:creator>SimexOS Assistant</dc:creator>" in z.read(info)
    except Exception:
        return False


def _linked(t):
    return any(s.get("url") for s in t.sources or []) or "](http" in (t.answer or "")


def _blank():
    return {"questions": 0, "answers": 0, "linked": 0, "opened": 0, "opens": 0, "copied": 0, "downloads": 0,
            "up": 0, "down": 0, "followups": 0, "short": 0, "words": [], "documents": 0, "saved": 0, "revised": 0,
            "used_unopened": 0, "sent": 0, "mostly": 0, "adapted": 0, "own": 0, "one_shot": 0, "chats": set()}


def figures(team=None):
    """{"total", "people": [...], "signs": [...], "messages": [...], "since"}: see the module's text."""
    turns = AssistantTurn.objects.select_related("chat", "chat__person", "chat__team").prefetch_related("files")
    done = events(team)
    if team is not None:
        turns = turns.filter(chat__team=team)
    turns = list(turns.exclude(status="failed").order_by("id"))
    total, people = _blank(), {}
    seen_chats, per_chat, by_person = set(), {}, {}
    file_ids = {s.get("file") for t in turns for s in t.saved or [] if s.get("file")}
    versions = {}
    for fid in DriveVersion.objects.filter(file_id__in=file_ids).values_list("file_id", flat=True):
        versions[fid] = versions.get(fid, 0) + 1
    for t in turns:
        p = t.chat.person
        row = people.setdefault(p.id, dict(_blank(), person=p, team=t.chat.team))
        by_person.setdefault(p.id, []).append(t)
        per_chat[t.chat_id] = per_chat.get(t.chat_id, 0) + 1
        ev = did(done.get(t.id, []))
        answered = bool((t.answer or "").strip() or t.documents)
        linked = answered and _linked(t)
        words = len(_words(t.question))
        used = ev["copied"] or ev["downloaded"] or bool(t.saved)
        for r in (total, row):
            r["questions"] += 1
            r["chats"].add(t.chat_id)
            r["answers"] += int(answered)
            r["linked"] += int(linked)
            r["opened"] += int(linked and bool(ev["opened"]))
            r["opens"] += len(ev["opened"])
            r["copied"] += int(bool(ev["copied"]))
            r["downloads"] += ev["downloaded"]
            r["up"] += int(ev["rating"] > 0)
            r["down"] += int(ev["rating"] < 0)
            r["followups"] += int(t.chat_id in seen_chats)
            r["short"] += int(words < SHORT and not t.files.all())
            r["words"].append(words)
            r["documents"] += len(t.documents or [])
            r["saved"] += len(t.saved or [])
            r["revised"] += sum(1 for s in t.saved or [] if versions.get(s.get("file"), 0) > 1)
            r["used_unopened"] += int(linked and used and not ev["opened"])
        seen_chats.add(t.chat_id)
    # messages to personas sent soon after asking: how much of each is the Assistant's text
    messages = []
    if by_person:
        sent = Response.objects.filter(person_id__in=by_person, kind="live").select_related("person", "team")
        if team is not None:
            sent = sent.filter(team=team)
        for r in sent.order_by("received_at"):
            near = [t for t in by_person[r.person_id]
                    if r.received_at - assistant.BEFORE <= t.created_at <= r.received_at]
            if not near:
                continue
            written = [t.answer or "" for t in near] + [d.get("body", "") for t in near for d in t.documents or []]
            share = overlap(r.text or "", written)
            if share is None:
                continue
            kind = "mostly" if share >= MOSTLY else "adapted" if share >= ADAPTED else "own"
            for row in (total, people[r.person_id]):
                row["sent"] += 1
                row[kind] += 1
            messages.append({"response": r, "person": r.person, "share": round(share * 100), "kind": kind,
                             "chat": near[-1].chat_id})
    for row in [total, *people.values()]:
        row["one_shot"] = sum(1 for c in row["chats"] if per_chat.get(c) == 1)
        row["chats"] = len(row["chats"])
        row["median_words"] = int(median(row["words"])) if row["words"] else 0
        del row["words"]
    first = MailAction.objects.filter(action__startswith=PREFIX).order_by("id").first()
    rows = sorted(people.values(), key=lambda r: (-r["questions"], r["person"].name))
    return {"total": total, "people": rows, "signs": _signs(rows),
            "messages": sorted(messages, key=lambda m: -m["share"])[:40],
            "since": first.at if first else None}


def _signs(rows):
    """Patterns worth ExCon's look, each with what it could mean and what to say about it. Signs,
    not proof: the wording says so."""
    out = []

    def add(r, text, hint, weight):
        out.append({"person": r["person"], "team": r["team"], "text": text, "hint": hint, "weight": weight,
                    "link": f"/assistants/chats/?person={r['person'].id}"})

    for r in rows:
        if r["mostly"]:
            add(r, f"{r['mostly']} of {r['sent']} message{'s' if r['sent'] != 1 else ''} sent to personas soon after "
                   "asking are mostly the Assistant's wording.",
                "Worth asking what they checked or changed before sending.", 3 * r["mostly"])
        if r["used_unopened"]:
            add(r, f"Copied, downloaded or saved {r['used_unopened']} answer{'s' if r['used_unopened'] != 1 else ''} "
                   "that had links, without opening one here.",
                "They may have read the pages elsewhere; if not, the figures in those answers went unchecked.",
                2 * r["used_unopened"])
        if r["linked"] >= 3 and not r["opened"]:
            add(r, f"Opened none of the links in {r['linked']} answers that had them.",
                "Suggest opening at least the source of any figure they pass on.", 2)
        if r["questions"] >= 4 and r["short"] * 2 > r["questions"]:
            add(r, f"{r['short']} of {r['questions']} questions are under {SHORT} words.",
                "Short questions get general answers: suggest saying who it is for, the place, the date and the format wanted.", 1)
        if r["chats"] >= 3 and not r["followups"]:
            add(r, f"{r['chats']} chats, one question each, never a follow-up.",
                "Suggest challenging an answer (\"what is your source for that?\") or asking it to revise a draft.", 1)
        if r["down"]:
            add(r, f"Rated {r['down']} answer{'s' if r['down'] != 1 else ''} not helpful.",
                "Read those chats: the question may need context, or the Assistant's instructions a change.", r["down"])
        if r["saved"] >= 2 and not r["revised"]:
            add(r, f"Saved {r['saved']} drafts to the Drive; none has a later version.",
                "The team may be filing first drafts as products.", 1)
    return sorted(out, key=lambda s: -s["weight"])[:60]
