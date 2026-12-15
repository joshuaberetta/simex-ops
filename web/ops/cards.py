"""Challenge cards (PRODUCT-525): short problems a team trainer hands their team during the
simulation, then a hotwash. The deck is ExCon's setup (the Learning workbook's Cards sheet,
learning.apply_sheets); each use with a team is a CardUse: sent in SimexOS Mail (a Message of
kind card and its Mail in the team's inbox and members' own, like the trainer's own messages,
or only in the own mailboxes of the members holding the card's team roles) or handed out on
paper, then marked answered and hotwash done. A card used prompts its activity in Learning
(learning.status_cells). Cards hold participant-facing text only."""

import email.utils

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import push
from .models import CARD_WAYS, CardUse, ChallengeCard, Mail, Message, Person


class CardError(Exception):
    pass


def deck(team):
    """Every active card with its use by this team (None: not used yet)."""
    uses = {u.card_id: u for u in CardUse.objects.filter(team=team)}
    return [{"card": c, "use": uses.get(c.id)} for c in
            ChallengeCard.objects.filter(active=True).select_related("area", "activity")]


def _holders(card, team):
    roles = {r.lower() for r in (card.team_roles or [])}
    people = Person.objects.participants().filter(team=team, active=True).select_related("team_role")
    return [p for p in people if p.team_role_id and p.team_role.name.lower() in roles]


@transaction.atomic
def use(card, team, way="sent", by=None):
    """Hand card to team (way "sent" or "paper"), once. by: the trainer (a Person) or ExCon's
    login name. Returns the CardUse."""
    if way not in CARD_WAYS:
        raise CardError("Send it, or mark it handed out on paper.")
    if CardUse.objects.filter(card=card, team=team).exists():
        raise CardError(f"{card.code} has already been used with {team.name}.")
    who = by.name if isinstance(by, Person) else str(by or "")
    u = CardUse(card=card, team=team, way=way, by=who[:150])
    if way == "sent":
        u.message = _send(card, team, by if isinstance(by, Person) else None)
    u.save()
    return u


def _send(card, team, trainer=None):
    subject = f"Challenge card {card.code}: {card.title}"[:300]
    body = (card.text or card.title).strip()[:20000]
    addr = f"trainer.{team.code}@{settings.MAIL_DOMAIN}".lower()
    frm = f"Team trainer ({trainer.name})" if trainer else "Team trainer"
    now = timezone.now()
    holders = _holders(card, team) if card.team_roles else []
    if card.team_roles and not holders:
        raise CardError(f"Nobody in {team.name} holds {' / '.join(card.team_roles)}.")
    m = Message.objects.create(kind="card", channel="inapp", target=team.name,
                               idem_key=f"card-{card.id}-{team.id}", from_addr=email.utils.formataddr((frm, addr)),
                               to=[p.name for p in holders] or [team.name], subject=subject, text=body, body=body,
                               team=team, inbox_team=team, author=trainer, status="sent", sent_at=now,
                               delivery="delivered", delivery_at=now)
    footer = "A challenge card from your team trainer: work on it as a team; the hotwash is in person."
    if holders:  # only the members holding the card's team roles, in their own mailboxes
        for p in holders:
            mail = Mail.objects.create(team=team, owner=p, folder="inbox", from_name=frm, from_addr=addr, to_label=p.name,
                                       to_person=p, subject=subject, body=body, message=m, is_test=team.is_test,
                                       footer=footer)
            push.notify_mail(mail)
        return m
    mail = Mail.objects.create(team=team, owner=None, folder="inbox", from_name=frm, from_addr=addr, to_label=team.name,
                               subject=subject, body=body, message=m, is_test=team.is_test, footer=footer)
    push.notify_mail(mail)
    from . import delivery
    delivery.to_members(mail)
    return m


def mark(u, answered=None, hotwash=None, note=None):
    """The trainer's (or ExCon's) word on a card used: answered, hotwash done (True / False)."""
    now = timezone.now()
    if answered is not None:
        u.answered_at = (u.answered_at or now) if answered else None
    if hotwash is not None:
        u.hotwash_at = (u.hotwash_at or now) if hotwash else None
    if note is not None:
        u.note = note.strip()[:4000]
    u.save()
    return u


def report_figures(team):
    """The team report's cards: each card used, how, and whether answered and hotwashed."""
    return [{"code": u.card.code, "title": u.card.title, "way": CARD_WAYS.get(u.way, u.way),
             "answered": bool(u.answered_at), "hotwash": bool(u.hotwash_at)}
            for u in CardUse.objects.filter(team=team).select_related("card")]


def clear():
    """Start afresh: the cards used (the deck is setup and stays)."""
    CardUse.objects.all().delete()
