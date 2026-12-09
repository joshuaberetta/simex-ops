"""Practice mode (ops/practice.py, PRODUCT-488): built-in practice messages from a practice
persona, sent with live disarmed, answered by the desk or SIMEX AI, kept out of the figures,
cleared by Clear practice mail and Start afresh; the help page's card and glossary."""

import random

from django.test import Client

from ops import ai, conf, glossary, npc, practice, reset
from ops.models import Inject, Mail, Message, NpcReply, Response, Sender, Team
from ops.tests.test_ai import FakeClient
from ops.tests.test_desk import FETCH, desk_client
from ops.tests.test_leaders import leader
from ops.tests.test_ops import SAMPLE, do_import, participant


def _on(excon):
    r = excon.post("/practice/", {"do": "mode", "on": "1"})
    assert r.status_code == 302 and practice.on()


def _send(excon, *codes, keys=("welcome", "file", "reply")):
    ids = [str(Team.objects.get(code=c).id) for c in codes]
    r = excon.post("/practice/", {"do": "send", "teams": ids, "keys": list(keys)})
    assert r.status_code == 302


def _reply(pa, team):
    got = Mail.objects.get(team=team, owner=None, folder="inbox", subject="Practice: please reply")
    r = pa.post("/inbox/send/", {"to": f"p:{practice.LOCAL}", "subject": "Re: Practice: please reply",
                                 "body": "Jane here. How do I attach a file?", "in_reply_to": got.id})
    assert r.status_code == 302
    return got, Response.objects.order_by("-id").first()


def test_practice_goes_out_with_live_disarmed(excon):
    do_import(excon, SAMPLE)
    assert conf.get("live_armed") == "0"
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    pa = participant("a", "Jane")
    before = list(Inject.objects.values_list("id", "status", "send_at"))
    assert excon.post("/practice/", {"do": "send", "teams": [str(ta.id)], "keys": ["welcome"]}).status_code == 302
    assert not Message.objects.filter(kind="practice").exists()  # not while practice is off
    _on(excon)
    s = Sender.objects.get(local_part=practice.LOCAL)
    assert s.npc.enabled and s.display_name == practice.NAME
    _send(excon, "a")
    msgs = Message.objects.filter(kind="practice")
    assert msgs.count() == 3 and all(m.status == "sent" and m.channel == "inapp" for m in msgs)
    box = Mail.objects.filter(team=ta, owner=None, folder="inbox")
    assert sorted(box.values_list("subject", flat=True)) == ["Practice: Welcome to SIMEX Mail",
                                                             "Practice: a file to open", "Practice: please reply"]
    assert all(m.banner == practice.BANNER for m in box)
    f = box.get(subject="Practice: a file to open").files.get()
    assert f.filename == "Practice 3W.csv" and b"Organisation A" in f.content()
    assert Mail.objects.filter(team=ta, owner=pa.person, folder="inbox").count() == 3  # her own mailbox too
    assert not Mail.objects.filter(team=tb).exists()  # teams never cross
    assert Mail.objects.filter(team=None, folder="sent", persona=practice.LOCAL).count() == 3  # the desk's Sent
    assert list(Inject.objects.values_list("id", "status", "send_at")) == before and conf.get("live_armed") == "0"
    page = excon.get("/practice/")
    row = next(r for r in page.context["rows"] if r["team"] == ta)
    assert len(row["sent"]) == 3 and row["people"][0]["person"] == pa.person


def test_reply_is_practice_and_the_desk_answers(excon):
    do_import(excon, SAMPLE)
    _on(excon)
    practice.set_ai(False)
    ta = Team.objects.get(code="a")
    pa = participant("a", "Jane")
    _send(excon, "a")
    got, r = _reply(pa, ta)
    assert (r.kind, r.persona, r.message.kind) == ("practice", practice.LOCAL, "practice")
    assert not Response.objects.filter(kind="live").exists()  # out of the Replies tab and the figures
    assert excon.get("/replies/").status_code == 200
    assert not NpcReply.objects.exists()
    desk_copy = Mail.objects.get(team=None, folder="inbox", desk_response=r)
    d = desk_client()
    res = d.post("/inbox/desk/send/", {"from": f"p:{practice.LOCAL}", "to": f"t:{ta.id}", "subject": "Re: Practice",
                                       "body": "Use the paper clip.", "in_reply_to": desk_copy.id}, headers=FETCH)
    assert res.json()["ok"], res.json()  # live disarmed: an answer still goes
    ans = Message.objects.get(kind="reply", response=r)
    assert Mail.objects.filter(team=ta, owner=None, thread=got.thread, message=ans).exists()
    progress = next(x for x in practice.progress() if x["team"] == ta)
    assert progress["replies"] == 1 and progress["answers"] == 1 and progress["people"][0]["replied"]


def test_simex_ai_answers_every_team_in_practice(excon):
    do_import(excon, SAMPLE)
    _on(excon)
    ai.set_client(FakeClient(lambda kw: ({"body": "Press the paper clip.", "shared": [], "flags": []}, "end_turn")))
    conf.put("ai_enabled", "1")
    conf.put("npc_enabled", "1")
    assert conf.get("npc_scope") == "test"
    npc.RNG = random.Random(1)
    ta = Team.objects.get(code="a")
    pa = participant("a", "Jane")
    _send(excon, "a")
    _, r = _reply(pa, ta)
    job = NpcReply.objects.get(response=r)  # team A is outside the AI personas' scope, but this is practice
    NpcReply.objects.filter(pk=job.pk).update(due_at=job.due_at.replace(year=2000))
    NpcReply.objects.filter(pk=job.pk).update(status="writing")
    npc.run(job.pk)
    m = Message.objects.get(kind="reply", response=r)
    assert m.npc and m.status == "sent" and "paper clip" in m.body
    # Practice off: the persona no longer answers on its own.
    practice.set_mode(False)
    _, r2 = _reply(pa, ta)
    assert not NpcReply.objects.filter(response=r2).exists()


def test_clear_and_start_afresh(excon):
    do_import(excon, SAMPLE)
    _on(excon)
    practice.set_ai(False)
    ta = Team.objects.get(code="a")
    pa = participant("a", "Jane")
    other = Mail.objects.create(team=ta, owner=None, folder="inbox", from_name="P", subject="Not practice", body="x")
    _send(excon, "a")
    _reply(pa, ta)
    r = excon.post("/practice/", {"do": "clear", "confirm": "nope"})
    assert Mail.objects.filter(message__kind="practice").exists()
    excon.post("/practice/", {"do": "clear", "confirm": "CLEAR"})
    assert list(Mail.objects.values_list("id", flat=True)) == [other.id]
    assert not Response.objects.exists() and not Message.objects.filter(kind="practice").exists()
    _send(excon, "a")
    assert reset.start_afresh()
    assert not practice.on() and not Sender.objects.filter(local_part=practice.LOCAL).exists()
    assert not Mail.objects.exists()
    assert r.status_code == 302


def test_bar_tips_help_card_and_glossary(excon):
    do_import(excon, SAMPLE)
    ta = Team.objects.get(code="a")
    pa, la = participant("a", "Jane"), leader("a")
    assert "Practice time" not in pa.get("/inbox/").content.decode()
    page = pa.get("/inbox/help/")
    html = page.content.decode()
    assert "How SIMEX Mail works" in html and "My mail" in html and "From" in html and "OSOCC" in html
    assert page.context["glossary"] == glossary.parse(glossary.DEFAULT)
    _on(excon)
    assert "Practice time" in pa.get("/inbox/").content.decode() and "Practice time" in la.get("/inbox/").content.decode()
    tips = pa.get("/inbox/setup/").context["practice_tips"]
    assert not tips["any"] and not any(s["done"] for s in tips["steps"])
    _send(excon, "a")
    Mail.objects.filter(team=ta, owner=None, subject__startswith="Practice: Welcome").update(read_at="2030-01-01T00:00Z")
    _reply(pa, ta)
    tips = pa.get("/inbox/setup/").context["practice_tips"]
    assert tips["any"] and tips["steps"][0]["done"] and tips["steps"][2]["done"] and not tips["steps"][3]["done"]
    assert la.get("/inbox/setup/").context["practice_tips"] is None  # the practice mail goes to the team
    assert "Your mailbox and your team" in la.get("/inbox/help/").content.decode()
    d = desk_client()
    desk_help = d.get("/inbox/desk/help/")
    assert "How SIMEX Mail works" not in desk_help.content.decode() and desk_help.context["glossary"]
    assert "Practice time" not in d.get("/inbox/desk/").content.decode()
    # ExCon edits the glossary; participants see the new list.
    excon.post("/practice/", {"do": "glossary", "glossary": "OSOCC: On-Site Operations Coordination Centre\nZZ: last"})
    assert [t for t, _ in pa.get("/inbox/help/").context["glossary"]] == ["OSOCC", "ZZ"]
    excon.post("/practice/", {"do": "glossary", "default": "1", "glossary": "x"})
    assert conf.get("glossary") == "" and glossary.terms() == glossary.parse(glossary.DEFAULT)


def test_practice_page_is_excon_only(excon):
    do_import(excon, SAMPLE)
    pa = participant("a", "Jane")
    assert pa.get("/practice/").status_code in (302, 403)
    assert pa.post("/practice/", {"do": "mode", "on": "1"}).status_code in (302, 403) and not practice.on()
    assert "/login/" in Client().get("/practice/")["Location"]
    assert excon.get("/practice/").status_code == 200
