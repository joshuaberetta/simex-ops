"""Regression tests of the AI pipeline and reports review (December 2026): readings that ran again
on every pass or were thrown away, reports' figures and what goes into them, the spending cap on
the long calls, untrusted files, the scheduler's ticks and the personas' memories."""

import time
from types import SimpleNamespace as NS

import pytest
from django.utils import timezone

from ops import ai, ai_docs, cal_seed, conf, days, desk, desk_ai, docscan, file_text, memory, report
from ops.management.commands import run_scheduler
from ops.models import (AiCall, DeskConversation, DocumentAnalysis, DriveVersion, ExerciseDay, ExerciseReport, FileText,
                        Inject, LoginEvent, Mail, MailAttachment, Message, Person, PersonaMemory, Report, Team)
from ops.tests.test_ai import FakeClient, a_reply
from ops.tests.test_desk import setup, team_writes
from ops.tests.test_desk_queue import triage_answer
from ops.tests.test_drive import up
from ops.tests.test_memory import remember
from ops.tests.test_ops import deliver_now, participant
from ops.tests.test_report import on


# --- readings that ran again and again --------------------------------------------------------------

def test_desk_triage_does_not_read_again_for_persona_mail(excon):
    setup(excon)
    deliver_now("3-13")
    ta = Team.objects.get(code="a")
    got, _ = team_writes(participant("a"), ta, "Where is the convoy?")
    c = FakeClient(triage_answer("reply"))
    ai.set_client(c)
    conf.put("ai_enabled", "1")
    conf.put("desk_triage", "1")
    assert desk_ai.tick(5) == 1 and desk_ai.tick(5) == 0
    # a persona's mail to another persona lands in the same desk conversation (desk._persona_mail)
    m = Message.objects.create(kind=desk.PERSONA_KIND, channel="inapp", target="x", idem_key="pp-x", subject="s",
                               persona="donotreply", thread=got.thread, status="sent")
    Mail.objects.create(team=None, owner=None, folder="inbox", thread=got.thread, persona="donotreply", subject="s",
                        body="b", message=m, recipients={"from": "p:donotreply", "to": ["p:donotreply"]})
    assert [desk_ai.tick(5) for _ in range(3)] == [0, 0, 0]  # the team still waits: read once, not on every pass
    assert DeskConversation.objects.get(thread=got.thread).ai_status == "done"


def test_prune_keeps_the_readings_of_drive_files(excon):
    setup(excon)
    conf.put("drive_enabled", "1")
    up(participant("a"))
    assert DriveVersion.objects.count() == 1
    conf.put("ai_enabled", "1")
    ai_docs.discover()
    DocumentAnalysis.objects.update(status="done")
    ai_docs.prune(Team.objects.get(code="a"))  # a withdrawn delivery, members' mailboxes cleared
    ai_docs.prune()
    assert DocumentAnalysis.objects.filter(status="done").count() == 1
    DriveVersion.objects.all().delete()
    ai_docs.prune()
    assert not DocumentAnalysis.objects.exists()  # the file gone from the Drive too: its reading goes


# --- reports: what counts for a team -------------------------------------------------------------------

def test_one_email_to_some_teams_is_not_every_teams(excon):
    r = a_reply(excon)
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    inj = Inject.objects.exclude(pk=r.inject_id).first()
    inj.delivery, inj.team_ids = "all_bcc", [ta.id]
    inj.save()
    m = Message.objects.create(kind="live", channel="email", inject=inj, target="all participants (Bcc)", idem_key="bcc-1",
                               subject="Only A", persona="donotreply", status="sent", sent_at=timezone.now())
    one = Message.objects.create(kind="live", channel="email", inject=inj, target="someone", idem_key="one-1", subject="x",
                                 persona="donotreply", status="sent", sent_at=timezone.now(),
                                 person=Person.objects.create(name="No Team", role="member"))
    qs = Message.objects.filter(pk__in=[m.id, one.id])
    assert list(report._to_team(qs, ta)) == [m] and not report._to_team(qs, tb).exists()
    inj.team_ids = None  # for every team: each team's
    inj.save()
    assert list(report._to_team(qs, tb)) == [m]
    inj.delivery = "custom"  # only the addresses below: nobody's
    inj.save()
    assert not report._to_team(qs, ta).exists()
    assert report.reaches(Inject(delivery="all_bcc", team_ids=[ta.id]), ta) and not report.reaches(
        Inject(delivery="all_bcc", team_ids=[ta.id]), tb)
    assert excon.get("/replies/").status_code == 200  # the grid uses the same rule


def test_withdrawn_followup_and_answer_stay_out_of_the_team_report(excon):
    r = a_reply(excon)
    for i, (kind, status) in enumerate([("followup", "withdrawn"), ("followup", "sent"), ("reply", "withdrawn"),
                                        ("reply", "pending")]):
        Message.objects.create(kind=kind, channel="inapp", inject=r.inject, team=r.team, target="t", idem_key=f"w{i}",
                               subject=f"{kind} {status}", body=f"BODY {kind} {status}", persona=r.persona, status=status,
                               sent_at=timezone.now(), response=r if kind == "reply" else None)
    text = report.team_traffic(r.team, "live")
    assert "BODY followup sent" in text
    assert "followup withdrawn" not in text and "reply withdrawn" not in text and "reply pending" not in text


def test_an_inject_to_each_member_is_one_message_to_the_team(excon):
    r = a_reply(excon)
    inj = r.inject
    for i in range(3):
        Message.objects.create(kind="live", channel="inapp", inject=inj, team=r.team, target=f"m{i}", idem_key=f"each{i}",
                               subject="Each", persona="cnn", status="sent", sent_at=timezone.now())
    from ops.views_excon import reply_grid
    f = report.team_figures(r.team, "live", reply_grid("live"))
    assert {p["persona"]: p["wrote_to_team"] for p in f["personas"]}[report.persona_name("cnn")] == 1


# --- the cap on the long calls ---------------------------------------------------------------------------

def test_reports_are_not_compiled_past_the_cap_or_twice(excon):
    a_reply(excon)
    fake = on()
    conf.put("ai_daily_usd", "0")
    r = excon.post("/reports/compile/", {"kind": "live"}, follow=True)
    assert b"spending cap is reached" in r.content and not ExerciseReport.objects.exists() and not fake.calls
    conf.put("ai_daily_usd", "50")
    excon.post("/reports/compile/", {"kind": "live"})
    ex = ExerciseReport.objects.get()
    rep = ex.reports.exclude(team=None).first()
    assert rep.status == "done"
    Report.objects.filter(pk=rep.pk).update(status="running", updated_at=timezone.now())  # still being written
    r = excon.post("/reports/compile/", {"kind": "live"})
    assert r.url == f"/reports/{ex.id}/" and ExerciseReport.objects.count() == 1
    Report.objects.filter(pk=rep.pk).update(status="done")
    conf.put("ai_daily_usd", "0")
    n = len(fake.calls)
    r = excon.post(f"/reports/part/{rep.id}/rewrite/", follow=True)
    assert b"spending cap is reached" in r.content and len(fake.calls) == n


def test_day_report_and_meeting_finder_stop_at_the_cap(excon, monkeypatch):
    a_reply(excon)
    fake = on()
    monkeypatch.setattr(days, "RUN_INLINE", True)
    day = ExerciseDay.objects.create(date=timezone.localdate(), start="08:00", end="18:00")
    conf.put("ai_daily_usd", "0")
    r = excon.post(f"/days/{day.id}/act/", {"op": "write"}, follow=True)
    assert b"spending cap is reached" in r.content and not day.reports.exists() and not fake.calls
    with pytest.raises(ai.AiError, match="cap"):
        cal_seed.start("undac")
    assert not fake.calls


# --- prices, and what a stream that never finished cost ---------------------------------------------------

def test_the_current_models_have_their_own_prices():
    u = NS(input_tokens=1_000_000, output_tokens=1_000_000)
    assert ai.cost("claude-sonnet-5-6", u) == 12.0 and ai.cost("claude-opus-5-6", u) == 24.0
    assert ai.cost("us.anthropic.claude-sonnet-5-6-v1:0", u) == 12.0


def test_a_stopped_stream_is_still_counted(excon):
    class Stop(BaseException):
        pass

    class Stream:
        current_message_snapshot = NS(model="claude-sonnet-5-5", usage=NS(input_tokens=100_000, output_tokens=1))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        @property
        def text_stream(self):
            yield "x" * 3000

        def get_final_message(self):
            raise AssertionError("never reached")

    ai.set_client(NS(messages=NS(stream=lambda **kw: Stream(), create=None), beta=NS(messages=NS(stream=lambda **kw: Stream()))))

    def on_text(_t):
        raise Stop()
    with pytest.raises(Stop):
        ai.tool_stream({"model": "claude-sonnet-5-5", "max_tokens": 10, "messages": []}, "assistant", "t1", on_text)
    row = AiCall.objects.get(purpose="assistant")
    assert not row.ok and row.input_tokens == 100_000 and row.output_tokens == 1000 and float(row.cost_usd) > 0.2
    assert ai.spent_today() > 0.2


# --- untrusted files -----------------------------------------------------------------------------------

def test_html_is_stripped_in_one_pass():
    assert docscan.strip_html("a<script>x<y</script>b<style type='a'>p{}</STYLE >c<p>d</p>") == "a b c d "
    assert docscan.strip_html("<scripted>keep</scripted> 1 < 2") == " keep  1 < 2"
    assert docscan.strip_html("<script>never closed <b>bold</b>") == " never closed  bold "
    t = time.monotonic()
    for bad in ("<script " * 40_000, "<" * 240_000, "<style><script>" * 20_000, "</script" * 30_000):
        docscan.strip_html(bad)
    assert docscan.read("x.html", "text/html", ("<script " * 30_000).encode()).kind in ("text", "none")
    assert time.monotonic() - t < 3  # the regular expression took 39 s on the first of these


def test_a_file_is_marked_before_it_is_read(excon, monkeypatch):
    setup(excon)
    deliver_now("3-13")
    mail = Mail.objects.filter(folder="inbox").first()
    MailAttachment.objects.create(mail=mail, filename="a.txt", content_type="text/plain", size=5, data=b"hello")

    def dies(*a):
        raise SystemExit("the worker is killed while reading")  # as an out-of-memory kill would
    monkeypatch.setattr(file_text, "extract", dies)
    with pytest.raises(SystemExit):
        file_text.tick(force=True)
    row = FileText.objects.get()
    assert row.status == "failed" and row.note == file_text.UNFINISHED
    monkeypatch.undo()
    assert file_text.tick(force=True) == 0  # not read again at every start


# --- the scheduler's ticks -----------------------------------------------------------------------------

def test_scheduler_ticks_are_one_list_and_one_failing_never_stops_the_rest(monkeypatch):
    ran = []

    def bad():
        raise RuntimeError("boom")
    assert run_scheduler.run((("a", lambda: ran.append("a")), ("bad", bad), ("c", lambda: ran.append("c") or 2))) == 2
    assert ran == ["a", "c"]
    main = [fn for _n, fn in run_scheduler.MAIN_TICKS]
    files = [n for n, _fn in run_scheduler.file_ticks()]
    assert file_text.tick not in main  # reading files never holds up a delivery
    assert files == ["file text", "blob migrate", "blob sweep"]
    # --once runs every list, the loop's own
    called = []
    monkeypatch.setattr(run_scheduler, "run", lambda ticks: called.extend(n for n, _ in ticks))
    run_scheduler.Command().handle(once=True, no_ai=False, demo=False)
    assert called == [n for n, _ in run_scheduler.MAIN_TICKS] + files + ["AI persona", "AI"]
    # a loop survives its ticks and stops when told
    monkeypatch.undo()
    stop = {"now": False}

    def last():
        stop["now"] = True
        raise RuntimeError("boom")
    run_scheduler.loop(stop, (("last", last),), 0)


def test_blob_steps_run_at_once_with_once_and_later_in_the_loop(monkeypatch):
    did = []
    monkeypatch.setattr(run_scheduler.blobstore, "enabled", lambda: True)
    monkeypatch.setattr(run_scheduler.blobstore, "migrate", lambda **kw: (did.append("migrate") or 0, 0))
    monkeypatch.setattr(run_scheduler.blobstore, "sweep", lambda **kw: did.append("sweep") or 0)
    b = run_scheduler.Blobs()
    b.migrate(), b.migrate(), b.sweep()
    assert did == ["migrate"]  # nothing left to move: not asked again; the first sweep hours after a start
    b = run_scheduler.Blobs(once=True)
    b.sweep()
    assert did == ["migrate", "sweep"]


# --- persona memories ----------------------------------------------------------------------------------

@pytest.fixture
def mem_on():
    c = FakeClient(remember)
    ai.set_client(c)
    conf.put("ai_enabled", "1")
    return c


def _memory(excon):
    setup(excon)
    deliver_now("3-13")
    ta = Team.objects.get(code="a")
    _got, r = team_writes(participant("a", "Jane Doe"), ta, "Is the N1 road open?")
    return ta, r


def _said(team, persona, n, **kw):
    return [Message.objects.create(**{"kind": "desk", "channel": "inapp", "team": team, "target": "t", "idem_key": f"s{n}-{i}",
                                      "subject": "Road", "body": "The N1 is closed.", "persona": persona, "status": "sent",
                                      "sent_at": timezone.now(), **kw}) for i in range(3)]


def test_memory_reads_what_the_team_got_once(excon, mem_on):
    ta, r = _memory(excon)
    leader = Person.objects.create(name="Lea Der", role="tl", team=ta)
    _said(ta, r.persona, "each")  # one message, a copy per member
    _said(ta, r.persona, "tl", body="For the leader only.", inbox_owner=leader)  # to the leader's own mailbox
    mem = PersonaMemory(team=ta, persona=r.persona.lower())
    got = [x for x in memory.items(mem, since=False) if x[1] == "persona"]
    assert [x[4] for x in got].count("The N1 is closed.") == 1 and not any("leader only" in x[4] for x in got)
    # only a leader's copy is new: nothing to update
    assert memory.tick(5) == 1 and memory.discover() == []
    _said(ta, r.persona, "tl2", body="Again for the leader.", inbox_owner=leader)
    assert memory.discover() == []


def test_a_failed_memory_update_loses_nothing_and_backs_off(excon):
    ta, r = _memory(excon)
    conf.put("ai_enabled", "1")

    def broken(kw):
        raise RuntimeError("the model is down")
    ai.set_client(FakeClient(broken))
    assert memory.tick(5) == 1
    mem = PersonaMemory.objects.get(team=ta)
    assert mem.status == "failed" and mem.attempts == 1 and (mem.upto_response, mem.upto_message) == (0, 0)
    assert memory.discover() == [] and memory.tick(5) == 0  # not on every pass
    PersonaMemory.objects.filter(pk=mem.pk).update(updated_at=timezone.now() - memory.retry_after(1))
    ai.set_client(FakeClient(remember))
    assert memory.tick(5) == 1
    mem.refresh_from_db()
    assert mem.status == "done" and mem.attempts == 0 and mem.upto_response == r.id and mem.told
    assert memory.retry_after(1) < memory.retry_after(3) <= memory.retry_after(50)


def test_forget_starts_again_from_the_next_message(excon, mem_on):
    ta, r = _memory(excon)
    memory.tick(5)
    mem = PersonaMemory.objects.get(team=ta)
    assert mem.told
    excon.post("/memories/", {"id": mem.id, "act": "forget"})
    mem.refresh_from_db()  # kept, emptied, and read up to now
    assert not mem.told and not mem.summary and mem.upto_response == r.id and memory.block(ta, r.persona) == ""
    n = len(mem_on.calls)
    assert memory.tick(5) == 0 and len(mem_on.calls) == n  # the history is not read again
    team_writes(participant("a", "John Roe"), ta, "And the N2?")
    assert memory.tick(5) == 1
    assert "And the N2?" in mem_on.calls[-1]["messages"][0]["content"][0]["text"]
    assert "Is the N1 road open?" not in mem_on.calls[-1]["messages"][0]["content"][0]["text"].split("THE NEW MESSAGES")[1]


# --- the day's figures ---------------------------------------------------------------------------------

def test_switching_logins_is_not_a_sign_in(excon):
    setup(excon)
    ta = Team.objects.get(code="a")
    pa = participant("a", "Jane Doe")
    LoginEvent.objects.all().delete()
    LoginEvent.objects.create(person=pa.person, kind="signin", method="switch")
    now = timezone.now()
    s, e = now - timezone.timedelta(hours=1), now + timezone.timedelta(hours=1)
    assert days.team_figures(ta, s, e)["members_signed_in"] == 0
    LoginEvent.objects.create(person=pa.person, kind="signin", method="password")
    assert days.team_figures(ta, s, e)["members_signed_in"] == 1
