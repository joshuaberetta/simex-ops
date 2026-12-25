"""Whole-database backup as one JSON file (Django serialization; binary data base64), and
a full restore. Includes user accounts, so participant logins survive a restore. Files in the
blob store (ops/blobstore.py) travel too: after each Blob row its bytes, as an entry of their own
({"blob": sha256, "b64": ...}, with files=True, the default), written back to the store on restore
(a backup without them restores the rows; their files are then wherever the store still has them)."""

import base64
import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import serializers
from django.db import connection, transaction
from django.utils import timezone

from . import models as m

FORMAT = "simex-inbox-backup-1"
# Dependency order for loading; deleted in reverse.
MODELS = [Group, get_user_model(), m.Setting, m.Team, m.TeamRole, m.Person, m.ThematicArea, m.Sender, m.Inject, m.Blob, m.Attachment, m.TestRun,
          m.TestRunItem, m.Message, m.MessageAttachment, m.Event, m.Mail, m.MailAttachment, m.MailNote, m.ThreadReview, m.MailReview, m.MailLabel, m.ThreadLabel, m.Response, m.ResponseAttachment, m.RubricCriterion,
          m.Grade, m.ImportBatch, m.Audit, m.ReplyAnalysis, m.AiGrade, m.AiReport, m.InjectDraft, m.AiCall,
          m.ExerciseReport, m.Report, m.MailAction, m.NpcProfile, m.NpcReply, m.NpcSandbox,
          m.RolePlay, m.RolePlaySlot, m.RolePlayFile, m.RolePlaySeen, m.LoginEvent, m.DocumentAnalysis, m.DeskConversation,
          m.KbDocument, m.ReplySuggestion, m.LeaderSuggestion, m.DeskWatch, m.DeskDefault, m.DeskPref, m.Signature, m.PersonaMemory,
          m.CalendarSeed, m.CalendarEvent, m.CalendarAttendee, m.CalendarSeedItem,
          m.PushSubscription, m.InjectReview, m.AttachmentImport, m.Notice, m.NoticeState, m.DeskNotice,
          m.WhatsNewSeen, m.DeskChat, m.DeskChatTurn, m.AssistantChat, m.AssistantTurn, m.AssistantFile,
          m.Room, m.RoomMember, m.RoomState, m.ReadMark, m.Post, m.PostEdit, m.PostReaction, m.PostAttachment,
          m.RoomChange, m.Site, m.WebFile, m.WebPage, m.WebRevision, m.WebMenuItem, m.OAuthClient, m.McpToken, m.OAuthCode,
          m.ExerciseDay, m.DayReport, m.LearningObjective, m.LearningActivity,
          m.DriveFolder, m.DriveFile, m.DriveVersion, m.DriveComment,
          m.ActivityTeam, m.LearningFeedback, m.Attendance, m.FileText, m.Recording]


# Rows serialized at a time: few for tables holding files, so a large exercise's backup (hundreds
# of MB) is streamed out instead of built in memory (the web instance has 1 GB).
BATCH, FILE_BATCH = 500, 5
FILE_MODELS = {m.Recording, m.Attachment, m.MessageAttachment, m.MailAttachment, m.ResponseAttachment, m.RolePlayFile, m.PostAttachment, m.WebFile, m.DriveVersion,
               m.AssistantFile}


def export_stream(files=True):
    """The backup as chunks of JSON text, the same file as export() gives. On Postgres it is read
    in one REPEATABLE READ transaction, so it is the database as it was at one moment: read table
    after table while the exercise goes on, a row could point at one made after its table was
    read (a Mail at a Message, say), and such a file cannot be restored."""
    nested = connection.in_atomic_block  # already in a transaction (a test's): its level can't change now
    with transaction.atomic():  # held open while the response streams; closing the stream ends it
        if connection.vendor == "postgresql" and not nested:
            with connection.cursor() as c:  # must be the transaction's first statement
                c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        yield from _export_rows(files)


def _export_rows(files):
    from . import blobstore
    yield json.dumps({"format": FORMAT, "exported_at": timezone.now().isoformat()})[:-1] + ', "objects": ['
    first = True
    for model in MODELS:
        size = FILE_BATCH if model in FILE_MODELS or model is m.Blob else BATCH
        pks = list(model.objects.order_by("pk").values_list("pk", flat=True))
        for i in range(0, len(pks), size):
            text = serializers.serialize("json", model.objects.filter(pk__in=pks[i:i + size]).order_by("pk"))[1:-1]
            if text.strip():
                yield ("" if first else ", ") + text
                first = False
            if model is m.Blob and files:  # the bytes, from the store
                for blob in m.Blob.objects.filter(pk__in=pks[i:i + size]).order_by("pk"):
                    raw = blobstore.read(blob)
                    if raw is not None:
                        yield ("" if first else ", ") + json.dumps({"blob": blob.sha256, "b64": base64.b64encode(raw).decode()})
                        first = False
    yield "]}"


def export():
    return json.loads("".join(export_stream()))


def restore(data):
    """Replace everything with the backup's rows. Loads them a batch at a time, inside one
    transaction (a failure anywhere leaves the database as it was), and empties data["objects"]
    as it goes, so a large backup is held in memory about once. Fields a newer app has get their
    defaults; fields an older one had are ignored."""
    if data.get("format") != FORMAT:
        raise ValueError("Not a simex-inbox backup file.")
    from . import blobstore
    objs = data.get("objects") or []
    counts = {}
    # Only the models a backup holds: never a session, a permission or anything else a file names.
    allowed = {x._meta.label_lower for x in MODELS}
    bad = {str(o.get("model")).lower() for o in objs if isinstance(o, dict) and "model" in o} - allowed
    if bad:
        raise ValueError(f"Not a backup of this app: it holds {', '.join(sorted(bad))[:200]}.")
    # The files' bytes first, into the store (content-addressed: writing one already there is nothing).
    for i, o in enumerate(objs):
        if isinstance(o, dict) and "blob" in o and "model" not in o:
            if blobstore.enabled():
                blobstore.write_raw(o["blob"], base64.b64decode(o["b64"]))
            counts["blob files"] = counts.get("blob files", 0) + 1
            objs[i] = None
    objs[:] = [o for o in objs if o is not None]
    with transaction.atomic():
        # Message.response and Response.message point at each other: break the cycle first.
        m.Message.objects.update(response=None)
        for model in reversed(MODELS):
            model.objects.all().delete()
        with connection.constraint_checks_disabled():
            for i in range(0, len(objs), BATCH):
                batch = objs[i:i + BATCH]
                for o in serializers.deserialize("python", batch, ignorenonexistent=True):
                    o.save()
                    name = o.object._meta.model_name
                    counts[name] = counts.get(name, 0) + 1
                objs[i:i + BATCH] = [None] * len(batch)  # free the rows already saved
        connection.check_constraints()
        if connection.vendor == "postgresql":
            from django.core.management.color import no_style
            for sql in connection.ops.sequence_reset_sql(no_style(), MODELS):
                with connection.cursor() as c:
                    c.execute(sql)
        m.Setting.objects.update_or_create(key="live_armed", defaults={"value": "0"})  # never come back armed
    m.audit("restore", json.dumps(counts))
    return counts
