"""Who in a team answered a conversation (PRODUCT-489), and the team's mail seen from a member's
own mailbox (PRODUCT-490, single-mailbox mode).

Every answer a team sends, from the team's address or from a member's own mailbox, has a copy
in the team inbox's Sent (views_inbox._send), so the team inbox says, per conversation, whether
anyone answered what came in last, who, when and from which address. SimexOS Mail shows it on the
list rows and above the conversation in the team's mailboxes (the team inbox, members' own, a
leader's read-only views of them, ExCon's), never on the persona desk, a leader's own mailbox or
another leader's. Teams never cross: everything is read from the viewer's own team inbox.

Also "someone is writing": a member with the reply open on a conversation of a team mailbox is
kept a minute in the cache (writing / writers), and the others reading it see their name.
"""
from django.core.cache import caches
from django.utils import timezone

from . import addresses, conf
from .models import Mail


def applies(v):
    """Whether the viewer's mailbox is one of a team's (team inbox, a member's own), where who
    answered is shown."""
    return v.team is not None and not v.desk and not v.peer and not v.leader_box


def single_mailbox():
    """Settings: members have only their own mailbox (the team inbox is hidden from them; it
    still gets the team's mail, for the leader, the desk, ExCon and the figures)."""
    return conf.flag("personal_mailboxes") and not conf.flag("team_inbox")


def for_threads(team, threads, me=None, box=None):
    """{thread: state} for the conversations of threads the team inbox has: state is
    {"state": "answered", "mail": the latest answer (its team inbox Sent copy), "by": who wrote
    it, "you": whether me did, "own": sent from a member's own address, "n": answers since}
    when something was sent after the latest mail received, {"state": "waiting"} when nothing
    was, and {"state": "out"} when the team only wrote (nothing received). box: the member whose
    own mailbox is being read, where mail sent to one teammate alone isn't shown: such mail
    doesn't count as the latest received, or the line would say nobody answered above an answer."""
    threads = list(dict.fromkeys(t for t in threads if t))
    if not threads:
        return {}
    by = {}
    for m in (Mail.objects.filter(team=team, owner=None, thread__in=threads).exclude(folder="drafts")
              .only("id", "thread", "folder", "author_id", "to_person_id", "author__name", "from_addr", "created_at", "sim_at")
              .select_related("author").order_by("id")):
        by.setdefault(m.thread, []).append(m)
    team_addr = addresses.team_address(team)
    out = {}
    for t, ms in by.items():
        got = max((m.id for m in ms if m.folder == "inbox"
                   and (box is None or m.to_person_id in (None, box.id))), default=None)
        if got is None:
            out[t] = {"state": "out"}
            continue
        after = [m for m in ms if m.folder == "sent" and m.id > got]
        if not after:
            out[t] = {"state": "waiting"}
            continue
        last = after[-1]
        you = me is not None and last.author_id == me.id
        out[t] = {"state": "answered", "mail": last, "you": you, "n": len(after),
                  "by": "you" if you else (last.author.name if last.author else team.name),
                  "own": (last.from_addr or "").lower() != team_addr}
    return out


def team_base(v):
    """The address of the viewer's team inbox (for its files and pictures)."""
    if v.base.startswith("/inbox/as/"):
        return f"/inbox/as/{v.team.id}"
    return "/inbox/team" if v.leader else "/inbox"


def team_answers(v, thread):
    """A member's own mailbox (theirs or viewed): what the rest of the team sent in this
    conversation from the team inbox (answers from the team's address or their own), which
    their own mailbox has no copy of. Each is marked team_copy, read-only."""
    if not v.member_box:
        return []
    from .views_inbox import FILES
    out = list(Mail.objects.filter(team=v.team, owner=None, thread=thread, folder="sent", trashed_at__isnull=True)
               .exclude(author=v.owner).select_related("author", "to_person", "in_reply_to").prefetch_related(FILES))
    base = team_base(v)
    for m in out:
        m.team_copy, m.file_base = True, base
    return out


# --- someone is writing --------------------------------------------------------------------------

WRITING_TTL = 60  # seconds a "writing" ping lasts (the composer pings every 20)


def _key(team_id, thread):
    return f"writing:{team_id}:{thread}"


def writing(v, thread, on=True):
    """The viewer has the reply open on this conversation (on) or closed it."""
    if not (applies(v) and v.person and not v.readonly and thread):
        return
    key = _key(v.team.id, thread)
    now = timezone.now().timestamp()
    cur = {pid: x for pid, x in (caches["shared"].get(key) or {}).items() if x[1] > now - WRITING_TTL}
    if on:
        cur[v.person.id] = (v.person.name, now)
    else:
        cur.pop(v.person.id, None)
    caches["shared"].set(key, cur, WRITING_TTL)


def writers(v, thread):
    """The names of the others in the team writing an answer in this conversation now."""
    if not (applies(v) and thread):
        return []
    now = timezone.now().timestamp()
    me = v.person.id if v.person else None
    return [x[0] for pid, x in (caches["shared"].get(_key(v.team.id, thread)) or {}).items()
            if pid != me and x[1] > now - WRITING_TTL]
