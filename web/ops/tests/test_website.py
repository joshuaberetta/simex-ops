"""Scenario websites (ops/website.py, views_website.py), on a made-up site: no exercise content
here (it lives in the private exercise repository)."""

import io
import json
import zipfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from ops import website
from ops.models import Inject, Message, Site, WebFile, WebMenuItem, WebPage

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
PASSWORD = "open-sesame"


def pages():
    soon = (timezone.localtime() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    return [
        {"path": "home/", "title": "Welcome to Testland", "format": "wp", "featured": "img/flag.png",
         "body": "<p>Welcome.</p>\nUse the search box."},
        {"path": "home/government/", "parent": "home/", "title": "Government", "format": "wp",
         "body": 'Our <a href="/home/government/treasury/">Treasury</a>.\n\nSecond paragraph\nwith a break.'},
        {"path": "home/government/treasury/", "parent": "home/government/", "title": "Ministry of Coins", "format": "wp",
         "body": '[caption id="attachment_34" align="alignright" width="203"]<img src="/files/img/flag.png" alt="flag" '
                 'width="203" /> The minister[/caption]Tariffs.<script>alert(1)</script><a href="javascript:alert(1)">x</a>'
                 '<img src="x" onerror="alert(1)"><a href="https://example.org/">out</a>'},
        {"path": "taxis/", "title": "Taxis", "format": "wp", "body": '[gallery files="img/flag.png,img/none.png"] Book a taxi to the airport.'},
        {"path": "plans/", "title": "Secret plan", "status": "draft", "body": "<p>Not yet</p>"},
        {"path": "news/", "title": "News", "body": "<p>The latest</p>", "meta": {"list": {"kind": "post"}}},
        {"path": "2035/05/18/visa/", "kind": "post", "title": "Visa waiver signed", "date": "2035-05-18T09:00",
         "body": "<p>A protocol.</p>"},
        {"path": "2035/05/19/floods/", "kind": "post", "title": "Floods hit the valley", "date": "2035-05-19T09:00",
         "body": "<p>Later news.</p>", "release": {"at": soon}},
        {"path": "2035/05/20/aid/", "kind": "post", "title": "Aid flight lands", "date": "2035-05-20T09:00",
         "body": "<p>With an inject.</p>", "release": {"serial": "3-14"}},
        {"path": "reports/", "title": "Reports", "meta": {"list": {"kind": "report", "facets": ["source", "country"]}}},
        {"path": "reports/sitrep-1/", "kind": "report", "title": "Situation report 1", "date": "2035-05-18",
         "body": "<p>Flooding in the north.</p>",
         "meta": {"tags": {"source": "Relief Office", "country": ["Testland"], "format": "Situation Report"},
                  "details": [["Published", "18 May 2035"]],
                  "files": [{"file": "docs/sitrep-1.pdf", "name": "Situation report 1 (PDF)"}]}},
        {"path": "reports/map-1/", "kind": "report", "title": "Flood extent map", "date": "2035-05-19",
         "meta": {"tags": {"source": "Mapping Unit", "country": ["Testland", "Neighbourland"]}}},
        {"path": "data/population/", "kind": "dataset", "title": "Population by district",
         "meta": {"tags": {"source": "Statistics Bureau"},
                  "files": [{"file": "data/population.csv", "format": "CSV", "description": "2034 census"}]}},
    ]


def bundle(key="testweb", name="TestWeb", css="", **extra):
    site = {"format": website.FORMAT, "key": key, "name": name, "tagline": "All Testland sites", "front": "home/",
            "theme": "portal", "css": "site.css" if css else "",
            "menus": {"primary": [{"title": "Government", "page": "home/government/",
                                   "children": [{"page": "home/government/treasury/"}, {"page": "plans/"}]},
                                  {"page": "news/"}, {"title": "Bad", "url": "javascript:alert(1)"}],
                      "social": [{"title": "Facebook", "url": "https://www.facebook.com"}]},
            "pages": pages(), **extra}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("site.json", json.dumps(site))
        z.writestr("files/img/flag.png", PNG)
        z.writestr("files/docs/sitrep-1.pdf", b"%PDF-1.4")
        z.writestr("files/data/population.csv", b"district,people\nNorth,100\n")
        z.writestr("files/../evil.txt", b"x")
        if css:
            z.writestr("site.css", css)
    buf.seek(0)
    return buf


def load(**kw):
    b, z, files = website.read_bundle(bundle(**kw))
    n = website.apply(b, z, files)
    Site.objects.filter(key=b["key"]).update(password=PASSWORD)
    return n


def visitor(base="/web/testweb/", **headers):
    c = Client(**headers)
    r = c.post(f"{base}enter/", {"password": PASSWORD, "next": f"{base}taxis/"})
    assert r.status_code == 302 and r["Location"] == f"{base}taxis/", r
    return c


def test_a_bundle_becomes_the_site():
    n = load()
    assert n["pages"] == 13 and n["files_new"] == 3 and n["unreleased"] == 3 and n["menus"] == 5
    site = Site.objects.get(key="testweb")
    assert site.front == "home/" and site.name == "TestWeb"
    assert not WebFile.objects.filter(path__contains="evil").exists()
    t = WebPage.objects.get(path="home/government/treasury/")
    assert t.parent.path == "home/government/"
    assert '<figure class="wp-caption alignright" style="max-width: 203px"><img' in t.html
    assert 'src="/__site__/files/img/flag.png"' in t.html and "The minister</figcaption>" in t.html
    for bad in ("script", "javascript", "onerror", 'src="x"'):
        assert bad not in t.html
    assert 'href="https://example.org/" target="_blank"' in t.html
    g = WebPage.objects.get(path="home/government/")
    assert 'href="/__site__/home/government/treasury/"' in g.html and "target" not in g.html
    assert "<p>Second paragraph<br>\nwith a break.</p>" in g.html
    gallery = WebPage.objects.get(path="taxis/").html
    assert 'class="gallery gallery-default"' in gallery and "none.png" not in gallery
    assert not WebMenuItem.objects.filter(url__contains="javascript").exists()
    # uploading again replaces pages and menus, keeps unchanged files and the password
    WebFile.objects.filter(path="docs/sitrep-1.pdf").update(title="kept")
    n = load()
    assert n["files_new"] == 0 and WebPage.objects.count() == 13 and WebMenuItem.objects.count() == 5
    assert WebFile.objects.get(path="docs/sitrep-1.pdf").title == "kept"


def test_bad_bundles_are_refused():
    def refused(data):
        try:
            website.read_bundle(io.BytesIO(data))
        except website.SiteError as e:
            return str(e)
        return None

    assert "zip" in refused(b"not a zip")
    for site, why in (({"format": "other"}, "bundle"), ({"format": website.FORMAT, "key": "Bad Key", "name": "x"}, "key"),
                      ({"format": website.FORMAT, "key": "k", "name": "x", "pages": [{"path": "../x/"}]}, "path"),
                      ({"format": website.FORMAT, "key": "k", "name": "x", "pages": [{"path": "a/"}, {"path": "a"}]}, "two")):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("site.json", json.dumps(site))
        assert why in refused(buf.getvalue()), site


def test_a_site_needs_its_password():
    load()
    anon = Client()
    for url in ("/web/testweb/", "/web/testweb/taxis/", "/web/testweb/files/img/flag.png", "/web/testweb/?s=taxi"):
        r = anon.get(url)
        assert r.status_code == 302 and r["Location"].startswith("/web/testweb/enter/"), url
    r = anon.post("/web/testweb/enter/", {"password": "wrong"})
    assert r.status_code == 403 and b"right" in r.content
    door = anon.get("/web/")  # the start page asks for the password first
    assert door.status_code == 200 and b'name="password"' in door.content and b"Testland" not in door.content
    c = visitor()
    page = c.get("/web/testweb/").content.decode()
    assert "Welcome to Testland" in page and "<p>Welcome.</p>" in page and "Ministry of Coins" in page
    assert 'href="/web/testweb/home/government/treasury/"' in page and "__site__" not in page
    assert "Secret plan" not in page  # the menu leaves out what isn't on the site
    assert 'href="https://www.facebook.com"' in page and "Source code" in page
    assert c.get("/web/testweb/home/").status_code == 302  # the front page lives at the site's root
    assert c.get("/web/testweb/files/img/flag.png")["Content-Type"] == "image/png"
    # another site has its own password
    load(key="otherweb", name="Other")
    assert c.get("/web/otherweb/").status_code == 302
    # a new password signs everyone out of that site
    Site.objects.filter(key="testweb").update(password="another")
    assert c.get("/web/testweb/").status_code == 302
    Site.objects.filter(key="testweb").update(password="")
    assert b"open yet" in anon.get("/web/testweb/enter/").content
    Site.objects.filter(key="otherweb").update(active=False)
    assert anon.get("/web/otherweb/").status_code == 404


def test_releases_listings_reports_and_search():
    load()
    c = visitor()
    assert c.get("/web/testweb/plans/").status_code == 404  # a draft is not on the site
    news = c.get("/web/testweb/news/").content.decode()
    assert "Visa waiver signed" in news and "Floods hit" not in news and "Aid flight" not in news
    WebPage.objects.filter(path="2035/05/19/floods/").update(release_at=timezone.now() - timedelta(minutes=1))
    inj = Inject.objects.create(mel_id="3-14")
    assert "Aid flight" not in c.get("/web/testweb/news/").content.decode()
    Message.objects.create(inject=inj, kind="live", idem_key="w1", from_addr="x", status="sent")
    news = c.get("/web/testweb/news/").content.decode()
    assert "Floods hit" in news and "Aid flight" in news
    reports = c.get("/web/testweb/reports/").content.decode()
    assert "Situation report 1" in reports and "Flood extent map" in reports and "Relief Office (1)" in reports
    narrowed = c.get("/web/testweb/reports/?country=Neighbourland").content.decode()
    assert "Flood extent map" in narrowed and "Situation report 1</a>" not in narrowed
    rep = c.get("/web/testweb/reports/sitrep-1/").content.decode()
    assert "Situation report 1 (PDF)" in rep and 'href="/web/testweb/files/docs/sitrep-1.pdf"' in rep
    assert "Relief Office" in rep and "18 May 2035" in rep
    ds = c.get("/web/testweb/data/population/").content.decode()
    assert "Data and resources" in ds and "2034 census" in ds and ">CSV<" in ds
    r = c.get("/web/testweb/government/treasury/")  # an old address: the page with that last segment
    assert r.status_code == 302 and r["Location"] == "/web/testweb/home/government/treasury/"
    found = c.get("/web/testweb/?s=taxi airport").content.decode()
    assert "Taxis</a></h2>" in found and found.count('class="kw-post-summary') == 1
    assert 'class="kw-post-summary' not in c.get("/web/testweb/?s=secret").content.decode()


def test_a_site_on_its_own_host(settings):
    settings.WEB_HOSTS = ["web.example.test"]
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "web.example.test"]
    load()
    Site.objects.filter(key="testweb").update(host="web.example.test")
    Site.objects.get(key="testweb").save()  # forgets the cached hosts
    c = visitor(base="/", HTTP_HOST="web.example.test")
    page = c.get("/").content.decode()
    assert "Welcome to Testland" in page and 'href="/home/government/treasury/"' in page
    assert c.get("/files/img/flag.png").status_code == 200
    assert c.get("/injects/").status_code == 404  # nothing of SIMEX ops there
    r = Client().get("/web/testweb/news/?page=2")
    assert r.status_code == 302 and r["Location"] == "http://web.example.test/news/?page=2"


def test_a_bundles_css_stays_on_the_site():
    load(css='@import url("https://evil.test/x.css"); body { background: url(/files/img/flag.png) } '
             '.x { background: url(https://evil.test/t.gif) } .y { width: expression(alert(1)) } </style><script>')
    css = Site.objects.get(key="testweb").css
    assert "evil" not in css and "@import" not in css and "expression" not in css and "<" not in css
    assert 'url("/__site__/files/img/flag.png")' in css
    assert 'url("/web/testweb/files/img/flag.png")' in visitor().get("/web/testweb/").content.decode()


def test_excon_previews_uploads_and_manages(excon):
    load()
    r = excon.get("/web/testweb/plans/")
    assert r.status_code == 200 and b"Draft: not on the site" in r.content
    assert b"released with inject 3-14" in excon.get("/web/testweb/2035/05/20/aid/").content
    assert b"TestWeb" in excon.get("/websites/").content
    page = excon.get("/websites/testweb/").content.decode()
    assert "Secret plan" in page and PASSWORD in page
    r = excon.post("/websites/", {"bundle": SimpleUploadedFile("other.zip", bundle(key="third", name="Third").read())})
    assert r.status_code == 302 and r["Location"] == "/websites/third/" and Site.objects.filter(key="third").exists()
    r = excon.post("/websites/", {"bundle": SimpleUploadedFile("bad.zip", b"nope")})
    assert r.status_code == 302 and r["Location"] == "/websites/"
    excon.post("/websites/testweb/", {"password": "new-one", "front": "taxis/", "active": "1", "host": ""})
    s = Site.objects.get(key="testweb")
    assert s.password == "new-one" and s.front == "taxis/" and s.active
    excon.post("/websites/testweb/", {"password": "x", "host": "not.allowed.test", "active": "1"})
    assert Site.objects.get(key="testweb").host == ""
    excon.post("/websites/third/", {"delete": "wrong"})
    assert Site.objects.filter(key="third").exists()
    excon.post("/websites/third/", {"delete": "third"})
    assert not Site.objects.filter(key="third").exists() and not WebPage.objects.filter(site__key="third").exists()


def test_autop_like_wordpress():
    assert website.autop("One\n\nTwo\nthree") == "<p>One</p>\n<p>Two<br />\nthree</p>\n"
    assert website.autop("<h2>Title</h2>\nText") == "<h2>Title</h2>\n<p>Text</p>\n"
    assert website.autop("<ul>\n<li>a</li>\n<li>b</li>\n</ul>").count("<br") == 0


def test_a_site_set_on_an_old_host_name_is_on_the_new_one(settings):
    settings.WEB_HOSTS = ["web.new.test"]
    settings.HOST_RENAMES = {"web.old.test": "web.new.test"}
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "web.new.test", "web.old.test"]
    load()
    Site.objects.filter(key="testweb").update(host="web.old.test")
    Site.objects.get(key="testweb").save()  # forgets the cached hosts
    assert "Welcome to Testland" in visitor(base="/", HTTP_HOST="web.new.test").get("/").content.decode()
    r = Client().get("/news/", HTTP_HOST="web.old.test")
    assert r.status_code == 301 and r["Location"] == "https://web.new.test/news/"
def test_the_start_page_bookmarks_and_searches_the_sites(settings):
    settings.WEB_HOSTS = ["web.example.test"]
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "web.example.test"]
    load()
    load(key="otherweb", name="Other Portal", order=-1)
    load(key="closedweb", name="Closed")
    Site.objects.filter(key="closedweb").update(password="something else")
    c = Client(HTTP_HOST="web.example.test")
    assert b'name="password"' in c.get("/").content
    assert c.get("/search/?q=taxi").status_code == 302  # nothing to search before the password
    r = c.post("/enter/", {"password": "wrong"})
    assert r.status_code == 403 and b"right" in r.content
    r = c.post("/enter/", {"password": PASSWORD})
    assert r.status_code == 302 and r["Location"] == "/"
    start = c.get("/").content.decode()  # one password opened both sites that have it
    assert start.index('href="/otherweb/"') < start.index('href="/testweb/"') and "Closed" not in start
    assert c.get("/testweb/taxis/").status_code == 200 and c.get("/closedweb/").status_code == 302
    found = c.get("/search/?q=taxi airport").content.decode()
    assert found.count('class="ws-result"') == 2 and 'href="/testweb/taxis/"' in found and "<b>airport</b>" in found
    assert "Secret" not in c.get("/search/?q=secret").content.decode()  # a draft is never found
    assert 'class="ws-result"' not in c.get("/search/?q=plan").content.decode()
    reports = c.get("/search/?q=flood&kind=report").content.decode()
    assert "Flood extent map" in reports and "Floods hit" not in reports
    r = c.get("/search/?q=ministry coins&lucky=1")
    assert r.status_code == 302 and r["Location"].endswith("web/home/government/treasury/")  # either site has it
    page = c.get("/testweb/").content.decode()  # links inside a site keep to its address here
    assert 'href="/testweb/home/government/treasury/"' in page
    # elsewhere, /web/ goes to the web's host
    r = Client().get("/web/testweb/news/?page=2")
    assert r.status_code == 302 and r["Location"] == "http://web.example.test/testweb/news/?page=2"
    c.post("/leave/")
    assert c.get("/testweb/").status_code == 302


def test_links_between_sites(settings):
    settings.WEB_HOSTS = ["web.example.test"]
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "web.example.test"]
    load(pages=[*pages(), {"path": "links/", "title": "Links", "body": '<a href="/@otherweb/reports/">Other reports</a>'}])
    assert 'href="/__web__/otherweb/reports/"' in WebPage.objects.get(path="links/").html
    c = visitor(base="/testweb/", HTTP_HOST="web.example.test")
    assert 'href="/otherweb/reports/"' in c.get("/testweb/links/").content.decode()
    settings.WEB_HOSTS = []
    assert 'href="/web/otherweb/reports/"' in visitor().get("/web/testweb/links/").content.decode()


def test_a_site_key_never_takes_the_start_pages_addresses():
    buf = bundle(key="search")
    try:
        website.read_bundle(buf)
    except website.SiteError as e:
        assert "start page" in str(e)
    else:
        raise AssertionError("refused")
