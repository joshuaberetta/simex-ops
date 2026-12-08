import io
import tarfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from ops import conf, website
from ops.models import WebFile, WebMenuItem, WebPage

BASE = "https://example-sim.wordpress.com"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


def item(wp_id, kind, slug, title, body="", status="publish", parent=0, link=None, meta=""):
    link = link if link is not None else f"{BASE}/{slug}/"
    return f"""<item><title><![CDATA[{title}]]></title><link>{link}</link>
<content:encoded><![CDATA[{body}]]></content:encoded><excerpt:encoded><![CDATA[]]></excerpt:encoded>
<wp:post_id>{wp_id}</wp:post_id><wp:post_date_gmt>2017-05-28 10:00:00</wp:post_date_gmt>
<wp:post_name><![CDATA[{slug}]]></wp:post_name><wp:status>{status}</wp:status><wp:post_parent>{parent}</wp:post_parent>
<wp:menu_order>0</wp:menu_order><wp:post_type>{kind}</wp:post_type><wp:post_password></wp:post_password>{meta}</item>"""


def postmeta(k, v):
    return f"<wp:postmeta><wp:meta_key>{k}</wp:meta_key><wp:meta_value><![CDATA[{v}]]></wp:meta_value></wp:postmeta>"


def nav(wp_id, order, obj, parent=0, title="", url="", kind="post_type", menu="primary"):
    meta = (postmeta("_menu_item_type", kind) + postmeta("_menu_item_object_id", obj)
            + postmeta("_menu_item_menu_item_parent", parent) + postmeta("_menu_item_url", url))
    return f"""<item><title>{title}</title><wp:post_id>{wp_id}</wp:post_id><wp:status>publish</wp:status>
<wp:post_parent>0</wp:post_parent><wp:menu_order>{order}</wp:menu_order><wp:post_type>nav_menu_item</wp:post_type>
<category domain="nav_menu" nicename="{menu}"><![CDATA[x]]></category>{meta}</item>"""


def export():
    items = [
        item(5, "page", "welcome", "Greetings!", "<p>Welcome to the Republic.</p>\nUse the search box.", link=f"{BASE}/",
             meta=postmeta("_thumbnail_id", 34)),
        item(2, "page", "government", "Government", f'Our <a href="{BASE}/welcome/government/treasury/">Treasury</a>.\n\nSecond paragraph\nwith a break.', parent=5,
             link=f"{BASE}/welcome/government/"),
        item(3, "page", "treasury", "Ministry of the Treasury",
             f'[caption id="attachment_34" align="alignright" width="203"]<img class="size-full wp-image-34" '
             f'src="{BASE}/wp-content/uploads/2017/05/flag-300x200.png?w=300" alt="flag" width="203" height="150" /> '
             f'Minister Titefist[/caption]Tariffs.<script>alert(1)</script><a href="javascript:alert(1)">x</a>'
             f'<img src="x" onerror="alert(1)">', parent=2, link=f"{BASE}/welcome/government/treasury/"),
        item(6, "page", "media", "Media", "All the latest news"),
        item(7, "page", "kiwitaxi", "Kiwitaxi", '[gallery ids="34,99" type="rectangular"] Book a taxi to the airport.'),
        item(8, "page", "secret-plan", "Secret plan", "Not yet", status="draft"),
        item(662, "post", "visa-waiver", "UAE visa waiver", "Somabad: a protocol.", link=f"{BASE}/2017/05/28/visa-waiver/"),
        item(663, "post", "floods", "Floods kill 41", "Draft news.", status="draft"),
        f"""<item><title>flag</title><wp:post_id>34</wp:post_id><wp:post_type>attachment</wp:post_type><wp:status>inherit</wp:status>
<wp:post_parent>0</wp:post_parent><wp:attachment_url>{BASE}/wp-content/uploads/2017/05/flag.png</wp:attachment_url></item>""",
        nav(16, 1, 2, title="Government"), nav(17, 2, 3, parent=16), nav(18, 3, 8), nav(19, 4, 6),
        nav(20, 0, 20, title="Facebook", url="http://www.facebook.com", kind="custom", menu="social-media"),
    ]
    return f"""<?xml version="1.0" encoding="UTF-8" ?>
<rss version="2.0" xmlns:excerpt="http://wordpress.org/export/1.2/excerpt/" xmlns:content="http://purl.org/rss/1.0/modules/content/"
 xmlns:wp="http://wordpress.org/export/1.2/"><channel><title>KlanndeWeb</title><link>{BASE}</link>
<description>All Klannde websites</description><wp:wxr_version>1.2</wp:wxr_version><wp:base_blog_url>{BASE}</wp:base_blog_url>
<wp:author><wp:author_login>someone</wp:author_login><wp:author_email>someone@example.org</wp:author_email></wp:author>
{''.join(items)}</channel></rss>""".encode()


def media():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for name, data in (("2017/05/flag.png", PNG), ("../evil.txt", b"x"), ("2017/06/report.pdf", b"%PDF-1.4")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    buf.seek(0)
    return buf


def load():
    n = website.apply(website.read(export()), media())
    conf.put("web_password", "klanndestan2026")
    return n


def visitor():
    c = Client()
    r = c.post("/web/enter/", {"password": "klanndestan2026", "next": "/web/kiwitaxi/"})
    assert r.status_code == 302 and r["Location"] == "/web/kiwitaxi/"
    return c


def test_import_keeps_the_site_and_its_addresses():
    n = load()
    assert n["pages"] == 6 and n["posts"] == 2 and n["drafts"] == 2 and n["files_new"] == 2 and n["menus"] == 5
    assert WebFile.objects.get(path="2017/05/flag.png").wp_id == 34
    assert not WebFile.objects.filter(path__contains="evil").exists()
    paths = dict(WebPage.objects.values_list("wp_id", "path"))
    assert paths[5] == "welcome/" and paths[3] == "welcome/government/treasury/"
    assert paths[662] == "2017/05/28/visa-waiver/" and paths[8] == "secret-plan/"
    assert conf.get("web_front") == "welcome/" and conf.get("web_posts") == "media/" and conf.get("web_title") == "KlanndeWeb"
    t = WebPage.objects.get(wp_id=3)
    assert '<figure class="wp-caption alignright" style="max-width: 203px"><img' in t.html
    assert 'src="/web/files/2017/05/flag.png"' in t.html and "Minister Titefist</figcaption>" in t.html
    assert "script" not in t.html and "javascript" not in t.html and "onerror" not in t.html and 'src="x"' not in t.html
    g = WebPage.objects.get(wp_id=2)
    assert 'href="/web/welcome/government/treasury/"' in g.html and "target" not in g.html
    assert "<p>Second paragraph<br>\nwith a break.</p>" in g.html
    assert 'class="gallery gallery-rectangular"' in WebPage.objects.get(wp_id=7).html
    assert WebPage.objects.get(wp_id=5).featured.path == "2017/05/flag.png"
    assert "someone" not in str(list(WebPage.objects.values_list("source", "html")))
    # importing again replaces, and frees paths that moved
    assert website.apply(website.read(export()))["removed"] == 0
    assert WebPage.objects.count() == 8 and WebMenuItem.objects.count() == 5


def test_the_site_needs_its_password():
    load()
    anon = Client()
    for url in ("/web/", "/web/kiwitaxi/", "/web/files/2017/05/flag.png", "/web/?s=taxi"):
        r = anon.get(url)
        assert r.status_code == 302 and r["Location"].startswith("/web/enter/"), url
    r = anon.post("/web/enter/", {"password": "wrong"})
    assert r.status_code == 403 and b"right" in r.content
    c = visitor()
    page = c.get("/web/").content.decode()
    assert "Greetings!" in page and "Welcome to the Republic." in page and "Ministry of the Treasury" in page
    assert "Secret plan" not in page  # the menu leaves out unpublished pages
    assert 'href="http://www.facebook.com"' in page and "Source code" in page
    assert c.get("/web/welcome/").status_code == 302  # the front page lives at /web/
    assert c.get("/web/files/2017/05/flag.png")["Content-Type"] == "image/png"
    # changing the password signs everyone out of the site
    conf.put("web_password", "another")
    assert c.get("/web/").status_code == 302
    conf.put("web_password", "")
    r = anon.get("/web/enter/")
    assert b"open yet" in r.content


def test_pages_posts_and_search():
    load()
    c = visitor()
    assert c.get("/web/secret-plan/").status_code == 404  # a draft is not on the site
    assert c.get("/web/2017/05/28/visa-waiver/").status_code == 200
    media_page = c.get("/web/media/").content.decode()
    assert "UAE visa waiver" in media_page and "Floods kill 41" not in media_page
    r = c.get("/web/government/treasury/")  # an old address: the page with that slug
    assert r.status_code == 302 and r["Location"] == "/web/welcome/government/treasury/"
    found = c.get("/web/?s=taxi airport").content.decode()
    assert "Kiwitaxi</a></h2>" in found and found.count('class="kw-post-summary"') == 1
    assert 'class="kw-post-summary"' not in c.get("/web/?s=secret").content.decode()


def test_excon_previews_and_imports(excon):
    load()
    assert excon.get("/web/secret-plan/").status_code == 200
    assert b"not on the site" in excon.get("/web/secret-plan/").content
    page = excon.get("/website/").content.decode()
    assert "Secret plan" in page and "klanndestan2026" in page
    WebPage.objects.all().delete()
    r = excon.post("/website/", {"xml": SimpleUploadedFile("site.xml", export()),
                                 "media": SimpleUploadedFile("media.tar", media().read())})
    assert r.status_code == 302 and WebPage.objects.count() == 8
    excon.post("/website/", {"password": "new-one", "web_front": "kiwitaxi/", "web_posts": "media/", "web_title": "KW"})
    assert conf.get("web_password") == "new-one" and conf.get("web_front") == "kiwitaxi/"
    r = excon.post("/website/", {"xml": SimpleUploadedFile("site.xml", b"<html>not wxr</html>")})
    assert r.status_code == 302 and WebPage.objects.count() == 8


def test_autop_like_wordpress():
    assert website.autop("One\n\nTwo\nthree") == "<p>One</p>\n<p>Two<br />\nthree</p>\n"
    assert website.autop("<h2>Title</h2>\nText") == "<h2>Title</h2>\n<p>Text</p>\n"
    assert website.autop("<ul>\n<li>a</li>\n<li>b</li>\n</ul>").count("<br") == 0
