"""The demo's sandboxes on Postgres (ops/demo/sandbox.py, middleware.py; DEMO_PLAN.md §13): a
template built, sandboxes copied from it, and nothing crossing between them. Skipped unless
DATABASE_URL is Postgres; run before each deploy of the demo:

    DATABASE_URL=postgres://... .venv/bin/python -m pytest -q ops/tests/test_demo_pg.py"""

import threading

import pytest
from django.conf import settings as dj_settings
from django.db import connection

pytestmark = [pytest.mark.skipif(not dj_settings.DATABASES["default"]["ENGINE"].endswith("postgresql"),
                                 reason="the demo's sandboxes are Postgres schemas"),
              pytest.mark.django_db(transaction=True)]


@pytest.fixture(scope="module")
def template(django_db_setup, django_db_blocker):
    from django.test import override_settings
    from ops.demo import registry, sandbox
    with django_db_blocker.unblock(), override_settings(DEMO_MODE=True):
        row = sandbox.build_template(out=lambda *a: None)
        yield row
        with connection.cursor() as c:
            for prefix in ("sbx_", "demo_tpl_"):
                for name in sandbox._schemas(prefix):
                    c.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
            c.execute("DROP TABLE IF EXISTS public.demo_sandbox, public.demo_template_version, public.demo_spend")
        del registry


@pytest.fixture
def demo(settings, template):
    settings.DEMO_MODE = True
    settings.CACHES = {k: {**v, "KEY_FUNCTION": "ops.demo.cache_key"} for k, v in settings.CACHES.items()}
    return template


def claimed(secret="s3cret"):
    from ops.demo import sandbox
    sandbox.build()
    return sandbox.claim(secret, "ip", 4)


def test_two_sandboxes_never_cross(demo):
    from django.core.cache import cache
    from ops import threads
    from ops.demo import use
    from ops.models import Mail, Team
    a, b = claimed(), claimed()
    assert a and b and a != b
    with use(a):
        n = Mail.objects.count()
        Mail.objects.create(team=Team.objects.get(code="a"), subject="Only in A")
        cache.set("who", "a")
        seen = []
        threads.start(lambda: seen.append(Mail.objects.filter(subject="Only in A").count())).join()
        assert seen == [1]  # a thread started in A works in A
    with use(b):
        assert Mail.objects.count() == n and not Mail.objects.filter(subject="Only in A").exists()
        assert cache.get("who") is None
        seen = []
        threads.start(lambda: seen.append(Mail.objects.filter(subject="Only in A").count())).join()
        assert seen == [0]


def test_a_request_reaches_only_its_own_sandbox(demo):
    from django.contrib.auth import get_user_model
    from django.test import Client
    from ops.demo import middleware, use
    a, b = claimed("one"), claimed("two")
    c = Client()
    assert c.get("/inbox/")["Location"].endswith("/demo/")  # no sandbox: nothing but /demo/
    c.cookies[dj_settings.DEMO_COOKIE] = middleware.cookie_value(a, "one")
    with use(a):
        c.force_login(get_user_model().objects.get(username="demo-a-amina"))  # the session is A's
    assert c.get("/inbox/").status_code == 200
    c.cookies[dj_settings.DEMO_COOKIE] = middleware.cookie_value(b, "one")  # B, with A's secret
    assert c.get("/inbox/")["Location"].endswith("/demo/")
    c.cookies[dj_settings.DEMO_COOKIE] = middleware.cookie_value(b, "two")  # B: A's session isn't there
    assert "/login/" in c.get("/inbox/")["Location"]
    with connection.cursor() as cur:
        cur.execute("SHOW search_path")
        assert cur.fetchone()[0] == "public"  # put back after the request


def test_claiming_moves_the_exercise_to_now(demo):
    from datetime import timedelta
    from django.utils import timezone
    from ops.demo import use
    from ops.models import Inject, Mail
    sid = claimed()
    with use(sid):
        soon = Inject.objects.filter(status="scheduled").order_by("send_at").first()
        assert timedelta(0) < soon.send_at - timezone.now() < timedelta(minutes=10)
        assert Mail.objects.order_by("-created_at").first().created_at <= timezone.now()


def test_dropping_takes_the_schema_and_the_row(demo):
    from ops.demo import registry, sandbox
    sid = claimed()
    sandbox.drop(sid)
    assert registry.get(sid) is None and f"sbx_{sid}" not in sandbox._schemas("sbx_")
    with connection.cursor() as c:
        c.execute("CREATE SCHEMA sbx_orphan0000000001")
    assert sandbox.drop_orphans() >= 1 and "sbx_orphan0000000001" not in sandbox._schemas("sbx_")


def test_two_claims_at_once_get_two_sandboxes(demo):
    from django.db import connections
    from ops.demo import registry, sandbox
    for row in registry.sandboxes("ready"):
        sandbox.drop(row["id"])
    sandbox.build()
    sandbox.build()
    got = []

    def take(secret):
        try:
            got.append(registry.claim(secret, "ip", 1)["id"])
        finally:
            connections.close_all()
    ts = [threading.Thread(target=take, args=(s,)) for s in ("x", "y")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(got) == 2 and got[0] != got[1]


def test_the_worker_ticks_each_active_sandbox(demo, settings):
    from datetime import timedelta
    from django.utils import timezone
    from ops.demo import use, worker
    from ops.models import Inject
    sid = claimed()
    with use(sid):  # the first scheduled inject falls due
        inj = Inject.objects.filter(status="scheduled").order_by("send_at").first()
        Inject.objects.filter(pk=inj.pk).update(send_at=timezone.now() - timedelta(seconds=5))
    assert sid in worker.active()
    worker.main_tick()
    with use(sid):
        assert Inject.objects.get(pk=inj.pk).status == "sent"


def test_housekeeping_expires_fills_and_drops_the_outdated(demo, settings):
    from ops.demo import registry, worker
    settings.DEMO_POOL, settings.DEMO_MAX_SANDBOXES = 2, 10
    old = claimed()
    with connection.cursor() as c:  # unused for longer than DEMO_IDLE_MINUTES
        c.execute("UPDATE public.demo_sandbox SET last_seen_at = now() - interval '3 hours' WHERE id = %s", [old])
    worker.housekeeping()
    assert registry.get(old) is None
    assert len(registry.sandboxes("ready")) == 2
    stale = claimed()
    with connection.cursor() as c:  # a sandbox of a template from before a deploy
        c.execute("UPDATE public.demo_sandbox SET template = 'older' WHERE id = %s", [stale])
    assert worker.outdated() >= 1 and registry.get(stale) is None


def test_ai_spending_is_counted_across_sandboxes(demo):
    from django.utils import timezone
    from ops.demo import limits, registry, use
    from ops.models import AiCall
    a, b = claimed(), claimed()
    before = registry.spent(timezone.localdate())
    for sid in (a, b):
        with use(sid):
            AiCall.objects.create(purpose="npc", ref="x", model="m", cost_usd=0.25)
    assert registry.spent(timezone.localdate()) == pytest.approx(before + 0.5)
    assert registry.get(a)["ai_calls"] == 1
    assert limits.daily_spent() == pytest.approx(before + 0.5)


def test_a_visitor_starts_plays_hands_off_and_ends(demo):
    import re
    from django.test import Client
    from ops.demo import registry, sandbox
    sandbox.build()
    c = Client()
    r = c.post("/demo/", {"action": "start"})
    assert r["Location"] == "/demo/roles/" and dj_settings.DEMO_COOKIE in r.cookies
    from django.core import signing
    from ops.demo import middleware
    sid = signing.Signer(salt=middleware.SALT).unsign(r.cookies[dj_settings.DEMO_COOKIE].value).split(".")[0]
    assert c.post("/demo/as/member/")["Location"].endswith("/inbox/")
    assert c.get("/inbox/").status_code == 200
    assert "min left" in c.get("/inbox/").content.decode()
    # the phone: the link works once
    link = re.search(r"/demo/join/[^/\"]+/", c.get("/demo/phone/").content.decode()).group(0)
    phone = Client()
    r = phone.get(link)
    assert r["Location"] == "/demo/join-as/member/"
    assert phone.get("/demo/join-as/member/")["Location"].endswith("/inbox/apps/setup/")  # one SimexOS app, on by default
    assert phone.get("/inbox/").status_code == 200
    assert Client().get(link)["Location"].startswith("/demo/?m=link")
    assert c.get("/inbox/").status_code == 200  # the computer still in
    # end: the sandbox goes
    c.post("/demo/end/")
    assert registry.get(sid) is None
    assert c.get("/inbox/")["Location"].endswith("/demo/")


def test_start_over_gives_a_new_sandbox_and_drops_the_old(demo):
    """Signed in as a role, then Start over: the old sandbox goes, a new one opens, no error."""
    from django.core import signing
    from django.test import Client
    from ops.demo import middleware, registry, sandbox

    def sid_of(resp):
        return signing.Signer(salt=middleware.SALT).unsign(resp.cookies[dj_settings.DEMO_COOKIE].value).split(".")[0]

    sandbox.build()
    sandbox.build()
    c = Client()
    first = sid_of(c.post("/demo/", {"action": "start"}))
    assert c.post("/demo/as/excon/").status_code == 302
    r = c.post("/demo/", {"action": "start"})
    assert r.status_code == 302 and r["Location"] == "/demo/roles/?m=again"
    second = sid_of(r)
    assert second != first and registry.get(first) is None and registry.get(second)["state"] == "live"
    assert c.post("/demo/as/member/")["Location"].endswith("/inbox/")
    assert c.get("/inbox/").status_code == 200


def test_the_seeds_scenario_times_stay_where_the_story_is(demo):
    """Claimed a day after the template was built, the mail is still dated by the story's clock."""
    from datetime import timedelta
    from django.utils import timezone
    from ops import demo as d, simclock
    from ops.demo import rebase
    from ops.models import Mail
    sid = claimed("later")
    with d.use(sid):  # the claim has moved the copy to now: the story's times didn't move with it
        latest = Mail.objects.order_by("-sim_at").values_list("sim_at", flat=True).first()
        assert abs(simclock.now() - latest) < timedelta(hours=1)
        assert not Mail.objects.filter(sim_at__gt=simclock.now() + timedelta(minutes=5)).exists()
        rebase.shift(timedelta(days=2, hours=1))  # and a later move leaves them too
        assert Mail.objects.order_by("-sim_at").values_list("sim_at", flat=True).first() == latest
        assert Mail.objects.order_by("-created_at").first().created_at > timezone.now() + timedelta(days=1)


def test_a_visitor_whose_sandbox_ended_gets_the_start_page(demo):
    from django.contrib.auth import get_user_model
    from django.test import Client
    from ops.demo import middleware, sandbox, use
    sid = claimed("gone")
    c = Client()
    c.cookies[dj_settings.DEMO_COOKIE] = middleware.cookie_value(sid, "gone")
    with use(sid):
        c.force_login(get_user_model().objects.get(username="demo-a-amina"))
    sandbox.drop(sid)  # a deploy, End demo, expiry: the session cookie stays in the browser
    r = c.get("/demo/")
    assert r.status_code == 200 and b"Start" in r.content
    assert r.cookies[dj_settings.SESSION_COOKIE_NAME].value == ""  # forgotten
    assert c.get("/inbox/")["Location"].endswith("/demo/")


def test_the_home_screen_app_brings_its_sandbox(demo):
    """One SimexOS app (Settings one_app): on an iPhone it has no cookies of its own, so its start
    link carries the visitor's sandbox and role, and only while that sandbox lives."""
    import re
    from django.contrib.auth import get_user_model
    from django.test import Client
    from ops import conf
    from ops.demo import middleware, sandbox, use
    sid = claimed("mine")
    c = Client()
    c.cookies[dj_settings.DEMO_COOKIE] = middleware.cookie_value(sid, "mine")
    with use(sid):
        conf.put("one_app", "1")
        c.force_login(get_user_model().objects.get(username="demo-a-amina"))
    join = re.search(r"/demo/join/[^/\"]+/", c.get("/demo/phone/").content.decode()).group(0)
    phone = Client()
    assert phone.get(join)["Location"] == "/demo/join-as/member/"
    assert phone.get("/demo/join-as/member/")["Location"].endswith("/inbox/apps/setup/")
    assert phone.get("/inbox/apps/setup/").status_code == 200
    start = phone.get("/inbox/apps/manifest.webmanifest").json()["start_url"]
    assert start.startswith("/demo/app/")
    app = Client()  # the installed app
    assert app.get(start)["Location"] == "/demo/join-as/member/"
    app.get("/demo/join-as/member/")
    assert app.get("/inbox/apps/").status_code == 200
    assert app.get(start)["Location"].endswith("/inbox/apps/")  # signed in already
    assert Client().get(start[:-4] + "xxx/")["Location"] == "/demo/?m=link"
    sandbox.drop(sid)
    assert Client().get(start)["Location"] == "/demo/"
