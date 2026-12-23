"""Clearing test traffic before the exercise goes live: one team's (or every team's) mailboxes
(Team inboxes → Clear mailboxes) and the whole exercise's activity (Settings → Start afresh); and,
after an exercise, the whole app for the next one (Settings → New exercise)."""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import conf
from .models import (AiGrade, DeskChat, LeaderSuggestion, AiReport, DeskConversation, DeskNotice, DeskWatch, DocumentAnalysis, ExerciseReport, Grade, Inject, Mail, MailAction, MailLabel, Message, Notice,
                     Person, Response, TestRun)

SCOPES = {"all": "Every mailbox: the team inbox, the leader's and each member's own",
          "members": "Members' own mailboxes only"}
# Injects that went out (or tried to) during testing; Start afresh puts them back on the schedule.
# "sending" too: one caught mid-send (paused or disarmed part-way) would otherwise find its
# Messages gone and go out again, to everyone, at the next armed tick.
SENT_STATUSES = ("sent", "partial", "failed", "overdue", "sending")


def _members(team):
    return Person.objects.filter(team=team, role="member")


def clear_team(team, scope="all", deliveries=False):
    """Empty a team's mailboxes. scope "all": every mailbox of the team (the shared inbox, the
    leader's and each member's own: received, sent, drafts, labels, what was done in them), its
    replies with their AI analysis and the readings of the files it sent, the persona answers to them, its grades and the desk's copies;
    "members": the members' own mailboxes only (the replies, whose copy is in the team inbox,
    stay). deliveries: also the team's deliveries in the Log, with their read and download
    events, so its delivery and reading figures on the Dashboard start from zero.
    Its chats in SimexOS Messenger go too (scope "members": its members' direct chats).
    Returns a dict of counts."""
    n = {"mails": 0, "replies": 0, "answers": 0, "grades": 0, "deliveries": 0}
    with transaction.atomic():
        if scope == "members":
            owners = _members(team)
            mails = Mail.objects.filter(team=team, owner__in=owners)
            n["mails"] = mails.count()
            mails.delete()
            MailLabel.objects.filter(team=team, owner__in=owners).delete()
            MailAction.objects.filter(team=team, owner__in=owners).delete()
            from . import calendar
            calendar.clear(team, owners)  # their own calendars
            from . import ai_docs, messenger
            messenger.clear(team, direct_only=True)  # their direct chats in SimexOS Messenger
            ai_docs.prune(team)  # readings of files no longer in any mailbox
        else:
            reps = Response.objects.filter(team=team)
            n["answers"] = Message.objects.filter(kind="reply", response__in=reps).delete()[0]
            n["replies"] = reps.count()
            reps.delete()
            n["mails"] = Mail.objects.filter(team=team).count()
            Mail.objects.filter(team=team).delete()
            LeaderSuggestion.objects.filter(team=team).delete()
            Mail.objects.filter(team=None, desk_team=team).delete()  # the persona desk's copies of its mail
            MailLabel.objects.filter(team=team).delete()
            MailAction.objects.filter(team=team).delete()
            from . import calendar
            calendar.clear(team)  # its calendars: the team's, the leader's and the members' own
            from . import cal_seed
            cal_seed.clear(team)  # the meetings found in its mail, not applied
            n["grades"] = Grade.objects.filter(team=team).delete()[0] + AiGrade.objects.filter(team=team).delete()[0]
            DocumentAnalysis.objects.filter(team=team).delete()  # the readings of the files it sent
            from . import drive
            drive.clear(team)  # its Drive: folders, files and their versions
            from . import messenger
            messenger.clear(team)  # its chats in SimexOS Messenger
            from . import desk
            desk.prune()  # the desk's state of conversations no longer on it
        from . import mail_notes
        mail_notes.prune()  # SimexOS AI's readings of conversations no longer there
        if scope != "members":
            from . import memory, recordings
            memory.prune(team)  # what the personas remember of it
            recordings.clear(team)  # its recorded calls and meetings
        if deliveries:
            msgs = Message.objects.filter(Q(team=team) | Q(inbox_team=team)).exclude(kind="login")
            if scope == "members":
                msgs = msgs.filter(inbox_owner__in=_members(team))
            n["deliveries"] = msgs.count()
            msgs.delete()  # with their Events
    return n


def clear_persona_mail(deliveries=False):
    """The persona desk's persona mail (personas writing to each other, desk._persona_mail):
    its desk copies (with their AI persona answers queued) and, with deliveries, its Messages."""
    with transaction.atomic():
        n = Mail.objects.filter(team=None, message__kind="persona").delete()[0]
        if deliveries:
            Message.objects.filter(kind="persona").delete()
        from . import desk, mail_notes
        desk.prune()
        mail_notes.prune()
    return n


def start_afresh(reschedule=True):
    """Everything that happened in the exercise so far, gone, for every team: every mailbox
    (teams, leaders, members, the persona desk) and calendar, replies, answers, grades, AI analyses (documents' too), the
    exercise summary and reports, test runs, notifications, role-play progress (every sitting
    pending again), and every delivery in the Log with
    its read/download events (login emails are kept). reschedule: injects already sent (or
    failed, or overdue) go back to scheduled, or draft without a send time, so they go out
    live. Injects, attachments, rubrics, personas, people, logins, settings and the audit trail
    stay. Returns a dict of counts."""
    now = timezone.now()
    with transaction.atomic():
        n = {"mails": Mail.objects.count(), "replies": Response.objects.count(),
             "deliveries": Message.objects.exclude(kind="login").count(),
             "grades": Grade.objects.count(), "test_runs": TestRun.objects.count(), "injects": 0}
        Response.objects.all().delete()  # with attachments, AI analyses, queued AI persona answers, notices
        Mail.objects.all().delete()
        LeaderSuggestion.objects.all().delete()  # the team leaders' suggested answers
        MailLabel.objects.all().delete()
        MailAction.objects.all().delete()
        from . import calendar
        calendar.clear()  # every calendar's events (SimexOS Calendar)
        from . import cal_seed
        cal_seed.clear()  # and the runs of Meetings in the mail
        DeskConversation.objects.all().delete()  # the persona desk's to-answer state
        from .models import ThreadReview
        ThreadReview.objects.all().delete()  # SimexOS AI's readings of conversations (notes went with their Mail)
        from . import memory, recordings
        memory.prune()  # what the personas remember of each team
        recordings.clear()  # recorded calls, VTCs and meetings
        DeskChat.objects.all().delete()  # AI chat: the desk's chats with SimexOS AI
        from . import assistant
        assistant.clear()  # the participants' chats with the Assistant, and their files
        from . import messenger
        messenger.clear()  # every chat in SimexOS Messenger
        DeskWatch.objects.all().delete()  # who on the desk follows what
        DeskNotice.objects.all().delete()  # and their notices
        Message.objects.exclude(kind="login").delete()  # with their Events
        Grade.objects.all().delete()
        AiGrade.objects.all().delete()
        DocumentAnalysis.objects.all().delete()
        from . import drive
        drive.clear()  # every team's Drive
        AiReport.objects.all().delete()
        ExerciseReport.objects.all().delete()
        from .models import DayReport
        DayReport.objects.all().delete()  # the days' wrap-up reports (the days themselves are setup)
        from . import learning
        learning.clear()  # the teams' progress on the learning activities, feedback, attendance
        TestRun.objects.all().delete()
        Notice.objects.all().delete()
        from . import roleplay
        roleplay.reset()  # every role-play sitting pending again, no reminder sent
        from . import practice
        practice.reset()  # practice mode off, the practice persona gone (its mail went above)
        if reschedule:
            sent = Inject.objects.filter(status__in=SENT_STATUSES)
            n["injects"] = sent.count()
            # attempt is kept: it is part of each delivery's idempotency key (live-<id>-a<attempt>-<n>),
            # and Resend remembers a key for 24 hours. Starting again from 0 would give the first
            # live email of the exercise the key of yesterday's rehearsal: Resend then answers
            # with the rehearsal's email without sending (same content), or refuses it (changed).
            sent.filter(send_at__isnull=False).update(status="scheduled", sent_at=None, last_error=None)
            sent.filter(send_at__isnull=True).update(status="draft", sent_at=None, last_error=None)
        # Received email from before now must not come back with the next Sync (inbound.sync).
        conf.put("reset_at", now.isoformat())
    return n


def new_exercise(keep_settings=True, user=""):
    """A clean app for the next exercise (Settings → New exercise; manage.py new_exercise): every
    row of every model in the backup deleted, so teams, people and their logins, personas,
    injects, role plays, the Library, websites, mail, chats, reports and the audit trail go; only
    ExCon's own logins stay (with what they have seen of What's new), and the Settings if
    keep_settings (else they go back to their defaults). Files' bytes in the blob store go with
    the scheduler's sweep, after its grace period, so a backup taken just before can still be
    restored. Live sending ends disarmed. Take a backup first. Returns a dict of counts."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.core.cache import cache

    from . import backup, reqcache
    from . import models as m
    from .access import is_excon

    User = get_user_model()
    keep = [u.id for u in User.objects.filter(is_active=True) if is_excon(u)]
    skip = {Group, User, m.Blob} | ({m.Setting} if keep_settings else set())
    with transaction.atomic():
        n = {"teams": m.Team.objects.count(), "people": m.Person.objects.count(), "injects": Inject.objects.count(),
             "senders": m.Sender.objects.count(), "mails": Mail.objects.count(), "sites": m.Site.objects.count(),
             "logins": User.objects.exclude(id__in=keep).count(), "kept": len(keep)}
        for model in reversed(backup.MODELS):
            if model in skip:
                continue
            qs = model.objects.all()
            if model is m.WhatsNewSeen:
                qs = qs.exclude(user_id__in=keep)
            qs.delete()
        User.objects.exclude(id__in=keep).delete()
        reqcache.clear()
        conf.put("live_armed", "0")
        conf.put("reset_at", timezone.now().isoformat())
        m.audit("new_exercise", ", ".join(f"{v} {k}" for k, v in n.items()), user)
    reqcache.clear()
    cache.clear()  # cached hosts, versions and presence of the old exercise
    return n
