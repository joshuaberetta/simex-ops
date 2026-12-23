"""People & logins, the parts shared by ExCon's views (views_excon.py), the roster import
(roster.py) and the login emails (logins.py): making a login, the role a spreadsheet cell
means, the one-leader-per-team rule, what stops a person being deleted, and what a change of
team or role leaves behind."""

import re
import secrets
import unicodedata

from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import Person, TeamRole

User = get_user_model()


def _password():
    words = ["cyclone", "balanjar", "plaida", "osocc", "sally", "tarim", "lagash", "relief", "convoy", "beacon",
             "harbour", "monsoon", "radio", "atlas", "summit", "compass"]
    return f"{secrets.choice(words)}-{secrets.choice(words)}-{secrets.randbelow(900) + 100}"


def _username_for(person):
    # First and last name, easy to type: "Rodrigo de Morais Oliveira (Rod)" -> rodrigo.oliveira, José -> jose
    ascii_name = unicodedata.normalize("NFKD", re.sub(r"\(.*?\)", " ", person.name)).encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-z0-9-]+", " ", ascii_name.lower()).replace(" -", " ").replace("- ", " ").split()
    base = ".".join(words[:1] + words[1:][-1:])[:24] or "participant"
    if person.team:
        base = f"{person.team.code}.{base}"
    name, n = base, 1
    while User.objects.filter(username=name).exists():
        n += 1
        name = f"{base}{n}"
    return name


def ensure_account(person, reset=False):
    """Create (or reset) the login of a participant. Returns the new password, or None. A new
    password is not shared yet (People & logins: email it, or mark it given by hand)."""
    if person.user and not reset:
        return None
    pw = _password()
    person.login_shared_at, person.login_shared_via = None, ""
    if person.pk:
        Person.objects.filter(pk=person.pk).update(login_shared_at=None, login_shared_via="")
    if person.user:
        person.user.set_password(pw)
        person.user.is_active = True
        person.user.save()
    else:
        u = User(username=_username_for(person), email=person.email, first_name=person.name[:150])
        u.set_password(pw)
        u.save()
        person.user = u
        person.save(update_fields=["user"])
    return pw


def _team_role(name):
    """The TeamRole called name (any case), created if new; None for an empty name."""
    name = " ".join((name or "").split())[:80]
    if not name:
        return None
    return TeamRole.objects.filter(name__iexact=name).first() or TeamRole.objects.create(
        name=name, sort=TeamRole.objects.count())


def _leader_problem(p):
    """Why p can't be a team leader (one active leader per team, who needs a team), or None."""
    if p.role != "tl" or not p.active:
        return None
    if not p.team_id:
        return f"{p.name}: a team leader needs a team."
    other = Person.objects.filter(team_id=p.team_id, role="tl", active=True).exclude(pk=p.pk).first()
    return f"{p.team.name} already has a team leader ({other.name}): one per team." if other else None


ROLE_WORDS = {"tl": ("tl", "team leader", "leader"), "desk": ("desk", "persona desk"),
              "rp": ("rp", "role player", "roleplayer"), "trainer": ("trainer", "team trainer", "mentor")}


def role_of(cell):
    """What a Role cell of a pasted list or roster means: (role, team role name). "tl", "desk",
    "rp" and "trainer" (and their long names) are roles; empty or "member" a team member; anything
    else a member holding that team role (Deputy Team Leader...)."""
    text = " ".join((cell or "").split())
    low = re.sub(r"\s*\(excon\)$", "", text.lower())
    for role, words in ROLE_WORDS.items():
        if low in words:
            return role, ""
    return "member", "" if low in ("", "member", "team member", "participant") else text


def records(person):
    """What deleting person would take with it, in words ([] = nothing): their own mailbox, what
    they did in SimexOS Mail, their Assistant chats and their Messenger posts."""
    from .models import AssistantChat, Mail, MailAction, Post
    if not person.pk:
        return []
    out = []
    if Mail.objects.filter(owner=person).exists():
        out.append("a mailbox with mail")
    if MailAction.objects.filter(owner=person).exists() or MailAction.objects.filter(person=person).exists():
        out.append("activity in SimexOS Mail")
    if AssistantChat.objects.filter(person=person).exists():
        out.append("Assistant chats")
    if Post.objects.filter(author=person).exists():
        out.append("Messenger posts")
    return out


def snapshot(person):
    """(team id, role) before a change, for moved()."""
    return (person.team_id, person.role) if person.pk else None


def moved(person, before):
    """After person's team or role changed (before: snapshot() taken first): they leave the
    direct and group chats they were in as a member or leader of the old team (SimexOS
    Messenger: teams never cross), and an old team's own room they were its leader in. Returns
    a warning for ExCon when they leave a mailbox behind in the old team, else ""."""
    from .models import Mail, PushSubscription, RoomMember
    if not before or before == (person.team_id, person.role):
        return ""
    old_team, old_role = before
    if old_role != person.role:  # a different mailbox from now on: its devices subscribe again
        PushSubscription.objects.filter(person=person).delete()
    rows = RoomMember.objects.filter(key__in=[f"m:{person.id}", f"l:{person.id}"], left_at__isnull=True).select_related("room")
    gone = [m for m in rows if m.room.kind != "team" or m.room.team_id != person.team_id or person.role != "tl"]
    if gone:
        from . import messenger
        RoomMember.objects.filter(pk__in=[m.pk for m in gone]).update(left_at=timezone.now())
        for m in gone:
            if m.room.kind != "team":
                messenger._refresh_teams(m.room)
            messenger.change(m.room, "member", key=m.key)
    if old_team and Mail.objects.filter(team_id=old_team, owner=person).exists():
        what = "team" if old_team != person.team_id else "role"
        return (f"{person.name} has a mailbox of their own from before this change of {what}: "
                + ("it stays with the old team and they no longer see it." if what == "team"
                   else "it is now the mailbox of their new role."))
    return ""
