"""What crawlers and corporate network filters see (middleware.Crawlers): only the landing page is
indexable, every host has robots.txt and security.txt, sign-in pages and scenario websites say
they belong to a training exercise, and a privacy page is linked."""

import os

from django.conf import settings
from django.test import Client

from .test_landing import _on


def test_landing_is_open_to_crawlers_and_the_app_is_not(settings, client):
    _on(settings)
    land = Client(HTTP_HOST="humex.org")
    r = land.get("/robots.txt")
    assert r.status_code == 200 and "Allow: /" in r.content.decode()
    assert "X-Robots-Tag" not in land.get("/")
    r = client.get("/robots.txt")
    assert r.content.decode() == "User-agent: *\nDisallow: /\n"
    assert client.get("/login/")["X-Robots-Tag"] == "noindex, nofollow"


def test_security_txt_everywhere(settings, client):
    _on(settings)
    for c in (client, Client(HTTP_HOST="humex.org")):
        body = c.get("/.well-known/security.txt").content.decode()
        assert "Contact: " in body and "Expires: " in body


def test_privacy_page_on_landing_and_app(settings, client):
    _on(settings)
    r = Client(HTTP_HOST="humex.org").get("/privacy/")
    assert r.status_code == 200 and "training platform" in r.content.decode()
    assert "Privacy" in Client(HTTP_HOST="humex.org").get("/").content.decode()
    assert client.get("/privacy/").status_code == 200


def test_sign_in_pages_say_what_they_are(client):
    excon = client.get("/login/").content.decode()
    assert "simulation exercise" in excon and settings.PRIVACY_URL in excon
    path = os.path.join(settings.BASE_DIR, "ops", "templates", "ops", "mail", "login.html")
    mail = open(path).read()
    assert "training exercise" in mail and "{{ PRIVACY_URL }}" in mail
    assert "<span>Terms</span>" not in mail  # no dead links copied from a webmail's sign-in


def test_scenario_websites_say_they_are_simulated():
    root = os.path.join(settings.BASE_DIR, "ops", "templates", "ops", "website")
    assert "Simulated website" in open(os.path.join(root, "_leave.html")).read()
    assert "An official government website" not in open(os.path.join(root, "gov", "header.html")).read()
    for name in ("start.html", "results.html", "door.html", "enter.html"):
        assert "Simulated websites" in open(os.path.join(root, name)).read(), name
