"""Regression tests for the December 2026 review of ExCon's side: people & logins, the roster
and senders imports, Settings, the Messenger team room and the engagement counters."""

import json

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages

from ops import conf, inbound, logins, mailer, messenger, people, roster
from ops import senders_import as si
from ops.models import (Audit, Mail, MailAction, Message, Person, Room, RoomMember, Sender, Team)
from ops.tests.test_ops import participant

User = get_user_model()


def _said(resp):
    return " | ".join(str(m) for m in get_messages(resp.wsgi_request))


def test_person_with_a_mailbox_is_not_deleted(excon):
    t = Team.objects.get(code="a")
    lead = t.leader()
    Mail.objects.create(team=t, owner=lead, folder="inbox", subject="x")
    r = excon.post(f"/people/{lead.id}/delete/")
    assert "make them inactive" in _said(r)
    assert Person.objects.filter(pk=lead.id).exists() and Mail.objects.filter(owner=lead).exists()
    free = Person.objects.create(name="Nobody Yet", team=t)
    excon.post(f"/people/{free.id}/delete/")
    assert not Person.objects.filter(pk=free.id).exists()


def test_replace_placeholders_keeps_those_with_activity(excon):
    t = Team.objects.get(code="a")
    used = Person.objects.participants().filter(team=t, email__endswith="placeholder.invalid").first()
    MailAction.objects.create(team=t, owner=used, person=used, action="star")
    excon.post("/people/bulk/", {"csv": "New One,new@kobotoolbox.org,a", "replace_placeholders": "1"})
    assert Person.objects.filter(pk=used.pk).exists()
    assert not Person.objects.filter(email__endswith="placeholder.invalid", team__code="b").exists()


def test_failed_login_email_keeps_the_old_password(excon):
    p = participant("a", "Amina").person
    Person.objects.filter(pk=p.pk).update(personal_email="amina@home.org", login_shared_via="by hand",
                                          login_shared_at="2026-12-01T10:00:00Z")
    p.refresh_from_db()

    class Down:
        name = "down"

        def send(self, *a, **k):
            raise RuntimeError("resend is down")
    mailer.set_mailer(Down())
    assert "resend is down" in logins.send(p)
    u = User.objects.get(pk=p.user_id)
    assert u.check_password("pw")
    p.refresh_from_db()
    assert p.login_shared_via == "by hand" and p.login_shared_at
    assert Message.objects.filter(kind="login", person=p, status="failed").exists()


def test_bulk_paste_same_email_twice_is_an_error_not_a_merge(excon):
    r = excon.post("/people/bulk/", {"csv": "Ann One,shared@kobotoolbox.org,a\nBen Two,Shared@kobotoolbox.org,a"})
    assert "same email as line 1" in _said(r)
    assert Person.objects.filter(email__iexact="shared@kobotoolbox.org").count() == 1
    assert Person.objects.get(email__iexact="shared@kobotoolbox.org").name == "Ann One"


def test_role_cells_mean_the_same_in_the_paste_and_the_roster(excon):
    assert people.role_of("Team Leader") == ("tl", "") and people.role_of("Role player (ExCon)") == ("rp", "")
    assert people.role_of("trainer") == ("trainer", "") and people.role_of("") == ("member", "")
    assert people.role_of("Deputy Team Leader") == ("member", "Deputy Team Leader")
    rows = [{"line": 2, "name": "Tara Trainer", "email": "tara@home.org", "team": "a", "role": "trainer", "known_as": ""},
            {"line": 3, "name": "Dan Desk", "email": "dan@home.org", "team": "", "role": "persona desk", "known_as": ""},
            {"line": 4, "name": "Dee Deputy", "email": "dee@home.org", "team": "b", "role": "deputy team leader",
             "known_as": ""}]
    items, _ = roster.plan(rows)
    assert [i["action"] for i in items] == ["add", "add", "add"]
    assert ("role", "", "Team trainer (ExCon)") in items[0]["changes"]
    added, _, _, errors = roster.apply(items, False, people.ensure_account)
    assert added == 3 and not errors
    assert Person.objects.get(name="Tara Trainer").role == "trainer"
    desk = Person.objects.get(name="Dan Desk")
    assert desk.role == "desk" and desk.team_id is None
    dee = Person.objects.get(name="Dee Deputy")
    assert dee.role == "member" and dee.team_role.name.lower() == "deputy team leader"
    assert Person.objects.participants().filter(name__in=["Tara Trainer", "Dan Desk"]).count() == 0


def test_team_room_is_made_once(excon):
    t = Team.objects.get(code="a")
    first = messenger.team_room(t)
    assert messenger.team_room(t).id == first.id
    assert Room.objects.filter(kind="team", team=t).count() == 1
    assert RoomMember.objects.filter(room=first, key=f"l:{t.leader().id}", left_at__isnull=True).count() == 1


def test_moving_teams_leaves_the_old_teams_chats_and_warns_about_the_mailbox(excon):
    a, b = Team.objects.get(code="a"), Team.objects.get(code="b")
    p = participant("a", "Mo").person
    room = Room.objects.create(kind="group", title="Logs")
    mine = RoomMember.objects.create(room=room, key=f"m:{p.id}", person=p, team=a)
    Mail.objects.create(team=a, owner=p, folder="inbox", subject="mine")
    r = excon.post("/people/save/", {"id": p.id, "name": p.name, "email": p.email, "role": "member", "team_id": b.id,
                                     "active": "1"})
    mine.refresh_from_db()
    assert mine.left_at is not None
    assert "no longer see it" in _said(r)
    excon.get("/people/")  # the page shows (and so clears) the warning
    # the same team and role again: nothing to leave, no warning
    r = excon.post("/people/save/", {"id": p.id, "name": p.name, "email": p.email, "role": "member", "team_id": b.id,
                                     "active": "1"})
    assert "mailbox" not in _said(r)


def test_editing_a_person_never_turns_a_disabled_login_back_on(excon):
    p = participant("a", "Zed").person
    excon.post(f"/people/{p.id}/account/", {"action": "deactivate"})
    excon.post("/people/save/", {"id": p.id, "name": "Zed Renamed", "email": p.email, "role": "member",
                                 "team_id": p.team_id, "active": "1"})
    assert not User.objects.get(pk=p.user_id).is_active
    excon.post(f"/people/{p.id}/account/", {"action": "activate"})
    excon.post("/people/save/", {"id": p.id, "name": "Zed Renamed", "email": p.email, "role": "member",
                                 "team_id": p.team_id})  # made inactive: the login goes off
    assert not User.objects.get(pk=p.user_id).is_active


def test_signin_slips_for_the_desk_and_role_players(excon):
    for name, role in (("Dora Desk", "desk"), ("Rolf Player", "rp")):
        p = Person.objects.create(name=name, role=role)
        people.ensure_account(p)
        assert name.encode() in excon.get(f"/people/slips/?person={p.id}").content
    everyone = excon.get("/people/slips/").content
    assert b"Dora Desk" in everyone and b"Rolf Player" in everyone
    assert b"Dora Desk" not in excon.get(f"/people/slips/?team={Team.objects.get(code='a').id}").content


def test_settings_save_writes_only_what_this_form_changed(excon):
    page = excon.get("/settings/")
    was = page.context["settings_was"]
    form = {**json.loads(was), "was": was}
    form.pop("team_inbox")
    conf.put("chat_enabled", "1")  # a colleague, after this page was loaded
    form["footer"] = "A new footer"
    excon.post("/settings/", form)
    assert conf.get("chat_enabled") == "1" and conf.get("footer") == "A new footer"
    assert Audit.objects.filter(action="settings_save").first().detail == "footer"
    form = {**form, "was": excon.get("/settings/").context["settings_was"], "chat_enabled": "0"}
    excon.post("/settings/", form)  # this form's own change is written
    assert conf.get("chat_enabled") == "0"
    excon.post("/settings/", {"footer": "No snapshot", "chat_enabled": "1"})  # an old page without one: as before
    assert conf.get("footer") == "No snapshot" and conf.get("chat_enabled") == "1"


def test_long_values_are_cut_to_their_columns(excon):
    rows = si.read("s.csv", ("Username,Display name,Category\nlongone," + "N" * 300 + "," + "C" * 90 + "\n").encode())
    items, _ = si.plan(rows)
    si.apply(items, {r["line"] for r in rows})
    x = Sender.objects.get(local_part="longone")
    assert len(x.category) == 60 and len(x.display_name) == 200
    excon.post("/teams/save/", {"code": "z", "name": "T" * 300})
    assert len(Team.objects.get(code="z").name) == 120
    excon.post("/people/save/", {"name": "P" * 300, "email": "", "role": "member"})
    assert Person.objects.filter(name="P" * 200).exists()


def test_open_and_click_counters_count_in_the_database(excon):
    m = Message.objects.create(kind="live", idem_key="k-1", from_addr="x@y.org", status="sent", channel="email")
    stale = Message.objects.get(pk=m.pk)  # another worker's copy, read before the first open
    inbound.record_engagement(m, "opened", {})
    inbound.record_engagement(stale, "opened", {})
    inbound.record_engagement(stale, "clicked", {"click": {"link": "https://example.org"}})
    m.refresh_from_db()
    assert (m.open_count, m.click_count) == (2, 1) and m.opened_at and m.clicked_at
    fresh = Message.objects.create(kind="live", idem_key="k-2", from_addr="x@y.org", status="sent", channel="email")
    inbound.record_engagement(fresh, "clicked", {})  # a click proves an open
    assert (fresh.open_count, fresh.click_count) == (1, 1)
