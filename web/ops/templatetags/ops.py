import hashlib
import re

from django import template
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from ops import render as rnd

register = template.Library()


@register.filter
def get(d, key):
    try:
        return d.get(key, "")
    except AttributeError:
        return ""


@register.filter
def waited(dt):
    """How long since dt, short: "4 min", "1 h 05", "2 d"."""
    if not dt:
        return ""
    mins = max(0, int((timezone.now() - dt).total_seconds() // 60))
    if mins < 60:
        return f"{mins} min"
    if mins < 24 * 60:
        return f"{mins // 60} h {mins % 60:02d}"
    return f"{mins // (24 * 60)} d"


@register.filter
def persona(local):
    """A persona's name for its username ("courier-press" -> "Nell Okafor"), for ExCon's pages."""
    if not local:
        return ""
    from .. import render
    from ..models import Team
    s, ctx = render.sender_by_local(local)
    if not s or not s.display_name:
        return local
    team = Team.objects.filter(code=ctx["team"]).first() if ctx.get("team") else None
    return render.fill(s.display_name, {**ctx, "team_name": team.name} if team else ctx)


KIND_WORDS = {"live": "Inject", "test": "Test send", "oneoff": "One-off", "reply": "Answer", "followup": "Follow-up",
              "leader": "Team leader", "desk": "Persona desk", "tl": "To a team leader", "persona": "Between personas",
              "login": "Login email", "chat": "Messenger", "practice": "Practice", "trainer": "Team trainer",
              "rp": "Role play reminder"}
CHANNEL_WORDS = {"inapp": "SimexOS Mail", "email": "Email", "chat": "Messenger"}


@register.filter
def method_word(method):
    """How a role play is played, in words, for the people who play or attend it: "F2F" -> "Face to face"."""
    return {"f2f": "Face to face", "vtc": "Video call", "ms teams": "Video call (Teams)"}.get(str(method or "").strip().lower(), method)


@register.filter
def kind_word(kind):
    """What a message is, in words (the Log): "followup" -> "Follow-up"."""
    return KIND_WORDS.get(kind, kind)


@register.filter
def channel_word(channel):
    return CHANNEL_WORDS.get(channel, channel)


@register.filter
def target_words(target):
    """Who a message went to, in names: the address-book keys a desk message keeps ("m:5, p:cnn")
    become the people's, teams' and personas' names; anything else stays as it is."""
    from ..models import Person, Team
    out = []
    for part in [x.strip() for x in str(target or "").split(",") if x.strip()]:
        kind, _, ref = part.partition(":")
        if kind in ("m", "l") and ref.isdigit():
            p = Person.objects.filter(pk=int(ref)).first()
            out.append(p.name if p else part)
        elif kind == "t" and ref.isdigit():
            t = Team.objects.filter(pk=int(ref)).first()
            out.append(t.name if t else part)
        elif kind == "p" and ref:
            out.append(persona(ref))
        elif part == "g:teams":
            out.append("All teams")
        else:
            out.append(part)
    return ", ".join(out)


@register.filter
def scenario(text):
    """An inject's scenario time as stored ("2031-10-14T16:20") in words: "14 Oct 2031, 16:20"."""
    from datetime import datetime
    try:
        d = datetime.fromisoformat(str(text).strip())
    except (TypeError, ValueError):
        return text or ""
    return f"{d.day} {d.strftime('%b %Y')}, {d:%H:%M}" if "T" in str(text) or ":" in str(text) else f"{d.day} {d.strftime('%b %Y')}"


@register.filter
def ago(seconds):
    """A number of seconds as a rough age: "40 seconds", "12 minutes", "3 hours", "5 days"."""
    try:
        n = int(seconds)
    except (TypeError, ValueError):
        return ""
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if n >= size:
            k = n // size
            return f"{k} {word}{'' if k == 1 else 's'}"
    return f"{n} second{'' if n == 1 else 's'}"


@register.filter
def nodot(text):
    """A sentence without its last full stop, for a template that adds its own."""
    return (text or "").rstrip().rstrip(".")


@register.filter
def mins(n):
    """A number of minutes, short, as `waited` writes them: 45 -> "45 min", 172 -> "2 h 52"."""
    if n in (None, ""):
        return ""
    n = max(0, int(n))
    if n < 60:
        return f"{n} min"
    if n < 24 * 60:
        return f"{n // 60} h {n % 60:02d}"
    return f"{n // (24 * 60)} d"


@register.filter
def kb(n):
    n = n or 0
    return f"{n / 1024 / 1024:.1f} MB" if n > 1024 * 1024 else f"{max(1, round(n / 1024))} KB"


@register.filter
def num(v):
    return "" if v is None else f"{float(v):g}"


@register.filter
def mailbody(text):
    """Plain message text -> safe HTML paragraphs with links (as in emails)."""
    return mark_safe(rnd.text_to_html(text or "")) if (text or "").strip() else ""


@register.filter
def richbody(m, base=""):
    """A Mail's body for SimexOS Mail: its formatting and images (ops/richtext.py), cleaned again
    on the way out, else the plain text as paragraphs. Pictures load lazily (only when scrolled to)."""
    if getattr(m, "html", ""):
        from .. import richtext
        html = richtext.render(m.html, m.files.all(), lambda f: f"{base}/file/{f.id}/?inline=1")
        return mark_safe(_IMG.sub(r'<img \1 loading="lazy" decoding="async"\2>', html))
    return mailbody(m.body)


_IMG = re.compile(r"<img ([^>]*?)\s*(/?)>")


@register.filter
def richbody_light(m, base=""):
    """richbody for light mode (low bandwidth, PRODUCT-486): the pictures aren't downloaded until
    asked for (mail.js: Show pictures swaps data-src back)."""
    out = str(richbody(m, base))
    if "<img " not in out:
        return mark_safe(out)
    return mark_safe(re.sub(r'<img ([^>]*?)src="', r'<img data-light \1data-src="', out))


@register.filter
def any_assistant(teams):
    """Whether any team of the ExCon report's figures used the Assistant."""
    return any((t or {}).get("assistant") for t in teams or [])


@register.filter
def joinlist(v, sep=", "):
    if isinstance(v, str):
        return v
    return sep.join(str(x) for x in (v or []))


@register.filter
def status_class(v):
    return {"new": "pending", "ignored": "cancelled", "reviewed": "sent"}.get(v, v)


# --- mail client helpers ------------------------------------------------------------------------

AVATAR_COLOURS = ["#1a73e8", "#d93025", "#188038", "#e37400", "#9334e6", "#007b83", "#c5221f", "#5f6368",
                  "#b06000", "#1967d2", "#a142f4", "#12b5cb"]


@register.filter
def avatar_colour(name):
    h = int(hashlib.md5((name or "?").encode()).hexdigest(), 16)
    return AVATAR_COLOURS[h % len(AVATAR_COLOURS)]


@register.filter
def initial(name):
    name = (name or "?").strip().lstrip('"')
    return (name[:1] or "?").upper()


def _maildate(dt, ref=None):
    loc = timezone.localtime(dt)
    today = timezone.localtime(ref).date() if ref else timezone.localdate()
    if loc.date() == today:
        return loc.strftime("%H:%M")
    if loc.year == today.year:
        return loc.strftime("%b %-d")
    return loc.strftime("%d/%m/%Y")


def _fulldate(dt, ref=None):
    loc = timezone.localtime(dt)
    secs = int(((ref or timezone.now()) - dt).total_seconds())
    if secs < 0:
        rel = ""
    elif secs < 60:
        rel = "just now"
    elif secs < 3600:
        rel = f"{secs // 60} minute{'s' if secs // 60 != 1 else ''} ago"
    elif secs < 86400:
        rel = f"{secs // 3600} hour{'s' if secs // 3600 != 1 else ''} ago"
    else:
        rel = f"{secs // 86400} day{'s' if secs // 86400 != 1 else ''} ago"
    year = f", {loc.year}" if ref and loc.year != timezone.localtime(ref).year else ""
    return f"{loc.strftime('%a, %b %-d')}{year}, {loc.strftime('%H:%M')}" + (f" ({rel})" if rel else "")


@register.filter
def maildate(dt):
    """Gmail list style: 14:05 today, Nov 23 this year, 23/11/2034 otherwise."""
    return _maildate(dt) if dt else ""


@register.filter
def fulldate(dt):
    """Thread header style: Mon, Nov 23, 14:05 (2 hours ago)."""
    return _fulldate(dt) if dt else ""


# --- the simulation clock (ops/simclock.py): context "sim" from ops.context.sim ------------

def _sim(context, m):
    """(sim on for this mail, show the real time too, the simulation time now)."""
    sim = context.get("sim") or {}
    return bool(sim.get("on") and m.sim_at), bool(sim.get("both")), sim.get("now")


def simlong(dt):
    return timezone.localtime(dt).strftime("%a, %b %-d, %Y, %H:%M") if dt else ""


@register.simple_tag(takes_context=True)
def listdate(context, m):
    """A list row's date: the simulation date for participants; for leaders, the desk and
    ExCon the real one with the simulation one under it."""
    on, both, ref = _sim(context, m)
    if not on:
        return _maildate(m.created_at)
    if not both:
        return format_html('<span title="{}">{}</span>', simlong(m.sim_at), _maildate(m.sim_at, ref))
    return format_html('{}<small class="gm-simdate" title="Simulation time: {}">{} {}</small>', _maildate(m.created_at),
                       simlong(m.sim_at), mark_safe(icon("clock", 12)), _maildate(m.sim_at, ref))


@register.simple_tag(takes_context=True)
def msgdate(context, m):
    """A message's date in a conversation (as listdate)."""
    on, both, ref = _sim(context, m)
    if not on:
        return format_html('<span title="{}">{}</span>', timezone.localtime(m.created_at).strftime("%a %d %b %Y %H:%M"),
                           _fulldate(m.created_at))
    if not both:
        return format_html('<span title="{}">{}</span>', simlong(m.sim_at), _fulldate(m.sim_at, ref))
    return format_html('<span title="Real time">{}</span><span class="gm-simdate" title="Simulation time">{} {}</span>',
                       _fulldate(m.created_at), mark_safe(icon("clock", 14)), _fulldate(m.sim_at, ref))


@register.simple_tag(takes_context=True)
def detaildates(context, m):
    """The date rows of a message's details."""
    on, both, _ = _sim(context, m)
    real = timezone.localtime(m.created_at).strftime("%b %-d, %Y, %H:%M")
    if not on:
        return format_html("<tr><th>date:</th><td>{}</td></tr>", real)
    sim = timezone.localtime(m.sim_at).strftime("%b %-d, %Y, %H:%M")
    if not both:
        return format_html("<tr><th>date:</th><td>{}</td></tr>", sim)
    return format_html("<tr><th>date:</th><td>{}</td></tr><tr><th>simulation:</th><td>{}</td></tr>", real, sim)


@register.filter
def snippet(text, n=110):
    t = " ".join((text or "").split())
    return t[:n] + ("…" if len(t) > n else "")


@register.filter
def snippet_at(text, terms, n=140):
    """A list row's snippet: as snippet, or, when a searched word (terms, mail_search's
    highlights) is found only further on, the words around it."""
    t = " ".join((text or "").split())
    low = t.lower()
    at = min((i for i in (low.find(w.lower()) for w in (terms or []) if w) if i >= 0), default=-1)
    if at < 0 or at + 40 <= n:
        return snippet(t, n)
    start = max(0, at - 40)
    start = t.rfind(" ", 0, start) + 1 if " " in t[:start] else start
    return "…" + t[start:start + n] + ("…" if start + n < len(t) else "")


@register.filter
def no_username(label):
    """'Dr Talia Wren (meca-director)' -> 'Dr Talia Wren': a report written for a team names a
    persona as the team knows it, never by its username."""
    return re.sub(r"\s*\([a-z0-9][a-z0-9{}._-]*\)$", "", label or "")


@register.filter
def name_only(label):
    """'CNN <cnn@x>' -> 'CNN'."""
    return (label or "").split(" <")[0].strip('"')


@register.filter
def domain(addr):
    return (addr or "").rsplit("@", 1)[-1] if "@" in (addr or "") else ""


@register.filter
def addr_only(label):
    return (label or "").split("<")[-1].rstrip(">") if "<" in (label or "") else (label or "")


@register.filter
def file_kind(name):
    ext = (name or "").rsplit(".", 1)[-1].lower() if "." in (name or "") else ""
    return {"pdf": "pdf", "doc": "doc", "docx": "doc", "odt": "doc", "xls": "xls", "xlsx": "xls", "csv": "xls",
            "ppt": "ppt", "pptx": "ppt", "ppsx": "ppt", "png": "img", "jpg": "img", "jpeg": "img", "gif": "img",
            "zip": "zip"}.get(ext, "file")


@register.filter
def preview_kind(name):
    """pdf | image | text | "" : the preview a file of that name is offered (ops/preview.py)."""
    from ..preview import kind
    return kind(name)


# Material Design icon paths (Apache 2.0), inlined so nothing loads from a CDN.
ICONS = {
    "done": "M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z",
    "menu": "M3 18h18v-2H3v2zm0-5h18v-2H3v2zm0-7v2h18V6H3z",
    "search": "M15.5 14h-.79l-.28-.27A6.471 6.471 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z",
    "edit": "M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04a.996.996 0 0 0 0-1.41l-2.34-2.34a.996.996 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z",
    "inbox": "M19 3H4.99c-1.11 0-1.98.89-1.98 2L3 19c0 1.1.88 2 1.99 2H19c1.1 0 2-.9 2-2V5c0-1.11-.9-2-2-2zm0 12h-4c0 1.66-1.35 3-3 3s-3-1.34-3-3H4.99V5H19v10z",
    "star": "M12 17.27L18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z",
    "star_border": "M22 9.24l-7.19-.62L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21 12 17.27 18.18 21l-1.63-7.03L22 9.24zM12 15.4l-3.76 2.27 1-4.28-3.32-2.88 4.38-.38L12 6.1l1.71 4.04 4.38.38-3.32 2.88 1 4.28L12 15.4z",
    "send": "M2.01 21L23 12 2.01 3 2 10l15 2-15 2z",
    "draft": "M6 2c-1.1 0-1.99.9-1.99 2L4 20c0 1.1.89 2 1.99 2H18c1.1 0 2-.9 2-2V8l-6-6H6zm7 7V3.5L18.5 9H13z",
    "all": "M20 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4l-8 5-8-5V6l8 5 8-5v2z",
    "mail": "M20 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4l-8 5-8-5V6l8 5 8-5v2z",
    "trash": "M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z",
    "archive": "M20.54 5.23l-1.39-1.68C18.88 3.21 18.47 3 18 3H6c-.47 0-.88.21-1.16.55L3.46 5.23C3.17 5.57 3 6.02 3 6.5V19c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V6.5c0-.48-.17-.93-.46-1.27zM12 17.5L6.5 12H10v-2h4v2h3.5L12 17.5zM5.12 5l.81-1h12l.94 1H5.12z",
    "unarchive": "M20.55 5.22l-1.39-1.68C18.88 3.21 18.47 3 18 3H6c-.47 0-.88.21-1.15.55L3.46 5.22C3.17 5.57 3 6.01 3 6.5V19c0 1.1.89 2 2 2h14c1.1 0 2-.9 2-2V6.5c0-.49-.17-.93-.45-1.28zM12 9.5l5.5 5.5H14v2h-4v-2H6.5L12 9.5zM5.12 5l.82-1h12l.93 1H5.12z",
    "read": "M21.99 8c0-.72-.37-1.35-.94-1.7L12 1 2.95 6.3C2.38 6.65 2 7.28 2 8v10c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2l-.01-10zM12 13L3.74 7.84 12 3l8.26 4.84L12 13z",
    "unread": "M20 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4l-8 5-8-5V6l8 5 8-5v2z",
    "refresh": "M17.65 6.35A7.958 7.958 0 0 0 12 4c-4.42 0-7.99 3.58-7.99 8s3.57 8 7.99 8c3.73 0 6.84-2.55 7.73-6h-2.08A5.99 5.99 0 0 1 12 18c-3.31 0-6-2.69-6-6s2.69-6 6-6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z",
    "more": "M12 8c1.1 0 2-.9 2-2s-.9-2-2-2-2 .9-2 2 .9 2 2 2zm0 2c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2zm0 6c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2z",
    "attach": "M16.5 6v11.5c0 2.21-1.79 4-4 4s-4-1.79-4-4V5a2.5 2.5 0 0 1 5 0v10.5c0 .55-.45 1-1 1s-1-.45-1-1V6H10v9.5a2.5 2.5 0 0 0 5 0V5c0-2.21-1.79-4-4-4S7 2.79 7 5v12.5c0 3.04 2.46 5.5 5.5 5.5s5.5-2.46 5.5-5.5V6h-1.5z",
    "reply": "M10 9V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z",
    "reply_all": "M7 8V5l-7 7 7 7v-3l-4-4 4-4zm6 1V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z",
    "forward": "M12 8V4l8 8-8 8v-4H4V8z",
    "call_made": "M9 5v2h6.59L4 18.59 5.41 20 17 8.41V15h2V5z",
    "call_received": "M20 5.41L18.59 4 7 15.59V9H5v10h10v-2H8.41z",
    "close": "M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z",
    "minimize": "M6 19h12v2H6z",
    "expand": "M21 11V3h-8l3.29 3.29-10 10L3 13v8h8l-3.29-3.29 10-10z",
    "pop_out": "M19 19H5V5h7V3H5c-1.11 0-2 .9-2 2v14c0 1.1.89 2 2 2h14c1.1 0 2-.9 2-2v-7h-2v7zM14 3v2h3.59l-9.83 9.83 1.41 1.41L19 6.41V10h2V3h-7z",
    "pop_in": "M22 3.41L16.71 8.7 20 12h-8V4l3.29 3.29L20.59 2 22 3.41zM3.41 22l5.29-5.29L12 20v-8H4l3.29 3.29L2 20.59 3.41 22z",
    "info": "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-6h2v6zm0-8h-2V7h2v2z",
    "logout": "M17 7l-1.41 1.41L18.17 11H8v2h10.17l-2.58 2.58L17 17l5-5zM4 5h8V3H4c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h8v-2H4V5z",
    "back": "M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z",
    "prev": "M15.41 7.41L14 6l-6 6 6 6 1.41-1.41L10.83 12z",
    "next": "M10 6L8.59 7.41 13.17 12l-4.58 4.59L10 18l6-6z",
    "drop": "M7 10l5 5 5-5z",
    "lock": "M18 8h-1V6c0-2.76-2.24-5-5-5S7 3.24 7 6v2H6c-1.1 0-2 .9-2 2v10c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V10c0-1.1-.9-2-2-2zm-6 9c-1.1 0-2-.9-2-2s.9-2 2-2 2 .9 2 2-.9 2-2 2zm3.1-9H8.9V6c0-1.71 1.39-3.1 3.1-3.1 1.71 0 3.1 1.39 3.1 3.1v2z",
    "label": "M17.63 5.84C17.27 5.33 16.67 5 16 5L5 5.01C3.9 5.01 3 5.9 3 7v10c0 1.1.9 1.99 2 1.99L16 19c.67 0 1.27-.33 1.63-.84L22 12l-4.37-6.16z",
    "restore": "M19 4h-3.5l-1-1h-5l-1 1H5v2h14zM6 7v12c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6zm8 7v4h-4v-4H8l4-4 4 4h-2z",
    "cloud_off": "M19.35 10.04C18.67 6.59 15.64 4 12 4c-1.48 0-2.85.43-4.01 1.17l1.46 1.46C10.21 6.23 11.08 6 12 6c3.04 0 5.5 2.46 5.5 5.5v.5H19c1.66 0 3 1.34 3 3 0 1.13-.64 2.11-1.56 2.62l1.45 1.45C23.16 18.16 24 16.68 24 15c0-2.64-2.05-4.78-4.65-4.96zM3 5.27l2.75 2.74C2.56 8.15 0 10.77 0 14c0 3.31 2.69 6 6 6h11.73l2 2L21 20.73 4.27 4 3 5.27zM7.73 10l8 8H6c-2.21 0-4-1.79-4-4s1.79-4 4-4h1.73z",
    "outbox": "M19 3H4.99C3.89 3 3 3.9 3 5l.01 14c0 1.1.89 2 1.99 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm0 12h-4c0 1.66-1.35 3-3 3s-3-1.34-3-3H4.99V5H19v10zM8 11h2v3h4v-3h2l-4-4-4 4z",
    "clock": "M11.99 2C6.47 2 2 6.48 2 12s4.47 10 9.99 10C17.52 22 22 17.52 22 12S17.52 2 11.99 2zM12 20c-4.42 0-8-3.58-8-8s3.58-8 8-8 8 3.58 8 8-3.58 8-8 8zm.5-13H11v6l5.25 3.15.75-1.23-4.5-2.67z",
    "notices": "M12 22c1.1 0 2-.9 2-2h-4c0 1.1.9 2 2 2zm6-6v-5c0-3.07-1.63-5.64-4.5-6.32V4c0-.83-.67-1.5-1.5-1.5s-1.5.67-1.5 1.5v.68C7.64 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2zm-2 1H8v-6c0-2.48 1.51-4.5 4-4.5s4 2.02 4 4.5v6z",
    "person": "M12 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4zm0 2c-2.67 0-8 1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4z",
    "bell": "M12 22c1.1 0 2-.9 2-2h-4c0 1.1.89 2 2 2zm6-6v-5c0-3.07-1.64-5.64-4.5-6.32V4c0-.83-.67-1.5-1.5-1.5s-1.5.67-1.5 1.5v.68C7.63 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2z",
    "sound": "M3 9v6h4l5 5V4L7 9H3zm13.5 3c0-1.77-1.02-3.29-2.5-4.03v8.05c1.48-.73 2.5-2.25 2.5-4.02zM14 3.23v2.06c2.89.86 5 3.54 5 6.71s-2.11 5.85-5 6.71v2.06c4.01-.91 7-4.49 7-8.77s-2.99-7.86-7-8.77z",
    "sound_off": "M16.5 12c0-1.77-1.02-3.29-2.5-4.03v2.21l2.45 2.45c.03-.2.05-.41.05-.63zm2.5 0c0 .94-.2 1.82-.54 2.64l1.51 1.51C20.63 14.91 21 13.5 21 12c0-4.28-2.99-7.86-7-8.77v2.06c2.89.86 5 3.54 5 6.71zM4.27 3L3 4.27 7.73 9H3v6h4l5 5v-6.73l4.25 4.25c-.67.52-1.42.93-2.25 1.18v2.06c1.38-.31 2.63-.96 3.69-1.81L19.73 21 21 19.73l-9-9L4.27 3zM12 4L9.91 6.09 12 8.18V4z",
    "file": "M14 2H6c-1.1 0-1.99.9-1.99 2L4 20c0 1.1.89 2 1.99 2H18c1.1 0 2-.9 2-2V8l-6-6zm2 16H8v-2h8v2zm0-4H8v-2h8v2zm-3-5V3.5L18.5 9H13z",
    "download": "M19 9h-4V3H9v6H5l7 7 7-7zM5 18v2h14v-2H5z",
    "help": "M11 18h2v-2h-2v2zm1-16C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8zm0-14c-2.21 0-4 1.79-4 4h2c0-1.1.9-2 2-2s2 .9 2 2c0 2-3 1.75-3 5h2c0-2.25 3-2.5 3-5 0-2.21-1.79-4-4-4z",
    "move": "M20 6h-8l-2-2H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V8c0-1.1-.9-2-2-2zm-6 12v-3h-4v-4h4V8l5 5-5 5z",
    "add": "M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z",
    "event": "M19 4h-1V2h-2v2H8V2H6v2H5c-1.11 0-1.99.9-1.99 2L3 20a2 2 0 0 0 2 2h14c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 16H5V10h14v10zM9 14H7v-2h2v2zm4 0h-2v-2h2v2zm4 0h-2v-2h2v2zm-8 4H7v-2h2v2zm4 0h-2v-2h2v2zm4 0h-2v-2h2v2z",
    "network": "M17 16c-.73 0-1.4.25-1.93.66l-4.2-2.45c.08-.39.08-.79 0-1.18l4.08-2.38A3 3 0 1 0 14 8c0 .22.03.43.07.63L9.99 11.01a3 3 0 1 0 0 3.98l4.11 2.4c-.06.2-.1.4-.1.61a3 3 0 1 0 3-3z",
    "f_bold": "M15.6 10.79c.97-.67 1.65-1.77 1.65-2.79 0-2.26-1.75-4-4-4H7v14h7.04c2.09 0 3.71-1.7 3.71-3.79 0-1.52-.86-2.82-2.15-3.42zM10 6.5h3c.83 0 1.5.67 1.5 1.5s-.67 1.5-1.5 1.5h-3v-3zm3.5 9H10v-3h3.5c.83 0 1.5.67 1.5 1.5s-.67 1.5-1.5 1.5z",
    "f_italic": "M10 4v3h2.21l-3.42 8H6v3h8v-3h-2.21l3.42-8H18V4z",
    "f_underline": "M12 17c3.31 0 6-2.69 6-6V3h-2.5v8c0 1.93-1.57 3.5-3.5 3.5S8.5 12.93 8.5 11V3H6v8c0 3.31 2.69 6 6 6zm-7 2v2h14v-2H5z",
    "f_strike": "M10 19h4v-3h-4v3zM5 4v3h5v3h4V7h5V4H5zM3 14h18v-2H3v2z",
    "f_colour": "M11 3L5.5 17h2.25l1.12-3h6.25l1.12 3h2.25L13 3h-2zm-1.38 9L12 5.67 14.38 12H9.62zM4 19h16v3H4z",
    "f_bullets": "M4 10.5c-.83 0-1.5.67-1.5 1.5s.67 1.5 1.5 1.5 1.5-.67 1.5-1.5-.67-1.5-1.5-1.5zm0-6c-.83 0-1.5.67-1.5 1.5S3.17 7.5 4 7.5 5.5 6.83 5.5 6 4.83 4.5 4 4.5zm0 12c-.83 0-1.5.68-1.5 1.5s.68 1.5 1.5 1.5 1.5-.68 1.5-1.5-.67-1.5-1.5-1.5zM7 19h14v-2H7v2zm0-6h14v-2H7v2zm0-8v2h14V5H7z",
    "f_numbers": "M2 17h2v.5H3v1h1v.5H2v1h3v-4H2v1zm1-9h1V4H2v1h1v3zm-1 3h1.8L2 13.1v.9h3v-1H3.2L5 10.9V10H2v1zm5-6v2h14V5H7zm0 14h14v-2H7v2zm0-6h14v-2H7v2z",
    "f_quote": "M6 17h3l2-4V7H5v6h3zm8 0h3l2-4V7h-6v6h3z",
    "f_link": "M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1zM8 13h8v-2H8v2zm9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5z",
    "f_image": "M21 19V5c0-1.1-.9-2-2-2H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2zM8.5 13.5l2.5 3.01L14.5 12l4.5 6H5l3.5-4.5z",
    "f_clear": "M3.27 5L2 6.27l6.97 6.97L6.5 19h3l1.57-3.66L16.73 21 18 19.73 3.55 5.27 3.27 5zM6 5v.18L8.82 8h2.4l-.72 1.68 2.1 2.1L14.21 8H20V5H6z",
    "f_text": "M5 4v3h5.5v12h3V7H19V4z",
    "comment": "M21.99 4c0-1.1-.89-2-1.99-2H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h14l4 4-.01-18zM18 14H6v-2h12v2zm0-3H6V9h12v2zm0-3H6V6h12v2z",
    "sparkle": "M19 9l1.25-2.75L23 5l-2.75-1.25L19 1l-1.25 2.75L15 5l2.75 1.25L19 9zm-7.5.5L9 4 6.5 9.5 1 12l5.5 2.5L9 20l2.5-5.5L17 12l-5.5-2.5zM19 15l-1.25 2.75L15 19l2.75 1.25L19 23l1.25-2.75L23 19l-2.75-1.25L19 15z",
    "eye":"M12 4.5C7 4.5 2.73 7.61 1 12c1.73 4.39 6 7.5 11 7.5s9.27-3.11 11-7.5c-1.73-4.39-6-7.5-11-7.5zM12 17c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5zm0-8c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3-1.34-3-3-3z",
    "settings": "M19.14 12.94c.04-.3.06-.61.06-.94 0-.32-.02-.64-.07-.94l2.03-1.58a.49.49 0 0 0 .12-.61l-1.92-3.32a.488.488 0 0 0-.59-.22l-2.39.96c-.5-.38-1.03-.7-1.62-.94l-.36-2.54a.484.484 0 0 0-.48-.41h-3.84c-.24 0-.43.17-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96c-.22-.08-.47 0-.59.22L2.74 8.87c-.12.21-.08.47.12.61l2.03 1.58c-.05.3-.09.63-.09.94s.02.64.07.94l-2.03 1.58a.49.49 0 0 0-.12.61l1.92 3.32c.12.22.37.29.59.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.05.24.24.41.48.41h3.84c.24 0 .44-.17.47-.41l.36-2.54c.59-.24 1.13-.56 1.62-.94l2.39.96c.22.08.47 0 .59-.22l1.92-3.32c.12-.22.07-.47-.12-.61l-2.01-1.58zM12 15.6c-1.98 0-3.6-1.62-3.6-3.6s1.62-3.6 3.6-3.6 3.6 1.62 3.6 3.6-1.62 3.6-3.6 3.6z",
    "tune":"M3 17v2h6v-2H3zM3 5v2h10V5H3zm10 16v-2h8v-2h-8v-2h-2v6h2zM7 9v2H3v2h4v2h2V9H7zm14 4v-2H11v2h10zm-6-4h2V7h4V5h-4V3h-2v6z",
    "campaign":"M18 11v2h4v-2h-4zm-2 6.61c.96.71 2.21 1.65 3.2 2.39.4-.53.8-1.07 1.2-1.6-.99-.74-2.24-1.68-3.2-2.4-.4.54-.8 1.08-1.2 1.61zM20.4 5.6c-.4-.53-.8-1.07-1.2-1.6-.99.74-2.24 1.68-3.2 2.4.4.53.8 1.07 1.2 1.6.96-.72 2.21-1.65 3.2-2.4zM4 9c-1.1 0-2 .9-2 2v2c0 1.1.9 2 2 2h1v4h2v-4h1l5 3V6L8 9H4zm11.5 3c0-1.33-.58-2.53-1.5-3.35v6.69c.92-.81 1.5-2.01 1.5-3.34z",
}


@register.filter
def report_md(text):
    from ops import report
    return report.markdown_html(text)


@register.simple_tag(takes_context=True)
def mail_apps(context):
    """The app drawer's tiles (views_inbox.apps) and the day its Calendar tile shows: the
    simulation's for a member when the clock is on (they never see a real date), else today."""
    from ops import simclock
    from ops.access import participant_of
    from ops.views_inbox import Viewer, apps
    request = context.get("request")
    if request is None:
        return {"tiles": []}
    v = context.get("v")
    tiles = apps(v if isinstance(v, Viewer) else None, request)  # (the role players' pages' v is a version)
    day = simclock.now() if participant_of(request.user) else None
    day = timezone.localtime(day) if day else timezone.localtime()
    return {"tiles": tiles, "day": day.day, "mon": day.strftime("%b")}


@register.simple_tag(takes_context=True)
def excon_menu(context):
    """ExCon's side menu (ops/excon_nav.py), the page open marked from the path or the view's tab."""
    from ops import excon_nav
    request = context.get("request")
    return excon_nav.menu(request.path if request else "", context.get("tab", ""),
                          {"replies": context.get("new_responses")})


@register.simple_tag
def icon(name, size=20, cls=""):
    """An icon: a reference into the sprite (static/ops/icons.svg, cached by the browser and the
    service workers) rather than its path in every row, so a list of 50 conversations isn't 90 KB of
    icons on a slow connection (PRODUCT-486)."""
    return format_html('<svg class="ic {}" width="{}" height="{}" viewBox="0 0 24 24" aria-hidden="true">'
                       '<use href="{}#{}"/></svg>', cls, size, size, _sprite_url(), name if name in ICONS else "file")


def _sprite_url():
    from django.templatetags.static import static
    return static("ops/icons.svg")


def sprite():
    """static/ops/icons.svg, from ICONS (tests/test_bandwidth.py checks it is up to date; after
    changing ICONS: .venv/bin/python manage.py shell -c "from ops.templatetags.ops import write_sprite; write_sprite()")."""
    body = "".join(f'<symbol id="{k}" viewBox="0 0 24 24"><path d="{v}"/></symbol>' for k, v in sorted(ICONS.items()))
    return f'<svg xmlns="http://www.w3.org/2000/svg">{body}</svg>\n'


def write_sprite():
    import os
    from django.conf import settings
    with open(os.path.join(settings.BASE_DIR, "ops", "static", "ops", "icons.svg"), "w") as f:
        f.write(sprite())


@register.filter
def md(text):
    """ExCon's Markdown (role-play briefing, FAQ, notes), its HTML escaped first."""
    import html

    import markdown
    from django.utils.safestring import mark_safe
    out = markdown.markdown(html.escape(text or "", quote=False), extensions=["tables", "sane_lists"])
    # links: web, the app's own, mail; never javascript: or data: (the text may come from an imported file)
    return mark_safe(re.sub(r'(href|src)="(?!https?://|/|#|mailto:)[^"]*"', r'\1="#"', out))


class _SqueezeNode(template.Node):
    def __init__(self, nodelist):
        self.nodelist = nodelist

    def render(self, context):
        return _SQUEEZE.sub("\n", self.nodelist.render(context))


_SQUEEZE = re.compile(r"\n\s+")


@register.tag
def squeeze(parser, token):
    """{% squeeze %}...{% endsqueeze %}: each run of whitespace with a line break becomes one line
    break (it still renders as the space it was), so a list's indentation doesn't weigh on a slow
    connection (PRODUCT-486). Only around markup without pre-formatted text or textareas."""
    nodelist = parser.parse(("endsqueeze",))
    parser.delete_first_token()
    return _SqueezeNode(nodelist)


@register.filter
def webtag(page, key):
    """A scenario website page's tag (meta.tags[key]: one value or a list) as text, "A, B"."""
    from ops import website
    tags = (page.meta or {}).get("tags") if isinstance(getattr(page, "meta", None), dict) else None
    return ", ".join(website.tag_values(tags.get(key))) if isinstance(tags, dict) else ""


@register.filter
def webformats(page):
    """A report's or dataset's file formats, for its list entry: its files' (meta.files), else
    its format tag."""
    meta = page.meta if isinstance(getattr(page, "meta", None), dict) else {}
    out = []
    for f in meta.get("files") or []:
        if isinstance(f, dict) and isinstance(f.get("file"), str):
            fmt = str(f.get("format") or f["file"].rsplit(".", 1)[-1]).upper()[:12]
            if fmt and fmt not in out:
                out.append(fmt)
    if not out:
        from ops import website
        tags = meta.get("tags") if isinstance(meta.get("tags"), dict) else {}
        out = [v.upper()[:12] for v in website.tag_values(tags.get("format"))]
    return out
