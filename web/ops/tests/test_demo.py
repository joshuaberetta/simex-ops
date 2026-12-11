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


def test_refused_views_are_404_in_the_demo(excon):
    routes = [(r, cb) for r, cb in _routes() if guard.view_name(cb) in guard.VIEWS]
    assert len(routes) >= len(guard.VIEWS)
    with demo_on:
        for route, _ in routes:
            url = _url(route)
            assert excon.get(url).status_code == 404, url
            assert excon.post(url).status_code == 404, url
    # outside the demo they are there (a GET may be refused for its method, but not a 404)
    assert excon.get("/settings/backup/").status_code != 404


def test_refused_paths_are_404_in_the_demo(excon):
    with demo_on:
        for url in ("/admin/", "/admin/login/", "/oauth/register", "/.well-known/oauth-authorization-server",
                    "/.well-known/openid-configuration", "/mcp/"):
            assert excon.get(url).status_code == 404, url
    assert excon.get("/admin/").status_code != 404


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


def test_the_rest_works_in_the_demo(excon):
    with demo_on:
        for url in ("/injects/", "/settings/", "/people/", "/dashboard/", "/inboxes/", "/npcs/", "/log/", "/compose/"):
            assert excon.get(url).status_code == 200, url


# --- threads ------------------------------------------------------------------------------------

def test_no_thread_is_started_but_through_ops_threads():
    allowed = {OPS / "threads.py", OPS / "management" / "commands" / "run_scheduler.py"}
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
