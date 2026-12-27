"""The public demo's exercise (web/docs/DEMO_PLAN.md §4): Cyclone Ilse, a made-up exercise
already under way, built from the content files in ops/demo/content/ through the app's own code.

`build()` (manage.py demo_seed) runs on an empty database (SQLite locally and in the tests) or,
on Postgres, in a template schema (demo_tpl_...). It refuses with DEMO_MODE off. Every step of
the story happens at its own time on the seed's clock (ops/demo/clock.py), counted in real
minutes from T0, the moment the template is built: the history is before T0, the injects still
to come after it, and claiming a sandbox moves it all to the visitor's now (ops/demo/rebase.py).

Mail, desk answers, chat posts, calendar events and Drive files are made by signing in as the
seed's people and posting to the app's own endpoints (`_Actor`), so the desk copies, members'
copies, threads, answered.py's figures and the Network come out as they would in an exercise.
Rows are written by hand only where the app has no such path (said so where it happens)."""

import json
import secrets
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.utils import timezone

from . import clock as _clock
from . import files

VERSION = 1  # bump whenever the story or ai.json changes (the template is rebuilt)
CONTENT = Path(__file__).resolve().parent / "content"
PASSWORD_LENGTH = 24
# AI personas answer fast in the demo: a visitor isn't left waiting (§6): mail in 6 to 18 seconds
# (Messenger: npc.DEMO_CHAT_MINUTES).
FAST = {"timing": "custom", "min_minutes": 0.1, "max_minutes": 0.3, "quick_chance": 0, "no_reply_chance": 0,
        "auto_send": True}


class Refused(Exception):
    pass


def content(name):
    return json.loads((CONTENT / name).read_text())


def check_allowed():
    """Only with DEMO_MODE; on Postgres only inside a template schema (never a real exercise's
    database); on SQLite (local, the tests, the screenshots) only on an empty exercise."""
    if not settings.DEMO_MODE:
        raise Refused("demo_seed runs only with DEMO_MODE=1.")
    from ..models import Inject, Mail
    if connection.vendor == "postgresql":
        with connection.cursor() as c:
            c.execute("SELECT current_schema()")
            schema = c.fetchone()[0] or ""
        if not schema.startswith("demo_tpl_"):
            raise Refused(f"demo_seed runs only in a demo_tpl_ schema (search_path is {schema!r}).")
    if Inject.objects.exists() or Mail.objects.exists():
        raise Refused("demo_seed needs an empty exercise: there are injects or mail already.")


# --- signing in as the seed's people ------------------------------------------------------------

FETCH = {"HTTP_X_REQUESTED_WITH": "fetch"}
MAIL_PREFIXES = ("/inbox/", "/chat/", "/assistant/")


class SeedError(Exception):
    pass


class _Actors:
    """A browser per login of the seed (django.test.Client, signed in without a password): what
    they do goes through the app's own views."""

    def __init__(self):
        self.clients = {}

    def _host(self, path):
        from django.conf import settings as s
        if s.MAIL_HOST and path.startswith(MAIL_PREFIXES) and not path.startswith(("/inbox/as/", "/inbox/file/")):
            return s.MAIL_HOST
        return s.PUBLIC_URL.split("://", 1)[-1].split("/")[0]

    def client(self, user):
        from django.test import Client
        c = self.clients.get(user.pk)
        if c is None:
            c = self.clients[user.pk] = Client(raise_request_exception=True)
            c.force_login(user)  # a sign-in on this day, as people do (LoginEvent)
        return c

    def get(self, user, path, **params):
        r = self.client(user).get(path, params, HTTP_HOST=self._host(path), **FETCH)
        if r.status_code >= 400:
            raise SeedError(f"GET {path} as {user.username}: {r.status_code}")
        return r

    def post(self, user, path, data, json_=True):
        r = self.client(user).post(path, data, HTTP_HOST=self._host(path), **(FETCH if json_ else {}))
        if r.status_code >= 400:
            raise SeedError(f"POST {path} as {user.username}: {r.status_code} {r.content[:300]!r}")
        if json_ and r.get("Content-Type", "").startswith("application/json"):
            out = r.json()
            if out.get("ok") is False or out.get("error"):
                raise SeedError(f"POST {path} as {user.username}: {out}")
            return out
        return r


def _upload(name, ctype, data):
    from django.core.files.uploadedfile import SimpleUploadedFile
    return SimpleUploadedFile(name, data, content_type=ctype)


# --- the build ----------------------------------------------------------------------------------

UNOPENED = ("D1-19", "D1-20", "D1-17")  # the newest injects: still unread when the visitor arrives


class _Seed:
    def __init__(self, t0):
        self.clock = _clock.Clock(t0)
        self.act = _Actors()
        self.people = {}  # login -> Person
        self.users = {}  # login -> User (people and the ExCon login)
        self.teams = {}  # code -> Team
        self.injects = {}  # key -> Inject
        self.answers = {}  # (inject key, team code) -> the team's latest Response
        self.threads = {}  # mail.json key -> (thread, the sender's login)
        self.events = []  # (minute, n, fn): the story, in order
        self.counts = {}

    def at(self, minute, fn):
        self.events.append((minute, len(self.events), fn))

    def sim(self, minute):
        from .. import simclock
        return simclock.parse(content("injects.json")["sim_start"]) + timedelta(minutes=minute)

    # --- the exercise's setup ---------------------------------------------------------------

    def settings(self):
        from .. import conf
        for k, v in {"channel_mode": "inapp", "live_armed": "1", "paused": "0", "personal_mailboxes": "1",
                     "team_inbox": "1", "chat_enabled": "1", "chat_personas": "1", "chat_npc": "1",
                     "chat_direct": "1", "chat_groups": "1", "drive_enabled": "1", "desk_injects": "1",
                     "desk_chat": "1", "tl_suggest": "1", "assistant_enabled": "1", "assistant_leaders": "1",
                     "assistant_daily": "5", "days_enabled": "0", "mail_review": "0", "ai_memory": "0",
                     "desk_triage": "0", "ai_enabled": "1", "npc_scope": "all", "sim_follow": "0",
                     "recordings_enabled": "0", "subject_inject_code": "0",
                     # on at the very end: no AI persona queues an answer to the seed's history
                     "npc_enabled": "0",
                     "footer": "MADE-UP EXERCISE: the SimexOS demo. Cyclone Ilse and Marrovia are fictional.",
                     "ai_prompt_exercise": (CONTENT / "story.md").read_text()}.items():
            conf.put(k, v)

    def people_and_logins(self):
        from ..delivery import test_team
        from ..models import Person, Team, TeamRole
        spec = content("people.json")
        User = get_user_model()
        # seed_simex's placeholders (an empty exercise may have them): the demo has its own teams
        Person.objects.filter(email__endswith="@placeholder.invalid").delete()
        Team.objects.filter(is_test=False).exclude(code__in=[t["code"] for t in spec["teams"]]).delete()
        test_team()

        def login(username, **extra):
            # nobody types these: the role picker signs in by username (§5)
            u = User.objects.create_user(username, password=secrets.token_urlsafe(PASSWORD_LENGTH), **extra)
            self.users[username] = u
            return u

        for n, t in enumerate(spec["teams"]):
            team, _ = Team.objects.update_or_create(code=t["code"], defaults={"name": t["name"], "sort": n, "active": True})
            self.teams[t["code"]] = team
            for p in t["people"]:
                role = TeamRole.objects.get_or_create(name=p["team_role"])[0] if p.get("team_role") else None
                self.people[p["login"]] = Person.objects.create(
                    name=p["name"], role=p.get("role", "member"), team=team, team_role=role, known_as=p.get("known_as", ""),
                    email=f"{p['login']}@demo.invalid", user=login(p["login"]))
        for p in spec["others"]:
            self.people[p["login"]] = Person.objects.create(
                name=p["name"], role=p["role"], team=self.teams.get(p.get("team")), email=f"{p['login']}@demo.invalid",
                user=login(p["login"]))
        x = spec["excon"]
        u = login(x["login"], first_name=x["first_name"], last_name=x["last_name"])
        u.groups.add(Group.objects.get_or_create(name="excon")[0])
        self.excon = u

    def personas(self):
        from ..models import NpcProfile, Sender
        Sender.objects.create(local_part="tl-{team}", display_name="{team_name} Team Leader", team_leader=True,
                              colour="#43d692", organisation="International coordination team")
        for p in content("personas.json")["personas"]:
            s = Sender.objects.create(
                local_part=p["username"], display_name=p["name"], inapp_local=p["inapp_local"], domain=p["domain"],
                colour=p["colour"], category=p["category"], organisation=p["organisation"],
                signature=f"<p><b>{p['name']}</b><br>{p['role']}<br>{p['organisation']}</p>")
            NpcProfile.objects.create(sender=s, enabled=True, organisation=p["organisation"], role=p["role"],
                                      personality=p["personality"], knowledge=p["knowledge"],
                                      boundaries=p["boundaries"], **FAST)

    def inject_rows(self):
        """The injects, written as rows (as an import of the MEL would make them): all drafts,
        each put on the schedule when its time comes (send) or at the end (the ones to come)."""
        from ..documents import put_attachment
        from ..models import Inject, RubricCriterion
        for n, i in enumerate(content("injects.json")["injects"]):
            teams = None if i["to"] == "all" else [self.teams[c].id for c in i["to"].split(",")]
            inj = Inject.objects.create(
                mel_id=i["key"], seq=n + 1, method="Email", channel="inapp", sender_local=i["persona"],
                delivery="each_team", team_ids=teams, subject=i["subject"], body=i["body"], status="draft",
                expects_reply=i.get("expects_reply", False), critical=i.get("critical", False),
                reply_due_minutes=60 if i.get("expects_reply") else None,
                scenario_dt=self.sim(i["at"]).strftime("%Y-%m-%dT%H:%M"), send_at=self.clock.real(i["at"]))
            for d in i.get("docs", []):
                name, _, data = files.make(d)
                put_attachment(inj, name, data)
            for k, label in enumerate(i.get("rubric", [])):
                RubricCriterion.objects.create(inject=inj, label=label, max_points=2, sort=k, critical=k == 0 and inj.critical)
            self.injects[i["key"]] = (inj, i)

    # --- the story ----------------------------------------------------------------------------

    def plan_injects(self):
        for key, (inj, i) in self.injects.items():
            if i["at"] > 0:
                continue  # still to come: scheduled at the end
            self.at(i["at"], lambda inj=inj: self.send(inj))
            # someone in each team opens it: the member who answers, a while before answering, else
            # the team's first member a few minutes in (the three newest stay unopened)
            if key not in UNOPENED:
                for code in (self.teams if i["to"] == "all" else i["to"].split(",")):
                    first = next((s for s in (i.get("teams") or {}).get(code, []) if "reply" in s), None)
                    if first:
                        who, wait, own = first["reply"], max(1, first.get("t", 3) // 3), first.get("own", False)
                    else:
                        who = next((login for login, p in self.people.items()
                                    if p.role == "member" and p.team_id == self.teams[code].id), None)
                        wait, own = 3 + len(self.events) % 7, False
                    if who:
                        self.at(i["at"] + wait, lambda inj=inj, who=who, own=own: self.open(inj, who, own))
            for code, steps in (i.get("teams") or {}).items():
                t = i["at"]
                for step in steps:
                    t = i["at"] + step["t"] if "t" in step else t + 1
                    self.at(t, lambda key=key, code=code, step=step: self.inject_step(key, code, step))

    def open(self, inj, login, own):
        """A member opens an inject's conversation: the read the Replies page and Dashboard count."""
        from ..models import Mail
        p = self.people[login]
        m = Mail.objects.filter(team=p.team, owner=p if own else None, folder="inbox", inject=inj).order_by("id").first()
        if m is not None:
            self.act.get(p.user, f"/inbox{'/me' if own else ''}/t/{m.thread}/")

    def send(self, inj):
        from .. import delivery
        inj.status, inj.send_at = "scheduled", timezone.now()
        inj.save(update_fields=["status", "send_at"])
        delivery.tick()
        inj.refresh_from_db()
        if inj.status != "sent":
            raise SeedError(f"{inj.mel_id} wasn't delivered: {inj.status} {inj.last_error or ''}")

    def inject_step(self, key, code, step):
        from ..models import Mail, Response
        inj, spec = self.injects[key]
        team = self.teams[code]
        if "reply" in step:
            p = self.people[step["reply"]]
            own = step.get("own", False)
            last = self.answers.get((key, code))
            box = "/inbox/me" if own else "/inbox"
            if last:  # the conversation goes on: answer the persona's latest in this box
                parent = Mail.objects.filter(team=team, owner=p if own else None, folder="inbox",
                                             thread=last.mail.thread if last.mail else "").order_by("-id").first()
            else:
                parent = None
            parent = parent or Mail.objects.filter(team=team, owner=p if own else None, folder="inbox", inject=inj).order_by("id").first()
            if parent is None:
                raise SeedError(f"{key}: no delivery in {p.name}'s {'own ' if own else ''}mailbox")
            subject = parent.subject if parent.subject.lower().startswith("re:") else f"Re: {parent.subject}"
            self.act.post(p.user, f"{box}/send/", {"to": f"p:{spec['persona']}", "subject": subject, "body": step["body"],
                                                   "in_reply_to": parent.id})
            self.answers[(key, code)] = Response.objects.filter(team=team).order_by("-id").first()
            self.answers[(key, code, "own")] = own and p
        elif "persona" in step:
            resp = self.answers[(key, code)]
            desk_copy = Mail.objects.filter(team=None, owner=None, folder="inbox", desk_response=resp).order_by("-id").first()
            if desk_copy is None:
                raise SeedError(f"{key}: the desk has no copy of {team.name}'s answer")
            own = self.answers.get((key, code, "own"))
            persona = spec["persona"] if step["persona"] is True else step["persona"]
            self.act.post(self.desk.user, "/inbox/desk/send/", {
                "from": f"p:{persona}", "to": f"m:{own.id}" if own else f"t:{team.id}",
                "subject": desk_copy.subject if desk_copy.subject.lower().startswith("re:") else f"Re: {desk_copy.subject}",
                "body": step["body"], "in_reply_to": desk_copy.id})
        elif "state" in step:
            resp = self.answers[(key, code)]
            desk_copy = Mail.objects.filter(team=None, owner=None, folder="inbox", desk_response=resp).order_by("-id").first()
            data = {"threads": desk_copy.thread, "act": {"done": "done", "follow_up": "follow", "assign": "assign"}[step["state"]]}
            if step["state"] == "follow_up":
                data.update(minutes="120", note="Check the figures came in")
            if step["state"] == "assign":
                data.update(assignee=self.desk.user.id)
            self.act.post(self.desk.user, "/inbox/desk/mark/", data)
        elif "grade" in step:
            crit = list(inj.rubric.order_by("sort", "id"))
            self.act.post(self.excon, f"/grades/{inj.id}/{team.id}/",
                          {**{f"c{c.id}": str(v) for c, v in zip(crit, step["grade"])}, "comment": step.get("note", "")},
                          json_=False)

    # --- mail that isn't an answer to an inject ------------------------------------------------

    def _keys(self, keys):
        out = []
        for k in keys:
            kind, _, v = k.partition(":")
            out.append(f"t:{self.teams[v].id}" if kind == "t" else f"m:{self.people[v].id}" if kind == "m" else k)
        return ",".join(out)

    def _box(self, frm):
        """(base URL, Mail filter) of the mailbox `frm` writes from."""
        if frm.startswith("p:"):
            return "/inbox/desk", {"team": None, "owner": None}
        p = self.people[frm]
        return ("/inbox", {"team": p.team, "owner": p}) if p.role == "tl" else ("/inbox/me", {"team": p.team, "owner": p})

    def _receiver_box(self, login):
        p = self.people[login]
        return "/inbox" if p.role == "tl" else "/inbox/me"

    def plan_mail(self):
        for m in content("mail.json")["mail"]:
            self.at(m["at"], lambda m=m: self.mail(m))

    def mail(self, m):
        from ..models import Mail
        base, box = self._box(m["from"])
        user = self.desk.user if m["from"].startswith("p:") else self.people[m["from"]].user
        data = {"to": self._keys(m["to"]), "cc": self._keys(m.get("cc", [])), "subject": m["subject"], "body": m["body"]}
        if m["from"].startswith("p:"):
            data["from"] = m["from"]
        if m.get("reply_to"):
            thread = self.threads[m["reply_to"]]
            parent = Mail.objects.filter(**box, folder="inbox", thread=thread).order_by("-id").first()
            if parent is None:
                raise SeedError(f"mail {m['key']}: nothing to answer in {m['from']}'s mailbox")
            data["in_reply_to"] = parent.id
        if m.get("draft"):
            data["draft_key"] = f"seed-{m['key']}"[:40]
            self.act.post(user, f"{base}/draft/", data)
            return
        out = self.act.post(user, f"{base}/send/", data)
        self.threads[m["key"]] = out["thread"]
        for login in m.get("read", []):
            self.act.post(self.people[login].user, f"{self._receiver_box(login)}/action/",
                          {"threads": [out["thread"]], "action": "read"})
        for login in m.get("star", []):
            self.act.post(self.people[login].user, f"{self._receiver_box(login)}/action/",
                          {"threads": [out["thread"]], "action": "star"})

    # --- Messenger ------------------------------------------------------------------------------

    def plan_chat(self):
        chat = content("extras.json")["chat"]
        for post in chat["team_a"]:
            self.at(post["at"], lambda post=post: self.chat_post(("team", "a"), post))
        for d in chat["direct"]:
            for post in d["posts"]:
                self.at(post["at"], lambda d=d, post=post: self.chat_post(("direct", tuple(d["between"])), post))
        for g in chat["persona"]:
            self.at(g["posts"][0]["at"] - 1, lambda g=g: self.chat_group(g))
            for post in g["posts"]:
                self.at(post["at"], lambda g=g, post=post: self.chat_post(("group", g["name"]), post))

    def chat_group(self, g):
        first, *others = g["with"]
        out = self.act.post(self.people[first].user, "/chat/new/",
                            {"keys": [f"m:{self.people[o].id}" for o in others] + [f"p:{g['persona']}"], "title": g["name"]})
        self.rooms[("group", g["name"])] = out["id"]

    def _room(self, where, login):
        from .. import messenger
        if where not in self.rooms:
            if where[0] == "team":
                self.act.get(self.people[login].user, "/chat/")  # the team's room is made on first opening
                self.rooms[where] = messenger.team_room(self.teams[where[1]]).id
            else:
                a, b = where[1]
                self.rooms[where] = self.act.post(self.people[a].user, "/chat/new/", {"keys": [f"m:{self.people[b].id}"]})["id"]
        return self.rooms[where]

    def chat_post(self, where, post):
        frm = post["from"]
        rid = self._room(where, None if frm.startswith("p:") else frm)
        key = f"seed-{rid}-{post['at']}"
        if frm.startswith("p:"):
            out = self.act.post(self.desk.user, f"/chat/desk/r/{rid}/send/",
                                {"persona": frm[2:], "body": post["text"], "client_key": key})
        else:
            out = self.act.post(self.people[frm].user, f"/chat/r/{rid}/send/", {"body": post["text"], "client_key": key})
        for login, emoji in post.get("react", []):
            self.act.post(self.people[login].user, f"/chat/p/{out['post']['id']}/react/", {"emoji": emoji, "set": "1"})

    # --- Calendar -------------------------------------------------------------------------------

    def plan_calendar(self):
        for ev in content("extras.json")["calendar"]:
            made = ev.get("made", min(ev["start"] - 105, -20))
            self.at(made, lambda ev=ev: self.calendar(ev))

    def calendar(self, ev):
        from .. import simclock
        start, end = self.clock.real(ev["start"]), self.clock.real(ev["start"] + ev["minutes"])
        guests = [f"t:{self.teams[g[2:]].id}" if g.startswith("t:") else g for g in ev["guests"]]
        if ev["owner"] == "team":
            # a member organises it on the team calendar, on their clock: the scenario's
            user, base, layer = self.people["demo-a-lukas"].user, "/inbox", "t"
            start, end = simclock.at(start), simclock.at(end)
        else:  # a persona's, from the desk (real time)
            user, base, layer = self.desk.user, "/inbox/desk", f"p:{ev['persona']}"
        fmt = "%Y-%m-%dT%H:%M"
        out = self.act.post(user, f"{base}/calendar/save/", {
            "layer": layer, "title": ev["title"], "location": ev.get("location", ""), "mode": "in_person",
            "start": timezone.localtime(start).strftime(fmt), "end": timezone.localtime(end).strftime(fmt),
            "guests": guests, "guests_given": "1"})
        for who, answer in ev.get("answer", {}).items():
            self.at(ev.get("answered", self.clock_minute() + 12), lambda who=who, answer=answer, eid=out["event"]["id"]:
                    self.act.post(self.desk.user, "/inbox/desk/calendar/respond/",
                                  {"event": eid, "layer": who, "answer": answer, "note": "See you there."}))

    def clock_minute(self):
        return round((self.clock.at - self.clock.t0).total_seconds() / 60)

    # --- the team's Drive -----------------------------------------------------------------------

    def plan_drive(self):
        drive = content("extras.json")["drive"]
        first = min(f["at"] for f in drive["files"]) - 1
        self.at(first, lambda: self.drive_folders(drive))
        for f in drive["files"]:
            self.at(f["at"], lambda f=f: self.drive_file(drive, f))
            for v in f.get("versions", []):
                self.at(v["at"], lambda f=f, v=v: self.drive_file(drive, {**f, **v}, version_of=f["name"]))
        c = drive["comment"]
        self.at(max(f["at"] for f in drive["files"]) + 3, lambda: self.drive_comment(drive, c))

    def drive_folders(self, drive):
        user = self.people["demo-a-mei"].user
        for name in drive["folders"]:
            self.act.post(user, "/inbox/drive/act/", {"op": "folder", "name": name, "next": "/inbox/drive/"}, json_=False)

    def drive_file(self, drive, f, version_of=None):
        from ..models import DriveFile, DriveFolder
        team = self.teams[drive["team"]]
        folder = DriveFolder.objects.get(team=team, name=f["folder"])
        name, ctype, data = files.make(f)
        post = {"op": "upload", "files": [_upload(name, ctype, data)], "folder": folder.id, "next": "/inbox/drive/"}
        if name.lower().endswith(".docx") and not f.get("author"):  # the story: written with the Assistant
            from ..assistant_use import NOTE
            post["note"] = NOTE
        if version_of:
            post["file"] = DriveFile.objects.get(team=team, name=version_of).id
        self.act.post(self.people[f["by"]].user, "/inbox/drive/act/", post, json_=False)
        if f.get("product") and not version_of:
            df = DriveFile.objects.get(team=team, name=name)
            a = self.activities[f["activity"]]
            self.act.post(self.people[f["by"]].user, "/inbox/drive/act/",
                          {"op": "product", "kind": "file", "id": df.id, "on": "1",
                           "for": f"{a.id}:{(a.outputs or [''])[0]}", "next": "/inbox/drive/"}, json_=False)

    def drive_comment(self, drive, c):
        from ..models import DriveFile
        df = DriveFile.objects.get(team=self.teams[drive["team"]], name=c["file"])
        self.act.post(self.excon, f"/drive/comment/{df.id}/", {"body": c["text"], "team_sees": "1" if c.get("team_sees") else ""},
                      json_=False)

    # --- what ExCon set up before the exercise ---------------------------------------------------

    def website(self):
        """The made-up sites: MECA's government portal and a reports portal for the response."""
        x = content("extras.json")
        self._site(x["site"], menu=[{"title": "Home", "page": "home/"},
                                    {"title": "Situation note 2", "page": "reports/situation-note-2/"},
                                    {"title": "Evacuation centres", "page": "data/evacuation-centres/"}])
        self._site(x["portal"], menu=[{"title": "Updates", "page": "home/"}])

    def _site(self, spec, menu):
        from .. import website_edit
        from ..models import WebPage
        site = website_edit.create_site(spec["key"], spec["name"], theme=spec["theme"], tagline=spec.get("tagline", ""),
                                        user="seed")
        site.password = spec["password"]
        site.save()
        for p in spec["pages"]:
            path = (p["slug"].strip("/") + "/") if p["slug"] else "home/"
            data = {"path": path, "kind": p["kind"], "format": "html", "title": p["title"], "body": p["body"]}
            if p.get("meta"):
                data["meta"] = p["meta"]
            if p.get("release_serial"):
                data["release"] = {"serial": p["release_serial"]}
            page = WebPage.objects.filter(site=site, path=path).first()
            page = website_edit.save_page(site, data, user="seed", page=page)
            website_edit.set_status(page, True, user="seed")
        website_edit.set_menu(site, "main", menu, user="seed")

    def recording(self):
        """A recorded meeting (ops/recordings.py), made by Team A's trainer: its transcript is the
        story's; SimexOS AI reads it with the rest (demo_seed --with-ai). Written as a row: the app
        makes recordings only from a phone's recorder or an upload. Its audio is a short silence."""
        from ..models import CalendarEvent, Recording
        spec = content("extras.json")["recording"]
        ev = CalendarEvent.objects.filter(title=spec["event"]).first()
        who = self.people[spec["by"]]
        audio = files.silent_wav(1.0)
        Recording.objects.create(
            filename="meca-meeting-day1.wav", content_type="audio/wav", data=audio, size=len(audio),
            team=self.teams[spec["team"]], event=ev, kind=spec["kind"], title=spec["title"], person=who,
            author_name=who.name, started_at=ev.starts_at if ev else timezone.now(), seconds=spec["minutes"] * 60,
            consent=True, status="done", transcript=spec["transcript"], transcript_model="typed by hand",
            read_status="queued")

    def library(self):
        from .. import kb
        for d in content("extras.json")["library"]:
            name, _, data = files.make(d)
            kb.add_file(name, data, release=d["release"], title=d.get("title", ""), user="seed")

    def learning(self):
        from ..models import LearningActivity, LearningObjective, ThematicArea
        self.activities = {}
        n = 0
        for k, area in enumerate(content("extras.json")["learning"]["areas"]):
            a = ThematicArea.objects.create(name=area["name"], code=area["name"][:3].upper(), sort=k)
            objectives = []
            for o in area["objectives"]:
                n += 1
                objectives.append(LearningObjective.objects.create(code=f"O{n}", title=o, area=a, sort=n))
            for j, act in enumerate(area["activities"]):
                la = LearningActivity.objects.create(code=act["key"].upper(), title=act["title"], area=a, sort=j,
                                                     outputs=act["outputs"], due_at=self.clock.real(240))
                la.objectives.set(objectives)
                la.injects.set([self.injects[i][0] for i in act["injects"]])
                self.activities[act["key"]] = la

    def roleplay(self):
        """A face-to-face sitting with Team A soon after the visitor arrives. Written as rows: the app
        makes role plays only by importing a MEL-MIL, which the demo hasn't got."""
        from .. import roleplay
        from ..models import RolePlay, RolePlaySlot
        spec = content("extras.json")["roleplay"]
        play = RolePlay.objects.create(key=spec["key"], serial=spec["key"], title=spec["title"], method="F2F",
                                       duration=spec["minutes"], script=spec["script"], outcomes=spec["outcomes"],
                                       location="MECA building, room 2")
        play.players.add(self.people[spec["player"]])
        slot = RolePlaySlot.objects.create(play=play, start=self.clock.real(spec["start"]), minutes=spec["minutes"])
        slot.teams.set([self.teams[spec["team"]]])
        from .. import conf
        conf.put("rp_briefing", spec["briefing"])  # the role players' Briefing & FAQ page
        conf.put("rp_faq", spec["faq"])
        roleplay.bump()

    # --- the end of the story: what people read, and what is still to come --------------------

    def reads(self):
        """Members have read most of their mail by now; the visitor (Amina) still has some waiting."""
        from ..models import Mail
        visitor = next(login for t in content("people.json")["teams"] for p in t["people"] if p.get("visitor")
                       for login in [p["login"]])
        latest = {self.injects[k][0].id for k in UNOPENED}
        keep_unread = set(Mail.objects.filter(inject_id__in=latest).values_list("thread", flat=True))
        keep_unread |= {self.threads[k] for k in ("a-ask-amina", "a-to-leader-re") if k in self.threads}
        for login, p in self.people.items():
            if p.role != "member":
                continue
            for base, owner in (("/inbox", None), ("/inbox/me", p)):
                threads = set(Mail.objects.filter(team=p.team, owner=owner).values_list("thread", flat=True))
                if login == visitor:
                    threads -= keep_unread
                if threads:
                    self.act.post(p.user, f"{base}/action/", {"threads": sorted(threads), "action": "read"})

    def desk_shifts(self):
        """The visitor's colleagues on the persona desk (people.json `shift`) share out the open
        conversations, so the Assign board has its people: each takes some in turn, one is given to
        the visitor (a notice for them), and every fourth stays with nobody."""
        from .. import desk
        from ..models import Mail
        shift = [p["login"] for p in content("people.json")["others"] if p.get("shift")]
        first = {t: i for t, i in Mail.objects.filter(team=None, owner=None, folder="inbox")
                 .order_by("-id").values_list("thread", "id")}
        open_ = sorted(desk.attention_threads(), key=lambda t: first.get(t, 0))
        mine = False
        for n, thread in enumerate(open_):
            if n % 4 == 3:
                continue  # Not assigned
            login = shift[n % len(shift)]
            if not mine and n % len(shift) == len(shift) - 1:
                self.act.post(self.people[login].user, "/inbox/desk/mark/",
                              {"threads": thread, "act": "assign", "assignee": self.desk.user.id})
                mine = True
            else:
                self.act.post(self.people[login].user, "/inbox/desk/mark/", {"threads": thread, "act": "take"})

    def finish(self):
        from .. import conf
        for inj, i in self.injects.values():
            if i["at"] > 0:
                inj.status = "scheduled"
                inj.save(update_fields=["status"])
        conf.put("npc_enabled", "1")  # from now on every persona answers by itself

    def run(self):
        from .. import simclock
        self.rooms = {}
        with _clock.running(self.clock):
            self.clock.set(-260)
            self.settings()
            self.people_and_logins()
            self.desk = self.people["demo-desk"]
            self.personas()
            self.inject_rows()
            self.learning()
            self.library()
            self.website()
            self.roleplay()
            simclock.set_clock(self.sim(-260), speed=1)
            self.plan_injects()
            self.plan_mail()
            self.plan_chat()
            self.plan_calendar()
            self.plan_drive()
            done = 0
            while done < len(self.events):  # steps may add steps (a calendar answer)
                self.events[done:] = sorted(self.events[done:])
                minute, _, fn = self.events[done]
                self.clock.set(minute)
                fn()
                done += 1
            self.clock.set(-2)
            self.recording()
            self.clock.set(-1)
            self.desk_shifts()
            self.reads()
            self.clock.set(0)
            self.finish()


def build(t0=None, with_ai=False, out=print):
    """Build the demo's exercise around t0 (default now), then put in SimexOS AI's frozen readings
    of it (ops/demo/frozen.py; with_ai: make them with the real model instead, for demo_freeze).
    Returns {"t0", "counts", "ai"}."""
    from . import frozen
    from ..models import Mail, Message, Post, Response
    check_allowed()
    s = _Seed(t0 or _clock._real_now().replace(second=0, microsecond=0))
    s.run()
    frozen.stamp(s.clock.t0)
    if with_ai:  # on the seed's clock, a minute after T0: what SimexOS AI writes says "today" of the story's day
        clk = _clock.Clock(s.clock.t0)
        clk.set(1)
        with _clock.running(clk):
            frozen.run_ai(out=out)
        ai = "made with the model: run demo_freeze"
    else:
        n = frozen.load()
        ai = f"{n} frozen reading(s)" if n else f"none ({frozen.matches() or 'empty'})"
    return {"t0": s.clock.t0, "ai": ai,
            "counts": {"mails": Mail.objects.count(), "messages": Message.objects.count(),
                       "responses": Response.objects.count(), "posts": Post.objects.count()}}
