"""Participants' names, for SimexOS AI when it writes as a persona (PRODUCT-479).

Four teams play at once and people go by names the app can't see (a nickname, the name they gave
face to face, a teammate writing on someone else's login), so an answer written by SimexOS AI can
greet the wrong person. Here:

- block(r): what the model is told about names for one team message: the team's people from the
  roster (People & logins, with Person.known_as), who wrote each message in this conversation and
  how they signed it, and the rule (only these names, never another team's people).
- check(body, team, context): the names in an answer that don't fit: one of another team's people
  ("other_team": clearly wrong unless the conversation itself names them) or a greeting to a name
  found nowhere in this team, its conversation or the personas ("unknown"). Used by npc.draft
  (an other_team name holds the answer for the desk), suggest.check and desk_chat.check
  (warnings).

Only roster names, personas and what the team itself wrote: participant-facing, nothing
control-side. The test team's people never count as another team's (ExCon staff, often named in
real traffic)."""

import re
import unicodedata

from .models import Inject, Mail, Person, Sender, Team

PEOPLE_ROLES = ("member", "tl")
SPLIT = re.compile(r"[,;/]+")
WORD = re.compile(r"[^\W\d_][\w'’\-]*")
GREETING = re.compile(
    r"^[ \t>]*(?:dear|hi|hello|hey|hiya|greetings|good (?:morning|afternoon|evening|day)|estimad[oa]s?|querid[oa]s?|"
    r"hola|bonjour|bonsoir|cher|chère|salut|ciao|hallo)\b([^\n]{0,80})", re.I | re.M)
CLOSING = re.compile(r"^(?:best|kind|warm|warmest|many|with|all the)?\s*(?:regards|wishes|thanks|thank you|cheers|best|"
                     r"sincerely|saludos|un saludo|cordialement|merci|greetings|respectfully|yours|take care)\b[^\n]{0,30}$",
                     re.I)
# Words a greeting may hold that are not names.
NOT_NAMES = {
    "mr", "mrs", "ms", "miss", "dr", "prof", "sir", "madam", "madame", "monsieur", "all", "everyone", "everybody",
    "team", "teams", "colleague", "colleagues", "friend", "friends", "partner", "partners", "there", "both", "you",
    "and", "y", "et", "dear", "again", "undac", "members", "member", "folks", "guys", "again", "to", "the", "of",
    "señor", "señora", "senor", "senora", "colegas", "equipo", "todos", "tous", "equipe", "équipe", "morning",
    "afternoon", "evening", "day", "excellency", "honourable", "hon", "ambassador", "minister", "director", "doctor",
    "coordinator", "commissioner", "officer", "chief", "general", "captain", "colonel", "major", "unit", "cell",
}


def key(word):
    """A name word compared without case or accents."""
    s = unicodedata.normalize("NFKD", word or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]+", "", s)


def known_as(p):
    """The other names p goes by: Person.known_as, and any "(Tony)" written into their name."""
    out = [x.strip() for x in SPLIT.split(p.known_as or "") if x.strip()]
    out += [x.strip() for x in re.findall(r"\(([^)]+)\)", p.name or "")
            if re.fullmatch(r"[^\W\d_][\w'’\-]*(?: [^\W\d_][\w'’\-]*){0,2}", x.strip()) and x.strip()[:1].isupper()]
    return list(dict.fromkeys(out))


def plain_name(p):
    return re.sub(r"\s*\([^)]*\)", "", p.name or "").strip() or p.name


def words_of(p):
    """Every word p may be called by (keys): their name's words and the names they go by."""
    text = " ".join([p.name or ""] + known_as(p))
    return {k for k in map(key, re.split(r"[\s\-]+", text)) if len(k) >= 2}


def first_words(p):
    """The words that name p on their own (keys): first name and the names they go by."""
    words = plain_name(p).split()[:1] + [x for n in known_as(p) for x in n.split()]
    return {k for k in map(key, words) if len(k) >= 2}


def people(team):
    return list(Person.objects.filter(team=team, role__in=PEOPLE_ROLES).order_by("-role", "name"))


def person_line(p):
    alias = known_as(p)
    return (f"- {plain_name(p)}" + (", team leader" if p.role == "tl" else "") + ("" if p.active else " (inactive)")
            + (f", known as {', '.join(alias)}" if alias else ""))


def roster_lines(team):
    return [person_line(p) for p in people(team) if p.active]


def signed(text):
    """The name a message is signed with (the line after "Best," or a short last line), or None."""
    lines = [x.strip() for x in (text or "").strip().splitlines() if x.strip()][-6:]
    for i in range(len(lines) - 1, -1, -1):
        if len(lines[i]) <= 40 and CLOSING.match(lines[i]):
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            return nxt if _namelike(nxt) else None
    return lines[-1] if lines and _namelike(lines[-1]) else None


def _namelike(line):
    words = line.split()
    return (0 < len(words) <= 4 and len(line) <= 40 and not re.search(r"[\d@:?!.]$|\d|@|https?:", line)
            and all(w[:1].isupper() for w in words if w.isalpha()) and any(w[:1].isalpha() for w in words))


def writers(items):
    """[(the message's login Person or its From name, how it is signed)] for the team's messages
    of a conversation (inbound.conversation items), oldest first."""
    from .ai import new_text
    out = []
    for kind, _at, obj in items:
        if kind == "team":
            who = plain_name(obj.person) if obj.person else (obj.from_name or obj.from_addr or "")
            out.append((who, signed(new_text(obj))))
    return out


def block(r, items=None):
    """What the model is told about names before it answers the team's message r."""
    from . import inbound
    team = r.team
    if team is None:
        return ""
    items = inbound.conversation(r) if items is None else items
    lines = [f"NAMES. {team.name}'s people (People & logins), the only people in this team:"]
    lines += roster_lines(team) or ["(nobody on the roster yet)"]
    seen = writers(items)
    if not any(x is r for k, _a, x in items if k == "team"):
        seen.append((plain_name(r.person) if r.person else (r.from_name or r.from_addr or ""),
                     signed(_new(r))))
    if seen:
        lines.append("Who wrote the team's messages in this conversation (the login used, and the name signed), oldest first:")
        lines += [f"- {who or 'unknown'}" + (f", signed “{s}”" if s else ", not signed") for who, s in seen]
        who, s = seen[-1]
        lines.append(f"The latest message: from {who or 'unknown'}" + (f", signed “{s}”." if s else "."))
    lines.append(
        "Call people only by these names (the one they sign with or are known as first). A message signed by "
        "someone other than its login was written by the person who signed it. Never use the name of someone "
        f"in another team, nor a name you can't find here or in the conversation: when unsure who wrote, greet "
        f"without a name (e.g. “Dear colleagues”). Teams don't know each other's people.")
    return "\n".join(lines)


def _new(r):
    from .ai import new_text
    return new_text(r)


# --- the check ---------------------------------------------------------------------------------

def _words(text):
    return {key(w) for w in WORD.findall(text or "") if len(key(w)) >= 2}


def context(team, texts=()):
    """The name words an answer to team may use besides its people: what the conversation and the
    team's other desk mail say, the personas, the teams' names and the injects delivered."""
    found = set()
    for t in texts:
        found |= _words(t)
    if team is not None:
        for subject, body in Mail.objects.filter(team=None, owner=None, desk_team=team).values_list("subject", "body")[:2000]:
            found |= _words(f"{subject} {body}")
    for s in Sender.objects.all().only("display_name", "organisation", "local_part"):
        found |= _words(f"{s.display_name} {s.organisation} {s.local_part.replace('-', ' ').replace('.', ' ')}")
    for name in Team.objects.values_list("name", flat=True):
        found |= _words(name)
    for subject, body, from_name in Inject.objects.filter(status__in=["sent", "partial"]).values_list(
            "subject", "body", "from_name"):
        found |= _words(f"{subject} {from_name} {body}")
    return found


def _others(team):
    """{word key: Person} of the other teams' people (first names and known-as), test team left out."""
    qs = Person.objects.filter(role__in=PEOPLE_ROLES).exclude(team=None).select_related("team")
    if team is not None:
        qs = qs.exclude(team=team)
    out = {}
    for p in qs:
        if p.team.is_test:
            continue
        for k in first_words(p):
            out.setdefault(k, p)
    return out


def _greeted(body):
    """The capitalised words of the answer's greeting lines (its first 400 characters)."""
    out = []
    for m in GREETING.finditer((body or "")[:400]):
        for w in WORD.findall(m.group(1)):
            if w[:1].isupper() and key(w) not in NOT_NAMES and len(key(w)) >= 2:
                out.append(w)
    return out


def check(body, team, ctx=None, texts=()):
    """Names in an answer to team that don't fit: [{"kind": other_team | unknown, "name", "text"}].
    ctx: context() already built (else built from texts)."""
    if not body or team is None:
        return []
    ctx = context(team, texts) if ctx is None else ctx
    own = set()
    for p in people(team):
        own |= words_of(p)
    others = _others(team)
    out, done = [], set()
    for w in WORD.findall(body):
        k = key(w)
        if not w[:1].isupper() or k in done or k in own or k in ctx or k not in others:
            continue
        done.add(k)
        p = others[k]
        out.append({"kind": "other_team", "name": w,
                    "text": f"“{w}” is someone in {p.team.name} ({plain_name(p)}), not in {team.name}: check who it addresses."})
    for w in _greeted(body):
        k = key(w)
        if k in done or k in own or k in ctx:
            continue
        done.add(k)
        out.append({"kind": "unknown", "name": w,
                    "text": f"It greets “{w}”, a name not in {team.name}'s roster or this conversation: check the name."})
    return out


def texts_of(items):
    """The texts of a conversation's items (inbound.conversation), for check's context."""
    out = []
    for _kind, _at, obj in items:
        out.append(f"{getattr(obj, 'subject', '') or ''} {getattr(obj, 'from_name', '') or ''} "
                   f"{getattr(obj, 'text', None) or getattr(obj, 'body', None) or ''}")
    return out
