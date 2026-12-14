"""The public landing page on its own host (settings.LANDING_HOSTS, middleware.Landing)."""

import os

from django.conf import settings
from django.test import Client


def _on(settings):
    settings.LANDING_HOSTS = ["humex.org", "www.humex.org"]
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "humex.org", "www.humex.org"]


def test_landing_host_serves_the_page_only(settings):
    _on(settings)
    c = Client(HTTP_HOST="humex.org")
    r = c.get("/")
    page = r.content.decode()
    assert r.status_code == 200 and "SimexOS" in page and "Roadmap" in page
    assert settings.SOURCE_URL in page  # AGPL: the source code is linked
    assert "/static/ops/landing/landing.css" in page
    assert c.get("/dashboard/").status_code == 404 and c.get("/login/").status_code == 404
    assert c.post("/").status_code == 405


def test_other_landing_hosts_go_to_the_first(settings):
    _on(settings)
    r = Client(HTTP_HOST="www.humex.org").get("/?x=1")
    assert r.status_code == 301 and r["Location"].endswith("://humex.org/?x=1")


def test_the_app_is_unchanged_on_its_own_host(settings, client):
    _on(settings)
    assert "Roadmap" not in client.get("/").content.decode()


def test_its_screenshots_are_there():
    page = open(os.path.join(settings.BASE_DIR, "ops", "templates", "ops", "landing.html")).read()
    root = os.path.join(settings.BASE_DIR, "ops", "static", "ops", "landing")
    for name in ("network", "injects", "inbox", "desk", "dashboard", "reply", "doc_d", "report_c", "phones", "chat",
                 "calendar", "drive", "gov", "hub", "leader", "assign", "suggest", "npcs", "roleplay", "learning", "slips",
                 "memories", "recording", "pacing"):
        assert f"ops/landing/{name}.webp" in page
        assert os.path.getsize(os.path.join(root, f"{name}.webp")) < 300 * 1024, name


def test_the_page_links_only_to_the_demo(settings):
    _on(settings)
    page = Client(HTTP_HOST="humex.org").get("/").content.decode()
    assert page.count('href="https://demo.humex.org/demo/"') == 4  # header, hero, the end, footer
    assert '/login/"' not in page and '/inbox/"' not in page and "Exercise control sign-in" not in page
    settings.DEMO_URL = "https://demo.example/demo/"
    assert 'href="https://demo.example/demo/"' in Client(HTTP_HOST="humex.org").get("/").content.decode()
