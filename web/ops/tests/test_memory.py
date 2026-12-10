"""Persona memories (ops/memory.py, views_memory.py): built from the persona's exchanges with one
team, kept up to date, read by the prompts, edited by ExCon, cleared with the team."""

import pytest

from ops import ai, conf, memory, reset
from ops.models import PersonaMemory, Team
from ops.tests.test_ai import FakeClient
from ops.tests.test_desk import desk_client, setup, team_writes
from ops.tests.test_ops import deliver_now, participant

SEEN = []


def remember(kw):
    text = kw["messages"][0]["content"][0]["text"]
    if text.startswith("THE PERSONA:"):  # the memory's update (the other readings answer too)
        SEEN.append(text)
    return {"summary": "Team A asked about the road; the persona said it is closed.",
            "people": [{"name": "Jane Doe", "known_as": "Jane", "about": "logistics"}],
            "told": ["The N1 road is closed at km 40"], "promised": ["Send the convoy schedule"],
            "asked": ["Fuel for two vehicles"], "tone": "Cooperative, a bit hurried."}, "end_turn"


@pytest.fixture
def fake():
    SEEN.clear()
    c = FakeClient(remember)
    ai.set_client(c)
    conf.put("ai_enabled", "1")
    return c


def test_a_memory_per_persona_and_team_kept_up_to_date(excon, fake):
    setup(excon)
    deliver_now("3-13")
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    pa = participant("a", "Jane Doe")
    got, r = team_writes(pa, ta, "Is the N1 road open?")
    assert ai.tick() >= 1
    mem = PersonaMemory.objects.get(team=ta)
    assert mem.persona == r.persona and mem.told == ["The N1 road is closed at km 40"] and mem.status == "done"
    assert "Is the N1 road open?" in SEEN[-1] and "FROM THE TEAM (Jane Doe)" in SEEN[-1]
    assert not PersonaMemory.objects.filter(team=tb).exists()  # teams never cross
    # read once: nothing new, no call
    n = len(SEEN)
    ai.tick()
    assert len(SEEN) == n

    # the prompts get it
    block = memory.block(ta, r.persona)
    assert "N1 road is closed" in block and "Jane Doe (goes by Jane)" in block
    assert memory.block(tb, r.persona) == ""

    # ExCon corrects it; the next update is told so
    memory.edit(mem, "undac", told="The N1 is closed at km 42\n", people="Jane Doe (Jane): logistics lead")
    mem.refresh_from_db()
    assert mem.told == ["The N1 is closed at km 42"] and mem.people[0]["about"] == "logistics lead" and mem.edited_by == "undac"
    team_writes(pa, ta, "Any news on fuel?")
    ai.tick()
    assert "EDITED BY EXCON" in SEEN[-1] and "Any news on fuel?" in SEEN[-1] and "Is the N1 road open?" not in SEEN[-1]

    # the persona desk sees it beside the conversation, read-only; the team never does
    dc = desk_client()
    page = dc.get(f"/inbox/desk/t/{got.thread}/").content.decode()
    assert "remembers of" in page and "km 40" in page and "Correct it</a>" not in page
    assert "Correct it</a>" in excon.get(f"/inbox/desk/t/{got.thread}/").content.decode()
    assert "remembers of" not in pa.get(f"/inbox/t/{got.thread}/").content.decode()

    r2 = excon.get("/memories/")
    assert r2.status_code == 200 and b"Cooperative" in r2.content
    assert excon.post("/memories/", {"id": mem.id, "act": "rebuild"}).status_code == 302
    mem.refresh_from_db()
    assert mem.upto_response == 0 and mem.edited_by == ""
    excon.post("/memories/", {"ai_memory_form": "1"})
    assert not conf.flag("ai_memory") and memory.tick(5) == 0
    conf.put("ai_memory", "1")

    # clearing the team's mailboxes forgets it
    reset.clear_team(ta)
    assert not PersonaMemory.objects.filter(team=ta).exists()


def test_never_for_the_desk_or_participants():
    assert desk_client().get("/memories/").status_code in (302, 403)
    assert participant("a").get("/memories/").status_code in (302, 403)
