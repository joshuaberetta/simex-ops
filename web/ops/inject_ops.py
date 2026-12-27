"""Changes to an inject, as plain functions: ExCon's inject pages (views_excon) and the connector
(ops/mcp_sim.py) both go through here, so the rules are the same whichever way a change comes.
Each takes the username for the audit trail and returns an error sentence or None."""
import re

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from . import conf, delivery
from .models import CHANNELS, DELIVERY_MODES, Attachment, Inject, RubricCriterion, Team, audit

TEXT_LIMITS = {"from_name": 200, "reply_to": 320, "scenario_dt": 20}  # the columns' lengths (Postgres refuses more)
TEXT_FIELDS = ("from_name", "reply_to", "to_extra", "cc", "bcc", "subject", "scenario_dt")
ACTIONS = ("schedule", "unschedule", "cancel", "stop", "reset")


def new(user=""):
    """A new, empty draft inject NEW-n."""
    n = Inject.objects.filter(mel_id__startswith="NEW-").count() + 1
    while Inject.objects.filter(mel_id=f"NEW-{n}").exists():
        n += 1
    inj = Inject.objects.create(mel_id=f"NEW-{n}", seq=(Inject.objects.aggregate(m=Max("seq"))["m"] or 0) + 1)
    audit("inject_new", inj.mel_id, user)
    return inj


def update(inj, values, user=""):
    """Set the fields named in values (the others stay): mel_id, send_at (an aware datetime or
    None), sender_local, the TEXT_FIELDS, footer, body, delivery, channel, footer_mode,
    to_leaders, also_email, team_ids (a list of ids: none or every exercise team means all)."""
    if inj.status == "sending":
        return "This inject is being sent; edit it when sending has finished."
    if "mel_id" in values:
        mel_id = (values["mel_id"] or "").strip()[:40]
        if mel_id and mel_id != inj.mel_id:
            if Inject.objects.filter(mel_id=mel_id).exclude(pk=inj.pk).exists():
                return f"Inject id {mel_id} already exists."
            inj.mel_id = mel_id
    if "send_at" in values:
        inj.send_at = values["send_at"]
    if "sender_local" in values:
        inj.sender_local = re.sub(r"@.*$", "", (values["sender_local"] or "").strip().lower())[:120] or None
    for f in TEXT_FIELDS:
        if f in values:
            setattr(inj, f, (values[f] or "").strip()[:TEXT_LIMITS.get(f)] or None)
    if "footer" in values:
        inj.footer = values["footer"] or None
    if "body" in values:
        inj.body = (values["body"] or "").replace("\r\n", "\n") or None
    if values.get("delivery") in DELIVERY_MODES:
        inj.delivery = values["delivery"]
    if values.get("channel") in CHANNELS:
        inj.channel = values["channel"]
    if values.get("footer_mode") in ("default", "custom", "none"):
        inj.footer_mode = values["footer_mode"]
    if "to_leaders" in values:
        inj.to_leaders = bool(values["to_leaders"])
    if "also_email" in values and conf.get("channel_mode") != "email":
        inj.also_email = bool(values["also_email"])
    if "team_ids" in values:
        team_ids = [int(x) for x in values["team_ids"] or []]
        all_ids = list(Team.objects.filter(active=True, is_test=False).values_list("id", flat=True))
        inj.team_ids = None if not team_ids or set(all_ids) <= set(team_ids) else team_ids
    if inj.status == "scheduled" and not inj.send_at:
        inj.status = "draft"
    inj.save()
    audit("inject_edit", inj.mel_id, user)
    return None


def check_schedule(inj):
    """Why this inject can't be scheduled now, or None."""
    if not inj.send_at:
        return "Set a send time first."
    if inj.send_at < timezone.now():
        return "The send time has passed: change it, or use Send now."
    if inj.status not in ("draft", "overdue", "cancelled", "failed"):
        return f"It is {inj.status}."
    return None


def status(inj, action, user=""):
    """schedule | unschedule | cancel | stop (held part-way) | reset (back to a draft).
    Returns (done, a sentence for the person or "")."""
    if action == "schedule":
        err = check_schedule(inj)
        if err and not inj.send_at or err and inj.send_at and inj.send_at < timezone.now():
            return False, err
        if not err:
            inj.status = "scheduled"
    elif action == "unschedule" and inj.status in ("scheduled", "overdue"):
        inj.status = "draft"
    elif action == "cancel" and inj.status in ("draft", "scheduled", "overdue"):
        inj.status = "cancelled"
    elif action == "stop" and inj.status == "sending":  # held part-way by Pause or disarming
        if delivery.stop(inj):
            audit("inject_stop", inj.mel_id, user)
            return True, "Stopped: what had not gone will not be sent."
        return False, "It is being sent right now. Pause or disarm live sending first, then stop it."
    elif action == "reset" and inj.status in ("sent", "partial", "failed"):
        inj.status = "draft"
    inj.save()
    audit(f"inject_{action}", inj.mel_id, user)
    return True, ""


COPY_FIELDS = ("method", "mailbox", "scenario_dt", "send_at", "channel", "sender_local", "from_name", "reply_to",
               "delivery", "team_ids", "to_extra", "cc", "bcc", "recipients_label", "subject", "body", "footer_mode",
               "footer", "supporting_documents", "expects_reply", "critical", "to_leaders", "also_email",
               "reply_due_minutes")


def _copy_id(base, team=None):
    """A free inject id for a copy: 1-12-A for Team A's, else 1-12.2, 1-12.3..."""
    if team:
        cand = f"{base}-{team.code.upper()}"[:40]
        if not Inject.objects.filter(mel_id=cand).exists():
            return cand
        base = cand
    n = 2
    while Inject.objects.filter(mel_id=f"{base}.{n}"[:40]).exists():
        n += 1
    return f"{base}.{n}"[:40]


def duplicate(inj, team=None, remove_team=False, user=""):
    """A copy of an inject as a draft (its files and rubric too), for the same teams or one team,
    so each team can get its own version. remove_team: the original no longer goes to that team
    (unless it has gone out, or that is its only team). Returns (the copy, a note or "")."""
    from . import importer
    note = ""
    with transaction.atomic():
        copy = Inject(mel_id=_copy_id(inj.mel_id, team), status="draft",
                      seq=(Inject.objects.aggregate(m=Max("seq"))["m"] or 0) + 1)
        for f in COPY_FIELDS:
            setattr(copy, f, getattr(inj, f))
        if team:
            copy.team_ids = [team.id]
        copy.save()
        for a in inj.attachments.all():
            Attachment.objects.create(inject=copy, filename=a.filename, content_type=a.content_type, size=a.size,
                                      **a.file_fields())
        for c in inj.rubric.all():
            RubricCriterion.objects.create(inject=copy, label=c.label, description=c.description,
                                           max_points=c.max_points, sort=c.sort, critical=c.critical)
        if team and remove_team:
            if inj.status in importer.LOCKED:
                note = f" {inj.mel_id} has gone out, so it still lists {team.name}."
            else:
                ids = inj.team_ids or list(Team.objects.filter(active=True, is_test=False).values_list("id", flat=True))
                rest = [i for i in ids if i != team.id]
                if not rest:
                    note = f" {team.name} is the only team on {inj.mel_id}, so it stays there."
                elif rest != ids:
                    inj.team_ids = rest
                    inj.save()
                    note = f" {inj.mel_id} no longer goes to {team.name}."
    audit("inject_duplicate", f"{inj.mel_id} -> {copy.mel_id}", user)
    return copy, note
