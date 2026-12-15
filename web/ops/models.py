"""Data model. Times are timezone-aware (stored UTC, shown in TIME_ZONE = Africa/Nairobi).

Two delivery channels share one pipeline: every inject delivery creates Message rows
(one per team / person / everyone, as for email). For the in-app channel each Message
also puts a Mail in the target team's simulated inbox; for the email channel it goes to
Resend. Participants' answers (in-app or by email) are Responses, which ExCon grades.
"""

import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

STATUSES = ["draft", "scheduled", "sending", "sent", "partial", "failed", "overdue", "cancelled"]
DELIVERY_MODES = {
    "each_team": "One message per team",
    "each_person": "One message per participant",
    "all_bcc": "Everyone (email: one email, all in Bcc; in-app: a copy in every team's inbox)",
    "custom": "Only the addresses below (email only)",
}
CHANNELS = {"inapp": "In-app inbox", "email": "Email (Resend)"}
# Fields an import may update; their last imported values are kept in Inject.imported so
# a re-import can tell local edits apart from MEL changes.
IMPORT_FIELDS = ["seq", "method", "mailbox", "scenario_dt", "send_at", "sender_local", "recipients_label",
                 "delivery", "to_leaders", "team_ids", "team_roles", "subject", "body", "supporting_documents"]
# A team member is a participant: one of the few people sharing the team's SimexOS Mail inbox.
# The team leader is the ExCon person who monitors the team (one per team): never a
# participant, with their own mailbox, a read-only view of the team's and the team Dashboard.
# The persona desk (ExCon, no team) shares one mailbox in SimexOS Mail where the teams' mail to
# the personas arrives and from which it writes as any persona (Senders tab); it reads every
# team's inbox and team leader's mailbox read-only, and has no access to the ExCon screens.
ROLES = {"member": "Team member", "tl": "Team leader (ExCon)", "desk": "Persona desk (ExCon)",
         "rp": "Role player (ExCon)", "trainer": "Team trainer (ExCon)"}
# A team trainer (ExCon, one team, never a participant) sits between a team and ExCon: reads
# the team's mailboxes, calendar and Drive read-only, marks attendance, follows the learning
# activities and products, gives feedback (ops/trainers.py, /inbox/trainer/).
# A role player (ExCon, no team) plays a character face to face, by phone or VTC at set times
# (RolePlay below); they reach only their own schedule and briefs in SimexOS Mail (/inbox/rp/).
# Within a team, members may also hold a team role (TeamRole: Deputy Team Leader, Logistics...),
# set by ExCon on People & logins, so the Dashboard and reports can break behaviour down by it.


class Team(models.Model):
    code = models.CharField(max_length=40, unique=True)  # fills {team}, e.g. "a"
    name = models.CharField(max_length=120)  # fills {team_name}
    email = models.CharField(max_length=320, blank=True, default="")  # shared inbox for the email channel
    sort = models.IntegerField(default=0)
    active = models.BooleanField(default=True)
    is_test = models.BooleanField(default=False)  # the "Test team": test runs deliver here

    class Meta:
        ordering = ["sort", "name"]

    def __str__(self):
        return self.name

    def leader(self):
        """The team's active leader (a Person, role tl), or None (once per web request)."""
        from . import reqcache
        return reqcache.memo(("team_leader", self.pk), lambda: self.people.filter(role="tl", active=True).first())


class TeamRole(models.Model):
    """A function a team member holds in the team (e.g. Deputy Team Leader). Only a label for
    the figures: a member with one is still a participant sharing the team's inbox."""
    name = models.CharField(max_length=80, unique=True)
    sort = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort", "name"]

    def __str__(self):
        return self.name


class PersonQuerySet(models.QuerySet):
    def participants(self):
        """Team members only: the leaders are ExCon and never get a participant's copy."""
        return self.filter(role="member")


class Person(models.Model):
    """A team member (participant) or the team's leader (ExCon), see ROLES. Has a login (user)
    for SimexOS Mail, an email for the email channel and a personal email outside the exercise."""
    name = models.CharField(max_length=200)
    email = models.CharField(max_length=320, blank=True, default="")
    # Their own address: login emails (ops/logins.py) and the email copies of in-app injects
    # marked "also by email" (Inject.also_email). `email` stays the email channel's address.
    personal_email = models.CharField(max_length=320, blank=True, default="")
    login_shared_at = models.DateTimeField(null=True, blank=True)  # their current password was given out
    login_shared_via = models.CharField(max_length=320, blank=True, default="")  # the address emailed, or "by hand"
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="people")
    role = models.CharField(max_length=20, default="member")  # member | tl | desk | rp (see ROLES)
    team_role = models.ForeignKey(TeamRole, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="people")  # members only
    # The names they go by besides their own ("Kata", "Tony"), comma-separated: set on the roster,
    # given to SimexOS AI when it writes as a persona and used by its name check (ops/names.py).
    known_as = models.CharField(max_length=200, blank=True, default="")
    active = models.BooleanField(default=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="person")
    lead_seen = models.IntegerField(default=0)  # leader: the last team-inbox Mail id they looked at
    last_seen_at = models.DateTimeField(null=True, blank=True)  # last signed-in request (ops/activity.py)

    objects = PersonQuerySet.as_manager()

    class Meta:
        ordering = ["team__sort", "-role", "name"]

    @property
    def is_leader(self):
        return self.role == "tl"

    @property
    def is_desk(self):
        return self.role == "desk"

    @property
    def is_rp(self):
        return self.role == "rp"

    def __str__(self):
        return self.name

    @property
    def first_name(self):
        return self.name.split()[0] if self.name.split() else self.name


class Sender(models.Model):
    local_part = models.CharField(max_length=120, unique=True)  # may contain {team}
    display_name = models.CharField(max_length=200, blank=True, default="")
    reply_to = models.CharField(max_length=320, blank=True, default="")  # email channel only
    # In-app (SimexOS Mail) only: the address participants see, e.g. news@cnn.com, when it isn't
    # <local_part>@MAIL_DOMAIN. local_part stays the persona's unique key (and its email username:
    # email always goes from MAIL_DOMAIN, the domain Resend can send from), so news@cnn.com and
    # news@reuters.com can be two personas, e.g. cnn-news and reuters-news.
    inapp_local = models.CharField(max_length=120, blank=True, default="")  # empty = local_part
    domain = models.CharField(max_length=200, blank=True, default="")  # empty = MAIL_DOMAIN
    active = models.BooleanField(default=True)
    # The team leader persona (e.g. undac-{team}-tl): played by each team's leader in SimexOS Mail.
    # What is sent as it shows in the leader's Sent; what members write to it, in their Inbox.
    team_leader = models.BooleanField(default=False)
    # Its colour on the persona desk (one of views_inbox.LABEL_COLOURS; empty = one picked from its username).
    colour = models.CharField(max_length=7, blank=True, default="")
    # ExCon's notes (who it is, what it's used for) and a category (UN, NGO, GoE...): the Senders
    # tab and its import/export only, never shown to participants.
    notes = models.TextField(blank=True, default="")
    category = models.CharField(max_length=60, blank=True, default="")
    # The organisation it speaks for, as the teams see it (SimexOS Calendar's guests, the address
    # book): participant-facing, unlike notes and category.
    organisation = models.CharField(max_length=200, blank=True, default="")
    # Its signature (ops/signatures.py), clean HTML: put under the desk's messages as this persona.
    signature = models.TextField(blank=True, default="")
    area = models.ForeignKey("ThematicArea", null=True, blank=True, on_delete=models.SET_NULL, related_name="personas")  # ops/learning.py

    class Meta:
        ordering = ["local_part"]

    def __str__(self):
        return f"{self.display_name} <{self.inapp_address}>"

    @property
    def inapp_address(self):
        """The SimexOS Mail address (with {team} unfilled)."""
        return f"{self.inapp_local or self.local_part}@{self.domain or settings.MAIL_DOMAIN}".lower()


class Inject(models.Model):
    mel_id = models.CharField(max_length=40, unique=True)
    seq = models.IntegerField(default=0)
    method = models.CharField(max_length=200, blank=True, null=True)
    mailbox = models.CharField(max_length=60, blank=True, null=True)
    scenario_dt = models.CharField(max_length=20, blank=True, null=True)
    send_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, default="draft")
    channel = models.CharField(max_length=10, default="inapp")
    sender_local = models.CharField(max_length=120, blank=True, null=True)
    from_name = models.CharField(max_length=200, blank=True, null=True)
    reply_to = models.CharField(max_length=320, blank=True, null=True)
    delivery = models.CharField(max_length=20, default="each_team")
    team_ids = models.JSONField(null=True, blank=True)  # None = all teams
    to_extra = models.TextField(blank=True, null=True)
    cc = models.TextField(blank=True, null=True)
    bcc = models.TextField(blank=True, null=True)
    recipients_label = models.CharField(max_length=200, blank=True, null=True)
    subject = models.TextField(blank=True, null=True)
    body = models.TextField(blank=True, null=True)
    footer_mode = models.CharField(max_length=10, default="default")  # default | custom | none
    footer = models.TextField(blank=True, null=True)
    supporting_documents = models.TextField(blank=True, null=True)
    # Its thematic area (ops/learning.py), for the focal points' view and the figures by area.
    area = models.ForeignKey("ThematicArea", null=True, blank=True, on_delete=models.SET_NULL, related_name="injects")
    imported = models.JSONField(null=True, blank=True)
    attempt = models.IntegerField(default=0)
    last_error = models.TextField(blank=True, null=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    expects_reply = models.BooleanField(default=False)
    critical = models.BooleanField(default=False)  # ExCon's key inject: no reply in time is a critical miss (reports)
    to_leaders = models.BooleanField(default=False)  # also a copy to each team's leader
    # Only to the members holding these team roles (TeamRole names, PRODUCT-524): one message each,
    # in their own mailboxes, as each_person ([]: everyone the delivery reaches).
    team_roles = models.JSONField(default=list, blank=True)
    # In-app: also emailed (Resend) to each recipient's personal email (Person.personal_email).
    also_email = models.BooleanField(default=False)
    reply_due_minutes = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["send_at", "seq"]

    def __str__(self):
        return self.mel_id

    @property
    def effective_channel(self):
        from . import conf
        return conf.channel_for(self)


def file_hash(data):
    import hashlib
    return hashlib.sha256(bytes(data)).hexdigest()


class Blob(models.Model):
    """A file's bytes, kept once by their sha256 in the blob store (ops/blobstore.py: DO Spaces,
    or a local directory), however many rows hold that file (every copy of a Mail shares one)."""
    sha256 = models.CharField(max_length=64, unique=True)
    size = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)


# Rows that have their own bytes, in the database or the blob store (FileContent): for filters.
HAS_FILE = models.Q(data__isnull=False) | models.Q(blob__isnull=False)


class FileContent(models.Model):
    """A row holding a file: its bytes in the blob store (blob) or, before `manage.py blobs
    migrate` and wherever the store is "db" (settings.BLOB_STORE), in data. Saving with data
    puts it in the store (once per sha256); content() reads either. Copy a file with
    file_fields(), never data=other.data (that is None once in the store)."""
    blob = models.ForeignKey(Blob, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.data is not None:
            from . import blobstore
            raw = bytes(self.data)
            if settings.DEMO_MODE and self._state.adding and not self.blob_id:  # the demo's caps (ops/demo/guard.py)
                from .demo import guard
                guard.check_file(len(raw))
            if hasattr(self, "sha256") and not self.sha256:
                self.sha256 = file_hash(raw)
            if blobstore.enabled():
                self.blob, self.data = blobstore.put(raw), None
                if hasattr(self, "sha256"):
                    self.sha256 = self.blob.sha256
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = list({*kwargs["update_fields"], "data", "blob",
                                                    *(["sha256"] if hasattr(self, "sha256") else [])})
        if self.blob_id and hasattr(self, "sha256") and not self.sha256:  # a copy made with file_fields()
            self.sha256 = self.blob.sha256
        super().save(*args, **kwargs)

    def content(self):
        """The file's bytes, or None (not kept: too large, or gone from the store)."""
        if self.blob_id:
            from . import blobstore
            return blobstore.read(self.blob)
        if self.data is not None:
            return bytes(self.data)
        linked = getattr(self, "attachment", None)  # a link to an inject document, no copy
        return linked.content() if linked is not None else None

    @property
    def has_file(self):
        if self.blob_id is not None:
            return True
        if "data" in self.get_deferred_fields():  # a list's row: ask, don't load the bytes
            return type(self).objects.filter(pk=self.pk, data__isnull=False).exists()
        return self.data is not None

    def file_fields(self):
        """What a copy of this file needs (no bytes read or written again)."""
        out = {"data": self.data, "blob": self.blob}
        if hasattr(self, "sha256"):
            out["sha256"] = self.sha256
        return out


class Attachment(FileContent):
    inject = models.ForeignKey(Inject, on_delete=models.CASCADE, related_name="attachments")
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["filename"]


class Setting(models.Model):
    key = models.CharField(max_length=60, primary_key=True)
    value = models.TextField(null=True, blank=True)


class TestRun(models.Model):
    __test__ = False
    name = models.CharField(max_length=200)
    status = models.CharField(max_length=20, default="active")  # active | paused | done | cancelled
    redirect = models.CharField(max_length=320, blank=True, default="")  # email channel: you+{key}@...
    dry_run = models.BooleanField(default=False)
    description = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    channel = models.CharField(max_length=10, blank=True, default="")  # "" = each inject's own | inapp | email

    def channel_for(self, inj):
        return self.channel or inj.effective_channel


class TestRunItem(models.Model):
    __test__ = False
    run = models.ForeignKey(TestRun, on_delete=models.CASCADE, related_name="items")
    inject = models.ForeignKey(Inject, on_delete=models.CASCADE)
    due_at = models.DateTimeField()
    status = models.CharField(max_length=20, default="pending")
    error = models.TextField(blank=True, null=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["due_at"]


class Message(models.Model):
    """One delivery: an email handed to Resend, or a Mail put in an in-app inbox."""
    inject = models.ForeignKey(Inject, null=True, blank=True, on_delete=models.SET_NULL)
    run = models.ForeignKey(TestRun, null=True, blank=True, on_delete=models.SET_NULL)
    kind = models.CharField(max_length=10)  # live | test | oneoff | reply | followup | leader | desk | login | chat
    channel = models.CharField(max_length=10, default="inapp")
    target = models.CharField(max_length=200, blank=True, default="")
    idem_key = models.CharField(max_length=200, unique=True)
    from_addr = models.CharField(max_length=400)
    reply_to = models.CharField(max_length=320, blank=True, null=True)
    to = models.JSONField(default=list)
    cc = models.JSONField(default=list)
    bcc = models.JSONField(default=list)
    original_to = models.JSONField(null=True, blank=True)
    subject = models.TextField(default="")
    text = models.TextField(default="")
    html = models.TextField(default="")
    attachment_ids = models.JSONField(default=list)
    status = models.CharField(max_length=10, default="pending")  # pending | sent | failed | dry | withdrawn
    resend_id = models.CharField(max_length=100, blank=True, null=True)
    error = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)  # pending -> sending
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL)
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL)
    reply_token = models.CharField(max_length=20, unique=True, null=True, blank=True)
    delivery = models.CharField(max_length=30, blank=True, null=True)  # delivered, bounced... (never overwritten by a late "delivered" after a bounce)
    delivery_at = models.DateTimeField(null=True, blank=True)
    # Engagement: email = Resend open/click tracking; in-app = the team opening the
    # conversation (opened = read) and downloading its attachments (clicked). Details in Event.
    opened_at = models.DateTimeField(null=True, blank=True)
    open_count = models.IntegerField(default=0)
    clicked_at = models.DateTimeField(null=True, blank=True)
    click_count = models.IntegerField(default=0)
    extra_headers = models.JSONField(null=True, blank=True)
    response = models.ForeignKey("Response", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="answers")  # ExCon reply: the response it answers
    # In-app: which team inbox it goes to and the thread it continues.
    inbox_team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    inbox_owner = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # a leader's box
    author = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # the leader who wrote it
    thread = models.CharField(max_length=40, blank=True, default="")
    banner = models.TextField(blank=True, default="")
    body = models.TextField(blank=True, default="")  # in-app: text without footer/banner
    body_html = models.TextField(blank=True, default="")  # its formatting and images (ops/richtext.py), or ""
    footer = models.TextField(blank=True, default="")
    persona = models.CharField(max_length=120, blank=True, default="")  # the sender's username (Sender.local_part, filled)
    # Follow-up (kind followup): the delivery of the inject it continues, in that thread.
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="followups")
    message_id_header = models.CharField(max_length=300, blank=True, default="")  # email: its Message-ID, from Resend
    # A follow-up or answer ExCon sent from an AI draft (Injects → Draft with AI), and whether
    # they changed its text first. Injects made from a draft link through InjectDraft.created.
    ai_draft = models.ForeignKey("InjectDraft", null=True, blank=True, on_delete=models.SET_NULL, related_name="messages")
    ai_edited = models.BooleanField(null=True, blank=True)
    npc = models.BooleanField(default=False)  # an answer an AI persona wrote and sent (ops/npc.py)

    class Meta:
        ordering = ["-id"]


class MessageAttachment(FileContent):
    """A file ExCon attached to an answer (kind reply) by uploading it: its own copy, sent by
    email or put on the in-app Mail. Inject documents go in Message.attachment_ids instead."""
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="files")
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    cid = models.CharField(max_length=80, blank=True, default="")  # an image in the text (body_html)


class Event(models.Model):
    """Every delivery/engagement event about one of our messages: Resend's (delivered,
    bounced, opened, clicked...) and in-app ones (read, download)."""
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="events")
    type = models.CharField(max_length=30)
    at = models.DateTimeField(default=timezone.now)
    link = models.TextField(blank=True, null=True)  # clicked URL / downloaded file
    user_agent = models.CharField(max_length=400, blank=True, null=True)
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL)  # in-app reader

    class Meta:
        ordering = ["at", "id"]


class Mail(models.Model):
    """An item in a mailbox (folder inbox, sent, drafts). A mailbox is (team, owner): owner None
    is the team's shared inbox, owner set is that team leader's own mailbox. A conversation
    between a team and its leader has the same thread id in both. Team None (and owner None) is
    the persona desk's shared mailbox (ops/desk.py): a copy of what each team writes to the
    personas (Inbox) and of what the personas send (Sent), desk_team being the team on the other side."""
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="mails")
    owner = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    folder = models.CharField(max_length=10, default="inbox")  # inbox | sent
    thread = models.CharField(max_length=40, default="")
    from_name = models.CharField(max_length=200, default="")
    from_addr = models.CharField(max_length=320, default="")
    to_label = models.TextField(default="")  # shown in the To line (every recipient)
    to_person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    persona = models.CharField(max_length=120, blank=True, default="")  # the persona on the other side
    to_team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # team-to-team
    subject = models.TextField(default="")
    body = models.TextField(default="")
    # The body with its formatting and images (clean HTML, ops/richtext.py; images as cid: files
    # of this Mail), or "" for plain text. body is always the text.
    html = models.TextField(blank=True, default="")
    footer = models.TextField(blank=True, default="")
    banner = models.TextField(blank=True, default="")  # test deliveries
    author = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    message = models.ForeignKey(Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="mails")
    inject = models.ForeignKey(Inject, null=True, blank=True, on_delete=models.SET_NULL)
    in_reply_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_test = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    # Its date and time in the scenario (ops/simclock.py), stamped when it lands; None: the clock was off.
    sim_at = models.DateTimeField(null=True, blank=True)
    # Mail-client state (per team): star, archive (out of the Inbox, still in All mail), trash.
    starred = models.BooleanField(default=False)
    archived = models.BooleanField(default=False)
    trashed_at = models.DateTimeField(null=True, blank=True)
    cc_label = models.TextField(blank=True, default="")
    # Address-book keys chosen in compose ({"to": ["p:cnn", "t:3"], "cc": [...], "bcc": [...]}),
    # kept on drafts and sent items.
    recipients = models.JSONField(default=dict, blank=True)
    # A draft's compose session (a random key from the composer, mail.js), so an autosave whose
    # answer was lost on a flaky connection updates that draft rather than starting another; kept
    # on the Sent copy, so a late autosave of a message already sent makes no draft.
    draft_key = models.CharField(max_length=40, blank=True, default="", db_index=True)
    forward_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # The persona desk's copies: the team on the other side, and for what a team wrote, its Response.
    desk_team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    desk_response = models.ForeignKey("Response", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # SimexOS Calendar (ops/calendar.py): a mail about an event, every copy of it (the invitation
    # card): request | update | cancel | reply (a guest's answer).
    event = models.ForeignKey("CalendarEvent", null=True, blank=True, on_delete=models.SET_NULL, related_name="mails")
    invite = models.CharField(max_length=8, blank=True, default="")

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["team", "folder", "thread"])]

    @property
    def attached(self):
        """Its files listed as attachments (not the images in its text)."""
        return [f for f in self.files.all() if not f.cid]

    def save(self, *args, **kwargs):
        if self._state.adding and not self.event_id:
            from . import calendar
            sending = calendar.SENDING.get()  # every Mail an invitation makes, in any mailbox
            if sending:
                self.event_id, self.invite = sending[0], sending[1]
                self.thread = self.thread or sending[2]
        if not self.thread:
            self.thread = uuid.uuid4().hex
        if self._state.adding and self.sim_at is None:
            from . import simclock
            self.sim_at = simclock.stamp(self)
        super().save(*args, **kwargs)


class MailNote(models.Model):
    """A person's note on one email of a conversation (ops/mail_notes.py), shown beside it in
    SimexOS Mail like a comment in a document, never to the mailbox's owner or the teams. scope:
    "desk" (written on the persona desk, by the desk or ExCon; read there), "leader" (a team
    leader's, in their own mailbox, the team inbox or a member's; read by that team's leader
    and ExCon) or "excon" (ExCon's, viewing a team's mailbox; ExCon only). (team, owner) is the
    mailbox the Mail is in; about_team the team it is about (the desk's: Mail.desk_team)."""
    scope = models.CharField(max_length=8)
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    owner = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    thread = models.CharField(max_length=40, db_index=True)
    mail = models.ForeignKey(Mail, on_delete=models.CASCADE, related_name="notes")
    about_team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author_name = models.CharField(max_length=150, default="")
    body = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)
    edited_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at", "id"]


class ThreadReview(models.Model):
    """SimexOS AI's reading of one conversation in one mailbox (ops/mail_notes.py): a summary of
    it to date, read again when a newer Mail lands in it (upto: the last Mail id read), with an
    assessment of each email the team side wrote (MailReview). box: mail_notes.box_key, the
    mailbox (team, owner); the persona desk's is "desk". Built from that mailbox's mail only."""
    box = models.CharField(max_length=24)
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    owner = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    thread = models.CharField(max_length=40)
    upto = models.IntegerField(default=0)
    seen = models.IntegerField(default=0)  # how many mails it read (one taken away: read again)
    status = models.CharField(max_length=10, blank=True, default="")  # "" | queued | done | failed
    summary = models.TextField(blank=True, default="")
    open_points = models.JSONField(default=list, blank=True)  # what is still open, a few words each
    model = models.CharField(max_length=120, blank=True, default="")
    error = models.TextField(blank=True, default="")
    attempts = models.IntegerField(default=0)
    read_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["box", "thread"], name="thread_review_unique")]


class PersonaMemory(models.Model):
    """What a persona remembers of one team (ops/memory.py, PRODUCT-477): who in the team it deals
    with and what they go by, what it told them, what it promised and what they asked or promised,
    and the tone between them; kept up to date by SimexOS AI after each exchange (upto_response /
    upto_message: the last Response and Message read), read by AI personas, Suggest a reply and AI
    chat, inspected and edited by ExCon at /memories/ (edited_by: ExCon's edits are kept by the
    next update). One per persona (its filled username) and team: teams never cross."""
    persona = models.CharField(max_length=120)
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    summary = models.TextField(blank=True, default="")
    people = models.JSONField(default=list, blank=True)  # [{"name", "known_as", "about"}]
    told = models.JSONField(default=list, blank=True)  # what the persona told the team
    promised = models.JSONField(default=list, blank=True)  # what the persona promised, still open
    asked = models.JSONField(default=list, blank=True)  # what the team asked for or promised, still open
    tone = models.TextField(blank=True, default="")  # the relationship and the tone between them
    upto_response = models.IntegerField(default=0)
    upto_message = models.IntegerField(default=0)
    seen = models.IntegerField(default=0)  # messages read so far
    status = models.CharField(max_length=10, blank=True, default="")  # "" | queued | done | failed
    model = models.CharField(max_length=120, blank=True, default="")
    error = models.TextField(blank=True, default="")
    attempts = models.IntegerField(default=0)
    edited_by = models.CharField(max_length=150, blank=True, default="")
    edited_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["persona", "team"], name="one_memory_per_persona_team")]


class MailReview(models.Model):
    """SimexOS AI's assessment of one email the team side wrote (a ThreadReview's), as a reviewer's
    comment: good | fair | poor, a sentence or two, and short issues ("No body text")."""
    mail = models.OneToOneField(Mail, on_delete=models.CASCADE, related_name="review")
    verdict = models.CharField(max_length=6, default="fair")
    assessment = models.TextField(blank=True, default="")
    issues = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=timezone.now)


class MailLabel(models.Model):
    """A mailbox's own label in SimexOS Mail (Gmail's "folders"): applied to whole conversations, which
    may carry several. "Move to" a label = label it and take it out of the Inbox."""
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="mail_labels")  # None: the desk
    owner = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")  # as Mail.owner
    name = models.CharField(max_length=60)
    colour = models.CharField(max_length=7, blank=True, default="")  # one of views_inbox.LABEL_COLOURS
    # Put on by the app (views_inbox.AUTO_LABELS): in a team leader's mailbox, mail from the team's
    # address ("team") or from a member's own ("member"). The leader may rename or recolour it.
    auto = models.CharField(max_length=10, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name", "id"]
        constraints = [models.UniqueConstraint(fields=["team", "owner", "name"], name="mail_label_unique_name")]

    def __str__(self):
        return self.name


class DeskConversation(models.Model):
    """What the persona desk keeps about one of its conversations (Mail.thread, team None), so
    the people sharing it can tell what still needs an answer (ops/desk.py states): marked
    as needing no reply (the teams' mail up to done_upto, a Mail id: a newer message from a team
    opens it again), to follow up (until a persona writes in it after follow_upto, due at
    follow_at or now), taken by one of them, and Claude's reading of whether the teams' latest
    message needs an answer (ops/desk_ai.py: ai_upto, the last Mail id it read)."""
    thread = models.CharField(max_length=40, unique=True)
    done_upto = models.IntegerField(default=0)
    done_by = models.CharField(max_length=150, blank=True, default="")
    done_at = models.DateTimeField(null=True, blank=True)
    follow_upto = models.IntegerField(default=0)  # 0: no follow-up
    follow_at = models.DateTimeField(null=True, blank=True)  # None: due now
    follow_note = models.CharField(max_length=300, blank=True, default="")
    follow_by = models.CharField(max_length=150, blank=True, default="")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    owner_name = models.CharField(max_length=150, blank=True, default="")
    assigned_by = models.CharField(max_length=150, blank=True, default="")  # who gave it to the owner ("" : they took it)
    assigned_at = models.DateTimeField(null=True, blank=True)
    follow_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    follow_told = models.IntegerField(default=0)  # the follow_upto its "follow-up due" notice was for
    ai_upto = models.IntegerField(default=0)
    ai_status = models.CharField(max_length=10, blank=True, default="")  # "" | queued | done | failed
    ai_need = models.CharField(max_length=10, blank=True, default="")  # reply | optional | none
    ai_urgency = models.CharField(max_length=10, blank=True, default="")  # high | normal | low
    ai_ask = models.CharField(max_length=300, blank=True, default="")
    ai_reason = models.CharField(max_length=400, blank=True, default="")
    ai_error = models.TextField(blank=True, default="")
    ai_at = models.DateTimeField(null=True, blank=True)
    # The owner came from the default assignments (DeskDefault, desk.auto_assign); auto_done:
    # they were applied, or someone on the desk gave, took or released it, so they never are again.
    auto = models.BooleanField(default=False)
    auto_done = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)


class DeskDefault(models.Model):
    """Who on the persona desk has a persona's conversations by default (the desk's Assign tab,
    Default assignments): with one team, or (team None) every team without its own rule. Given
    once, to a conversation nobody has (desk.auto_assign: its first desk copy, or Apply now).
    Setup like the Senders: kept through Start afresh."""
    sender = models.ForeignKey(Sender, on_delete=models.CASCADE, related_name="desk_defaults")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    set_by = models.CharField(max_length=150, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["sender", "team"], condition=models.Q(team__isnull=False), name="desk_default_team"),
            models.UniqueConstraint(fields=["sender"], condition=models.Q(team__isnull=True), name="desk_default_all"),
        ]


class DeskWatch(models.Model):
    """Someone on the persona desk (a login: a desk member or ExCon staff) involved in one of
    its conversations (Mail.thread, team None): they answered in it, took it or were given it,
    set a follow-up, or follow it (reason follow). off: they stopped following it, and nothing
    they do in it starts it again (but following it on purpose)."""
    thread = models.CharField(max_length=40, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    reason = models.CharField(max_length=10)  # answered | owner | follow_up | follow
    off = models.BooleanField(default=False)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["thread", "user"], name="desk_watch_once")]


class DeskPref(models.Model):
    """One login's own settings on the persona desk (the gear at the top of SimexOS Mail on the
    desk, desk.prefs_of). only_mine: notifications, pushes and new-mail alerts only for the
    conversations they have or follow (desk.mine), and anything given to them. Setup: kept
    through Start afresh, in backups."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="desk_pref")
    only_mine = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)


class Signature(models.Model):
    """A person's email signature in SimexOS Mail (ops/signatures.py, `<base>/signature/`), one per
    identity they write as: kind team (from the team's address), me (their own address) or leader
    (as the team leader persona). Clean HTML without pictures, and its text. Setup: kept through
    Start afresh, in backups."""
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="signatures")
    kind = models.CharField(max_length=10)
    html = models.TextField(blank=True, default="")
    text = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["person", "kind"], name="one_signature_per_kind")]


class DeskNotice(models.Model):
    """One update for one person on the persona desk (ops/desk.py notify; the bell in SimexOS
    Mail): a conversation given to them, a follow-up due, a team writing again in a conversation
    they are involved in, someone else answering it, a team waiting too long, an AI persona's
    answer held. One per event and person (key)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=120)  # e.g. in:<mail id>, fu:<thread>:<follow_upto>
    kind = models.CharField(max_length=10)  # assign | follow_up | reply | answer | wait | npc
    title = models.CharField(max_length=300)
    body = models.CharField(max_length=500, blank=True, default="")
    thread = models.CharField(max_length=40, blank=True, default="", db_index=True)
    url = models.CharField(max_length=300, blank=True, default="")
    test = models.BooleanField(default=False)  # about the Test team
    at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="desk_notice_once")]


class ThreadLabel(models.Model):
    """A label on a conversation (Mail.thread) of the label's mailbox."""
    label = models.ForeignKey(MailLabel, on_delete=models.CASCADE, related_name="threads")
    thread = models.CharField(max_length=40, db_index=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["label", "thread"], name="thread_label_unique")]


class MailAction(models.Model):
    """Something a participant did in their SimexOS Mail (star, archive, label, search, draft,
    send...): Mail only keeps the inbox as it is now; this keeps when. For the end-of-exercise
    reports (how the team managed its inbox). Reading and downloads are Events."""
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    owner = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")  # as Mail.owner
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # who did it
    action = models.CharField(max_length=20)  # see views_inbox.TRACKED
    threads = models.JSONField(default=list, blank=True)
    detail = models.JSONField(default=dict, blank=True)  # label name, search text, draft minutes...
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=["team", "action"])]


class LoginEvent(models.Model):
    """A sign-in (password or QR code), a sign-out or a failed sign-in, with the device it came
    from (ops/activity.py, from Django's auth signals). Kept through Start afresh, like the logins."""
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="login_events")
    username = models.CharField(max_length=150, blank=True, default="")
    kind = models.CharField(max_length=10)  # signin | signout | failed
    method = models.CharField(max_length=10, blank=True, default="")  # password | qr (sign-ins)
    at = models.DateTimeField(default=timezone.now)
    ip = models.CharField(max_length=64, blank=True, default="")
    user_agent = models.CharField(max_length=400, blank=True, default="")
    host = models.CharField(max_length=10, blank=True, default="")  # mail | ops

    class Meta:
        ordering = ["-at", "-id"]
        indexes = [models.Index(fields=["person", "at"])]


class PushSubscription(models.Model):
    """A participant's (or leader's) device that gets a push notification for new mail (Web Push: a phone's
    home-screen app or a browser). Not in backups: devices subscribe again on their next visit."""
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.URLField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    user_agent = models.CharField(max_length=400, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    last_ok_at = models.DateTimeField(null=True, blank=True)
    app = models.CharField(max_length=8, default="mail")  # mail (SimexOS Mail, role plays) | chat (SimexOS Messenger)


class MailAttachment(FileContent):
    """A file on a Mail: either a link to an inject Attachment (no copy) or its own data."""
    mail = models.ForeignKey(Mail, on_delete=models.CASCADE, related_name="files")
    attachment = models.ForeignKey(Attachment, null=True, blank=True, on_delete=models.SET_NULL)
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)  # of its own data (ops/ai_docs.py)
    cid = models.CharField(max_length=80, blank=True, default="")  # an image in the text (Mail.html), not listed


class Response(models.Model):
    """A participant's message to a persona: an in-app reply/compose or a received email."""
    channel = models.CharField(max_length=10, default="inapp")  # inapp | email
    resend_id = models.CharField(max_length=100, unique=True, null=True, blank=True)
    mail = models.OneToOneField(Mail, null=True, blank=True, on_delete=models.SET_NULL, related_name="response")
    received_at = models.DateTimeField(default=timezone.now)
    from_addr = models.CharField(max_length=320, default="")
    from_name = models.CharField(max_length=200, blank=True, null=True)
    to = models.JSONField(default=list)
    cc = models.JSONField(default=list)
    subject = models.TextField(default="")
    text = models.TextField(blank=True, null=True)
    html = models.TextField(blank=True, null=True)
    headers = models.JSONField(null=True, blank=True)
    message_id_header = models.CharField(max_length=400, blank=True, null=True)
    persona = models.CharField(max_length=120, blank=True, null=True)
    reply_token = models.CharField(max_length=20, blank=True, null=True)
    message = models.ForeignKey(Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="responses")
    inject = models.ForeignKey(Inject, null=True, blank=True, on_delete=models.SET_NULL, related_name="responses")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL)
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL)
    match = models.CharField(max_length=10, default="none")  # exact | token | guess | manual | leader | none
    kind = models.CharField(max_length=10, default="live")  # live | test
    status = models.CharField(max_length=10, default="new")  # new | reviewed | ignored
    fetched = models.BooleanField(default=False)
    error = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ["received_at", "id"]


class ResponseAttachment(FileContent):
    response = models.ForeignKey(Response, on_delete=models.CASCADE, related_name="attachments")
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)


class RubricCriterion(models.Model):
    inject = models.ForeignKey(Inject, on_delete=models.CASCADE, related_name="rubric")
    label = models.CharField(max_length=200)
    description = models.TextField(blank=True, null=True)
    max_points = models.IntegerField(default=3)
    sort = models.IntegerField(default=0)
    critical = models.BooleanField(default=False)  # a must-have point: a low score is a critical miss (reports)

    class Meta:
        ordering = ["sort", "id"]


class Grade(models.Model):
    inject = models.ForeignKey(Inject, on_delete=models.CASCADE)
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    scores = models.JSONField(default=dict)  # criterion id (str) -> points
    comment = models.TextField(blank=True, null=True)
    grader = models.CharField(max_length=120, blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("inject", "team")]

    def total(self):
        return sum(float(v) for v in (self.scores or {}).values() if v not in (None, ""))


class ImportBatch(models.Model):
    filename = models.CharField(max_length=300)
    payload = models.JSONField()
    applied = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)


class Audit(models.Model):
    at = models.DateTimeField(default=timezone.now)
    user = models.CharField(max_length=150, blank=True, default="")
    action = models.CharField(max_length=60)
    detail = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ["-id"]


def audit(action, detail=None, user=""):
    Audit.objects.create(action=action, detail=detail, user=str(user or ""))


# --- Claude analysis (ops/ai.py). Suggestions for ExCon only: never shown to participants,
# never counted in Grade totals. ------------------------------------------------------------

class ReplyAnalysis(models.Model):
    """One participant message read by the fast model: summary, tone, quality, flags."""
    response = models.OneToOneField(Response, on_delete=models.CASCADE, related_name="analysis")
    status = models.CharField(max_length=10, default="done")  # queued | done | failed
    model = models.CharField(max_length=120, default="")
    prompt_version = models.IntegerField(default=0)
    input_hash = models.CharField(max_length=64, default="")
    attempts = models.IntegerField(default=0)
    error = models.TextField(blank=True, null=True)
    summary = models.TextField(blank=True, default="")
    sentiment = models.IntegerField(null=True, blank=True)  # -2 (very negative) .. 2 (very positive)
    tone = models.CharField(max_length=20, blank=True, default="")  # calm | urgent | stressed | ...
    clarity = models.IntegerField(null=True, blank=True)  # 1..5
    completeness = models.IntegerField(null=True, blank=True)
    actionability = models.IntegerField(null=True, blank=True)
    asks = models.JSONField(default=list, blank=True)  # what the team requests
    commitments = models.JSONField(default=list, blank=True)  # decisions / actions it commits to
    facts = models.JSONField(default=list, blank=True)  # figures, places, times it states
    flags = models.JSONField(default=list, blank=True)  # see ai.FLAGS
    ai_written = models.IntegerField(null=True, blank=True)  # 0..100, the model's estimate
    ai_signals = models.TextField(blank=True, default="")
    language = models.CharField(max_length=20, blank=True, default="")
    words = models.IntegerField(default=0)
    wpm = models.FloatField(null=True, blank=True)  # words per minute since the team first read the inject
    updated_at = models.DateTimeField(auto_now=True)


class AiGrade(models.Model):
    """The deep model's suggested rubric scores for one inject x team thread."""
    inject = models.ForeignKey(Inject, on_delete=models.CASCADE, related_name="+")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=10, default="done")  # queued | done | failed
    model = models.CharField(max_length=120, default="")
    prompt_version = models.IntegerField(default=0)
    input_hash = models.CharField(max_length=64, default="")
    attempts = models.IntegerField(default=0)
    error = models.TextField(blank=True, null=True)
    scores = models.JSONField(default=dict, blank=True)  # criterion id (str) -> points
    notes = models.JSONField(default=dict, blank=True)  # criterion id (str) -> {"rationale", "evidence"}
    overall = models.TextField(blank=True, default="")
    strengths = models.JSONField(default=list, blank=True)
    gaps = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("inject", "team")]

    def total(self):
        return sum(float(v) for v in (self.scores or {}).values() if v not in (None, ""))


class InjectReview(models.Model):
    """The fast model's read of an unsent inject before it goes out: what looks missing, unfilled
    or inconsistent. ExCon-only; dismissed until the inject changes."""
    inject = models.OneToOneField(Inject, on_delete=models.CASCADE, related_name="review")
    status = models.CharField(max_length=10, default="queued")  # queued | done | failed
    model = models.CharField(max_length=120, default="")
    prompt_version = models.IntegerField(default=0)
    input_hash = models.CharField(max_length=64, default="")
    attempts = models.IntegerField(default=0)
    error = models.TextField(blank=True, null=True)
    issues = models.JSONField(default=list, blank=True)  # [{"severity": fix|check, "kind": ..., "detail": ...}]
    dismissed = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)


class FileText(models.Model):
    """The text of a file in SimexOS Mail, read in code for search (ops/file_text.py, PRODUCT-482):
    one per content (sha256), or per inject document a Mail links to without a copy
    (attachment_id, no sha256). Derived from the files: never shown, only matched, and always
    through the viewer's own mails (ops/mail_search.py)."""
    sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    attachment_id = models.IntegerField(null=True, blank=True, db_index=True)  # an inject Attachment (no FK: a cache)
    status = models.CharField(max_length=10, default="done")  # done | none (no text) | failed
    text = models.TextField(blank=True, default="")
    note = models.CharField(max_length=300, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)


class DocumentAnalysis(models.Model):
    """A file a team sent (attached by a member or the leader, in SimexOS Mail or by email) read
    by the model (ops/ai_docs.py): what it is and an estimate of how likely it was written with
    an AI assistant. One per team and file content (sha256): the copies of a file in several
    mailboxes, and a file sent again, are read once. ExCon and the team's leader only."""
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    sha256 = models.CharField(max_length=64)
    filename = models.CharField(max_length=300, default="")
    content_type = models.CharField(max_length=120, default="")
    size = models.IntegerField(default=0)
    kind = models.CharField(max_length=10, default="live")  # live | test (the Test team)
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # who first sent it
    mail_file = models.ForeignKey(MailAttachment, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    response_file = models.ForeignKey(ResponseAttachment, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    response = models.ForeignKey(Response, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # its covering message
    post_file = models.ForeignKey("PostAttachment", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # SimexOS Messenger
    drive_version = models.ForeignKey("DriveVersion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # the team's Drive
    inject = models.ForeignKey(Inject, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    sent_at = models.DateTimeField(default=timezone.now)  # when the team first sent it
    status = models.CharField(max_length=10, default="queued")  # queued | done | failed | skipped (not readable)
    model = models.CharField(max_length=120, default="")
    prompt_version = models.IntegerField(default=0)
    attempts = models.IntegerField(default=0)
    error = models.TextField(blank=True, null=True)
    facts = models.JSONField(default=dict, blank=True)  # from the file itself (ops/docscan.py): app, author, editing time...
    words = models.IntegerField(default=0)
    pages = models.IntegerField(null=True, blank=True)
    summary = models.TextField(blank=True, default="")
    doc_type = models.CharField(max_length=60, blank=True, default="")
    language = models.CharField(max_length=20, blank=True, default="")
    answers_inject = models.CharField(max_length=10, blank=True, default="")  # yes | partly | no | unknown
    ai_written = models.IntegerField(null=True, blank=True)  # 0..100, the model's estimate
    ai_signals = models.TextField(blank=True, default="")
    passages = models.JSONField(default=list, blank=True)  # [{"quote", "why"}]: the parts that read most like AI
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("team", "sha256")]
        ordering = ["-sent_at", "-id"]

    def file(self):
        """A stored copy of the file (any of the team's: the first one may have been cleared)."""
        for f in (self.mail_file if self.mail_file_id else None, self.response_file if self.response_file_id else None,
                  self.drive_version if self.drive_version_id else None):
            if f is not None and f.has_file:
                return f
        return (MailAttachment.objects.filter(HAS_FILE, sha256=self.sha256).first()
                or ResponseAttachment.objects.filter(HAS_FILE, sha256=self.sha256).first()
                or DriveVersion.objects.filter(HAS_FILE, sha256=self.sha256, file__team_id=self.team_id).first())


class AiReport(models.Model):
    """An exercise-wide write-up (Dashboard → Exercise summary)."""
    kind = models.CharField(max_length=10, default="live")  # live | test
    status = models.CharField(max_length=10, default="running")  # running | done | failed
    model = models.CharField(max_length=120, default="")
    body = models.JSONField(default=dict)
    error = models.TextField(blank=True, null=True)
    user = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)


class ExerciseReport(models.Model):
    """One compile of the end-of-exercise reports (Dashboard → Reports, ops/report.py): a
    Report for each team and one for ExCon."""
    kind = models.CharField(max_length=10, default="live")  # live | test
    include_ai_written = models.BooleanField(default=False)  # the AI-written estimate in the team reports
    user = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-id"]


class Report(models.Model):
    """A team's report (written for the team, read at the debrief) or, with no team, ExCon's.
    figures are computed in code and kept as they were when it was compiled; body is
    Claude's write-up; sections is what is shown and printed, ExCon's edits included."""
    exercise = models.ForeignKey(ExerciseReport, on_delete=models.CASCADE, related_name="reports")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, default="queued")  # queued | running | done | failed
    model = models.CharField(max_length=120, default="")
    figures = models.JSONField(default=dict)
    body = models.JSONField(default=dict)
    sections = models.JSONField(default=dict)  # section key -> Markdown
    edited = models.JSONField(default=list)  # section keys ExCon changed
    error = models.TextField(blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["team__sort", "team__name"]


class InjectDraft(models.Model):
    """A message Claude drafted on ExCon's request (Injects → Draft with AI): a new inject, a
    follow-up in a delivered inject's conversation, or a persona's answer to a reply. Nothing
    is sent from here: ExCon turns it into a draft inject or copies it into the follow-up or
    answer form."""
    mode = models.CharField(max_length=10, default="new")  # new | followup | answer
    prompt = models.TextField(blank=True, default="")
    inject = models.ForeignKey(Inject, null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_drafts")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL)
    response = models.ForeignKey(Response, null=True, blank=True, on_delete=models.SET_NULL)
    previous = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL)  # the draft this revises
    status = models.CharField(max_length=10, default="running")  # running | done | failed
    model = models.CharField(max_length=120, default="")
    body = models.JSONField(default=dict)
    error = models.TextField(blank=True, null=True)
    created = models.ForeignKey(Inject, null=True, blank=True, on_delete=models.SET_NULL, related_name="drafted_from")
    user = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)


class AiCall(models.Model):
    """Every model call, for the spend cap and the Settings usage line."""
    at = models.DateTimeField(default=timezone.now)
    purpose = models.CharField(max_length=10)  # reply | grade | summary | inject | draft
    ref = models.CharField(max_length=40, blank=True, default="")
    model = models.CharField(max_length=120, default="")
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    cache_read_tokens = models.IntegerField(default=0)
    cost_usd = models.FloatField(default=0)
    ok = models.BooleanField(default=True)
    error = models.TextField(blank=True, null=True)


class AttachmentImport(models.Model):
    """A zip of inject documents being matched to injects, in a thread of the web process
    (ops/documents.py) so a large upload doesn't hold up a request."""
    filename = models.CharField(max_length=300)
    user = models.CharField(max_length=150, blank=True, default="")
    status = models.CharField(max_length=10, default="running")  # running | done | failed
    total = models.IntegerField(default=0)  # injects to look at
    done = models.IntegerField(default=0)
    attached = models.IntegerField(default=0)
    unused = models.JSONField(default=list)  # files in the zip that matched no inject
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]

    @property
    def interrupted(self):
        """Still 'running' but no progress for a while: the process was restarted (a deploy)."""
        return self.status == "running" and self.updated_at < timezone.now() - timedelta(minutes=5)

    @property
    def active(self):
        return self.status == "running" and not self.interrupted


class Notice(models.Model):
    """An update in ExCon's Notifications panel (ops/notices.py): a reply, an AI flag, an inject
    that failed or went overdue, a background job that finished, the scheduler stopping. One per
    event (key); read and dismissed by each ExCon user on their own (NoticeState)."""
    key = models.CharField(max_length=120, unique=True)  # e.g. reply:12, overdue:4:<send_at>
    kind = models.CharField(max_length=10)  # reply | flag | delivery | system
    title = models.CharField(max_length=300)
    body = models.TextField(blank=True, default="")
    note = models.TextField(blank=True, default="")  # a muted line: a reply's opening words
    url = models.CharField(max_length=300, blank=True, default="")
    test = models.BooleanField(default=False)  # about the Test team
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # gone with what it is about (a cleared inbox, a deleted inject)
    response = models.ForeignKey(Response, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    inject = models.ForeignKey(Inject, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]


class WhatsNewSeen(models.Model):
    """A What's new note (ops/whatsnew.py ENTRIES key) a login has seen (the drawer opened):
    its star on the bell is gone."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=80)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="whatsnew_seen_once")]


class NoticeState(models.Model):
    """What one ExCon user has done with a Notice."""
    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name="states")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    read_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["notice", "user"], name="notice_state_once")]


# --- AI personas (ops/npc.py): personas whose answers Claude writes in character, sent after a
# delay drawn from their timing. ------------------------------------------------------------

class NpcProfile(models.Model):
    """The character behind a persona (Sender): who they are, what they know and may share
    with the teams, how they write and how fast they answer. Only what the teams may learn
    goes here, never control-side material."""
    sender = models.OneToOneField(Sender, on_delete=models.CASCADE, related_name="npc")
    enabled = models.BooleanField(default=False)  # answers on its own
    organisation = models.CharField(max_length=200, blank=True, default="")
    role = models.CharField(max_length=200, blank=True, default="")
    personality = models.TextField(blank=True, default="")
    knowledge = models.TextField(blank=True, default="")
    boundaries = models.TextField(blank=True, default="")
    timing = models.CharField(max_length=20, default="responsive")  # a key of npc.TIMINGS, or custom
    min_minutes = models.FloatField(default=5)
    max_minutes = models.FloatField(default=20)
    quick_chance = models.FloatField(default=0)  # 0..1: answers within a few minutes instead
    no_reply_chance = models.FloatField(default=0)  # 0..1: doesn't answer at all
    office_from = models.IntegerField(null=True, blank=True)  # hour, exercise time; empty = any time
    office_to = models.IntegerField(null=True, blank=True)
    auto_send = models.BooleanField(default=True)  # else each answer waits for ExCon
    # Generate with AI: the brief, and the run filling this profile in (a web-process thread).
    brief = models.TextField(blank=True, default="")
    gen_status = models.CharField(max_length=10, blank=True, default="")  # "" | running | done | failed
    gen_error = models.TextField(blank=True, default="")
    gen_notes = models.JSONField(default=dict, blank=True)  # rationale, new facts to check
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sender__display_name", "sender__local_part"]


class NpcReply(models.Model):
    """An AI persona's answer to a team's conversation: due at a time drawn on arrival, drafted
    at once, sent when due (or held for ExCon). Messages that arrive while it is queued in the same
    conversation move it on to the latest (one answer to all of them)."""
    npc = models.ForeignKey(NpcProfile, on_delete=models.CASCADE, related_name="replies")
    # A team's conversation: its team and the team's latest message it answers. Persona mail
    # (another persona wrote to it, on the desk): no team or response, mail = the desk's Inbox copy.
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    response = models.ForeignKey(Response, null=True, blank=True, on_delete=models.CASCADE, related_name="npc_replies")
    mail = models.ForeignKey("Mail", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    thread_key = models.CharField(max_length=300, default="")
    status = models.CharField(max_length=10, default="queued")  # queued | writing | held | sent | skipped | failed
    due_at = models.DateTimeField(default=timezone.now)
    note = models.CharField(max_length=300, blank=True, default="")  # why skipped, held...
    body = models.TextField(blank=True, default="")
    # The draft is written as soon as it is queued (the persona desk's Scheduled folder shows it,
    # editable): draft_for = the response (or mail) id it answers; when a later message moves the
    # job on, it no longer matches and SimexOS AI writes it again. edited_by: who on the desk (or
    # ExCon) edited it; then it is theirs and never rewritten.
    draft_for = models.IntegerField(null=True, blank=True)
    edited_by = models.CharField(max_length=150, blank=True, default="")
    out = models.JSONField(default=dict, blank=True)  # shared, flags, note for ExCon
    model = models.CharField(max_length=120, default="")
    attempts = models.IntegerField(default=0)
    error = models.TextField(blank=True, null=True)
    message = models.ForeignKey(Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]


class NpcSandbox(models.Model):
    """ExCon trying an AI persona out (its page → Try it): a conversation nothing delivers."""
    npc = models.ForeignKey(NpcProfile, on_delete=models.CASCADE, related_name="sandboxes")
    user = models.CharField(max_length=150, blank=True, default="")
    turns = models.JSONField(default=list)  # [{"who": "team" | "npc", "text": ...}]
    status = models.CharField(max_length=10, default="done")  # running | done | failed
    error = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)


# --- role play (ops/roleplay.py) ----------------------------------------------------------------
# Control-side by nature (scripts, expected outcomes): read only by ExCon (views_roleplay.py), by
# the role players assigned (views_rp.py) and by Suggest a reply (ops/suggest.py, its notes for
# the persona desk and ExCon only), never by participants' or leaders' mail views, the other AI
# readings, the AI personas or the reports (tests/test_roleplay.py scans those modules).

RP_STATUSES = {"pending": "Pending", "ready": "In position", "done": "Done", "skipped": "Skipped"}


class RolePlay(models.Model):
    """One event of the role-play schedule (a MEL serial: 1-25 Immigration), played by role
    players (or team leaders) at one or more sittings (slots)."""
    key = models.CharField(max_length=40, unique=True)  # the serial; -b, -c for more rows of one serial
    serial = models.CharField(max_length=40, default="")
    seq = models.IntegerField(default=0)
    day = models.CharField(max_length=40, blank=True, default="")  # as the sheet says: "Monday"
    time_text = models.CharField(max_length=200, blank=True, default="")  # "1440 - A", "18:00 + 18:20"
    duration = models.CharField(max_length=120, blank=True, default="")  # "10 min max per team"
    title = models.TextField(blank=True, default="")  # the sheet's Description / Event
    role = models.CharField(max_length=200, blank=True, default="")  # "Immigration officers x 2"
    players_text = models.CharField(max_length=300, blank=True, default="")  # the sheet's Role player cell
    location = models.CharField(max_length=200, blank=True, default="")
    method = models.CharField(max_length=60, blank=True, default="")  # F2F | Phone | VTC...
    script = models.TextField(blank=True, default="")
    outcomes = models.TextField(blank=True, default="")
    documents = models.TextField(blank=True, default="")  # to bring / print, one per line
    notes = models.TextField(blank=True, default="")  # ExCon's notes and FAQ for this event
    optional = models.BooleanField(default=False)
    # The personas (usernames) whose character this role play plays, optional: Suggest a reply and
    # AI chat take the persona's voice from its script (roleplay.characters), also found by name.
    personas = models.CharField(max_length=500, blank=True, default="")
    players = models.ManyToManyField(Person, blank=True, related_name="role_plays")
    imported = models.JSONField(null=True, blank=True)  # last imported values (local edits kept)
    # Made from a persona's meeting on SimexOS Calendar (Meetings → Make a role play, roleplay.from_event):
    # its sitting follows the event. The event never reads the role play's material.
    event = models.ForeignKey("CalendarEvent", null=True, blank=True, on_delete=models.SET_NULL, related_name="role_plays")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["seq", "key"]

    def __str__(self):
        return f"{self.serial or self.key} {self.title[:40]}"


class RolePlaySlot(models.Model):
    """One sitting of a role play: a time, its length and the teams it is for (none = all
    teams together)."""
    play = models.ForeignKey(RolePlay, on_delete=models.CASCADE, related_name="slots")
    start = models.DateTimeField(null=True, blank=True)
    minutes = models.IntegerField(null=True, blank=True)
    teams = models.ManyToManyField(Team, blank=True, related_name="+")
    status = models.CharField(max_length=10, default="pending")  # see RP_STATUSES
    status_at = models.DateTimeField(null=True, blank=True)
    status_by = models.CharField(max_length=200, blank=True, default="")
    reminded = models.CharField(max_length=10, blank=True, default="")  # "" | soon | start
    changed_at = models.DateTimeField(null=True, blank=True)  # moved or reassigned (players told)
    was_start = models.DateTimeField(null=True, blank=True)  # the time before the last change
    imported_start = models.DateTimeField(null=True, blank=True)  # as last imported

    class Meta:
        ordering = ["start", "id"]

    def end(self):
        return self.start + timedelta(minutes=self.minutes or 0) if self.start else None


class RolePlayFile(FileContent):
    play = models.ForeignKey(RolePlay, on_delete=models.CASCADE, related_name="files")
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["filename"]


class RolePlaySeen(models.Model):
    """A role player has seen their schedule since its last change (ExCon's board ticks them)."""
    person = models.OneToOneField(Person, on_delete=models.CASCADE, related_name="rp_seen")
    at = models.DateTimeField(default=timezone.now)


# --- the knowledge library and suggested answers (ops/kb.py, ops/suggest.py) -------------------

KB_RELEASES = {"ref": "Background guidance", "all": "Participants have it", "with": "Released with an inject or role play", "no": "Not given to participants"}


class KbDocument(models.Model):
    """A participant-facing document from the exercise package (baseline documents, inject
    documents, maps), as text, exported from the knowledge base (../undac-simex,
    scripts/export_ops.py) and uploaded on ExCon's Library page. Searched when Claude suggests a
    persona's answer (ops/suggest.py), with whether the team has it yet: release "all" (the
    participants have it from the start), "with" (it comes with the inject or role play
    `serial`, so a team has it once that reached them) or "no" (not given, until ExCon says); or
    "ref", background guidance ExCon uploaded itself (handbooks, guidance notes: key "up-...",
    ops/kb.py add_file), used for how things are done, never for scenario facts."""
    key = models.CharField(max_length=40, unique=True)  # the knowledge base's document id
    path = models.CharField(max_length=500)
    title = models.CharField(max_length=300)
    category = models.CharField(max_length=40, blank=True, default="")
    release = models.CharField(max_length=10, default="no")  # see KB_RELEASES
    serial = models.CharField(max_length=40, blank=True, default="")
    imported_release = models.CharField(max_length=60, blank=True, default="")  # release|serial as last imported
    text = models.TextField(blank=True, default="")
    chars = models.IntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category", "path"]

    def __str__(self):
        return self.title


class LeaderSuggestion(models.Model):
    """Claude's suggested answer for a team leader to a message in their own mailbox from their
    team or a member, written as the team leader persona (ops/suggest_leader.py). Unlike
    ReplySuggestion it is built from what the leader may see only (the team's mail, the injects
    delivered to the team, the documents the team has, background guidance), so it holds no
    control-side notes: the answer, what it asks, the sources and questions. Never sent."""
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="leader_suggestions")
    leader = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="leader_suggestions")
    thread = models.CharField(max_length=40)  # the conversation in the leader's own mailbox
    mail = models.ForeignKey("Mail", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")  # what it answers
    prompt = models.TextField(blank=True, default="")
    status = models.CharField(max_length=10, default="running")  # running | done | failed
    model = models.CharField(max_length=120, default="")
    body = models.JSONField(default=dict)
    error = models.TextField(blank=True, null=True)
    steps = models.IntegerField(default=0)  # model calls
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-id"]


class DeskChat(models.Model):
    """A chat with SimexOS AI on the persona desk ("AI chat", ops/desk_chat.py), private to the
    login that started it (a desk member, or ExCon staff on the desk). Its answers can quote
    role-play scripts, planned injects, Sender.notes and teams' internal mail: served by
    views_desk_chat only, to its owner. Never sends anything. Scope (optional): a team, a
    persona (username), a pinned desk conversation (thread)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="desk_chats")
    title = models.CharField(max_length=200, blank=True, default="")  # from the first question
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    persona = models.CharField(max_length=120, blank=True, default="")
    thread = models.CharField(max_length=40, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-updated_at", "-id"]


class DeskChatTurn(models.Model):
    """One question in a DeskChat and SimexOS AI's answer, written in a thread of the web process.
    body: sources, draft (with its check), brief, hold_back, not_available, questions. trace:
    the tool calls so far, for the panel while it runs."""
    chat = models.ForeignKey(DeskChat, on_delete=models.CASCADE, related_name="turns")
    question = models.TextField()
    scope = models.JSONField(default=dict)  # {team, persona, thread} as asked
    status = models.CharField(max_length=10, default="running")  # running | done | failed
    answer = models.TextField(blank=True, default="")
    body = models.JSONField(default=dict)
    trace = models.JSONField(default=list)
    model = models.CharField(max_length=120, default="")
    steps = models.IntegerField(default=0)
    error = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["id"]


class AssistantChat(models.Model):
    """A chat with the Assistant (ops/assistant.py): a participant's (or a team leader's) own,
    ChatGPT-style. ExCon reads every chat (/assistants/); nobody else does, the team's leader
    included. Its answers are built only from what its person can see."""
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="assistant_chats")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    title = models.CharField(max_length=200, blank=True, default="")  # from the first question, or renamed
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)
    hidden_at = models.DateTimeField(null=True, blank=True)  # deleted by its person: gone from their list, ExCon keeps it

    class Meta:
        ordering = ["-updated_at", "-id"]


class AssistantTurn(models.Model):
    """One question in an AssistantChat and the answer, written in a thread of the web process
    (answer grows as it streams). documents: the drafts it wrote [{id, title, body (Markdown)}];
    sources: what it cited or opened; tools: {tool name: times used}; trace: the steps, for the
    page while it runs."""
    chat = models.ForeignKey(AssistantChat, on_delete=models.CASCADE, related_name="turns")
    question = models.TextField()
    status = models.CharField(max_length=10, default="running")  # running | done | failed | stopped
    answer = models.TextField(blank=True, default="")
    documents = models.JSONField(default=list, blank=True)
    sources = models.JSONField(default=list, blank=True)
    tools = models.JSONField(default=dict, blank=True)
    trace = models.JSONField(default=list, blank=True)
    saved = models.JSONField(default=list, blank=True)  # documents saved to the Drive: [{doc, file}]
    model = models.CharField(max_length=120, blank=True, default="")
    steps = models.IntegerField(default=0)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    cost_usd = models.FloatField(default=0)
    error = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    sim_at = models.DateTimeField(null=True, blank=True)  # the simulation clock's time (ops/simclock.py)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]


class AssistantFile(FileContent):
    """A file attached to a question in the Assistant: its bytes (blob store) and the text read
    from it (ops/docscan.py), once."""
    chat = models.ForeignKey(AssistantChat, on_delete=models.CASCADE, related_name="files")
    turn = models.ForeignKey(AssistantTurn, null=True, blank=True, on_delete=models.SET_NULL, related_name="files")
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    kind = models.CharField(max_length=10, blank=True, default="")  # docscan: text | pdf | image | none
    text = models.TextField(blank=True, default="")
    note = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["id"]


class ReplySuggestion(models.Model):
    """Claude's suggested answer to a team's message to a persona, for the persona desk or ExCon:
    an answer the team may see and notes for the desk (sources, what the team has and hasn't
    been given yet, what not to get ahead of). Nothing is sent from here; the desk copies the
    answer into its reply. The notes may quote role-play scripts and planned injects, so they
    are shown to the desk and ExCon only."""
    response = models.ForeignKey(Response, on_delete=models.CASCADE, related_name="suggestions")
    thread = models.CharField(max_length=40, blank=True, default="")  # the desk's conversation, if asked there
    prompt = models.TextField(blank=True, default="")
    status = models.CharField(max_length=10, default="running")  # running | done | failed
    model = models.CharField(max_length=120, default="")
    body = models.JSONField(default=dict)
    error = models.TextField(blank=True, null=True)
    steps = models.IntegerField(default=0)  # model calls
    user = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-id"]


# --- SimexOS Calendar (ops/calendar.py, views_calendar.py) -------------------------------------------

def _event_uid():
    return uuid.uuid4().hex[:16]


class CalendarEvent(models.Model):
    """A meeting or appointment on SimexOS Calendar. It belongs to its organiser's mailbox
    ((team, owner) as Mail; team None and owner None = the persona desk, organiser_key
    p:<username> the persona organising it) and shows on the calendar of every mailbox with a
    CalendarAttendee row for it, the organiser's own row included. Times are real (as
    everywhere in the DB); SimexOS Calendar shows members their simulation time
    (calendar.to_sim), everyone else both. Participant-facing text only."""
    uid = models.CharField(max_length=32, unique=True, default=_event_uid)  # also the invitation thread (step 2)
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    owner = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    organiser_key = models.CharField(max_length=140, default="")  # t:<id> | m:<pid> | l:<pid> | p:<username>
    organiser_name = models.CharField(max_length=200, blank=True, default="")
    title = models.CharField(max_length=200, default="")
    location = models.CharField(max_length=200, blank=True, default="")
    description = models.TextField(blank=True, default="")
    mode = models.CharField(max_length=12, default="in_person")  # in_person | phone | vtc | other
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    all_day = models.BooleanField(default=False)
    status = models.CharField(max_length=12, default="confirmed")  # confirmed | cancelled
    sequence = models.IntegerField(default=0)  # bumped on changes that matter to the guests
    source_mail = models.ForeignKey(Mail, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Found in the mail by SimexOS AI and applied by ExCon (ops/cal_seed.py): "From the mail".
    seeded = models.ForeignKey("CalendarSeed", null=True, blank=True, on_delete=models.SET_NULL, related_name="events")
    created_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_test = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["starts_at", "id"]
        indexes = [models.Index(fields=["starts_at"])]

    def __str__(self):
        return self.title


class CalendarAttendee(models.Model):
    """An event on one mailbox's calendar: the organiser (role organiser) or a guest. (team,
    owner) is the mailbox whose calendar shows it, as Mail; a persona's row has team None,
    owner None (the persona desk) and its username in persona."""
    event = models.ForeignKey(CalendarEvent, on_delete=models.CASCADE, related_name="attendees")
    key = models.CharField(max_length=140, default="")  # address-book key, as organiser_key
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    owner = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    persona = models.CharField(max_length=120, blank=True, default="")
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    name = models.CharField(max_length=200, blank=True, default="")
    addr = models.CharField(max_length=320, blank=True, default="")
    role = models.CharField(max_length=10, default="required")  # organiser | required | optional
    response = models.CharField(max_length=14, default="needs_action")  # needs_action | accepted | tentative | declined
    responded_at = models.DateTimeField(null=True, blank=True)
    responded_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    comment = models.TextField(blank=True, default="")
    remind_minutes = models.IntegerField(null=True, blank=True)  # None: conf cal_lead
    reminded_at = models.DateTimeField(null=True, blank=True)
    hidden = models.BooleanField(default=False)  # removed from this calendar

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["team", "owner"]), models.Index(fields=["persona"])]


class CalendarSeed(models.Model):
    """A run of "Find meetings in the mail" (ops/cal_seed.py, ExCon only): SimexOS AI reads the teams'
    mail (participant-facing only) for meetings already proposed or agreed, as CalendarSeedItems
    for ExCon to check and apply."""
    status = models.CharField(max_length=10, default="running")  # running | done | failed
    teams = models.JSONField(default=list, blank=True)  # team ids; [] = every active team
    since = models.DateTimeField(null=True, blank=True)
    until = models.DateTimeField(null=True, blank=True)
    include_seeded = models.BooleanField(default=False)  # read threads earlier runs read too
    scanned = models.JSONField(default=list, blank=True)  # "team id:thread" read by this run
    total = models.IntegerField(default=0)  # chunks
    done = models.IntegerField(default=0)
    threads = models.IntegerField(default=0)
    error = models.TextField(blank=True, default="")
    model = models.CharField(max_length=120, blank=True, default="")
    user = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    applied_by = models.CharField(max_length=150, blank=True, default="")

    class Meta:
        ordering = ["-id"]


class CalendarSeedItem(models.Model):
    """A meeting SimexOS AI found in the mail: for ExCon to edit, tick and apply (an event and its
    attendee rows, quietly: no mail). allowed: the address-book keys its evidence mails belong to
    or are addressed to, the only calendars it may go on (teams never cross)."""
    seed = models.ForeignKey(CalendarSeed, on_delete=models.CASCADE, related_name="items")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    thread = models.CharField(max_length=40, blank=True, default="")
    title = models.CharField(max_length=200, default="")
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    all_day = models.BooleanField(default=False)
    location = models.CharField(max_length=200, blank=True, default="")
    mode = models.CharField(max_length=12, default="in_person")
    organiser_key = models.CharField(max_length=140, blank=True, default="")
    guests = models.JSONField(default=list, blank=True)  # [{"key", "response"}]
    status = models.CharField(max_length=10, default="proposed")  # proposed | confirmed | declined | cancelled
    confidence = models.IntegerField(default=0)  # 0-100
    sources = models.JSONField(default=list, blank=True)  # [{"mail": id, "quote": "..."}]
    allowed = models.JSONField(default=list, blank=True)
    note = models.TextField(blank=True, default="")  # SimexOS AI's
    problems = models.JSONField(default=list, blank=True)  # what the checks dropped or doubt
    duplicate = models.ForeignKey(CalendarEvent, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    duplicate_why = models.CharField(max_length=200, blank=True, default="")
    ticked = models.BooleanField(default=False)
    event = models.ForeignKey(CalendarEvent, null=True, blank=True, on_delete=models.SET_NULL, related_name="seed_items")

    class Meta:
        ordering = ["starts_at", "id"]


# --- SimexOS Messenger (ops/messenger.py; web/docs/MESSENGER_PLAN.md) --------------------------------

class Room(models.Model):
    """A chat in SimexOS Messenger: kind "team" (one per team: the team key t:<id> and its leader),
    "direct" (two keys, one room per pair: direct_key) or "group" (named, admins). Its members are
    RoomMember rows, by address-book key. team: the one team on the team side (None when it holds
    no team, or two with team_to_team); teams: every team with a member in it."""
    kind = models.CharField(max_length=10)  # team | direct | group
    title = models.CharField(max_length=120, blank=True, default="")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    teams = models.JSONField(default=list, blank=True)
    has_persona = models.BooleanField(default=False)  # the persona desk's rooms
    direct_key = models.CharField(max_length=300, blank=True, default="", db_index=True)
    created_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    last_post_id = models.IntegerField(default=0)
    last_post_at = models.DateTimeField(null=True, blank=True)
    is_test = models.BooleanField(default=False)
    frozen = models.BooleanField(default=False)  # ExCon: nobody can post

    class Meta:
        indexes = [models.Index(fields=["team", "last_post_id"])]


class RoomMember(models.Model):
    """Who is in a room: key m:<pid> (a member), l:<pid> (a team leader), p:<username> (a persona,
    played by the persona desk) or t:<team id> (every participant of the team). Posts before
    joined_post_id are not theirs to read."""
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="members")
    key = models.CharField(max_length=130)
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    persona = models.CharField(max_length=120, blank=True, default="")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    admin = models.BooleanField(default=False)
    joined_at = models.DateTimeField(default=timezone.now)
    joined_post_id = models.IntegerField(default=0)
    left_at = models.DateTimeField(null=True, blank=True)
    added_by = models.CharField(max_length=150, blank=True, default="")

    class Meta:
        indexes = [models.Index(fields=["key", "left_at"])]


class RoomState(models.Model):
    """One person's own state of a room: read up to (a Post id), muted, pinned, and when they
    were last pushed about it (one push per burst)."""
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="states")
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="+")
    upto = models.IntegerField(default=0)
    read_at = models.DateTimeField(null=True, blank=True)
    muted = models.BooleanField(default=False)
    pinned = models.BooleanField(default=False)
    pushed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("room", "person")]


class ReadMark(models.Model):
    """Each time someone's read position in a room moved on: for the reports' time-to-read."""
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="+")
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="+")
    upto = models.IntegerField()
    at = models.DateTimeField(default=timezone.now)


class Post(models.Model):
    """A message in a room. author: the member or leader who wrote it; for a persona's post,
    persona (its username) and author_user (the desk or ExCon login, None for an AI persona),
    with its Message (kind chat). A team's turn to a persona is a Response (channel chat) shared
    by its posts. Edits keep the earlier text (PostEdit); a deletion keeps the text for ExCon."""
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="posts")
    author = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    persona = models.CharField(max_length=120, blank=True, default="")
    kind = models.CharField(max_length=8, default="text")  # text | system
    body = models.TextField(blank=True, default="")
    reply_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    mentions = models.JSONField(default=list, blank=True)
    response = models.ForeignKey(Response, null=True, blank=True, on_delete=models.SET_NULL, related_name="posts")
    message = models.ForeignKey(Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="posts")
    npc = models.BooleanField(default=False)
    client_key = models.CharField(max_length=40, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    sim_at = models.DateTimeField(null=True, blank=True)
    edited_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.CharField(max_length=150, blank=True, default="")
    is_test = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["room", "id"])]
        constraints = [models.UniqueConstraint(fields=["room", "client_key"], condition=~models.Q(client_key=""),
                                               name="post_client_key")]

    def save(self, *args, **kwargs):
        if self._state.adding and self.sim_at is None:
            from . import simclock
            self.sim_at = simclock.now()
        super().save(*args, **kwargs)


class PostEdit(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="edits")
    body = models.TextField(default="")  # the text before this edit
    at = models.DateTimeField(default=timezone.now)
    by = models.CharField(max_length=150, blank=True, default="")


class PostReaction(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="reactions")
    key = models.CharField(max_length=130)  # who: m:<pid> | l:<pid> | p:<username>
    name = models.CharField(max_length=200, default="")
    emoji = models.CharField(max_length=8)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = [("post", "key")]


class PostAttachment(FileContent):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="files")
    attachment = models.ForeignKey(Attachment, null=True, blank=True, on_delete=models.SET_NULL)  # an inject document
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)


class RoomChange(models.Model):
    """The feed SimexOS Messenger's clients poll: one row per change of a room (a post, an edit or
    deletion, a reaction, a read, members, the room itself, someone typing). Its id is the
    clients' cursor, so "anything new?" is one index lookup."""
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=8)  # post | edit | react | read | member | room | typing
    post_id = models.IntegerField(null=True, blank=True)
    key = models.CharField(max_length=130, blank=True, default="")  # typing, read: who
    name = models.CharField(max_length=200, blank=True, default="")
    at = models.DateTimeField(default=timezone.now)



class Site(models.Model):
    """A scenario website (ops/website.py): one of the exercise's simulated sites (a government
    portal, a news site, a reports or data portal), loaded from a site bundle exported from the
    private exercise repository. Served at /web/<key>/, at /<key>/ on the web's own host (a host of
    settings.WEB_HOSTS no site has: its root is the start page, with a bookmark per site and a
    search engine over them all) and, with `host` set (one of settings.WEB_HOSTS), at that host's
    root; open to whoever enters its password (which opens every site with that password), and to
    ExCon."""
    key = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=200)
    tagline = models.CharField(max_length=300, blank=True, default="")
    theme = models.CharField(max_length=20, default="portal")  # see website.THEMES
    css = models.TextField(blank=True, default="")  # the bundle's own stylesheet, cleaned
    host = models.CharField(max_length=200, blank=True, default="")
    password = models.CharField(max_length=200, blank=True, default="")  # empty: ExCon only
    front = models.CharField(max_length=500, blank=True, default="")  # the front page's path
    active = models.BooleanField(default=True)
    order = models.IntegerField(default=0)  # its place among the start page's bookmarks
    colour = models.CharField(max_length=7, blank=True, default="")  # its bookmark's colour, "#0988bb"
    icon = models.CharField(max_length=300, blank=True, default="")  # its bookmark's picture: a WebFile's path
    imported_at = models.DateTimeField(null=True, blank=True)
    edited_at = models.DateTimeField(null=True, blank=True)  # last changed in the app (pages, files): a bundle upload then asks first
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from django.core.cache import cache
        cache.delete("web-hosts")


class WebFile(FileContent):
    """A file of a scenario website (an image, a report's PDF, a dataset's spreadsheet), served
    behind the site's password at <site>/files/<path>; its bytes in the blob store."""
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="files")
    path = models.CharField(max_length=300)  # as in the bundle's files/, e.g. 2017/05/flag.jpg
    title = models.CharField(max_length=300, blank=True, default="")
    content_type = models.CharField(max_length=120, blank=True, default="")
    size = models.IntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, default="")
    data = models.BinaryField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["site", "path"]
        constraints = [models.UniqueConstraint(fields=["site", "path"], name="webfile_site_path")]

    def __str__(self):
        return self.path


class WebPage(models.Model):
    """A page of a scenario website: a page, a news post, a report or a dataset (website.KINDS),
    from the site bundle. `source` as the bundle has it (format html, or wp: WordPress's classic
    text with its captions and galleries), `html` rendered and cleaned from it, `text` for search.
    On the site only while `status` is publish and it is released (`release_at` passed, the inject
    `release_serial` delivered); ExCon previews the rest. `meta` holds a report's or dataset's
    tags, details and files, and a listing page's list (see website.py)."""
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="pages")
    kind = models.CharField(max_length=10, default="page")  # page | post | report | dataset
    status = models.CharField(max_length=12, default="publish")  # publish | draft
    path = models.CharField(max_length=500)  # under the site, e.g. "welcome/government/"
    title = models.CharField(max_length=300, blank=True, default="")
    format = models.CharField(max_length=8, default="html")  # html | md | wp
    source = models.TextField(blank=True, default="")
    html = models.TextField(blank=True, default="")
    text = models.TextField(blank=True, default="")
    excerpt = models.TextField(blank=True, default="")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children")
    menu_order = models.IntegerField(default=0)
    featured = models.ForeignKey(WebFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    published_at = models.DateTimeField(null=True, blank=True)  # the date shown
    release_at = models.DateTimeField(null=True, blank=True)
    release_serial = models.CharField(max_length=40, blank=True, default="")
    meta = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    edited_at = models.DateTimeField(null=True, blank=True)  # last changed in the app, not by a bundle
    edited_by = models.CharField(max_length=150, blank=True, default="")
    # A change an AI app proposed to a published page (website_edit.propose): its fields, waiting
    # for ExCon to approve them (they go live) or discard them; the page stays as it is meanwhile.
    pending = models.JSONField(default=dict, blank=True)
    pending_by = models.CharField(max_length=150, blank=True, default="")
    pending_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["site", "kind", "path"]
        constraints = [models.UniqueConstraint(fields=["site", "path"], name="webpage_site_path")]

    def __str__(self):
        return self.title or self.path

    @property
    def byline(self):
        """A report's or dataset's source and format, for lists: "OCHA · Situation Report"."""
        tags = (self.meta or {}).get("tags") if isinstance(self.meta, dict) else None
        if not isinstance(tags, dict):
            return ""
        out = []
        for k in ("source", "organisation", "organization", "format"):
            v = tags.get(k)
            out += [str(x) for x in (v if isinstance(v, list) else [v]) if x]
        return " · ".join(out)


class WebRevision(models.Model):
    """A scenario website page as it was before a change made in the app (the Websites page or
    the AI apps' MCP, ops/mcp.py): `page` its fields as a bundle has them (website.page_fields),
    empty for a page that didn't exist yet. Restoring one makes the page that again."""
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="revisions")
    page = models.ForeignKey(WebPage, null=True, blank=True, on_delete=models.SET_NULL, related_name="revisions")
    path = models.CharField(max_length=500)
    action = models.CharField(max_length=12)  # create | edit | publish | unpublish | delete | restore
    before = models.JSONField(default=dict, blank=True)
    by = models.CharField(max_length=150, blank=True, default="")
    via = models.CharField(max_length=10, blank=True, default="")  # web | mcp
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-at", "-id"]


class McpToken(models.Model):
    """An ExCon login's key for an AI app (Claude, ChatGPT...) to change the scenario websites
    through the MCP server (ops/mcp.py, /mcp/). Only its sha256 is kept: the key is shown once.
    Revoked, or its login no longer ExCon's, it opens nothing."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mcp_tokens")
    name = models.CharField(max_length=80, blank=True, default="")
    prefix = models.CharField(max_length=12)  # the key's start, to tell keys apart
    digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    # Given by the OAuth sign-in (ops/oauth.py) rather than made by hand: the app, when it stops
    # working, and the refresh token that gets the next one (sha256).
    client = models.ForeignKey("OAuthClient", null=True, blank=True, on_delete=models.CASCADE, related_name="tokens")
    expires_at = models.DateTimeField(null=True, blank=True)
    refresh_digest = models.CharField(max_length=64, null=True, blank=True, unique=True)
    refresh_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class OAuthClient(models.Model):
    """An AI app registered with the websites' OAuth sign-in (ops/oauth.py, dynamic client
    registration): what it calls itself and where it may be sent back to."""
    client_id = models.CharField(max_length=64, unique=True)
    secret_digest = models.CharField(max_length=64, blank=True, default="")  # none: a public client (PKCE)
    name = models.CharField(max_length=120, blank=True, default="")
    redirect_uris = models.JSONField(default=list)
    created_at = models.DateTimeField(default=timezone.now)


class OAuthCode(models.Model):
    """A one-time authorisation code (sha256), for ten minutes, tied to its PKCE challenge."""
    digest = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    redirect_uri = models.CharField(max_length=1000)
    challenge = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)


class WebMenuItem(models.Model):
    """An entry of one of a website's menus (primary: the header's; social: the footer's): one of
    its pages or a URL."""
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="menu_items")
    menu = models.CharField(max_length=40)
    title = models.CharField(max_length=300, blank=True, default="")  # empty: the page's title
    page = models.ForeignKey(WebPage, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    url = models.CharField(max_length=500, blank=True, default="")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="children")
    order = models.IntegerField(default=0)

    class Meta:
        ordering = ["site", "menu", "order"]



# --- the teams' Drive (ops/drive.py): products and working files, per team ---------------------------

class DriveFolder(models.Model):
    """A folder of a team's Drive. In the trash (deleted_at) with everything in it."""
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="children")
    name = models.CharField(max_length=200)
    created_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name", "id"]


class DriveFile(models.Model):
    """A file of a team's Drive: its versions (DriveVersion, the newest is the file), who made and
    changed it, whether the team calls it a product (a deliverable: ExCon's and the reports' list)."""
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    folder = models.ForeignKey(DriveFolder, null=True, blank=True, on_delete=models.CASCADE, related_name="files")
    name = models.CharField(max_length=300)
    created_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    updated_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)
    product = models.BooleanField(default=False)
    product_at = models.DateTimeField(null=True, blank=True)
    product_by = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # A product for a learning activity (ops/learning.py): which one, and which of its outputs.
    activity = models.ForeignKey("LearningActivity", null=True, blank=True, on_delete=models.SET_NULL, related_name="products")
    output = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        ordering = ["name", "id"]

    def current(self):
        return self.versions.order_by("-id").first()


class DriveVersion(FileContent):
    """One version of a Drive file: its bytes (blob store), who uploaded it and when."""
    file = models.ForeignKey(DriveFile, on_delete=models.CASCADE, related_name="versions")
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    author = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    sim_at = models.DateTimeField(null=True, blank=True)  # the simulation clock's time (ops/simclock.py)
    note = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        ordering = ["-id"]


class DriveComment(models.Model):
    """ExCon's (or a mentor's) comment on a Drive file: for ExCon only, or shown to the team too."""
    file = models.ForeignKey(DriveFile, on_delete=models.CASCADE, related_name="comments")
    version = models.ForeignKey(DriveVersion, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author_name = models.CharField(max_length=150, default="")
    team_sees = models.BooleanField(default=False)
    body = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]


class ExerciseDay(models.Model):
    """A day of the exercise and its working hours (ops/days.py, Dashboard → Days): with Settings
    days_enabled, nothing automatic happens outside them (scheduled injects wait for the next
    opening, AI personas answer then, no desk-waiting notices or reminders) and, optionally, the
    simulation clock stops. report_instructions is what that day's wrap-up report should cover
    (each day's can differ)."""
    date = models.DateField(unique=True)
    title = models.CharField(max_length=120, blank=True, default="")  # "Day 1: arrival"
    start = models.TimeField()
    end = models.TimeField()
    report_instructions = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["date"]

    def __str__(self):
        return self.title or f"{self.date:%a %d %b}"


class DayReport(models.Model):
    """A day's wrap-up report (ops/days.py): figures computed in code for that day's hours,
    SimexOS AI's write-up following the day's instructions (Markdown), ExCon's edits kept in text."""
    day = models.ForeignKey(ExerciseDay, on_delete=models.CASCADE, related_name="reports")
    status = models.CharField(max_length=10, default="queued")  # queued | running | done | failed
    instructions = models.TextField(blank=True, default="")  # as they were when it was written
    figures = models.JSONField(default=dict)
    text = models.TextField(blank=True, default="")
    edited = models.BooleanField(default=False)
    model = models.CharField(max_length=120, blank=True, default="")
    error = models.TextField(blank=True, null=True)
    user = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]


# --- Learning: objectives, activities, thematic areas, mentor feedback, attendance (ops/learning.py) --

class ThematicArea(models.Model):
    """A thematic area of the exercise (e.g. Information management, Assessment and analysis), with
    its focal points: ExCon or persona desk logins who run its learning activities (ops/learning.py)."""
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=40, blank=True, default="")
    colour = models.CharField(max_length=20, blank=True, default="")
    sort = models.IntegerField(default=0)
    focal_points = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="focal_areas")

    class Meta:
        ordering = ["sort", "name"]

    def __str__(self):
        return self.name


class LearningObjective(models.Model):
    """What the exercise means the teams to learn (its wording as given to the faculty, not an
    expected outcome of an inject: those stay control-side, never here)."""
    code = models.CharField(max_length=40, unique=True)  # "LO1", "IM-2"
    title = models.TextField()
    description = models.TextField(blank=True, default="")
    area = models.ForeignKey(ThematicArea, null=True, blank=True, on_delete=models.SET_NULL, related_name="objectives")
    sort = models.IntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort", "code"]

    def __str__(self):
        return f"{self.code} {self.title[:60]}"


class LearningActivity(models.Model):
    """A learning activity the faculty runs: started by its prompting inject(s), producing outputs
    (the names of the deliverables a team hands in, e.g. "Situation report"), assessed against its
    objectives. Its status per team is computed (learning.status), or set by ExCon (ActivityTeam)."""
    code = models.CharField(max_length=40, unique=True)  # "A1", "IM-3"
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True, default="")
    area = models.ForeignKey(ThematicArea, null=True, blank=True, on_delete=models.SET_NULL, related_name="activities")
    objectives = models.ManyToManyField(LearningObjective, blank=True, related_name="activities")
    injects = models.ManyToManyField("Inject", blank=True, related_name="activities")  # its prompting injects
    # ... and its prompting role plays (PRODUCT-528): a sitting for a team that has started
    # prompts it for that team (in-person briefings, interceptions, plenaries). Only the sittings'
    # times and teams are read for this, never the role plays' material.
    roleplays = models.ManyToManyField("RolePlay", blank=True, related_name="activities")
    outputs = models.JSONField(default=list, blank=True)  # the deliverables' names
    # What the faculty expects of a team (PRODUCT-526): control-side, walled off like the role
    # plays: read only by ExCon's Learning pages, its focal points and the team trainers
    # (tests/test_learning.py scans everything else), never by participants, leaders or SimexOS AI.
    expected_outcomes = models.TextField(blank=True, default="")
    focal = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    day = models.ForeignKey(ExerciseDay, null=True, blank=True, on_delete=models.SET_NULL, related_name="activities")
    due_at = models.DateTimeField(null=True, blank=True)  # its outputs are due
    sort = models.IntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort", "code"]

    def __str__(self):
        return f"{self.code} {self.title}"


class ActivityTeam(models.Model):
    """ExCon's word on one activity for one team: a status set by hand (else computed) and a note;
    and when this team plays it, if not when the activity says (a course whose teams take the
    activities in turn, PRODUCT-528): its own day and due time."""
    activity = models.ForeignKey(LearningActivity, on_delete=models.CASCADE, related_name="team_states")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=12, blank=True, default="")  # "" computed | learning.STATUSES
    note = models.TextField(blank=True, default="")
    day = models.ForeignKey(ExerciseDay, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    due_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.CharField(max_length=150, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("activity", "team")]


class LearningFeedback(models.Model):
    """A mentor's or trainer's feedback on a team (ops/learning.py): a rating against an objective
    (learning.RATINGS) and a comment, on an activity and / or one of its outputs; with person, on
    one member (private: never in the team's report)."""
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    activity = models.ForeignKey(LearningActivity, null=True, blank=True, on_delete=models.CASCADE, related_name="feedback")
    objective = models.ForeignKey(LearningObjective, null=True, blank=True, on_delete=models.CASCADE, related_name="feedback")
    drive_file = models.ForeignKey("DriveFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    rating = models.IntegerField(null=True, blank=True)
    comment = models.TextField(blank=True, default="")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author_name = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class Attendance(models.Model):
    """Whether a team attended a meeting (a calendar event) or a role-play sitting, marked by its
    trainer or ExCon (ops/trainers.py); a missed one tells ExCon."""
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    event = models.ForeignKey(CalendarEvent, null=True, blank=True, on_delete=models.CASCADE, related_name="attendance")
    slot = models.ForeignKey("RolePlaySlot", null=True, blank=True, on_delete=models.CASCADE, related_name="attendance")
    status = models.CharField(max_length=10)  # attended | late | missed | excused
    note = models.CharField(max_length=300, blank=True, default="")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author_name = models.CharField(max_length=150, blank=True, default="")
    at = models.DateTimeField(default=timezone.now)


class Recording(FileContent):
    """A recording of a call, VTC or meeting with a team (ops/recordings.py, PRODUCT-475): made on a
    role player's or a team trainer's phone (or uploaded) for a role-play sitting or a calendar
    event, transcribed (ops/transcribe.py) and read by SimexOS AI (summary, points, asks,
    commitments) for ExCon and the reports. ExCon's only: its recorder sees that it went, not
    what it says. consent: the recorder confirmed the team was told. Cleared by Start afresh."""
    filename = models.CharField(max_length=300)
    content_type = models.CharField(max_length=120, default="audio/webm")
    size = models.IntegerField(default=0)
    data = models.BinaryField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    slot = models.ForeignKey("RolePlaySlot", null=True, blank=True, on_delete=models.SET_NULL, related_name="recordings")
    event = models.ForeignKey("CalendarEvent", null=True, blank=True, on_delete=models.SET_NULL, related_name="recordings")
    kind = models.CharField(max_length=10, default="call")  # call | vtc | meeting | f2f
    title = models.CharField(max_length=200, blank=True, default="")
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # who recorded
    author_name = models.CharField(max_length=150, blank=True, default="")
    started_at = models.DateTimeField(default=timezone.now)
    seconds = models.IntegerField(default=0)
    consent = models.BooleanField(default=False)
    status = models.CharField(max_length=12, default="queued")  # queued | transcribing | done | failed | none (no provider) | manual
    transcript = models.TextField(blank=True, default="")
    segments = models.JSONField(default=list, blank=True)  # [{"start": s, "end": s, "text": ...}]
    language = models.CharField(max_length=20, blank=True, default="")
    transcript_model = models.CharField(max_length=120, blank=True, default="")
    error = models.TextField(blank=True, default="")
    attempts = models.IntegerField(default=0)
    # SimexOS AI's reading of the transcript
    read_status = models.CharField(max_length=10, blank=True, default="")  # "" | queued | done | failed
    summary = models.TextField(blank=True, default="")
    points = models.JSONField(default=list, blank=True)
    asks = models.JSONField(default=list, blank=True)
    commitments = models.JSONField(default=list, blank=True)
    read_model = models.CharField(max_length=120, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-started_at", "-id"]



class ChallengeCard(models.Model):
    """A challenge card (PRODUCT-525): a short problem a team trainer hands their team during the
    simulation (in the Refresher, about 60 across five themes), then a hotwash. Participant-facing
    text only: no expected outcomes here. Optionally for an activity (a card used prompts it, in
    Learning) and for some profiles (team roles: only they get it)."""
    code = models.CharField(max_length=40, unique=True)
    title = models.CharField(max_length=300)
    text = models.TextField(blank=True, default="")
    area = models.ForeignKey(ThematicArea, null=True, blank=True, on_delete=models.SET_NULL, related_name="cards")
    activity = models.ForeignKey(LearningActivity, null=True, blank=True, on_delete=models.SET_NULL, related_name="cards")
    team_roles = models.JSONField(default=list, blank=True)  # TeamRole names; [] the whole team
    sort = models.IntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["area__sort", "sort", "code"]

    def __str__(self):
        return f"{self.code} {self.title}"


CARD_WAYS = {"sent": "Sent in SimexOS Mail", "paper": "Handed out on paper"}


class CardUse(models.Model):
    """One card used with one team: sent (a Message and its Mail, like the trainer's messages) or
    handed out on paper, then answered and its hotwash done (marked by the trainer or ExCon)."""
    card = models.ForeignKey(ChallengeCard, on_delete=models.CASCADE, related_name="uses")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="+")
    way = models.CharField(max_length=10, default="sent")  # CARD_WAYS
    message = models.ForeignKey(Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    by = models.CharField(max_length=150, blank=True, default="")
    at = models.DateTimeField(default=timezone.now)
    answered_at = models.DateTimeField(null=True, blank=True)
    hotwash_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True, default="")

    class Meta:
        unique_together = [("card", "team")]
        ordering = ["at", "id"]
