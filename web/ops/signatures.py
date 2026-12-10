"""Email signatures (PRODUCT-484). A person sets one per identity they write as in SimexOS Mail
(`<base>/signature/`, views_inbox.signature): `team` (from the team's address), `me` (their own
address, with personal mailboxes) and `leader` (a team leader, as the team leader persona); the
persona desk's messages take the persona's (`Sender.signature`, set on the Senders tab). Rich
text without pictures, cleaned by richtext.

The composer (mail.js) puts the one for the From under a new message, reply or forward, in a
`<div data-sig="1">` it swaps when the From changes; it is part of the text from then on, so
nothing else changes on sending (email and SimexOS Mail alike)."""

import re

from . import richtext
from .models import Sender, Signature

KINDS = {"team": "From the team's address", "me": "From your own address", "leader": "As the team leader"}
MAX = 4000  # characters of HTML


def clean(html):
    """(html, text): the signature as kept, pictures taken out."""
    html = re.sub(r"<img\b[^>]*>", "", richtext.clean((html or "")[:MAX * 2]))[:MAX]
    text = richtext.to_text(html).strip()
    return (html if text else ""), text


def from_form(value):
    """A persona's signature typed on the Senders tab: HTML as it is, or plain lines made into
    lines of HTML. Returns the clean HTML ("" for none)."""
    value = (value or "").strip()
    if value and "<" not in value:
        from django.utils.html import escape
        value = "".join(f"<div>{escape(line) or '<br>'}</div>" for line in value.splitlines())
    return clean(value)[0]


def kinds_for(v):
    """The signatures this mailbox's person can set: [(kind, label)]."""
    if v.readonly or v.desk or not v.person:
        return []
    if v.leader_box or v.person.is_leader:
        return [("leader", KINDS["leader"])]
    from .views_inbox import from_choices
    keys = [c["key"] for c in from_choices(v)]
    return [(k, KINDS[k]) for k in ("team", "me") if k in keys] or [("team", KINDS["team"])]


def of(person):
    """kind -> Signature of the person."""
    return {s.kind: s for s in Signature.objects.filter(person=person)} if person else {}


def save(person, kind, html):
    html, text = clean(html)
    if not text:
        Signature.objects.filter(person=person, kind=kind).delete()
        return None
    sig, _ = Signature.objects.update_or_create(person=person, kind=kind, defaults={"html": html, "text": text})
    return sig


def for_composer(v):
    """What mail.js puts under a new message: the From select's key -> HTML ("" for a mailbox
    with no From to choose)."""
    if v.readonly:
        return {}
    if v.desk:
        return {f"p:{s.local_part}": s.signature for s in Sender.objects.exclude(signature="")
                .only("local_part", "signature")}
    kinds = kinds_for(v)
    if not kinds:
        return {}
    mine = of(v.person)
    out = {k: mine[k].html for k, _ in kinds if k in mine}
    if len(kinds) == 1 and kinds[0][0] in mine:
        out[""] = mine[kinds[0][0]].html
    return out
