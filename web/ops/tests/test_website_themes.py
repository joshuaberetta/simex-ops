"""The scenario websites' themes with templates of their own (gov, reliefweb, hdx: views_website.SKINS)
and the start page's account corner (views_website._account), on the made-up site of test_website."""

from django.contrib.auth.models import User
from django.test import Client

from ops.models import Person, Site, Team
from ops.tests.test_website import PASSWORD, load, pages, visitor

HOST = "web.example.test"


def test_the_government_portal():
    load(theme="gov")
    c = visitor()
    front = c.get("/web/testweb/").content.decode()
    assert "ops/website_gov.css" in front and 'class="gv-hero' in front and "An official government website" in front
    assert 'href="/web/testweb/home/government/" class="gv-card"' in front  # the sections as cards
    assert "Latest news" in front and "Visa waiver signed" in front and "Floods hit" not in front  # released only
    gov = c.get("/web/testweb/home/government/").content.decode()
    assert 'aria-label="You are here"' in gov and 'href="/web/testweb/home/government/treasury/" class="gv-card"' in gov
    coins = c.get("/web/testweb/home/government/treasury/").content.decode()
    assert '<li><a href="/web/testweb/home/government/">Government</a></li>' in coins  # crumbs, Home first
    assert 'aria-current="page">Ministry of Coins</a>' in coins  # the section's pages beside it
    assert "kw-hero" not in coins and "<script>" not in coins


def test_reliefweb_filters_are_links():
    load(theme="reliefweb")
    c = visitor()
    river = c.get("/web/testweb/reports/").content.decode()
    assert "ops/website_reliefweb.css" in river and "Refine the list with filters" in river
    assert "Showing <b>1</b> - <b>2</b> of <b>2</b> results" in river
    assert 'href="?source=Relief+Office"' in river
    one = c.get("/web/testweb/reports/?source=Relief+Office").content.decode()
    assert "of <b>1</b> results" in one and 'href="?" class="rw-chip"' in one
    assert "Neighbourland" not in one.split("rw-filters")[1].split("</section>")[0]  # counts follow the choice
    report = c.get("/web/testweb/reports/sitrep-1/").content.decode()
    assert 'class="rw-title"' in report and "<dt>Source</dt><dd>Relief Office</dd>" in report
    assert 'href="/web/testweb/files/docs/sitrep-1.pdf" class="rw-download"' in report


def test_hdx_datasets():
    load(theme="hdx", pages=[*pages(), {"path": "datasets/", "title": "Datasets",
                                         "meta": {"list": {"kind": "dataset", "facets": ["source"]}}}])
    c = visitor()
    found = c.get("/web/testweb/datasets/").content.decode()
    assert "ops/website_hdx.css" in found and '<span class="hx-chip">CSV</span>' in found and "datasets found" in found
    ds = c.get("/web/testweb/data/population/").content.decode()
    assert "Data and Resources" in ds and 'class="hx-btn">Download</a>' in ds


def test_the_look_is_set_on_the_sites_page(excon):
    load()
    r = excon.post("/websites/testweb/", {"password": PASSWORD, "host": "", "theme": "gov", "front": "home/", "active": "1"})
    assert r.status_code == 302 and Site.objects.get(key="testweb").theme == "gov"
    excon.post("/websites/testweb/", {"password": PASSWORD, "host": "", "theme": "nonsense", "active": "1"})
    assert Site.objects.get(key="testweb").theme == "gov"


def test_the_start_pages_account_corner(settings):
    settings.WEB_HOSTS = [HOST]
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, HOST]
    settings.PUBLIC_URL, settings.MAIL_URL = "https://ops.example.test", "https://mail.example.test"
    load()
    anon = Client(HTTP_HOST=HOST)
    door = anon.get("/").content.decode()
    assert 'href="https://mail.example.test/login/?next=http%3A%2F%2Fweb.example.test%2F" class="ws-signin"' in door
    team = Team.objects.get_or_create(name="Team A")[0]
    user = User.objects.create_user("ana", password="pw")
    Person.objects.create(user=user, name="Ana Lopez", team=team, role="member")
    c = Client(HTTP_HOST=HOST)
    c.force_login(user)
    c.post("/enter/", {"password": PASSWORD})
    start = c.get("/").content.decode()
    assert '<a href="https://mail.example.test/inbox/" class="ws-top-link">Mail</a>' in start
    assert 'data-apps' in start and "Team A inbox" in start and "Hi, Ana Lopez!" in start
    assert 'action="/signout/"' in start and "Leave the websites" in start
    assert "Hi, Ana Lopez!" in c.get("/search/?q=taxi").content.decode()  # the results too
    r = c.post("/signout/")
    assert r.status_code == 302 and r["Location"] == "/"
    assert "ws-signin" in c.get("/").content.decode() and c.get("/testweb/").status_code == 302


def test_sign_in_comes_back_to_the_websites(settings):
    settings.WEB_HOSTS = [HOST]
    User.objects.create_user("ana", password="pw")
    r = Client().post("/login/", {"username": "ana", "password": "pw", "next": f"http://{HOST}/"})
    assert r.status_code == 302 and r["Location"] == f"http://{HOST}/"
    r = Client().post("/login/", {"username": "ana", "password": "pw", "next": "http://evil.test/"})
    assert r["Location"] != "http://evil.test/"
