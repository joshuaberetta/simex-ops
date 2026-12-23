"""Regression tests of the December 2026 review of the persona desk and AI personas: answers
that were never written or sent twice, conversations wrongly shown as answered, and tool loops
that held a person's chat after the app restarted."""

import json
from datetime import timedelta

import pytest
from django.utils import timezone

from ops import conf, desk, desk_chat, npc, suggest, suggest_leader
from ops.models import (AiCall, DeskChat, DeskChatTurn, Inject, LeaderSuggestion, Mail, Message, Notice,
                        NpcReply, Person, ReplySuggestion, Response, Team)
from ops.tests.test_desk import desk_client
from ops.tests.test_messenger_desk import F, say
from ops.tests.test_messenger_desk import setup as chat_setup
from ops.tests.test_npc import ANSWER, due_now, fake, make_npc, write_to  # noqa: F401, F811
from ops.tests.test_ops import participant


def desk_thread():
    return Mail.objects.filter(team=None, owner=None).first().thread


# --- an answer nobody writes ------------------------------------------------------------------------

def test_nothing_is_queued_while_simexos_ai_is_off(excon, fake):
    make_npc("instant")
    conf.put("ai_enabled", "0")
    write_to(participant("test", "Jo"))
    assert not NpcReply.objects.exists()
    st = desk.states([desk_thread()])[desk_thread()]
    assert st["section"] == desk.ATTENTION and st["npc"] is None


def test_an_overdue_answer_is_the_desks_and_fails_when_ai_is_off(excon, fake):
    make_npc("instant")
    write_to(participant("test", "Jo"))
    job = NpcReply.objects.get()
    th = desk_thread()
    assert desk.states([th])[th]["section"] == desk.LATER
    conf.put("ai_enabled", "0")  # switched off (or over its limit) before it was written
    NpcReply.objects.update(due_at=timezone.now() - npc.OVERDUE - timedelta(minutes=1))
    st = desk.states([th])[th]
    assert st["section"] == desk.ATTENTION and st["npc"]["overdue"] and th in desk.attention_threads()
    assert npc.tick() == 0
    job.refresh_from_db()
    assert job.status == "failed" and "switched off" in job.error
    assert Notice.objects.filter(key=f"npc:{job.id}:failed").exists()
    assert desk.states([th])[th]["section"] == desk.ATTENTION


def test_a_job_not_yet_overdue_waits_while_ai_is_off(excon, fake):
    make_npc("instant")
    write_to(participant("test", "Jo"))
    conf.put("ai_enabled", "0")
    due_now()
    npc.tick()
    assert NpcReply.objects.get().status == "queued"


# --- a chat turn that grows ---------------------------------------------------------------------------

def test_a_chat_turn_that_grows_is_written_again(excon, fake):
    chat_setup()
    conf.put("npc_scope", "all")
    make_npc()
    pa = participant("a", "Jane")
    rid = pa.post("/chat/new/", {"keys": ["p:gov-plaida"]}, **F).json()["id"]
    say(pa, rid, "Hi")
    npc.tick()  # drafted at once
    job = NpcReply.objects.get()
    assert job.body and npc.draft_current(job)
    say(pa, rid, "How many casualties in Plaida?")  # the same turn, longer
    assert "casualties" in Response.objects.get().text
    job.refresh_from_db()
    assert not npc.draft_current(job)
    due_now()
    npc.tick()
    npc.tick()
    job.refresh_from_db()
    assert job.status == "sent" and len(fake.calls) == 2
    assert "casualties" in json.dumps(fake.calls[-1]["messages"])
    assert Message.objects.filter(kind="chat", npc=True).count() == 1


def test_an_edited_chat_answer_is_held_when_the_turn_grows(excon, fake):
    chat_setup()
    conf.put("npc_scope", "all")
    make_npc()
    pa = participant("a", "Jane")
    rid = pa.post("/chat/new/", {"keys": ["p:gov-plaida"]}, **F).json()["id"]
    say(pa, rid, "Hi")
    npc.tick()
    job = npc.edit(NpcReply.objects.get(), "Hello Jane, a person wrote this.", "Anna Desk")
    say(pa, rid, "And the casualties?")
    job.refresh_from_db()
    assert job.status == "held" and "wrote again" in job.note and job.body.startswith("Hello Jane")


# --- one open answer per conversation -----------------------------------------------------------------

def test_a_new_message_supersedes_the_held_answer(excon, fake):
    make_npc("instant", auto_send=False)
    pa = participant("test", "Jo")
    first = write_to(pa)
    due_now()
    npc.tick()
    npc.tick()
    old = NpcReply.objects.get()
    assert old.status == "held"
    write_to(pa, "Re: Roads", "Hello? Urgent.", parent=Mail.objects.get(pk=first.mail_id))
    old.refresh_from_db()
    new = NpcReply.objects.exclude(pk=old.pk).get()
    assert old.status == "skipped" and "Superseded" in old.note and new.status == "queued"
    npc.tick()
    new.refresh_from_db()
    npc.send_now(new, "", "Desk Dan")
    assert not NpcReply.objects.filter(status__in=npc.OPEN).exists() and desk.scheduled_threads() == []
    th = desk_thread()
    st = desk.states([th])[th]
    assert st["section"] == desk.REST and not st["waiting"]


# --- a person answers: the AI persona's own answer goes ---------------------------------------------

def test_excon_answering_on_the_replies_page_skips_the_ai_answer(excon, fake):
    make_npc("responsive")
    r = write_to(participant("test", "Jo"))
    excon.post(f"/replies/{r.id}/answer/", {"body": "ExCon answers by hand."})
    job = NpcReply.objects.get()
    assert job.status == "skipped" and "Replies page" in job.note
    NpcReply.objects.update(due_at=timezone.now() - timedelta(seconds=1))
    npc.tick()
    npc.tick()
    assert list(Message.objects.filter(kind="reply").values_list("npc", flat=True)) == [False]


def test_skip_ai_takes_an_answer_being_written(excon, fake):
    p = make_npc("responsive")
    r = write_to(participant("test", "Jo"))
    NpcReply.objects.update(status="writing")
    assert desk.skip_ai(r, p.sender, "Anna Desk") == 1
    job = NpcReply.objects.get()
    assert job.status == "skipped"
    npc.draft(job.pk)  # the model's answer arriving late changes nothing
    job.refresh_from_db()
    assert job.status == "skipped" and not job.body


# --- the worker ------------------------------------------------------------------------------------

def test_one_answers_crash_does_not_stop_the_pass(excon, fake, monkeypatch):
    make_npc("responsive")
    pa = participant("test", "Jo")
    write_to(pa)
    write_to(pa, "Fuel", "Is there fuel?")
    bad, good = NpcReply.objects.order_by("due_at")
    gone = npc._gone
    monkeypatch.setattr(npc, "_gone", lambda job: 1 / 0 if job.pk == bad.pk else gone(job))
    npc.tick()
    bad.refresh_from_db()
    good.refresh_from_db()
    assert good.body and bad.status == "queued" and "ZeroDivisionError" in bad.error and bad.attempts == 1
    for _ in range(npc.MAX_ATTEMPTS):
        NpcReply.objects.filter(pk=bad.pk).update(updated_at=timezone.now() - npc.RETRY_AFTER * 2)
        npc.tick()
    bad.refresh_from_db()
    assert bad.status == "failed" and bad.attempts == npc.MAX_ATTEMPTS
    assert Notice.objects.filter(key=f"npc:{bad.id}:failed").exists()


def test_send_now_that_crashes_fails_the_job(excon, fake, monkeypatch):
    make_npc("responsive")
    write_to(participant("test", "Jo"))
    npc.tick()
    job = NpcReply.objects.get()

    def boom(*a, **kw):
        raise RuntimeError("no connection")
    monkeypatch.setattr(npc.delivery, "answer", boom)
    with pytest.raises(npc.JobError):
        npc.send_now(job, "", "Anna Desk")
    job.refresh_from_db()
    assert job.status == "failed" and "no connection" in job.error
    monkeypatch.undo()
    npc.send_now(job, "", "Anna Desk")  # tried again: it goes
    job.refresh_from_db()
    assert job.status == "sent" and job.message.status == "sent"


def test_send_now_is_refused_while_sending_is_paused(excon, fake):
    make_npc("responsive")
    write_to(participant("test", "Jo"))
    npc.tick()
    job = NpcReply.objects.get()
    conf.put("paused", "1")
    with pytest.raises(npc.JobError, match="paused"):
        npc.send_now(job, "", "Anna Desk")
    job.refresh_from_db()
    assert job.status == "queued" and not Message.objects.filter(npc=True).exists()


def test_a_message_arriving_while_the_answer_goes_gets_its_own(excon, fake, monkeypatch):
    make_npc("instant")
    pa = participant("test", "Jo")
    first = write_to(pa)
    npc.tick()
    job = NpcReply.objects.get()
    answer = npc.delivery.answer
    later = []

    def slow(response, body, **kw):  # the team writes again while the answer is on its way
        later.append(write_to(pa, "Re: Roads", "One more thing.", parent=Mail.objects.get(pk=first.mail_id)))
        return answer(response, body, **kw)
    monkeypatch.setattr(npc.delivery, "answer", slow)
    due_now()
    npc.tick()
    job.refresh_from_db()
    assert job.status == "sent" and job.response_id == first.id
    new = NpcReply.objects.exclude(pk=job.pk).get()
    assert new.status == "queued" and new.response_id == later[0].id


# --- what the persona knows: only the injects that team has -----------------------------------------

def test_an_ai_persona_knows_only_the_injects_its_team_has(excon, fake):
    make_npc("instant")
    a, b = Team.objects.get(code="a"), Team.objects.get(code="b")
    for n, (mel, team) in enumerate([("1-01", a), ("1-02", b)]):
        inj = Inject.objects.create(mel_id=mel, seq=n, subject=f"Subject {mel}", body=f"Body of {mel}", status="sent",
                                    sent_at=timezone.now())
        Message.objects.create(inject=inj, kind="live", status="sent", team=team, idem_key=f"t-{mel}",
                               from_addr="x@example.org", sent_at=timezone.now())
    assert "Body of 1-01" in npc.sent_injects_block([a]) and "Body of 1-02" not in npc.sent_injects_block([a])
    assert "Body of 1-02" in npc.sent_injects_block([b]) and "Body of 1-01" not in npc.sent_injects_block([b])
    assert "(none yet)" in npc.sent_injects_block([a, b])  # persona mail with both in copy: what both have
    both = npc.sent_injects_block()  # the sandbox: no team
    assert "Body of 1-01" in both and "Body of 1-02" in both


# --- the desk's sections ---------------------------------------------------------------------------

def test_a_follow_up_does_not_answer_a_waiting_team(excon, fake):
    conf.put("npc_enabled", "0")
    r = write_to(participant("test", "Jo"))
    box = Mail.objects.get(team=None, owner=None, folder="inbox")
    th = box.thread
    assert desk.states([th])[th]["waiting"]
    for kind in ("followup", "live"):
        m = Message.objects.create(kind=kind, status="sent", team=r.team, idem_key=f"t-{kind}", from_addr="x@example.org")
        Mail.objects.create(team=None, owner=None, folder="sent", thread=th, desk_team=r.team, message=m,
                            persona="gov-plaida", subject="More", body="An update.", from_addr="x@example.org")
        assert desk.states([th])[th]["waiting"], kind
    m = Message.objects.create(kind="reply", status="sent", team=r.team, idem_key="t-reply", from_addr="x@example.org")
    Mail.objects.create(team=None, owner=None, folder="sent", thread=th, desk_team=r.team, message=m,
                        persona="gov-plaida", subject="Re", body="The answer.", from_addr="x@example.org")
    assert not desk.states([th])[th]["waiting"]


# --- tool loops that died ------------------------------------------------------------------------------

def test_a_dead_suggestion_expires_after_one_silent_round(excon, fake):
    r = write_to(participant("test", "Jo"))
    old = timezone.now() - suggest.IDLE - timedelta(minutes=1)
    dead = ReplySuggestion.objects.create(response=r, created_at=old)
    alive = ReplySuggestion.objects.create(response=r, created_at=old)
    AiCall.objects.create(purpose="suggest", ref=f"s{alive.id}", at=timezone.now() - timedelta(minutes=1))
    young = ReplySuggestion.objects.create(response=r)
    assert suggest.expire() == 1
    assert [ReplySuggestion.objects.get(pk=x.pk).status for x in (dead, alive, young)] == ["failed", "running", "running"]
    # However busy it looks, none runs past STALE.
    ReplySuggestion.objects.filter(pk=alive.pk).update(created_at=timezone.now() - suggest.STALE - timedelta(minutes=1))
    assert suggest.expire() == 1

    lead = Person.objects.create(name="Lea Leader", role="tl", team=r.team)
    ls = LeaderSuggestion.objects.create(team=r.team, leader=lead, thread="t", created_at=old)
    assert suggest_leader.expire() == 1
    ls.refresh_from_db()
    assert ls.status == "failed"


def test_asking_again_gives_up_ones_own_running_suggestion(excon, fake):
    r = write_to(participant("test", "Jo"))
    mine = ReplySuggestion.objects.create(response=r, user="Anna Desk")
    theirs = ReplySuggestion.objects.create(response=r, user="Ben Desk")
    assert suggest.supersede(r, "Anna Desk") == theirs
    mine.refresh_from_db()
    theirs.refresh_from_db()
    assert mine.status == "failed" and "asked again" in mine.error and theirs.status == "running"
    assert suggest.supersede(r, "Ben Desk") is None


def test_a_stuck_chat_question_does_not_block_the_next(excon, fake):
    d = desk_client()
    user = d.person.user
    chat = DeskChat.objects.create(user=user)
    stuck = DeskChatTurn.objects.create(chat=chat, question="?", created_at=timezone.now() - timedelta(minutes=5))
    assert desk_chat.supersede(user) is None
    stuck.refresh_from_db()
    assert stuck.status == "failed" and "another question" in stuck.error
    fresh = DeskChatTurn.objects.create(chat=chat, question="?")  # asked a moment ago: the next one waits
    assert desk_chat.supersede(user) == fresh
    old = DeskChatTurn.objects.create(chat=chat, question="?", created_at=timezone.now() - suggest.IDLE - timedelta(minutes=1))
    assert desk_chat.expire() == 1
    old.refresh_from_db()
    assert old.status == "failed"


# --- Suggest a reply: what went to a team leader only -------------------------------------------------

def test_mail_to_a_team_leader_is_not_something_the_team_has(excon, fake):
    r = write_to(participant("test", "Jo"))
    lead = Person.objects.create(name="Lea Leader", role="tl", team=r.team)
    m = Message.objects.create(kind="desk", status="sent", team=r.team, inbox_owner=lead, idem_key="t-tl",
                               from_addr="x@example.org")
    to_lead = Mail.objects.create(team=None, owner=None, folder="sent", thread="tl1", desk_team=r.team, message=m,
                                  persona="gov-plaida", subject="For you only", body="The minister resigns at noon.",
                                  from_addr="x@example.org")
    m2 = Message.objects.create(kind="desk", status="sent", team=r.team, idem_key="t-team", from_addr="x@example.org")
    to_team = Mail.objects.create(team=None, owner=None, folder="sent", thread="tm1", desk_team=r.team, message=m2,
                                  persona="gov-plaida", subject="To the team", body="The airport is open.",
                                  from_addr="x@example.org")
    tl = suggest.Timeline(r.team)
    assert tl.mail(to_lead.id)[0] == "not_given" and "team leader" in tl.mail(to_lead.id)[1]
    assert tl.mail(to_team.id)[0] == "known"
    block = suggest.mail_block(r)
    line = next(x for x in block.splitlines() if f"mail:{to_lead.id} " in x)
    assert "team leader ONLY" in line
    assert "team leader ONLY" not in next(x for x in block.splitlines() if f"mail:{to_team.id} " in x)
