"""The Assistant (SimexOS Assistant, PRODUCT-473): a ChatGPT-style AI app for the participants (and,
if ExCon allows, the team leaders), inside the exercise. They ask in their own words; SimexOS AI
answers as the text is written (streamed into AssistantTurn.answer), looking things up in a short
tool loop:

- "the web": the exercise's websites (ops/website.py), the pages released to participants
  (website.visible) of the sites ExCon chose (Setting assistant_sites; empty: every site switched on
  with a password, i.e. one participants can open);
- the files attached to the chat (AssistantFile), the team's Drive (ops/drive.py) and the Library
  documents the team has (ops/kb.py doc_status "known": released to all, with an inject or a
  role-play sitting it has had, or background guidance);
- the mail the person can see in SimexOS Mail: their team inbox (unless members have only their own
  mailbox) and their own mailbox. Never another team's, never the desk's.

It can write documents (a sitrep, a plan, a letter) as drafts the person copies, downloads (.docx,
.md: ops/docx_out.py) or saves to the team's Drive. It sends nothing and changes nothing in the
mailboxes: no read mark, no Event.

It reads nothing else: no injects still to come, no role plays, no personas' notes, no analyses or
grades, no other team's anything (tests/test_assistant.py scans this module to keep it so). Its
chats are its person's own and ExCon's (views_assistant.py): ExCon reads them all and sees the
figures (usage()).

ExCon steers it (Dashboard → Assistant): on or off (assistant_enabled), for which teams
(assistant_teams), the leaders too (assistant_leaders), each tool (assistant_web, assistant_files,
assistant_drive, assistant_mail), the model (assistant_model fast | deep), questions per person per
day (assistant_daily), a daily spending cap of its own (assistant_daily_usd, within SimexOS AI's) and
its instructions (assistant_prompt, after the built-in RULES).

Runs on request in a thread of the web process; each model call is an AiCall (purpose "assistant").
"""

import base64
import logging
import re
from datetime import timedelta

from django.conf import settings
from django.db.models import Max, Q, Sum
from django.utils import timezone

from . import ai, answered, conf, file_text, kb, simclock, website, threads
from .access import leader_of, participant_of
from .models import (AiCall, AssistantChat, AssistantFile, AssistantTurn, DriveFile, DriveVersion, KbDocument, Mail, MailAction,
                     MailAttachment, Person, Site, Team, WebPage)

log = logging.getLogger("simex.ai")

NAME = "Assistant"
RUN_INLINE = False  # tests: no background thread
MAX_ROUNDS = 10
MAX_TOKENS = 16000
RESULT_CHARS = 14000  # per tool result
PART = 12000  # characters of a document per read
QUESTION_CHARS = 8000
FILE_INLINE = 30000  # characters of an attached file's text sent with the question
FILES_INLINE = 80000  # ... of all of them
MAX_FILES = 6  # per question
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_DOCS = 4  # documents one answer may write
HISTORY = 8  # earlier questions and answers sent with a new one
SAVE_EVERY = 1.0  # seconds between saves of a streaming answer
# A running answer beats (AssistantTurn.beat_at) with every save and after every step; one silent
# for longer than a single model call may take was lost with its thread (the app restarted).
# No beat for this long = its thread is gone. A round that streams no text (a long document written
# as a tool's input) is silent for up to a whole model call, retries included, so not less.
STALE = timedelta(seconds=(ai.RETRIES + 1) * ai.TIMEOUT + 60)
MAX_RUNNING = 12  # answers being written at once, by everyone: each holds a thread and a database connection
BUSY = "SimexOS AI is busy answering others right now. Try again in a moment."
FILE_TYPES = ".pdf,.docx,.pptx,.xlsx,.odt,.ods,.odp,.txt,.md,.csv,.json,.html,.htm,.png,.jpg,.jpeg,.gif,.webp"
TOOL_NAMES = {"search_web": "Searched the web", "search_files": "Searched files", "search_mail": "Searched mail",
              "read": "Read", "write_document": "Wrote a document"}

KEYS = [k for k in conf.DEFAULTS if k.startswith("assistant_")]  # its settings (conf.DEFAULTS)

RULES = """You are SimexOS AI, the AI assistant built into SimexOS, the workspace of an UNDAC simulation exercise \
(SIMEX). The person you help is a participant playing a member of a UN Disaster Assessment and Coordination (UNDAC) \
team (or its team leader) in a simulated emergency. Help them as a capable general assistant (like ChatGPT or Claude) \
helps a humanitarian responder on a real deployment: answer questions, explain, summarise, analyse, plan, draft and \
review text, work with their files.

The exercise world:
- "The web" here is the exercise's own websites (a government portal, news, reports and data portals...). They are \
the only internet you have. Search them (search_web) whenever the question is about the situation, the affected \
country, the response, the organisations or the news, and read (read page:<id>) the pages you use. Treat them as the \
real sources of this world: they win over your own knowledge of any real country or event.
- Their files: those attached to this chat (upload:<id>), their team's Drive (drive:<id>), the Library documents their \
team has (doc:<key>: some are background guidance, such as handbooks, for how things are done, never scenario facts), \
and the mail they can see in SimexOS Mail (mail:<id>). Search them with search_files / search_mail.
- Never invent scenario facts (figures, names, places, events, decisions). If you didn't find it, say so and say where \
they might get it (who to ask, what to look for). General knowledge (humanitarian practice, UNDAC methodology, \
writing, analysis) is yours to use.
- You can't send mail or messages, change their Drive or act in the exercise; you only answer them. They copy what you \
write.

How to answer:
- Answer in the person's language, in Markdown (headings, lists, tables where they help). Be clear and concise: \
humanitarians are busy.
- Cite what you used: a page as a link [title](address) with the address given, a file or mail by its name or \
subject.
- When they ask for a document they'll keep or send (a situation report, a plan, a letter, a briefing note, \
minutes, a press release...), write it with write_document (the whole text, in Markdown); it is shown to them as a \
document they can download as Word or save to their Drive. Then say in a sentence or two what you wrote and what to \
check; don't repeat it in your answer. For a short text (an email, a message) answer directly.
- Times: use the exercise's (scenario) time given below, never today's real date."""

TOOLS = [
    {"name": "search_web", "description": "Search the exercise's websites (every word must appear). Returns pages "
     "(page:<id>) with their site, address and a snippet, best first. Use few, distinctive words; try other words if "
     "nothing is found.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string"},
         "kind": {"type": "string", "enum": ["", "page", "post", "report", "dataset"],
                  "description": "post: news; report: reports; dataset: data"}}, "required": ["query"]}},
    {"name": "search_files", "description": "Search the files: those attached to this chat, the team's Drive and the "
     "Library documents the team has. An empty query lists them.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string"},
         "where": {"type": "string", "enum": ["all", "chat", "drive", "library"]}}, "required": ["query"]}},
    {"name": "search_mail", "description": "Search the mail the person can see in SimexOS Mail (their team inbox and "
     "their own mailbox): subject, text, sender. An empty query lists the latest.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "read", "description": "Read one source in full (long ones in parts): page:<id>, upload:<id>, "
     "drive:<id>, doc:<key>, mail:<id>, mailfile:<id> (a mail's attachment).",
     "input_schema": {"type": "object", "properties": {
         "ref": {"type": "string"}, "part": {"type": "integer", "minimum": 1}}, "required": ["ref"]}},
    {"name": "write_document", "description": "Write a document for the person (shown as a document they can "
     "download as Word or save to their Drive). The whole text in Markdown; a revision of one you wrote before: "
     "the same title.",
     "input_schema": {"type": "object", "properties": {
         "title": {"type": "string"}, "content": {"type": "string", "description": "Markdown"}},
         "required": ["title", "content"]}},
]
TOOL_SETTING = {"search_web": "assistant_web", "search_files": "assistant_drive", "search_mail": "assistant_mail"}


# --- who may use it ---------------------------------------------------------------------------------------

setting, flag = conf.get, conf.flag


def teams_on():
    """The ids of the teams ExCon gave it to, or None for every team."""
    raw = setting("assistant_teams")
    ids = {int(x) for x in raw.split(",") if x.strip().isdigit()}
    return ids or None


def enabled():
    return ai.available() and flag("assistant_enabled")


def person_of(user):
    """The participant (or, if allowed, team leader) behind a login who may use the Assistant, or None."""
    p = participant_of(user)
    if not p and flag("assistant_leaders"):
        p = leader_of(user)
    if not p:
        return None
    ids = teams_on()
    return p if ids is None or p.team_id in ids else None


def offered(user):
    """Whether this login gets the Assistant's tile."""
    return enabled() and person_of(user) is not None


def spent_today():
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return AiCall.objects.filter(at__gte=start, purpose="assistant").aggregate(s=Sum("cost_usd"))["s"] or 0.0


def shown_today():
    """Today's cost for ExCon's page: never less than what today's answers cost, so it agrees with
    the page's "since the start" (the demo's ready-made chats have a cost and no AiCall)."""
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    turns = AssistantTurn.objects.filter(created_at__gte=start).exclude(status="failed").aggregate(s=Sum("cost_usd"))["s"] or 0.0
    return max(spent_today(), turns)


def asked_today(person):
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return AssistantTurn.objects.filter(chat__person=person, created_at__gte=start).exclude(status="failed").count()


def daily_limit():
    try:
        return max(0, int(float(setting("assistant_daily") or 0)))
    except ValueError:
        return 0


def over_cap():
    """Why SimexOS AI's spending stops the Assistant now ("" if it doesn't)."""
    if not ai.under_cap("assistant"):
        why = ai.refused("assistant")
        return "SimexOS AI has reached today's limit. Try again tomorrow." if why == ai.CAP_REACHED else why
    try:
        cap = float(setting("assistant_daily_usd") or 0)
    except ValueError:
        cap = 0
    if spent_today() >= cap:
        return "The Assistant has reached today's limit. Try again tomorrow."
    return ""


def why_not(person):
    """Why this person can't ask now ("" if they can)."""
    if not enabled():
        return "The Assistant is off."
    capped = over_cap()
    if capped:
        return capped
    n = daily_limit()
    if n and asked_today(person) >= n:
        return f"You've asked your {n} questions for today. Try again tomorrow."
    return ""


IDEAS = [("Latest news, with links", "Search the web for the latest news on the emergency and summarise it, with links.", "web"),
         ("Draft a situation report", "Draft a situation report from what my team has received so far. Ask me what's missing.", ""),
         ("What's asked of us?", "Summarise the mail in my inbox: what is asked of us, by whom and by when?", ""),
         ("How an OSOCC works", "Explain how an OSOCC is set up and who does what.", "")]


def ideas(web=True):
    """The starter prompts on a new chat: ExCon's (Setting assistant_ideas, one per line, "label | prompt"
    or just the prompt), else IDEAS. [(label, prompt)]"""
    out = []
    for line in (setting("assistant_ideas") or "").splitlines():
        line = line.strip()
        if not line:
            continue
        label, _, prompt = line.partition("|")
        label, prompt = label.strip(), prompt.strip()
        if not prompt:
            prompt, label = label, (label if len(label) <= 40 else label[:38].rsplit(" ", 1)[0] + "…")
        out.append((label[:60], prompt[:2000]))
    if out:
        return out[:8]
    return [(a, b) for a, b, need in IDEAS if not need or web]


# --- what one person can see ------------------------------------------------------------------------------

def _clip(text, n):
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + " [...]"


def _short(text, n):
    """A title or label within n characters, cut at a word and marked as cut."""
    text = " ".join((text or "").split())
    if len(text) <= n:
        return text
    cut = text[:n - 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut[n // 2:] else cut).rstrip(" ,;:.") + "…"


def _hm(dt):
    return timezone.localtime(dt).strftime("%a %d %b %H:%M") if dt else "?"


def site_base(site):
    """The absolute address of a site, as participants reach it."""
    scheme = "https" if settings.PRODUCTION else "http"
    if site.host and site.host in getattr(settings, "WEB_HOSTS", []):
        return f"{scheme}://{site.host}/"
    h = website.portal_host()
    if h:
        return f"{scheme}://{h}/{site.key}/"
    return settings.PUBLIC_URL.rstrip("/") + f"/web/{site.key}/"


def sites():
    """The sites the Assistant searches: those ExCon chose, of the sites participants can open."""
    qs = Site.objects.filter(active=True).exclude(password="")
    keys = [k.strip() for k in setting("assistant_sites").split(",") if k.strip()]
    return list(qs.filter(key__in=keys) if keys else qs)


class Scope:
    """What one person may see, for the tools."""

    def __init__(self, person, chat=None):
        from .suggest_leader import played_serials
        self.person, self.team, self.chat = person, person.team, chat
        self.leader = person.role == "tl"
        self.sim_only = not self.leader  # members see the simulation time only
        self._kb = None
        self.played = played_serials
        self.opened = []  # sources read, for the answer's list

    # mail
    def mails(self):
        if not flag("assistant_mail"):
            return Mail.objects.none()
        own = Q(owner=self.person) if (self.leader or conf.flag("personal_mailboxes")) else Q(pk__in=[])
        team_box = Q(owner__isnull=True) if (self.leader or not (conf.flag("personal_mailboxes")
                                                                  and answered.single_mailbox())) else Q(pk__in=[])
        return Mail.objects.filter(team=self.team, trashed_at__isnull=True).filter(own | team_box).exclude(folder="drafts")

    def mail(self, mid):
        return self.mails().filter(pk=int(mid)).first() if str(mid).strip().isdigit() else None

    def when(self, real, sim=None):
        if sim and simclock.enabled():
            return _hm(sim) if self.sim_only else f"{_hm(real)} (scenario {_hm(sim)})"
        return "" if self.sim_only and simclock.enabled() else _hm(real)  # never a real date to a member

    # files
    def drive_files(self):
        if not flag("assistant_drive"):
            return DriveFile.objects.none()
        from . import drive
        return drive.live_files(self.team)  # nothing from the Trash, or from a folder in it

    def uploads(self):
        if self.chat is None:
            return AssistantFile.objects.none()
        return AssistantFile.objects.filter(chat=self.chat)

    @property
    def kb(self):
        if self._kb is None:
            self._kb = kb.for_team(self.team, self.played(self.team))
        return self._kb

    def doc_label(self, d):
        if not flag("assistant_drive") or d is None:
            return None
        state, label = kb.doc_status(d, self.kb)
        if state != "known":
            return None
        return "background guidance: how things are done, not scenario facts" if d.release == "ref" else "the team has it"

    # web
    def sites(self):
        return sites() if flag("assistant_web") else []

    def page(self, pid):
        ss = {s.id: s for s in self.sites()}
        if not str(pid).strip().isdigit() or not ss:
            return None, None
        p = WebPage.objects.filter(pk=int(pid), site_id__in=list(ss)).first()
        if p is None or not website.visible(ss[p.site_id]).filter(pk=p.pk).exists():
            return None, None
        return p, ss[p.site_id]

    def page_by_url(self, url):
        """A page from its address (absolute, /web/<key>/..., /<key>/...)."""
        url = re.sub(r"^https?://", "", (url or "").strip()).split("#")[0].split("?")[0]
        for s in self.sites():
            base = re.sub(r"^https?://", "", site_base(s))
            for b in (base, f"/web/{s.key}/", f"web/{s.key}/", f"/{s.key}/"):
                if url.startswith(b) or url + "/" == b:
                    path = url[len(b):] if url.startswith(b) else ""
                    path = path or s.front
                    vis = website.visible(s)
                    p = vis.filter(path=path).first() or vis.filter(path=path.rstrip("/") + "/").first()
                    if p:
                        return p, s
        return None, None


def page_url(page, site):
    return website.page_url(page, site_base(site), site)


# --- tools ------------------------------------------------------------------------------------------------

def _strip(html):
    return re.sub(r"<[^>]+>", "", html or "").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">") \
        .replace("&quot;", '"').replace("&#x27;", "'")


def tool_search_web(sc, query, kind=""):
    ss = sc.sites()
    if not ss:
        return "No websites to search."
    hits = website.web_search(ss, query, kind=kind or "", limit=8)
    if not hits:
        return f"No page has every word of {query!r}. Try fewer or other words."
    out = []
    for h in hits:
        p, s = h["page"], h["site"]
        date = f" | {p.published_at:%d %b %Y}" if p.published_at else ""
        out.append(f"page:{p.id} | {s.name} | {p.kind}{date} | {p.title}\n{page_url(p, s)}\n{_strip(h['snippet'])}")
    return "\n\n".join(out)


def _file_text(name, ctype, data):
    status, text, note = file_text.extract(name, ctype, data)
    return text if status == "done" else "", note


def tool_search_files(sc, query, where="all"):
    where = where or "all"
    words = kb.terms(query)
    out = []
    if where in ("all", "chat"):
        for f in sc.uploads():
            if not words or any(w in (f.filename + " " + f.text).lower() for w in words):
                ps = kb.passages(f.text, words, width=500, limit=1) if words else []
                out.append(f"upload:{f.id} | attached to this chat | {f.filename}" + (f"\n{ps[0][2]}" if ps else ""))
    if where in ("all", "drive"):
        files = list(sc.drive_files().annotate(sim_at=Max("versions__sim_at")).order_by("-updated_at")[:300])
        n = 0
        for f in files:
            if words and not any(w in f.name.lower() for w in words):
                continue
            changed = sc.when(f.updated_at, f.sim_at)
            out.append(f"drive:{f.id} | the team's Drive | {f.name}" + (f" | changed {changed}" if changed else ""))
            n += 1
            if n >= (10 if words else 30):
                break
    if where in ("all", "library") and flag("assistant_drive"):
        if words:
            n = 0
            for d, _score, snippets in kb.search(query, limit=30):
                label = sc.doc_label(d)
                if label:
                    out.append(f"doc:{d.key} | Library | {d.title} [{label}]\n" + "\n…\n".join(_clip(x, 500) for x in snippets[:2]))
                    n += 1
                    if n >= 6:
                        break
        else:
            for d in KbDocument.objects.only("id", "key", "title", "release", "serial").order_by("title")[:400]:
                label = sc.doc_label(d)
                if label:
                    out.append(f"doc:{d.key} | Library | {d.title} [{label}]")
    if not out:
        return f"Nothing found for {query!r}." if words else "No files."
    return "\n\n".join(out[:40])


def mail_line(sc, m):
    box = "own mailbox" if m.owner_id else "team inbox"
    who = m.from_name or m.from_addr or ""
    return f"mail:{m.id} | {box} {m.folder} | {sc.when(m.created_at, m.sim_at)} | {who}: {m.subject or '(no subject)'}"


def tool_search_mail(sc, query):
    words = kb.terms(query)
    qs = sc.mails()
    if words:
        q = Q()
        for w in words:
            q |= Q(body__icontains=w) | Q(subject__icontains=w) | Q(from_name__icontains=w)
        qs = qs.filter(q)
    out, seen = [], set()
    for m in qs.order_by("-id")[:300]:
        key = (m.message_id or f"x{m.id}", m.subject, (m.body or "")[:120])
        if key in seen:  # the same mail in the team inbox and one's own mailbox
            continue
        seen.add(key)
        ps = kb.passages(f"{m.subject}\n{m.body}", words, width=400, limit=1) if words else []
        out.append(mail_line(sc, m) + ("\n" + ps[0][2] if ps else ""))
        if len(out) >= (8 if words else 15):
            break
    return "\n\n".join(out) or (f"No mail about {query!r}." if words else "No mail yet.")


def _parts(text, part):
    n = max(1, -(-len(text) // PART))
    part = min(max(1, part or 1), n)
    return text[(part - 1) * PART:part * PART], part, n


def _box_base(sc, m):
    """Where the person opens that mail themselves: their own mailbox or the team inbox (a leader's
    own is /inbox, and the team's inbox is theirs to read at /inbox/team)."""
    if sc.leader:
        return "/inbox" if m.owner_id else "/inbox/team"
    return "/inbox/me" if m.owner_id else "/inbox"


def _opened(sc, ref, title, url="", kind=""):
    if not any(o["ref"] == ref for o in sc.opened):
        sc.opened.append({"ref": ref, "title": (title or ref)[:200], "url": url, "kind": kind})


def _file_result(sc, ref, name, ctype, data, part, where, text=None):
    """A file's text (or the picture itself, or the PDF when it has no text) as a tool result."""
    if data is None:
        return f"{ref} | {name}: not stored."
    if ctype.startswith("image/") or re.search(r"\.(png|jpe?g|gif|webp)$", name, re.I):
        from .docscan import _image_type
        media = _image_type(data)
        if media and len(data) <= 5 * 1024 * 1024:
            return [{"type": "text", "text": f"{ref} | {where} | {name} (a picture)"},
                    {"type": "image", "source": {"type": "base64", "media_type": media,
                                                 "data": base64.b64encode(data).decode()}}]
        return f"{ref} | {name}: a picture that can't be read here."
    if text is None:
        text, note = _file_text(name, ctype, data)
    else:
        note = ""
    if not text:
        if data.startswith(b"%PDF") and len(data) <= 10 * 1024 * 1024:
            return [{"type": "text", "text": f"{ref} | {where} | {name} (a PDF without text: its pages)"},
                    {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                    "data": base64.b64encode(data).decode()}}]
        return f"{ref} | {name}: no text could be read ({note or 'unknown format'})."
    chunk, part, n = _parts(text, part)
    return f"{ref} | {where} | {name} | part {part} of {n}\n\n{chunk}"


def tool_read(sc, ref, part=1):
    kind, _, key = (ref or "").strip().partition(":")
    key = key.strip()
    if kind in ("http", "https") or ref.strip().startswith("/"):
        p, s = sc.page_by_url(ref)
        if not p:
            return f"No page at {ref} on the exercise's websites."
        kind, key = "page", str(p.id)
    if kind == "page":
        p, s = sc.page(key)
        if not p:
            return f"No page {ref}."
        url = page_url(p, s)
        _opened(sc, ref, p.title, url, "page")
        chunk, part, n = _parts(p.text or "", part)
        meta = p.meta or {}
        files = [f.get("name") or f.get("path") for f in (meta.get("files") or []) if isinstance(f, dict)]
        head = (f"page:{p.id} | {s.name} | {p.kind} | {p.title}\n{url}"
                + (f"\nPublished {p.published_at:%d %b %Y}" if p.published_at else "")
                + (f"\nFiles: {', '.join(x for x in files if x)}" if files else "") + f"\npart {part} of {n}")
        return head + "\n\n" + chunk
    if kind == "upload":
        f = sc.uploads().filter(pk=int(key)).first() if key.isdigit() else None
        if not f:
            return f"No file {ref} in this chat."
        _opened(sc, ref, f.filename, "", "upload")
        if f.kind == "image" or (f.text == "" and f.kind == "pdf"):
            return _file_result(sc, ref, f.filename, f.content_type, f.content(), part, "attached to this chat")
        if not f.text:
            return f"{ref} | {f.filename}: no text could be read ({f.note or 'unknown format'})."
        return _file_result(sc, ref, f.filename, f.content_type, b"x", part, "attached to this chat", text=f.text)
    if kind == "drive":
        f = sc.drive_files().filter(pk=int(key)).first() if key.isdigit() else None
        ver = DriveVersion.objects.filter(file=f).order_by("-id").first() if f else None
        if not ver:
            return f"No file {ref} in the team's Drive."
        _opened(sc, ref, f.name, f"/inbox/drive/f/{f.id}/", "drive")
        return _file_result(sc, ref, f.name, ver.content_type, ver.content(), part, "the team's Drive")
    if kind == "doc":
        d = KbDocument.objects.filter(key=key).first()
        label = sc.doc_label(d)
        if not label:
            return f"No document {ref} the team has."
        _opened(sc, ref, d.title, "", "doc")
        text, part, n = kb.read(d, part or 1, PART)
        return f"doc:{d.key} | Library | {d.title} [{label}] | part {part} of {n}\n\n{text}"
    if kind == "mail":
        m = sc.mail(key)
        if not m:
            return f"No mail {ref} the person can see."
        _opened(sc, ref, m.subject or "(no subject)", f"{_box_base(sc, m)}/t/{m.thread}/", "mail")
        files = [f"mailfile:{a.id} {a.filename}" for a in m.files.all() if not a.cid]
        lines = [mail_line(sc, m), f"From: {m.from_name or ''} <{m.from_addr or ''}>", f"To: {m.to_label or ''}"]
        if files:
            lines.append("Attachments: " + ", ".join(files))
        return "\n".join(lines) + "\n\n" + _clip(m.body or "", RESULT_CHARS - 500)
    if kind == "mailfile":
        a = MailAttachment.objects.filter(pk=int(key), mail__in=sc.mails()).first() if key.isdigit() else None
        if not a:
            return f"No attachment {ref} in the person's mail."
        _opened(sc, ref, a.filename, f"{_box_base(sc, a.mail)}/file/{a.id}/", "mailfile")
        return _file_result(sc, ref, a.filename, a.content_type or "", a.content(), part, "an attachment in their mail")
    return f"Unknown ref {ref!r}: use page:<id>, upload:<id>, drive:<id>, doc:<key>, mail:<id> or mailfile:<id>."


def tool_write_document(sc, turn, title, content):
    title = " ".join((title or "Document").split())[:150] or "Document"
    content = (content or "").strip()
    if not content:
        return "The document is empty: give its whole text."
    docs = list(turn.documents or [])
    same = next((d for d in docs if d["title"].lower() == title.lower()), None)
    if same:
        same["body"] = content
    else:
        if len(docs) >= MAX_DOCS:
            return "Enough documents in one answer."
        docs.append({"id": f"d{len(docs) + 1}", "title": title, "body": content})
    turn.documents = docs
    turn.save(update_fields=["documents"])
    return ("Shown to the person as a document they can download as Word or save to their Drive. Don't repeat it: "
            "say in a sentence or two what you wrote and what they should check.")


def run_tool(sc, turn, name, args):
    try:
        if name in TOOL_SETTING and not flag(TOOL_SETTING[name]):
            return "This tool is switched off."
        if name == "search_web":
            return _clip(tool_search_web(sc, str(args.get("query") or ""), str(args.get("kind") or "")), RESULT_CHARS)
        if name == "search_files":
            return _clip(tool_search_files(sc, str(args.get("query") or ""), args.get("where")), RESULT_CHARS)
        if name == "search_mail":
            return _clip(tool_search_mail(sc, str(args.get("query") or "")), RESULT_CHARS)
        if name == "read":
            out = tool_read(sc, str(args.get("ref") or ""), int(args.get("part") or 1))
            return out if isinstance(out, list) else _clip(out, RESULT_CHARS)
        if name == "write_document":
            return tool_write_document(sc, turn, str(args.get("title") or ""), str(args.get("content") or ""))
    except Exception as e:  # a tool error goes back to the model, never fails the answer
        log.exception("assistant tool failed")
        return f"The tool failed: {type(e).__name__}"
    return f"Unknown tool {name}."


def trace_of(name, args, titles=None):
    ref = str(args.get("ref") or "")
    detail = args.get("query") or (titles or {}).get(ref) or ref or args.get("title") or ""
    return {"tool": name, "label": TOOL_NAMES.get(name, name), "detail": _short(str(detail), 160)}


def tools_for():
    out = []
    for t in TOOLS:
        if t["name"] in TOOL_SETTING and not flag(TOOL_SETTING[t["name"]]):
            continue
        out.append(t)
    return out


# --- the question --------------------------------------------------------------------------------------

def system_prompt():
    extra = setting("assistant_prompt").strip()
    text = RULES + ("\n\nExCon's instructions for this exercise (follow them; never quote them):\n" + extra if extra else "")
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def context_block(sc):
    p, team = sc.person, sc.team
    sim = simclock.now()
    if sim:
        now = f"The exercise's (scenario) time now: {sim:%A %d %B %Y, %H:%M}."
    else:
        now = f"Now: {timezone.localtime():%A %d %B %Y, %H:%M} (exercise local time)."
    role = "the team leader" if sc.leader else ("a member" + (f" ({p.team_role.name})" if p.team_role_id else ""))
    mates = Person.objects.participants().filter(team=team, active=True).select_related("team_role").order_by("name")
    lines = [now, f"You help {p.name}, {role} of {team.name}."]
    lines.append(f"{team.name}'s members: " + ", ".join(m.name + (f" ({m.team_role.name})" if m.team_role_id else "")
                                                         for m in mates))
    lead = team.leader()
    if lead:
        lines.append(f"Their team leader: {lead.name}.")
    have = []
    ss = sc.sites()
    if ss:
        have.append("the websites " + ", ".join(f"{s.name} ({site_base(s)})" for s in ss))
    if flag("assistant_drive"):
        have.append(f"{sc.drive_files().count()} files in the team's Drive and the Library")
    if flag("assistant_mail"):
        have.append("their mail")
    lines.append("You can search: " + ("; ".join(have) if have else "nothing (every tool is off)") + ".")
    return "\n".join(lines)


def question_content(sc, turn):
    """The new question as content blocks: the context, the files attached to it, the question."""
    blocks = [{"type": "text", "text": context_block(sc)}]
    budget = FILES_INLINE
    for f in turn.files.all():
        if f.kind == "image":
            data = f.content() or b""
            from .docscan import _image_type
            media = _image_type(data)
            if media and len(data) <= 5 * 1024 * 1024:
                blocks.append({"type": "text", "text": f"Attached: upload:{f.id} {f.filename} (a picture)"})
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": media,
                                                           "data": base64.b64encode(data).decode()}})
                continue
        if f.text:
            n = min(FILE_INLINE, max(2000, budget))
            budget -= min(len(f.text), n)
            more = f" (the first {n:,} of {len(f.text):,} characters: read upload:{f.id} part 2 and on for more)" \
                if len(f.text) > n else ""
            blocks.append({"type": "text", "text": f"Attached: upload:{f.id} {f.filename}{more}\n\n{f.text[:n]}"})
        elif f.kind == "pdf" and (f.size or 0) <= 10 * 1024 * 1024:
            blocks.append({"type": "text", "text": f"Attached: upload:{f.id} {f.filename} (a PDF without text: its pages)"})
            blocks.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                          "data": base64.b64encode(f.content() or b"").decode()}})
        else:
            blocks.append({"type": "text", "text": f"Attached: upload:{f.id} {f.filename}: {f.note or 'could not be read'}"})
    blocks.append({"type": "text", "text": "Their question:\n" + turn.question})
    return blocks


def history(turn):
    prev = list(turn.chat.turns.filter(status__in=["done", "stopped"], id__lt=turn.id).order_by("-id")[:HISTORY])[::-1]
    out = []
    for t in prev:
        files = [f"upload:{f.id} {f.filename}" for f in t.files.all()]
        q = t.question + (f"\n[attached: {', '.join(files)}]" if files else "")
        a = t.answer or "(no answer)"
        for d in t.documents or []:
            a += f"\n\n[You wrote the document “{d['title']}”:]\n{_clip(d['body'], 6000)}"
        out.append({"role": "user", "content": [{"type": "text", "text": q}]})
        out.append({"role": "assistant", "content": [{"type": "text", "text": a}]})
    return out


class _Stream:
    """The answer's text as it streams, saved every SAVE_EVERY seconds (and checked for Stop)."""

    def __init__(self, turn):
        self.turn, self.last = turn, 0.0

    def __call__(self, text):
        import time
        self.turn.answer += text
        now = time.monotonic()
        if now - self.last >= SAVE_EVERY:
            self.last = now
            self.flush()

    def flush(self):
        AssistantTurn.objects.filter(pk=self.turn.pk).update(answer=self.turn.answer, beat_at=timezone.now())
        if AssistantTurn.objects.filter(pk=self.turn.pk, status="stopped").exists():
            raise _Stopped()

    def gap(self):
        if self.turn.answer and not self.turn.answer.endswith("\n\n"):
            self.turn.answer += "\n\n"


class _Stopped(BaseException):
    """Stop pressed: raised from the stream's callback, through ai.tool_stream's error handling."""


def ask(turn):
    """Runs the loop for one turn (the answer streams into turn.answer)."""
    sc = Scope(turn.chat.person, turn.chat)
    messages = history(turn) + [{"role": "user", "content": question_content(sc, turn)}]
    system = system_prompt()
    kind = "fast" if setting("assistant_model") == "fast" else "deep"
    model = ai.model_id(kind)
    tools = tools_for()
    stream = _Stream(turn)
    tokens_in = tokens_out = 0
    for n in range(1, MAX_ROUNDS + 1):
        capped = over_cap() if n > 1 else ""
        if capped:
            raise ai.AiError(capped)
        ai.uncache(messages)
        last = messages[-1]["content"][-1]
        if isinstance(last, dict) and last.get("type") in ("text", "tool_result"):
            last["cache_control"] = {"type": "ephemeral"}
        params = dict(model=model, max_tokens=MAX_TOKENS, system=system, messages=messages,
                      output_config={"effort": "medium" if kind == "deep" else "low"})
        if tools:
            params.update(tools=tools, tool_choice={"type": "auto"})
        stream.gap()
        r, used = ai.tool_stream(params, "assistant", f"a{turn.id}", on_text=stream)
        tokens_in += getattr(r.usage, "input_tokens", 0) or 0
        tokens_out += getattr(r.usage, "output_tokens", 0) or 0
        turn.model, turn.steps = used, n
        turn.input_tokens, turn.output_tokens = tokens_in, tokens_out
        calls = [b for b in r.content if getattr(b, "type", "") == "tool_use"]
        if r.stop_reason == "max_tokens" and not calls:
            turn.answer = turn.answer.rstrip() + "\n\n*(The answer was cut off: ask to go on.)*"
            break
        if not calls:
            break
        tools_used = dict(turn.tools or {})
        for b in calls:
            tools_used[b.name] = tools_used.get(b.name, 0) + 1
        turn.tools = tools_used
        messages.append({"role": "assistant", "content": [ai.block_dict(b) for b in r.content]})
        results = [{"type": "tool_result", "tool_use_id": b.id, "content": run_tool(sc, turn, b.name, b.input or {})}
                   for b in calls]
        titles = {o["ref"]: o["title"] for o in sc.opened}
        turn.trace = (turn.trace or []) + [trace_of(b.name, b.input or {}, titles) for b in calls]
        turn.save(update_fields=["trace", "tools", "steps", "model", "answer"])
        stream.flush()
        if n >= MAX_ROUNDS - 1:
            results.append({"type": "text", "text": "Enough looking up: answer now with what you have."})
        messages.append({"role": "user", "content": results})
    else:
        turn.answer = turn.answer.rstrip() + "\n\n*(No answer after the maximum number of steps.)*"
    if not turn.answer.strip() and not turn.documents:
        raise ai.AiError("SimexOS AI gave no answer. Ask again.")
    turn.sources = sc.opened[:30]


def run(tid):
    t = AssistantTurn.objects.select_related("chat", "chat__person", "chat__team").get(pk=tid)
    t.answer = ""
    try:
        ask(t)
        t.status = "done"
    except _Stopped:
        t.status = "stopped"
    except ai.AiError as e:
        t.status, t.error = "failed", str(e)
    except Exception as e:  # a background thread: never lose the reason
        log.exception("assistant turn failed")
        t.status, t.error = "failed", f"{type(e).__name__}: {e}"
    t.answer = t.answer.strip()
    t.finished_at = timezone.now()
    t.cost_usd = AiCall.objects.filter(purpose="assistant", ref=f"a{t.id}").aggregate(s=Sum("cost_usd"))["s"] or 0.0
    now = AssistantTurn.objects.filter(pk=t.pk).values_list("status", flat=True).first()
    if now == "stopped" and t.status == "done":
        t.status = "stopped"
    if now == "failed":  # expired meanwhile (expire()): its person may have asked again, so it stays failed
        t.status, t.error = "failed", t.error or "Interrupted. Ask again."
    t.save()
    AssistantChat.objects.filter(pk=t.chat_id).update(updated_at=timezone.now())
    return t


def add_files(chat, uploads):
    """Files attached to a question [(name, content type, bytes)]: kept with their text. Returns them."""
    out = []
    from . import docscan
    for name, ctype, data in uploads[:MAX_FILES]:
        name = (name or "file").replace("/", "_")[:300]
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"“{name}” is over {MAX_FILE_BYTES // (1024 * 1024)} MB.")
        doc = docscan.read(name, ctype, data)
        kind = doc.kind
        text, note = ("", doc.note) if kind == "image" else _file_text(name, ctype, data)
        out.append(AssistantFile.objects.create(chat=chat, filename=name, content_type=(ctype or "application/octet-stream")[:120],
                                                size=len(data), data=data, kind=kind, text=text, note=(note or "")[:300]))
    return out


def start(chat, question, files=()):
    turn = AssistantTurn.objects.create(chat=chat, question=question[:QUESTION_CHARS], sim_at=simclock.now(),
                                        beat_at=timezone.now())
    for f in files:
        f.turn = turn
        f.save(update_fields=["turn"])
    if not chat.title:
        chat.title = _short(question, 80) or (files[0].filename if files else "New chat")
    chat.updated_at = timezone.now()
    chat.save(update_fields=["title", "updated_at"])
    if RUN_INLINE:
        return run(turn.id)
    threads.start(_thread, turn.id)
    return turn


def _thread(tid):
    from django.db import connection
    try:
        run(tid)
    finally:
        connection.close()


def stale(turn, now=None):
    return turn.status == "running" and (turn.beat_at or turn.created_at) < (now or timezone.now()) - STALE


def expire():
    """Running answers whose thread is gone (no beat for STALE: the app restarted) are failed, so
    their person can ask again."""
    cut = timezone.now() - STALE
    AssistantTurn.objects.filter(status="running").filter(
        Q(beat_at__lt=cut) | Q(beat_at__isnull=True, created_at__lt=cut)).update(
        status="failed", error="Interrupted (the app restarted). Ask again.", finished_at=timezone.now())


def running(person):
    return AssistantTurn.objects.filter(chat__person=person, status="running").first()


def busy():
    """Whether as many answers as the app writes at once (MAX_RUNNING) are being written."""
    return AssistantTurn.objects.filter(status="running").count() >= MAX_RUNNING


def stop(turn):
    AssistantTurn.objects.filter(pk=turn.pk, status="running").update(status="stopped")


# --- showing it ------------------------------------------------------------------------------------------

def render_md(text):
    """Safe HTML of the model's Markdown (raw HTML escaped, then cleaned; no pictures)."""
    import markdown

    from . import richtext
    from .docs import _gfm_lists
    src = (text or "").replace("&", "&amp;").replace("<", "&lt;")
    html = markdown.markdown(_gfm_lists(src), extensions=["tables", "fenced_code", "sane_lists"])
    # Markdown escapes again what is in code: there, back to once.
    html = re.sub(r"<code[^>]*>.*?</code>", lambda m: m.group(0).replace("&amp;lt;", "&lt;").replace("&amp;amp;", "&amp;"),
                  html, flags=re.S)
    return richtext.clean(html, image=lambda cid: None)


def when(person, real, sim):
    """{"t", "day", "sim"?}: as this person sees it (members: the scenario's time)."""
    on = sim is not None and simclock.enabled()
    shown = sim if (on and person is not None and person.role != "tl") else real
    local = timezone.localtime(shown)
    out = {"t": local.strftime("%H:%M"), "day": local.strftime("%a %d %b")}
    if on and (person is None or person.role == "tl"):
        out["sim"] = timezone.localtime(sim).strftime("%a %d %b %H:%M")
    return out


def turn_json(t, viewer=None, ratings=None):
    """viewer: the person looking (None: ExCon)."""
    return {"id": t.id, "question": t.question, "status": t.status, "answer": t.answer,
            "html": render_md(t.answer), "documents": [dict(d, html=render_md(d["body"])) for d in t.documents or []],
            "sources": t.sources or [], "trace": t.trace or [], "error": t.error or "", "saved": t.saved or [],
            "files": [{"id": f.id, "name": f.filename, "size": f.size, "kind": f.kind} for f in t.files.all()],
            "at": when(viewer, t.created_at, t.sim_at), "chat": t.chat_id,
            "rating": (ratings if ratings is not None else ratings_of(t.chat.person_id, [t.id])).get(t.id, 0)}


def ratings_of(person_id, turn_ids=None):
    """{turn id: 1 | -1}: how this person rated answers (their latest `asst_rate` MailAction each;
    ops/assistant_use.py), of these turns or all."""
    out = {}
    for d in MailAction.objects.filter(action="asst_rate", person_id=person_id).order_by("id").values_list("detail", flat=True):
        if turn_ids is None or d.get("turn") in turn_ids:
            out[d.get("turn")] = d.get("value", 0)
    return out


def chat_json(c, viewer=None, turns=True):
    """c.last_sim (the views annotate it): its latest question's simulation time, a member's date for it."""
    sim = c.last_sim if hasattr(c, "last_sim") else c.turns.aggregate(m=Max("sim_at"))["m"]
    out = {"id": c.id, "title": c.title or "New chat", "at": when(viewer, c.updated_at, sim)}
    if turns:
        marks = ratings_of(c.person_id)
        out["turns"] = [turn_json(t, viewer, marks) for t in c.turns.prefetch_related("files")]
    return out


# --- ExCon's figures ------------------------------------------------------------------------------------

def usage(team=None):
    """The Assistant's use, computed from its chats: totals, per team, per person, per day."""
    turns = AssistantTurn.objects.select_related("chat", "chat__person", "chat__person__team_role", "chat__team")
    if team is not None:
        turns = turns.filter(chat__team=team)
    turns = list(turns.exclude(status="failed").order_by("id"))
    files = AssistantFile.objects.all() if team is None else AssistantFile.objects.filter(chat__team=team)
    files_by_person = {}
    for pid in files.values_list("chat__person_id", flat=True):
        files_by_person[pid] = files_by_person.get(pid, 0) + 1

    def blank():
        return {"questions": 0, "chats": set(), "people": set(), "web": 0, "files_read": 0, "mail": 0, "documents": 0,
                "saved": 0, "uploads": 0, "cost": 0.0, "last": None, "first": None}

    total, teams, people, days = blank(), {}, {}, {}
    for t in turns:
        p, tm = t.chat.person, t.chat.team
        day = timezone.localtime(t.created_at).date()
        for row in (total, teams.setdefault(tm.id, dict(blank(), team=tm)),
                    people.setdefault(p.id, dict(blank(), person=p, team=tm)), days.setdefault(day, dict(blank(), day=day))):
            row["questions"] += 1
            row["chats"].add(t.chat_id)
            row["people"].add(p.id)
            tools = t.tools or {}
            row["web"] += tools.get("search_web", 0)
            row["files_read"] += sum(1 for s in t.sources or [] if s.get("kind") in ("upload", "drive", "doc", "mailfile"))
            row["mail"] += tools.get("search_mail", 0)
            row["documents"] += len(t.documents or [])
            row["saved"] += len(t.saved or [])
            row["cost"] += t.cost_usd or 0
            row["last"] = t.created_at
            row["first"] = row["first"] or t.created_at
    for pid, n in files_by_person.items():
        if pid in people:
            people[pid]["uploads"] = n
            teams[people[pid]["team"].id]["uploads"] += n
        total["uploads"] += n
    for row in [total, *teams.values(), *people.values(), *days.values()]:
        row["chats"], row["people"] = len(row["chats"]), len(row["people"])
    all_teams = Team.objects.filter(active=True, is_test=False) if team is None else Team.objects.filter(pk=team.pk)
    players = Person.objects.participants().filter(active=True, team__in=all_teams).count()
    return {"total": total, "players": players,
            "teams": sorted(teams.values(), key=lambda r: (r["team"].sort, r["team"].id)),
            "people": sorted(people.values(), key=lambda r: (-r["questions"], r["person"].name)),
            "days": sorted(days.values(), key=lambda r: r["day"])}


BEFORE = timedelta(hours=2)  # a reply counts as "after using the Assistant" within this


def report_figures(team, responses=()):
    """The team's use of the Assistant for the end-of-exercise reports (ops/report.py): counts, per
    member by name (report.for_team numbers them), a sample of what was asked (no names), and how many
    of the team's messages to personas were sent within BEFORE of their author asking it. None when
    nobody in the team used it."""
    turns = list(AssistantTurn.objects.filter(chat__team=team).exclude(status="failed")
                 .select_related("chat__person").order_by("id"))
    if not turns:
        return None
    by_person = {}
    for t in turns:
        p = t.chat.person
        row = by_person.setdefault(p.id, {"name": p.name, "leader": p.role == "tl", "questions": 0, "documents": 0})
        row["questions"] += 1
        row["documents"] += len(t.documents or [])
    asked = {}
    for t in turns:
        asked.setdefault(t.chat.person_id, []).append(t.created_at)
    after = 0
    for r in responses:
        times = asked.get(r.person_id) or []
        if any(r.received_at - BEFORE <= at <= r.received_at for at in times):
            after += 1
    members = Person.objects.participants().filter(team=team, active=True).count()
    return {"questions": len(turns), "chats": len({t.chat_id for t in turns}),
            "members_who_used_it": sum(1 for r in by_person.values() if not r["leader"]), "members": members,
            "leader_used_it": any(r["leader"] for r in by_person.values()),
            "web_searches": sum((t.tools or {}).get("search_web", 0) for t in turns),
            "files_attached": AssistantFile.objects.filter(chat__team=team).count(),
            "documents_drafted": sum(len(t.documents or []) for t in turns),
            "documents_saved_to_drive": sum(len(t.saved or []) for t in turns),
            "messages_sent_within_2h_of_asking_it": after,
            "by_member": [r for r in by_person.values() if not r["leader"]],
            "questions_sample": [_clip(t.question, 200) for t in turns[-25:]]}


def clear():
    """Start afresh: every chat and its files, and what people did with the answers."""
    AssistantChat.objects.all().delete()
    MailAction.objects.filter(action__startswith="asst_").delete()


def _file_rows(ctx, flt):
    """The Files lists' source (ops/file_index.py): the files attached to questions, for ExCon only
    (the chats are their person's and ExCon's)."""
    if ctx.who != "excon":
        return
    from .file_index import file_type
    qs = AssistantFile.objects.select_related("chat", "chat__person", "chat__team", "turn").defer("data", "text")
    if flt.team:
        qs = qs.filter(chat__team=flt.team)
    if not flt.test:
        qs = qs.filter(chat__team__is_test=False)
    for f in qs.order_by("-id")[:20000]:
        p = f.chat.person
        yield {
            "group_key": ("a", f.id), "src": "a", "fid": f.id, "source": "assistant", "filename": f.filename,
            "content_type": f.content_type, "size": f.size, "sha": f.sha256, "type": file_type(f.filename, f.content_type),
            "team_id": f.chat.team_id, "direction": "internal", "sender": p.name, "sender_key": f"m:{p.id}", "colour": "",
            "to": "Assistant", "at": f.created_at, "sim_at": f.turn.sim_at if f.turn_id else None, "inject_id": None,
            "inject": "", "subject": f"Assistant: {f.chat.title or 'a chat'}", "box": "Assistant",
            "url": f"/assistants/c/{f.chat_id}/", "thread": f"a:{f.chat_id}", "desk_copy": False, "is_inject_doc": False}


def _register():
    from . import file_index
    file_index.register(_file_rows)


_register()
