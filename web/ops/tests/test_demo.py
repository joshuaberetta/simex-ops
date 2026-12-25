"""The public demo (ops/demo/, web/docs/DEMO_PLAN.md), step 1: DEMO_MODE locks the app down to a
single exercise that sends nothing out; ops/threads.py carries the sandbox into threads.

The sandboxes themselves are Postgres schemas: their tests are in test_demo_pg.py. Here, on
SQLite, the sandbox layer is stubbed (demo.current set, no search_path)."""

import re
from pathlib import Path

import pytest
from django.test import override_settings
from django.urls import URLPattern, URLResolver, get_resolver

from ops import conf, demo, mailer, threads
from ops.demo import guard

OPS = Path(__file__).resolve().parent.parent
demo_on = override_settings(DEMO_MODE=True)

from .conftest import sqlite_only  # noqa: E402


def _routes(patterns=None, prefix=""):
    for p in get_resolver().url_patterns if patterns is None else patterns:
        if isinstance(p, URLResolver):
            yield from _routes(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern), p.callback


def _url(route):
    route = re.sub(r"<int:\w+>", "1", re.sub(r"<(?:str|slug|path):\w+>", "x", route))
    return "/" + route.lstrip("^").rstrip("$")


# --- nothing leaves the box ---------------------------------------------------------------------

class _Resend(mailer.LogMailer):
    name = "resend"


def test_the_demo_never_hands_out_a_real_mailer():
    mailer.set_mailer(_Resend())
    assert mailer.get().name == "resend"  # outside the demo: as configured
    with demo_on:
        assert mailer.get().name == "log"
        mailer.get().send({"to": ["x@example.org"]}, "k")  # recorded, not sent
        assert not mailer._mailer.sent


@demo_on
def test_resend_refuses_in_the_demo_whatever_is_configured():
    with pytest.raises(mailer.SendError):
        mailer.ResendMailer("re_key").send({"to": ["x@example.org"]}, "k")


@demo_on
def test_no_web_fetches_in_the_demo():
    from ops import web_media
    with pytest.raises(web_media.FetchError):
        web_media.fetch("https://example.org/a.png")


# --- the locked settings ------------------------------------------------------------------------

def test_the_demo_holds_its_settings():
    conf.put("channel_mode", "email")
    conf.put("live_armed", "0")
    with demo_on:
        assert conf.get("channel_mode") == "inapp" and conf.get("live_armed") == "1" and conf.get("paused") == "0"
        assert conf.get_all()["channel_mode"] == "inapp"
        conf.put("channel_mode", "email")  # left as it is
        conf.put("paused", "1")
        assert conf.get("paused") == "0" and conf.get("max_upload_mb") == "2"
        conf.put("footer", "made-up")  # the rest change as usual
        assert conf.get("footer") == "made-up"
    assert conf.get("channel_mode") == "email" and conf.get("live_armed") == "0"  # never written
    assert conf.get("paused") == "0"


def test_locked_keys_are_settings():
    assert set(guard.locked()) <= set(conf.DEFAULTS)


# --- the views refused --------------------------------------------------------------------------

def test_every_refused_view_exists():
    names = {guard.view_name(cb) for _, cb in _routes()}
    assert set(guard.VIEWS) <= names, set(guard.VIEWS) - names


@sqlite_only
def test_refused_views_are_404_in_the_demo(excon):
    routes = [(r, cb) for r, cb in _routes() if guard.view_name(cb) in guard.VIEWS]
    assert len(routes) >= len(guard.VIEWS)
    with demo_on:
        for route, _ in routes:
            url = _url(route)
            assert excon.get(url).status_code == 404, url
            assert excon.post(url).status_code == 404, url
    # outside the demo they are there (a GET may be refused for its method, but not a 404)
    assert excon.post("/settings/backup/").status_code != 404


@sqlite_only
def test_refused_paths_are_404_in_the_demo(excon):
    with demo_on:
        for url in ("/admin/", "/admin/login/", "/oauth/register", "/.well-known/oauth-authorization-server",
                    "/.well-known/openid-configuration", "/mcp/"):
            assert excon.get(url).status_code == 404, url
    assert excon.get("/admin/").status_code != 404


@sqlite_only
def test_demo_hides_what_it_refuses(excon):
    page = excon.get("/settings/").content.decode()
    assert "/settings/afresh/" in page and "/settings/backup/" in page and "/settings/pause/" in page
    with demo_on:
        page = excon.get("/settings/").content.decode()
        for gone in ("/settings/afresh/", "/settings/new-exercise/", "/settings/backup/", "/settings/restore/",
                     "/settings/dump/", "/settings/channel/", "/settings/arm/", "/settings/pause/"):
            assert gone not in page, gone
        assert 'name="ai_daily_usd"' in page  # shown, read-only
        people = excon.get("/people/").content.decode()
        assert "/people/logins/email/" not in people
        assert 'href="/recordings/"' not in page


@sqlite_only
def test_the_rest_works_in_the_demo(excon):
    with demo_on:
        for url in ("/injects/", "/settings/", "/people/", "/dashboard/", "/inboxes/", "/npcs/", "/log/", "/compose/"):
            assert excon.get(url).status_code == 200, url


# --- threads ------------------------------------------------------------------------------------

def test_no_thread_is_started_but_through_ops_threads():
    allowed = {OPS / "threads.py", OPS / "management" / "commands" / "run_scheduler.py",
               OPS / "demo" / "worker.py"}  # the scheduler's own loops
    found = [str(p.relative_to(OPS)) for p in OPS.rglob("*.py")
             if "tests" not in p.parts and p not in allowed and "threading.Thread(" in p.read_text()]
    assert not found, f"start threads with ops.threads.start (or bound for a pool): {found}"


def test_a_thread_runs_in_the_sandbox_that_started_it():
    seen = []
    token = demo.current.set("abcd1234")
    try:
        threads.start(lambda: seen.append(demo.current.get()), close_db=False).join()
        job = threads.bound(lambda: seen.append(demo.current.get()))
    finally:
        demo.current.reset(token)
    threads.start(job, close_db=False).join()  # run later, elsewhere: still the sandbox that bound it
    threads.start(lambda: seen.append(demo.current.get()), close_db=False).join()
    assert seen == ["abcd1234", "abcd1234", None]


def test_a_thread_started_while_a_template_is_built_runs_in_it():
    seen = []
    with demo.in_schema("demo_tpl_abc123"):
        job = threads.bound(lambda: seen.append(demo.search_path()))
    threads.start(job, close_db=False).join()
    threads.start(lambda: seen.append(demo.search_path()), close_db=False).join()
    assert seen == ["demo_tpl_abc123", "public"]


def test_the_seed_pushes_nothing_with_or_without_a_key(settings):
    """The template is built in push.quiet(): with a VAPID key the seed's chat pushes would add
    RoomState rows, and ai.json's fingerprint (made without one) would no longer match."""
    from ops import push
    settings.VAPID_PRIVATE_KEY = "a-key"
    try:
        push.set_sender(lambda info, data: 201)
        assert push.sending()
        with push.quiet():
            assert not push.sending()
        assert push.sending()
    finally:
        push.set_sender(None)


def test_sandbox_ids_are_checked_before_they_name_a_schema():
    assert demo.schema("abcd1234") == "sbx_abcd1234"
    for bad in ("", "x", "ABCD1234", "abcd1234; drop", "abcd-1234", None):
        with pytest.raises(ValueError):
            demo.schema(bad)


def test_cookie_names_come_from_settings():
    from django.conf import settings
    from ops import accounts, views_inbox
    assert accounts.COOKIE == settings.LOGINS_COOKIE == settings.COOKIE_PREFIX + "simex_logins"
    assert views_inbox.SIGNED_OUT == settings.SIGNED_OUT_COOKIE
    assert settings.SESSION_COOKIE_NAME.startswith(settings.COOKIE_PREFIX)


# --- moving an exercise in time (ops/demo/rebase.py) --------------------------------------------

def test_rebase_moves_every_real_time():
    import datetime as dt
    from datetime import timedelta
    from django.utils import timezone
    from ops.demo import rebase
    from ops.models import ExerciseDay, Inject, Mail, Setting, Team
    t = timezone.now()
    inj = Inject.objects.create(mel_id="R1", send_at=t, status="scheduled", scenario_dt="2031-10-14T15:00")
    mail = Mail.objects.create(team=Team.objects.get(code="a"), subject="x", created_at=t, sim_at=t)
    for d in (1, 2):
        ExerciseDay.objects.create(date=dt.date(2030, 1, d), start=dt.time(8), end=dt.time(17))
    Setting.objects.create(key="sim_anchor_real", value=t.isoformat())
    Setting.objects.create(key="sim_anchor", value="2031-10-14T15:00:00")
    rebase.shift(timedelta(days=1, hours=2), days=1)
    inj.refresh_from_db(); mail.refresh_from_db()
    assert inj.send_at == mail.created_at == t + timedelta(days=1, hours=2)
    assert mail.sim_at == t  # scenario time stays: the clock goes on from where the seed left it
    assert inj.scenario_dt == "2031-10-14T15:00"  # scenario text stays
    assert sorted(ExerciseDay.objects.values_list("date", flat=True)) == [dt.date(2030, 1, 2), dt.date(2030, 1, 3)]
    assert conf.get("sim_anchor_real") == (t + timedelta(days=1, hours=2)).isoformat()
    assert conf.get("sim_anchor") == "2031-10-14T15:00:00"


def test_rebase_covers_every_model_with_times():
    from django.apps import apps
    from ops.demo import rebase
    covered = {m for m, dts, _ in rebase.date_models() if dts}
    for model in apps.get_app_config("ops").get_models():
        if any(f.get_internal_type() == "DateTimeField" for f in model._meta.concrete_fields):
            assert model in covered, model


def test_every_time_setting_is_rebased_or_known_not_real():
    from ops.demo import rebase
    timelike = re.compile(r"(_at$|_real$|_days$|time|date|tick|^sim_|_minutes$|_lead$)")
    for key in conf.DEFAULTS:
        if timelike.search(key):
            assert key in rebase.SETTINGS or key in rebase.NOT_REAL, f"rebase.SETTINGS or NOT_REAL: {key}"


# --- SimexOS AI's limits in the demo (ops/demo/limits.py) ---------------------------------------

def _calls(n, purpose="summary", cost=0.0):
    from ops.models import AiCall
    AiCall.objects.bulk_create([AiCall(purpose=purpose, ref="x", model="m", cost_usd=cost) for _ in range(n)])


@override_settings(DEMO_MODE=True, DEMO_AI_CALLS=20)
@sqlite_only
def test_the_last_calls_are_kept_for_the_ai_personas():
    from ops import ai
    from ops.demo import limits
    assert ai.under_cap("summary") and ai.under_cap("npc") and limits.left() == 20
    _calls(10)
    assert ai.refused("summary") == ai.refused("assistant") == limits.USED  # the rest is the personas'
    assert ai.under_cap("npc")
    _calls(10, "npc")
    assert ai.refused("npc") == limits.USED and limits.left() == 0


@override_settings(DEMO_MODE=True, DEMO_AI_CALLS=60)
@sqlite_only
def test_one_feature_cant_eat_the_rest():
    from ops import ai
    from ops.demo import limits
    _calls(limits.CAPS["suggest"] - 1, "suggest_tl")
    _calls(1, "suggest")
    assert ai.refused("suggest") == ai.refused("suggest_tl") == limits.USED  # the desk's and the leaders' share one
    assert ai.under_cap("assistant") and ai.under_cap("chat") and ai.under_cap("reply")


@override_settings(DEMO_MODE=True, DEMO_AI_DAILY_USD=1)
def test_the_daily_cap_rests_the_ai():
    from ops import ai
    from ops.demo import limits
    _calls(2, cost=0.6)
    assert ai.refused("npc") == limits.RESTING


@override_settings(DEMO_MODE=True, DEMO_AI_CALLS=12)
@sqlite_only
def test_no_model_call_past_the_limits_whoever_calls():
    from ops import ai

    class NoModel:
        def __getattr__(self, name):
            raise AssertionError("called the model")

    ai.set_client(NoModel())
    _calls(2)
    with pytest.raises(ai.AiError, match="used up"):
        ai.call("summary", "x", "fast", "s", "c", {"type": "object"}, "low", 100)
    with pytest.raises(ai.AiError, match="used up"):
        ai.tool_create({"model": "m"}, "assistant", "x")
    ai.set_client(None)


@override_settings(DEMO_MODE=True, DEMO_AI_CALLS=20)
@sqlite_only
def test_what_the_ai_reads_by_itself_is_not_out_of_the_visitors_answers():
    """Each reply, grade and inject SimexOS AI reads in the background has a budget of its own:
    the bar's "AI answers left" goes down only for what the visitor asks for."""
    from ops import ai
    from ops.demo import limits
    _calls(30, "reply")
    _calls(15, "inject")
    assert limits.left() == 20 and ai.under_cap("assistant") and ai.under_cap("npc") and ai.under_cap("reply")
    _calls(limits.BACKGROUND_CALLS, "grade")
    assert ai.refused("reply") == limits.USED and ai.under_cap("assistant") and limits.left() == 20


@override_settings(DEMO_MODE=True, DEMO_AI_CALLS=60)
@sqlite_only
def test_the_assistant_answers_several_questions():
    """A question that looks things up is several model calls (DEMO_TOOL_TURNS): the cap leaves
    room for at least five of them."""
    from django.conf import settings as st
    from ops import ai
    from ops.demo import limits
    for group in ("assistant", "chat", "suggest"):
        assert limits.CAPS[group] >= 5 * st.DEMO_TOOL_TURNS
    _calls(4 * st.DEMO_TOOL_TURNS, "assistant")
    assert ai.under_cap("assistant")


@override_settings(DEMO_MODE=True)
@sqlite_only
def test_a_hand_sent_demo_inject_is_dated_by_the_clock():
    from datetime import timedelta
    from ops import simclock
    from ops.models import Inject, Mail, Message, Team
    conf.put("sim_enabled", "1"), conf.put("sim_follow", "0")
    simclock.set_clock(simclock.parse("2031-10-14T15:38"))
    team = Team.objects.get_or_create(code="a", defaults={"name": "Team A"})[0]
    inj = Inject.objects.create(mel_id="D1-30", subject="s", scenario_dt="2031-10-14T16:07", status="sent")
    msg = Message.objects.create(inject=inj, team=team, kind="live", status="sent", from_addr="x@y", text="t", idem_key="k1")
    m = Mail.objects.create(team=team, inject=inj, message=msg, subject="s")
    assert abs(m.sim_at - simclock.now()) < timedelta(minutes=1)
    inj.scenario_dt = "2031-10-14T15:00"  # sent late: its own time, as ever
    inj.save()
    late = Mail.objects.create(team=team, inject=inj, message=msg, subject="s")
    assert late.sim_at == simclock.parse("2031-10-14T15:00")


def test_outside_the_demo_only_the_spending_cap_counts():
    from ops import ai
    conf.put("ai_daily_usd", "5")
    _calls(500, "assistant")
    assert ai.under_cap("assistant") and ai.refused("npc") == ""


# --- what a visitor can put in (§8, §10) and the AI personas' rule (§6) --------------------------

@override_settings(DEMO_MODE=True)
@sqlite_only
def test_very_long_messages_are_refused(client):
    from ops.tests.test_ops import participant
    pa = participant("a")
    r = pa.post("/inbox/send/", {"to": "p:x", "subject": "s", "body": "x" * 20_001}, HTTP_X_REQUESTED_WITH="fetch")
    assert r.status_code == 400 and "20,000" in r.json()["error"]


@override_settings(DEMO_MODE=True, DEMO_MAX_UPLOAD_MB=1, DEMO_SANDBOX_MB=2, BLOB_STORE="db")
def test_files_are_capped_per_upload_and_per_sandbox():
    from django.core.exceptions import PermissionDenied
    from ops.models import Inject
    inj = Inject.objects.create(mel_id="F1")
    mb = 1024 * 1024
    with pytest.raises(PermissionDenied):
        inj.attachments.create(filename="big.pdf", data=b"x" * (mb + 1))
    inj.attachments.create(filename="a.pdf", data=b"x" * (mb - 10))
    inj.attachments.create(filename="b.pdf", data=b"x" * (mb - 10))
    with pytest.raises(PermissionDenied, match="in all"):
        inj.attachments.create(filename="c.pdf", data=b"x" * 100)


def test_the_ai_personas_stay_in_the_made_up_scenario_in_the_demo():
    from ops import ai
    assert ai.DEMO_PERSONA_RULE not in ai.system("npc")
    with demo_on:
        assert ai.system("npc").endswith(ai.DEMO_PERSONA_RULE)
        assert ai.DEMO_PERSONA_RULE not in ai.system("reply")
