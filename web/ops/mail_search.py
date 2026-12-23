"""SimexOS Mail's search (PRODUCT-482): the search box's words and operators, Gmail-like.

  words, "a phrase"   in the subject, the text, the sender, the recipients, a file's name or
                      what a file says (ops/file_text.py); every word must be found
  from:jane  to:who   the sender / recipients (from:me = what this mailbox sent, to:me = what it got)
  subject:budget      in the subject
  label:"Follow up"   conversations with that label (this mailbox's own labels)
  has:file            messages with files attached
  is:unread is:read is:starred is:unstarred
  after:2026-03-05    on or after that day; before: before it. YYYY-MM-DD (or D/M/YYYY). In the
                      dates the viewer is shown: a team member's are the simulation's
                      (views_inbox.sees_sim_only, ops/simclock.py), everyone else's the real ones
  answered:yes / no   whether the conversation was answered: in a team's mailboxes by anyone in
                      the team (ops/answered.py, as mail_filters.TEAM), elsewhere by this mailbox

Several from:, to: or label: values are any of them; several words or subject: values all of
them. An unknown operator is searched as a word (10:30, http://...). parse() reads the text,
Query.narrow() narrows a mailbox's Mail queryset (always one from v.mails(): a search never widens
it, so teams never cross and a member's search finds only their own mailbox's files), and
Query.keep() is the row-level part (answered:), applied to views_inbox.conversations' rows.
Nothing is stored: the search is the URL's q, carried by paging, row links, the thread view's
neighbours and its back link (views_inbox.search_of).
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time

from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

OPS = ("from", "to", "subject", "label", "has", "is", "before", "after", "answered")
FILE_WORDS = ("file", "files", "attachment", "attachments")
YES, NO = ("yes", "y", "true", "1"), ("no", "n", "false", "0", "none", "nobody")
MAX_TERMS = 12  # words searched of one query (the rest dropped)
MAX_LEN = 300

TOKEN = re.compile(r'(?:([A-Za-z]+):)?(?:"([^"]*)"?|(\S+))')


@dataclass
class Query:
    raw: str = ""
    words: list = field(default_factory=list)
    frm: list = field(default_factory=list)
    to: list = field(default_factory=list)
    subject: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    has_file: bool = False
    unread: object = None  # True | False | None (either)
    starred: object = None
    answered: object = None
    after: object = None  # a date
    before: object = None
    errors: list = field(default_factory=list)

    # --- what it is ---------------------------------------------------------------------------
    @property
    def active(self):
        return bool(self.words or self.frm or self.to or self.subject or self.labels or self.has_file
                    or self.unread is not None or self.starred is not None or self.answered is not None
                    or self.after or self.before)

    def highlights(self):
        """The words to mark in the list's rows and the conversation (longest first)."""
        out = []
        for w in self.words + self.subject:
            if w.strip() and w.lower() not in [x.lower() for x in out]:
                out.append(w.strip())
        return sorted(out, key=len, reverse=True)[:MAX_TERMS]

    def describe(self):
        """For the search's MailAction detail: what was asked, by kind."""
        out = {}
        for name in ("words", "frm", "to", "subject", "labels"):
            if getattr(self, name):
                out["from" if name == "frm" else name] = list(getattr(self, name))
        if self.has_file:
            out["has_file"] = True
        for name in ("unread", "starred", "answered"):
            if getattr(self, name) is not None:
                out[name] = getattr(self, name)
        for name in ("after", "before"):
            if getattr(self, name):
                out[name] = getattr(self, name).isoformat()
        return out

    def form(self):
        """The advanced search panel's fields, filled from this query."""
        words = " ".join(_quote(w) for w in self.words)
        return {"words": words, "from": " ".join(self.frm), "to": " ".join(self.to),
                "subject": " ".join(self.subject), "label": self.labels[0] if self.labels else "",
                "has_file": self.has_file, "unread": self.unread is True, "starred": self.starred is True,
                "answered": "" if self.answered is None else "yes" if self.answered else "no",
                "after": self.after.isoformat() if self.after else "",
                "before": self.before.isoformat() if self.before else ""}

    # --- narrowing ----------------------------------------------------------------------------
    def narrow(self, v, qs, sim_dates=False):
        """Narrow a Mail queryset of the viewer's mailbox (from v.mails()) to the mails that match.
        sim_dates: dates are the simulation's (a team member's)."""
        from . import file_text
        from .models import MailAttachment, ThreadLabel
        files = MailAttachment.objects.filter(cid="")
        for w in self.words:
            qs = qs.filter(Q(subject__icontains=w) | Q(body__icontains=w) | Q(from_name__icontains=w)
                           | Q(from_addr__icontains=w) | Q(to_label__icontains=w)
                           | Q(pk__in=files.filter(Q(filename__icontains=w) | file_text.matching(w)).values("mail_id")))
        if self.frm:
            qs = qs.filter(_any(self.frm, lambda x: Q(folder="sent") if x.lower() == "me"
                                else Q(from_name__icontains=x) | Q(from_addr__icontains=x)))
        if self.to:
            qs = qs.filter(_any(self.to, lambda x: Q(folder="inbox") if x.lower() == "me"
                                else Q(to_label__icontains=x)))
        for s in self.subject:
            qs = qs.filter(subject__icontains=s)
        if self.labels:
            found = [lab for lab in v.labels() if any(_label_is(lab.name, n) for n in self.labels)]
            if not found:
                return qs.none()
            qs = qs.filter(thread__in=ThreadLabel.objects.filter(label__in=found).values("thread"))
        if self.has_file:
            qs = qs.filter(pk__in=files.values("mail_id"))
        if self.unread is not None:
            new = Q(folder="inbox", read_at__isnull=True)
            qs = qs.filter(new) if self.unread else qs.exclude(new)
        if self.starred is not None:
            qs = qs.filter(starred=self.starred)
        if self.after or self.before:
            qs = qs.annotate(_when=Coalesce("sim_at", "created_at") if sim_dates else F("created_at"))
            if self.after:
                qs = qs.filter(_when__gte=_day_start(self.after))
            if self.before:
                qs = qs.filter(_when__lt=_day_start(self.before))
        return qs

    def keep(self, r):
        """Whether a conversation row passes the row-level part (answered:)."""
        if self.answered is None:
            return True
        a = r.get("team_answer")
        if a:  # a team's mailboxes: what anyone in the team did (ops/answered.py)
            return a.get("state") == ("answered" if self.answered else "waiting")
        return bool(r.get("replied")) if self.answered else bool(r.get("awaiting"))

    def apply(self, rows, keep_thread=None):
        if self.answered is None:
            return rows
        return [r for r in rows if r["thread"] == keep_thread or self.keep(r)]


# --- reading the text --------------------------------------------------------------------------

def parse(q):
    """The Query of the search box's text."""
    q = (q or "")[:MAX_LEN]
    out = Query(raw=q.strip())
    for m in TOKEN.finditer(q):
        key, quoted, bare = (m.group(1) or "").lower(), m.group(2), m.group(3)
        val = (quoted if quoted is not None else bare or "").strip()
        if key and key not in OPS:  # not an operator: a word (10:30, http://...)
            key, val = "", f"{m.group(1)}:{val}"
        if not val or (not key and val.endswith(":") and val[:-1].lower() in OPS):  # "from:" alone
            continue
        if not key:
            if len(out.words) < MAX_TERMS:
                out.words.append(val)
            continue
        low = val.lower()
        if key == "from":
            out.frm.append(val)
        elif key == "to":
            out.to.append(val)
        elif key == "subject":
            out.subject.append(val)
        elif key == "label":
            out.labels.append(val)
        elif key == "has":
            if low in FILE_WORDS:
                out.has_file = True
            else:
                out.errors.append(f'"has:{val}" isn\'t known: use has:file.')
        elif key == "is":
            if low in ("unread", "read"):
                out.unread = low == "unread"
            elif low in ("starred", "unstarred"):
                out.starred = low == "starred"
            else:
                out.errors.append(f'"is:{val}" isn\'t known: use is:unread, is:read, is:starred or is:unstarred.')
        elif key == "answered":
            if low in YES:
                out.answered = True
            elif low in NO:
                out.answered = False
            else:
                out.errors.append(f'"answered:{val}" isn\'t known: use answered:yes or answered:no.')
        elif key in ("after", "before"):
            d = parse_date(val)
            if d is None:
                out.errors.append(f'"{key}:{val}" isn\'t a date: use the form 2026-03-05.')
            else:
                setattr(out, key, d)
    return out


def parse_date(s):
    """YYYY-MM-DD, YYYY/MM/DD, or day first D/M/YYYY, D-M-YYYY, D.M.YYYY (None: not a date)."""
    s = (s or "").strip()
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    parts = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None
    if not m:
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
        parts = (int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None
    if not parts or not 1900 <= parts[0] <= 2200:  # a year no exercise is in (and the database can't compare)
        return None
    try:
        return date(*parts)
    except ValueError:
        return None


def compose(GET):
    """The search text of the advanced search panel's fields (s_words, s_from, s_to, s_subject,
    s_label, s_file, s_unread, s_starred, s_answered, s_after, s_before)."""
    parts = []
    words = (GET.get("s_words") or "").strip()
    if words:
        parts.append(words)
    for key in ("from", "to", "subject", "label"):
        val = (GET.get(f"s_{key}") or "").strip().replace('"', "")
        if val:
            parts.append(f"{key}:{_quote(val)}")
    if GET.get("s_file"):
        parts.append("has:file")
    if GET.get("s_unread"):
        parts.append("is:unread")
    if GET.get("s_starred"):
        parts.append("is:starred")
    if GET.get("s_answered") in ("yes", "no"):
        parts.append(f"answered:{GET['s_answered']}")
    for key in ("after", "before"):
        d = parse_date(GET.get(f"s_{key}") or "")
        if d:
            parts.append(f"{key}:{d.isoformat()}")
    return " ".join(parts)[:MAX_LEN]


def _quote(val):
    return f'"{val}"' if re.search(r"\s", val) else val


def _any(values, q_of):
    out = Q()
    for x in values:
        out |= q_of(x)
    return out


def _label_is(name, asked):
    """A label named as asked: case aside, and with - or _ for spaces (label:follow-up)."""
    norm = lambda s: re.sub(r"[\s_-]+", " ", (s or "").strip().lower())  # noqa: E731
    return norm(name) == norm(asked)


def _day_start(d):
    return timezone.make_aware(datetime.combine(d, time()), timezone.get_current_timezone())
