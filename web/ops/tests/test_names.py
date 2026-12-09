"""Participants' names for SIMEX AI writing as a persona (ops/names.py, PRODUCT-479): the roster with
the names people go by, who wrote and signed each message, and the check of an answer's names in
the AI personas, Suggest a reply and ChatSIMEX. Fake models; made-up people."""

import io
import json
import random

import openpyxl
import pytest

from ops import ai, conf, desk_chat, names, npc, roster, suggest
from ops.models import Mail, NpcReply, Person, ReplySuggestion, Team
from ops.tests.test_desk import desk_client, setup, team_writes
from ops.tests.test_desk_chat import Script
from ops.tests.test_npc import due_now, make_npc, write_to
from ops.tests.test_ops import deliver_now, participant


def person(team_code, name, **kw):
    return Person.objects.create(name=name, team=Team.objects.get(code=team_code), **kw)


# --- the module -------------------------------------------------------------------------------------

def test_known_as_signed_and_the_block():
    p = person("a", "Katalaine Duaibe", known_as="Kata, K.D.")
    q = person("a", "Joel Cretet (Tony)")
    assert names.known_as(person("a", "Team A Member (placeholder)")) == []
    assert names.known_as(p) == ["Kata", "K.D."] and names.known_as(q) == ["Tony"]
    assert names.plain_name(q) == "Joel Cretet" and "tony" in names.first_words(q)
    assert names.signed("Can you help?\n\nBest wishes,\nKata\nA&A cell") == "Kata"
    assert names.signed("Could you update it please?\nEkin") == "Ekin"
    assert names.signed("Thanks for the update.") is None
    lines = names.roster_lines(Team.objects.get(code="a"))
    assert "- Katalaine Duaibe, known as Kata, K.D." in lines and "- Joel Cretet, known as Tony" in lines


def test_check_flags_another_teams_people_and_unknown_greetings():
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    person("a", "Sudarat Wajapattana", known_as="Sudi")
    person("b", "Alexander Parsons", known_as="Alex")
    person("test", "Nic Tester")
    ok = names.check("Dear Sudi,\nThe road is open.\nGrace", ta, texts=["Grace"])
    assert ok == []
    wrong = names.check("Dear Alex,\nThe road is open.", ta, texts=[])
    assert [w["kind"] for w in wrong] == ["other_team"] and "Team B" in wrong[0]["text"]
    assert "Alexander Parsons" in wrong[0]["text"]
    # the conversation itself named them: not a mix-up
    assert names.check("Dear Sudi, I will write to Alex too.", ta, texts=["Please copy Alex from Team B"]) == []
    unknown = names.check("Hi Bob and team,\nNoted.", ta, texts=[])
    assert [(w["kind"], w["name"]) for w in unknown] == [("unknown", "Bob")]
    assert names.check("Dear colleagues,\nNoted.", ta, texts=[]) == []
    # the test team's people never count as another team's
    assert names.check("Dear Nic,", ta, texts=["Nic"]) == []
    assert [w["kind"] for w in names.check("Hello Nic,", tb, texts=[])] == ["unknown"]


# --- AI personas ------------------------------------------------------------------------------------

def npc_answer(body):
    def answers(kw):
        if kw["system"] == ai.system("npc"):
            return {"body": body, "shared": [], "flags": [], "note": ""}, "end_turn"
        return {}, "end_turn"
    return answers


@pytest.fixture
def npc_on():
    from ops.tests.test_ai import FakeClient
    conf.put("ai_enabled", "1")
    conf.put("npc_enabled", "1")
    npc.RNG = random.Random(1)

    def use(body):
        c = FakeClient(npc_answer(body))
        ai.set_client(c)
        return c
    return use


def test_npc_is_told_the_names_and_holds_an_answer_to_another_teams_person(excon, npc_on):
    make_npc("instant")
    person("a", "Alexander Parsons", known_as="Alex")
    pa = participant("test", "Joanna Smith")
    Person.objects.filter(pk=pa.person.pk).update(known_as="Jo")
    fake = npc_on("Dear Alex,\nThe coast road is cut.\nGrace")
    write_to(pa, body="Which roads are open?\n\nBest,\nJo")
    npc.tick()
    sent = json.dumps(fake.calls[0]["messages"])
    assert "NAMES. Test team's people" in sent and "Joanna Smith, known as Jo" in sent
    assert "The latest message: from Joanna Smith, signed \\u201cJo\\u201d." in sent
    job = NpcReply.objects.get()
    assert job.out["names_hold"] and "Team A" in job.out["names"][0]
    due_now()
    npc.tick()
    job.refresh_from_db()
    assert job.status == "held" and "isn't in this team" in job.note and job.message is None
    # shown at the foot of the desk's conversation
    d = desk_client()
    thread = Mail.objects.get(team=None, owner=None, folder="inbox", desk_response=job.response).thread
    page = d.get(f"/inbox/desk/t/{thread}/").content.decode()
    assert "Name to check" in page and "Alexander Parsons" in page
    # a person approving it (Send now) sends it as it is
    npc.send_now(job, job.body, "Anna Desk")
    job.refresh_from_db()
    assert job.status == "sent"


def test_npc_flags_an_unknown_name_but_still_sends(excon, npc_on):
    make_npc("instant")
    pa = participant("test", "Joanna Smith")
    npc_on("Dear Bob,\nThe coast road is cut.\nGrace")
    write_to(pa)
    npc.tick()
    due_now()
    npc.tick()
    job = NpcReply.objects.get()
    assert job.status == "sent" and not job.out.get("names_hold") and "“Bob”" in job.out["names"][0]
    npc_on("Dear Joanna,\nThe coast road is cut.\nGrace")
    write_to(pa, subject="More roads")
    npc.tick()
    assert "names" not in NpcReply.objects.order_by("-id").first().out


# --- Suggest a reply and ChatSIMEX ----------------------------------------------------------------

def test_suggestion_is_told_the_names_and_warned_of_another_teams_person(excon):
    setup(excon)
    deliver_now("3-13")
    ta = Team.objects.get(code="a")
    person("b", "Omar Haddad")
    pa = participant("a", "Jane Doe")
    _, r = team_writes(pa, ta, "Where is the road report?\n\nThanks,\nJJ")
    fake = Script([[("submit", {"asks": "", "body": "Dear Omar,\nIt comes tomorrow.", "facts": [], "corrections": [],
                                "not_available": [], "hold_back": [], "notes": "", "questions": []})]])
    ai.set_client(fake)
    conf.put("ai_enabled", "1")
    suggest.RUN_INLINE = True
    try:
        s = suggest.start(r)
    finally:
        suggest.RUN_INLINE = False
    s = ReplySuggestion.objects.get(pk=s.id)
    first = fake.calls[0]["messages"][0]["content"][0]["text"]
    assert "NAMES. Team A's people" in first and "- Jane Doe" in first and "signed “JJ”" in first
    assert s.status == "done" and any("Omar Haddad" in w and "Team B" in w for w in s.body["warnings"])


def test_chat_roster_has_known_as_and_the_draft_is_checked(excon):
    setup(excon)
    deliver_now("3-13")
    ta = Team.objects.get(code="a")
    person("b", "Omar Haddad")
    pa = participant("a", "Jane Doe")
    Person.objects.filter(pk=pa.person.pk).update(known_as="JD")
    _, r = team_writes(pa, ta, "Is the bridge open?")
    thread = Mail.objects.get(team=None, owner=None, folder="inbox", desk_response=r).thread
    fake = Script([[("answer", {"answer": "Here is a draft.", "sources": [], "hold_back": [], "not_available": [],
                                "questions": [], "draft": {"team": "Team A", "persona": "donotreply",
                                                            "body": "Dear Omar,\nWe are checking.", "facts": []}})]])
    ai.set_client(fake)
    conf.put("ai_enabled", "1")
    desk_chat.RUN_INLINE = True
    try:
        d = desk_client()
        c = d.post("/inbox/desk/chat/", {"thread": thread}, headers={"x-requested-with": "fetch"}).json()["chat"]
        t = d.post(f"/inbox/desk/chat/{c['id']}/ask/", {"question": "Draft it", "thread": thread},
                   headers={"x-requested-with": "fetch"}).json()["turn"]
    finally:
        desk_chat.RUN_INLINE = False
    first = fake.calls[0]["messages"][0]["content"][0]["text"]
    assert "Jane Doe (known as JD;" in first and "NAMES. Team A's people" in first
    assert any("Omar Haddad" in w for w in t["body"]["draft"]["warnings"])


# --- the roster -------------------------------------------------------------------------------------

def test_known_as_set_on_the_roster_and_by_import(excon):
    p = person("a", "Katalaine Duaibe")
    r = excon.post("/people/save/", {"id": p.id, "name": p.name, "email": "", "personal_email": "", "role": "member",
                                     "team_id": p.team_id, "active": "1", "known_as": " Kata ,  KD "})
    assert r.status_code == 302
    p.refresh_from_db()
    assert p.known_as == "Kata , KD" and names.known_as(p) == ["Kata", "KD"]
    assert 'name="known_as" value="Kata , KD"' in excon.get("/people/").content.decode()
    wb = openpyxl.Workbook()
    wb.active.append(["Name", "Email", "Team", "Known as"])
    wb.active.append(["Katalaine Duaibe", "kata.duaibe@kobotoolbox.org", "A", "Kata"])
    buf = io.BytesIO()
    wb.save(buf)
    rows = roster.read("r.xlsx", buf.getvalue())
    assert rows[0]["known_as"] == "Kata"
    items, _ = roster.plan(rows)
    assert ("known as", "Kata , KD", "Kata") in items[0]["changes"]
    roster.apply(items, False, None)
    p.refresh_from_db()
    assert p.known_as == "Kata"
