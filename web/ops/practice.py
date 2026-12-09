"""Practice mode (PRODUCT-488): before the exercise, the teams try SimexOS Mail with a few built-in
practice messages from a practice persona, and the help page's "How Mail works" card
and glossary.

Settings `practice_mode` (ExCon's Practice page, views_practice.py). While it is on, ExCon sends
the MESSAGES (written here, generic: never scenario content) to the teams they choose: each a
Message of kind `practice`, always in-app, to the team inbox (and so its members' own), from the
practice persona (Sender LOCAL, made on demand, with an AI persona profile). It needs no live
arming and never touches injects or the schedule; the subjects begin "Practice:" and each carries
a banner. The teams' answers to the persona are Responses of kind `practice` (inbound.from_mail):
out of the Replies tab, SimexOS AI's analyses and every figure. SimexOS AI answers them in character
when AI personas are on (npc.answers, every team, whatever the AI personas' scope), else the
persona desk does (desk copies as for any persona). clear() removes the practice mail;
Start afresh (reset.start_afresh) removes it all with the persona, and turns practice off.
"""

import uuid

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import conf, render
from .models import Mail, Message, Person, Response, Sender, Team, audit

LOCAL = "simex-practice"  # the practice persona's username
NAME = "SimexOS Practice"
KIND = "practice"  # Message.kind and Response.kind
BANNER = "PRACTICE: not part of the exercise. Nothing you do here counts."

PROFILE = {
    "organisation": "Exercise Control (practice)",
    "role": "Practice coordinator who helps the teams try SimexOS Mail before the exercise",
    "personality": "Warm, brief and encouraging. Plain English, short sentences. Never pretends there is an emergency.",
    "knowledge": (
        "SimexOS Mail is the exercise's email. The team inbox is shared by the whole team; each member may also have "
        "their own mailbox (My mail), which gets a copy of the team's mail. When writing, a member chooses From: the "
        "team's address or their own. Files are attached with the paper clip and opened from under a message. The "
        "search bar finds mail by words, sender or subject. The Help page has a short guide and a glossary of terms "
        "(OSOCC, 3W, sitrep...). Alerts are turned on from the setup page; on an iPhone, first Add to Home Screen. "
        "This is only practice: nothing counts, and Exercise Control clears it all before the exercise."),
    "boundaries": (
        "Never invent an emergency, a scenario, places or figures. Don't answer questions about the coming exercise's "
        "story: say ExCon will brief the teams. Help only with using SimexOS Mail and the exercise's terms."),
}

CSV_3W = (
    "Organisation,Sector,Activity,District,Status\r\n"
    "Organisation A,Health,Mobile clinic,District 1,Ongoing\r\n"
    "Organisation B,WASH,Water trucking,District 1,Planned\r\n"
    "Organisation C,Shelter,Tarpaulin distribution,District 2,Ongoing\r\n"
    "Organisation A,Food security,Food parcels,District 3,Completed\r\n"
)

MESSAGES = [
    {"key": "welcome", "title": "Welcome",
     "subject": "Practice: Welcome to SimexOS Mail",
     "body": (
         "Hello {team_name},\n\n"
         "Welcome to SimexOS Mail, the email you will use during the exercise. This is a practice message: nothing "
         "you do now counts, and it will all be cleared before the exercise starts.\n\n"
         "Things to try:\n"
         "- Star this message, or put a label on it.\n"
         "- Search for the word \"practice\" in the search bar at the top.\n"
         "- Open Help (the question mark at the top) for a short guide and the glossary of terms.\n"
         "- On your phone, turn on alerts so you know when new mail arrives.\n\n"
         "Two more practice messages are on their way: one with a file, one asking you to reply.\n\n"
         "SimexOS Practice")},
    {"key": "file", "title": "A file to open",
     "subject": "Practice: a file to open",
     "body": (
         "Hello {team_name},\n\n"
         "Attached is a small practice 3W table (who does what where). Open it from under this message, or "
         "download it.\n\n"
         "During the exercise many messages come with documents: maps, reports, tables. You can also attach your "
         "own files when you write, with the paper clip.\n\n"
         "SimexOS Practice"),
     "files": [("Practice 3W.csv", "text/csv", CSV_3W.encode())]},
    {"key": "reply", "title": "Please reply",
     "subject": "Practice: please reply",
     "body": (
         "Hello {team_name},\n\n"
         "Please reply to this message: press Reply, write who you are and one question you have about SimexOS Mail, "
         "then Send. If you have your own mailbox too, look at the From line before sending: it can be the team's "
         "address or yours.\n\n"
         "You will get an answer here, in the same conversation.\n\n"
         "SimexOS Practice")},
]
BY_KEY = {m["key"]: m for m in MESSAGES}


class PracticeError(Exception):
    pass


def on():
    return conf.flag("practice_mode")


def is_persona(local):
    return (local or "").lower() == LOCAL


def sender():
    return Sender.objects.filter(local_part=LOCAL).first()


def ensure_persona():
    """The practice persona and its AI persona profile (made the first time practice is on)."""
    from .models import NpcProfile
    s, _ = Sender.objects.get_or_create(local_part=LOCAL, defaults={
        "display_name": NAME, "organisation": PROFILE["organisation"], "category": "Practice",
        "notes": "Built in: the practice persona (Settings → Practice). Start afresh removes it."})
    if not s.active:
        s.active = True
        s.save(update_fields=["active"])
    NpcProfile.objects.get_or_create(sender=s, defaults={**PROFILE, "enabled": True, "timing": "instant", "min_minutes": 1,
        "max_minutes": 3, "auto_send": True})
    return s


def set_mode(value, user=""):
    conf.put("practice_mode", "1" if value else "0")
    if value:
        ensure_persona()
    audit("practice_mode", "on" if value else "off", user)


def set_ai(value):
    """Whether SimexOS AI answers as the practice persona (its AI persona profile switched on)."""
    from .models import NpcProfile
    s = ensure_persona()
    NpcProfile.objects.filter(sender=s).update(enabled=bool(value))


def ai_on():
    s = sender()
    return bool(s and getattr(s, "npc", None) and s.npc.enabled)


def ai_answers():
    """Whether SimexOS AI is answering the practice persona's mail right now (else the desk must)."""
    from . import ai, npc
    return ai_on() and npc.active() and ai.enabled()


def teams():
    return list(Team.objects.filter(active=True).order_by("is_test", "sort", "name"))


def send(team_list, keys, user=""):
    """The practice messages keys to each team in team_list: in-app to its inbox, delivered now.
    Returns the Messages; raises PracticeError when nothing can go."""
    from . import delivery
    if not on():
        raise PracticeError("Turn practice on first.")
    if conf.flag("paused"):
        raise PracticeError("Sending is paused (Settings).")
    chosen = [BY_KEY[k] for k in keys if k in BY_KEY]
    if not chosen or not team_list:
        raise PracticeError("Choose the messages and the teams.")
    s = ensure_persona()
    cfg = conf.get_all()
    batch = uuid.uuid4().hex[:10]
    msgs = []
    for t in team_list:
        ctx = render.team_ctx(t)
        for item in chosen:
            d = render.Draft(target=t.name, from_addr=f'"{NAME}" <{render.persona_address(s, LOCAL, ctx)}>',
                             reply_to=None, to=[], cc=[], bcc=[], subject=render.fill(item["subject"], ctx),
                             body=render.fill(item["body"], ctx), footer=cfg.get("footer", ""), attachment_ids=[],
                             banner=BANNER, team_id=t.id, reply_local=LOCAL, channel="inapp", inbox_team_id=t.id,
                             to_label=t.name)
            m = delivery.new_message(None, d, KIND, f"practice-{item['key']}-t{t.id}-{batch}")
            with transaction.atomic():  # its file is there before it can be delivered
                m.save()
                delivery.save_files(m, item.get("files", []))
            msgs.append(m)
    delivery.deliver(msgs)
    audit("practice_send", f"{', '.join(i['key'] for i in chosen)} -> {', '.join(t.name for t in team_list)}", user)
    return msgs


def _threads():
    threads = set(Mail.objects.filter(Q(message__kind=KIND) | Q(persona=LOCAL) | Q(desk_response__persona=LOCAL))
                  .values_list("thread", flat=True))
    threads |= set(Response.objects.filter(persona=LOCAL, mail__isnull=False).values_list("mail__thread", flat=True))
    threads.discard("")
    return threads


def clear(user=""):
    """Every practice conversation, in every mailbox (teams', members', leaders', the desk's),
    with the teams' answers and the persona's, and its queued AI answers. Returns the number of
    mails removed."""
    from . import ai_docs, desk, mail_notes
    from .models import NpcReply
    with transaction.atomic():
        threads = _threads()
        reps = Response.objects.filter(Q(persona=LOCAL) | Q(kind=KIND))
        Message.objects.filter(kind="reply", response__in=reps).delete()
        NpcReply.objects.filter(npc__sender__local_part=LOCAL).delete()
        reps.delete()
        n = Mail.objects.filter(thread__in=threads).delete()[0] if threads else 0
        Message.objects.filter(Q(kind=KIND) | Q(persona=LOCAL)).delete()
        desk.prune()
        mail_notes.prune()
        ai_docs.prune()
    audit("practice_clear", f"{n} mails", user)
    return n


def reset():
    """Start afresh: practice off and the practice persona gone (its mail went with the rest)."""
    conf.put("practice_mode", "0")
    Sender.objects.filter(local_part=LOCAL).delete()  # with its AI persona profile and answers


def progress():
    """ExCon's Practice page: per team, the practice messages delivered, who has signed in and
    who has answered the practice persona."""
    from .models import LoginEvent
    out = []
    signed = set(LoginEvent.objects.filter(kind="signin").values_list("person_id", flat=True))
    wrote, replies = {}, {}
    for pid, tid in Response.objects.filter(persona=LOCAL).values_list("person_id", "team_id"):
        wrote.setdefault(tid, set()).add(pid)
        replies[tid] = replies.get(tid, 0) + 1
    answered = dict()
    for tid in Message.objects.filter(kind="reply", response__persona=LOCAL, status="sent").values_list("team_id", flat=True):
        answered[tid] = answered.get(tid, 0) + 1
    sent = {}
    for tid, subject in Message.objects.filter(kind=KIND, status="sent").values_list("inbox_team_id", "subject"):
        sent.setdefault(tid, []).append(subject)
    for t in teams():
        people = list(Person.objects.participants().filter(team=t, active=True).order_by("name"))
        out.append({"team": t, "sent": sent.get(t.id, []),
                    "people": [{"person": p, "signed_in": p.id in signed or bool(p.last_seen_at),
                                "replied": p.id in wrote.get(t.id, set())} for p in people],
                    "signed_in": sum(1 for p in people if p.id in signed or p.last_seen_at),
                    "replies": replies.get(t.id, 0),
                    "answers": answered.get(t.id, 0)})
    return out


# --- in SimexOS Mail ------------------------------------------------------------------------------

def bar(v):
    """The practice bar at the top of SimexOS Mail: for the teams and their leaders while practice
    is on (never the desk or ExCon's views)."""
    if not on() or v.desk or v.desk_person or (v.readonly and not v.leader) or not v.team:
        return None
    return {"on": True}


def tips(v):
    """The setup page's practice steps for this mailbox, each with done or not (members only:
    the practice messages go to the team's mail)."""
    if not on() or v.desk or v.desk_person or v.readonly or v.leader or not v.person:
        return None
    mine = v.mails().filter(message__kind=KIND)
    got = {m.message.idem_key.split("-")[1] for m in mine.select_related("message") if m.message_id}
    read = mine.filter(read_at__isnull=False).exists()
    replied = Response.objects.filter(team=v.team, persona=LOCAL, person=v.person).exists()
    answered = v.mails().filter(persona=LOCAL, message__kind="reply").exists()
    return {"steps": [
        {"done": read, "text": "Open the message “Practice: Welcome to SimexOS Mail” in your inbox.", "wait": "welcome" not in got},
        {"done": False, "text": "Open the file in “Practice: a file to open”.", "wait": "file" not in got, "optional": True},
        {"done": replied, "text": "Reply to “Practice: please reply”: write a line, check From, press Send.",
         "wait": "reply" not in got},
        {"done": answered, "text": "Wait for the answer: it comes back in the same conversation.", "wait": not replied},
    ], "any": bool(got)}


def help_card(v):
    """What the help page's "How Mail works" card says for this mailbox: which sections
    apply (own mailbox, a single mailbox, From choices, the Drive)."""
    from . import drive
    personal = conf.flag("personal_mailboxes")
    return {"leader": bool(v.leader or v.leader_box), "desk": bool(v.desk or v.desk_person), "personal": personal,
            "single": personal and not conf.flag("team_inbox"), "drive": drive.enabled(), "practice": on(),
            "team": v.team.name if v.team and not v.desk else "your team"}
