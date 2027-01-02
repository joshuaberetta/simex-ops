"""Operator settings stored in the database (Settings tab)."""

from . import reqcache
from .models import Setting

DEFAULTS = {
    "footer": "EXERCISE EXERCISE EXERCISE\nThis message is part of the UNDAC SIMEX. It does not describe a real emergency.",
    "subject_prefix": "",
    "subject_inject_code": "0",  # "[<inject code>] " before every inject's subject
    "default_reply_to": "",  # email channel: leave empty so replies are tracked
    "excon_bcc": "",  # email channel: copy of every live email
    "test_address": "",
    "login_reply_to": "",  # login emails (People & logins): where answers to them go
    "test_redirect": "delivered+{key}@resend.dev",
    "grace_minutes": "10",
    # Inject pacing (ops/pacing.py, Injects → Pacing): more than pace_max injects needing an answer
    # within pace_window minutes for one team is a burst, flagged on the Injects list.
    "pace_window": "60",
    "pace_max": "3",
    "desk_wait_minutes": "20",  # a Notice when a team waits this long for a persona's answer on the desk (0: never)
    "cal_lead": "10",  # SimexOS Calendar: remind the people of a calendar this many minutes before an event (0: never)
    "live_armed": "0",
    "paused": "0",
    "team_to_team": "0",  # participants may write to other teams' inboxes
    # Each team member also has their own mailbox (besides the team's shared inbox), which gets a
    # copy of the team's mail, and members and their leader write to each other there.
    "personal_mailboxes": "1",
    # With personal mailboxes, whether members also see the team's shared inbox. Off ("single
    # mailbox"): members have only their own mailbox, which gets a copy of the team's mail anyway
    # (marked Team) and shows what teammates answered; the team inbox still gets everything, for
    # the leader, the desk, ExCon, SimexOS AI and the figures (ops/answered.py).
    "team_inbox": "1",
    # SimexOS Mail addresses of the teams and members' own mailboxes (ops/addresses.py; Senders tab):
    # empty = the defaults, <team>@teams.<MAIL_DOMAIN> and <name>@<team>.teams.<MAIL_DOMAIN>.
    "addr_team_local": "",
    "addr_team_domain": "",
    "addr_member_local": "",
    "addr_member_domain": "",
    "max_upload_mb": "10",  # participants' attachments
    # The scenario websites' start page (ops/website.py, Injects → Websites): its search engine's
    # name and the line under it.
    "web_search_name": "Search",
    "web_search_tagline": "",
    # SimexOS Mail offline (templates/ops/mail/sw.js, static/ops/mail_offline.js): pages opened are kept
    # on the device, mail written offline waits in an Outbox; offline_prefetch is how many
    # conversations of a list are saved ahead (0: only what is opened).
    "offline_mail": "1",
    # The teams' Drive (ops/drive.py): a shared space per team for its products and working files.
    "drive_enabled": "1",
    # One SimexOS app on the home screen (ops/launcher.py): a launcher with every app and its alerts,
    # in place of installing Mail, Messenger and the Assistant one by one.
    "one_app": "1",
    "offline_prefetch": "20",
    # How injects are delivered: "email" (Resend, the main flow), "inapp" (SimexOS Mail, the
    # backup if email has problems) or "per_inject" (each inject's own channel field).
    "channel_mode": "email",
    # Claude analysis of replies (ops/ai.py): off until ExCon turns it on.
    "ai_enabled": "0",
    "ai_auto": "1",  # analyse every reply as it arrives (else only on request)
    "ai_tests": "1",  # include Test team replies
    "ai_injects": "1",  # review unsent injects (missing attachments, placeholders...) when they change
    "ai_documents": "1",  # read the files teams send (ops/ai_docs.py): what they are, AI-written estimate
    "ai_documents_deep": "0",  # with the deep model (else the fast one)
    "tl_suggest": "1",  # team leaders' Suggest a reply in their own mailbox (ops/suggest_leader.py)
    "desk_injects": "1",  # the persona desk's Injects tab, read-only (ops/views_desk_injects.py)
    "desk_chat": "1",  # AI chat: the persona desk's chat with SimexOS AI (ops/desk_chat.py)
    "ai_memory": "1",  # each persona's memory of each team (ops/memory.py), for AI personas, Suggest a reply and AI chat
    # Recordings of calls, VTCs and meetings (ops/recordings.py): off until ExCon turns them on;
    # recording_notice is what the recorder reads out to the team (empty: recordings.NOTICE).
    "recordings_enabled": "0",
    "recording_notice": "",
    "mail_review": "1",  # SimexOS AI's summary of each conversation and assessment of each email the team wrote (ops/mail_notes.py)
    "desk_triage": "1",  # read the persona desk's waiting conversations: needs an answer? (ops/desk_ai.py)
    "ai_daily_usd": "5",  # spend cap per day (Nairobi), estimated
    # AI personas (ops/npc.py): personas whose answers Claude writes. Off, and for the Test team
    # only ("test") until ExCon widens it to every team ("all").
    "npc_enabled": "0",
    "npc_scope": "test",
    # The simulation clock (ops/simclock.py; Settings → Simulation clock): SimexOS Mail shows the
    # scenario's date and time. sim_anchor (scenario time, exercise timezone) was the time at
    # sim_anchor_real (real, UTC ISO); it runs sim_rate times real speed.
    "sim_enabled": "0",
    "sim_anchor": "",
    "sim_anchor_real": "",
    "sim_rate": "1",
    "sim_follow": "1",  # a live inject delivered with a later Scenario time moves the clock forward to it
    # SimexOS Messenger (ops/messenger.py): chat between the teams, their leaders and the personas.
    "chat_enabled": "0",
    "chat_direct": "1",  # members' direct chats with each other
    "chat_groups": "1",  # members may start groups
    "chat_personas": "1",  # members may start chats with the personas (the persona desk answers)
    "chat_edit_minutes": "15",
    "chat_push_preview": "0",  # the start of the text in pushes (else who and where only)
    "chat_npc": "1",  # AI personas answer in Messenger too (within npc_enabled and npc_scope)
    # Exercise days (ops/days.py, Dashboard → Days): nothing automatic outside their hours; optionally
    # the simulation clock stops then too.
    "days_enabled": "0",
    "sim_pause_closed": "0",
    # Practice mode (ops/practice.py, the Practice page): the teams try SimexOS Mail with built-in practice
    # messages before the exercise; Start afresh turns it off. glossary: SimexOS Mail's help page, one
    # "TERM: meaning" per line (empty: glossary.DEFAULT).
    "practice_mode": "0",
    "glossary": "",
    # The Assistant (ops/assistant.py, Dashboard → Assistant): the participants' ChatGPT-style app.
    "assistant_enabled": "0",
    "assistant_leaders": "1",  # team leaders have it too
    "assistant_teams": "",  # team ids, comma-separated: "" every team
    "assistant_web": "1",  # it searches the exercise's websites
    "assistant_files": "1",  # files may be attached to questions
    "assistant_drive": "1",  # it reads the team's Drive and the Library documents the team has
    "assistant_mail": "1",  # it reads the mail its person can see
    "assistant_model": "deep",  # fast | deep
    "assistant_daily": "0",  # questions per person per day (0: no limit)
    "assistant_daily_usd": "20",  # its own daily spending cap, within SimexOS AI's (ai_daily_usd)
    "assistant_prompt": "",  # ExCon's instructions, after the built-in ones
    "assistant_sites": "",  # site keys it searches: "" every site participants can open
    "assistant_ideas": "",  # the starter prompts on a new chat, one per line ("label | prompt"): "" the built-in ones
    "reset_at": "",  # Settings → Start afresh (ops/reset.py): received email from before it is not synced back
}
CHANNEL_MODES = {"email": "Email (Resend)", "inapp": "SimexOS Mail (in-app inboxes)", "per_inject": "Per inject"}


# Read fresh every time, even within a request: a long-running send must see a pause (or
# disarming) straight away; the scheduler's heartbeat changes under a request.
FRESH = {"paused", "live_armed", "scheduler_tick"}


def _locked():
    """The settings the public demo holds (ops/demo/guard.py); none outside it."""
    from django.conf import settings
    if not settings.DEMO_MODE:
        return {}
    from .demo import guard
    return guard.locked()


def get(key):
    lock = _locked()
    if key in lock:
        return lock[key]
    if key not in FRESH and reqcache.active():  # once per web request (ops/reqcache.py)
        return _all().get(key, DEFAULTS.get(key, ""))
    value = Setting.objects.filter(key=key).values_list("value", flat=True).first()
    return value if value is not None else DEFAULTS.get(key, "")


def _read_all():
    out = dict(DEFAULTS)
    for key, value in Setting.objects.values_list("key", "value"):
        if value is not None:
            out[key] = value
    out.update(_locked())
    return out


def _all():
    return reqcache.memo("conf", _read_all)


def get_all():
    """Every setting (a copy: callers may change it). Within a web request, as the request
    began; get() reads the FRESH ones (pause, arming) anew each time."""
    return dict(_all()) if reqcache.active() else _read_all()


def put(key, value):
    if key in _locked():
        return  # the demo holds it (ops/demo/guard.py)
    Setting.objects.update_or_create(key=key, defaults={"value": value})
    reqcache.clear()


def flag(key):
    return get(key) == "1"


def upload_limit():
    """Bytes a participant's attachment may be (Settings max_upload_mb)."""
    try:
        return max(1, int(float(get("max_upload_mb") or 10))) * 1024 * 1024
    except ValueError:
        return 10 * 1024 * 1024


def channel_for(inj):
    """The channel an inject is delivered by right now (the global switch wins)."""
    mode = get("channel_mode")
    return inj.channel if mode == "per_inject" else ("inapp" if mode == "inapp" else "email")
