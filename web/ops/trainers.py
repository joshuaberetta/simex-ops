"""Team trainers (PRODUCT-495): one per team (Person role "trainer", ExCon, never a participant),
the bridge between the team and ExCon. In SimexOS Mail at /inbox/trainer/ (views_trainer.py): today's
meetings and role-play sittings with the team's attendance (marked here; a missed one is a
Notice for ExCon), the learning activities and products (ops/learning.py), mentor feedback, the
team's mailboxes, calendar and Drive read-only (the /inbox/as/<team>/ views, as ExCon's, their
own team only: views_inbox.Viewer), and a message to the team (into its inbox, from "Team
trainer", a Message of kind "trainer") or to ExCon (a Notice).
"""
import email.utils
from datetime import datetime, time, timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from . import notices, push
from .models import Attendance, CalendarEvent, Mail, Message, RolePlaySlot

STATUSES = [("attended", "Attended"), ("late", "Late"), ("missed", "Missed"), ("excused", "Excused")]
STATUS_NAMES = dict(STATUSES)


def team_of(user):
    from .access import trainer_of
    p = trainer_of(user)
    return p.team if p else None


def _day(day=None):
    tz = timezone.get_current_timezone()
    d = day or timezone.localdate()
    s = timezone.make_aware(datetime.combine(d, time(0, 0)), tz)
    return s, s + timedelta(days=1)


def meetings(team, day=None):
    """The team's meetings of a day (its calendars' events, any of its mailboxes, not cancelled)
    and the role-play sittings it is in, in order, each with its attendance."""
    s, e = _day(day)
    out = []
    events = (CalendarEvent.objects.filter(starts_at__lt=e, ends_at__gt=s, attendees__team=team).exclude(status="cancelled")
              .distinct().order_by("starts_at"))
    marks = {(a.event_id, a.slot_id): a for a in Attendance.objects.filter(team=team).filter(
        Q(event__in=events) | Q(slot__isnull=False))}
    for ev in events:
        out.append({"kind": "event", "id": ev.id, "title": ev.title, "start": ev.starts_at, "end": ev.ends_at,
                    "where": ev.location, "mode": ev.mode, "mark": marks.get((ev.id, None))})
    slots = (RolePlaySlot.objects.filter(start__gte=s, start__lt=e).filter(Q(teams=team) | Q(teams__isnull=True))
             .select_related("play").distinct().order_by("start"))
    for sl in slots:
        end = sl.end() if callable(getattr(sl, "end", None)) else None
        out.append({"kind": "slot", "id": sl.id, "title": f"Role play: {sl.play.title or sl.play.key}", "start": sl.start,
                    "end": end, "where": "", "mode": getattr(sl.play, "mode", ""), "mark": marks.get((None, sl.id))})
    for x in out:
        x["mark_name"] = STATUS_NAMES.get(x["mark"].status, "") if x["mark"] else ""
    out.sort(key=lambda x: x["start"])
    return out


def mark(team, user, status, event=None, slot=None, note=""):
    """The team's attendance at a meeting or sitting; a missed one tells ExCon (once)."""
    if status not in STATUS_NAMES:
        raise ValueError("Choose attended, late, missed or excused.")
    p = getattr(user, "person", None)
    name = (p.name if p else "") or user.get_full_name() or user.get_username()
    a, _ = Attendance.objects.update_or_create(team=team, event=event, slot=slot, defaults={
        "status": status, "note": (note or "").strip()[:300], "user": user, "author_name": name[:150], "at": timezone.now()})
    if status == "missed":
        what = event.title if event else f"role play {slot.play.title or slot.play.key}"
        when = timezone.localtime(event.starts_at if event else slot.start)
        notices.add(f"missed:{team.id}:{'e' if event else 's'}{(event or slot).id}", "system",
                    f"{team.name} missed {what}", f"{when:%a %H:%M} · marked by {name}" + (f": {a.note}" if a.note else ""),
                    url="/learning/trainers/")
    return a


def attendance_figures(team):
    """For the reports: the meetings marked, by status."""
    rows = list(Attendance.objects.filter(team=team).values_list("status", flat=True))
    return {k: rows.count(k) for k, _ in STATUSES} | {"marked": len(rows)}


def message_team(trainer, subject, body):
    """The trainer's message to the whole team: a Mail in its inbox (and every member's own) from
    "Team trainer (name)", kept as a Message of kind trainer (the Log, the Network). No answer
    goes back to it: the team answers the trainer in person."""
    team = trainer.team
    subject, body = (subject or "").strip()[:300], (body or "").strip()[:20000]
    if not (subject and body):
        raise ValueError("Write a subject and a message.")
    addr = f"trainer.{team.code}@{settings.MAIL_DOMAIN}".lower()
    frm = f"Team trainer ({trainer.name})"
    now = timezone.now()
    m = Message.objects.create(kind="trainer", channel="inapp", target=team.name, idem_key=f"trainer-{trainer.id}-{now.timestamp()}",
                               from_addr=email.utils.formataddr((frm, addr)), to=[team.name], subject=subject, text=body,
                               body=body, team=team, inbox_team=team, author=trainer, status="sent", sent_at=now,
                               delivery="delivered", delivery_at=now)
    mail = Mail.objects.create(team=team, owner=None, folder="inbox", from_name=frm, from_addr=addr, to_label=team.name,
                               subject=subject, body=body, message=m, is_test=team.is_test,
                               footer="From your team trainer: answer them in person, not by mail.")
    push.notify_mail(mail)
    from . import delivery
    delivery.to_members(mail)
    return m


def message_excon(trainer, text):
    text = (text or "").strip()[:2000]
    if not text:
        raise ValueError("Write the message first.")
    now = timezone.now()
    return notices.add(f"trainer:{trainer.id}:{now.timestamp()}", "system", f"{trainer.team.name}'s trainer: {trainer.name}",
                       text, url="/learning/trainers/")
