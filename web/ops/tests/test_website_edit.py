"""Changing a scenario website in the app (ops/website_edit.py), on the made-up site of
test_website.py."""

import io
import json
import zipfile

import pytest

from ops import website, website_edit as we
from ops.models import Audit, Site, WebFile, WebPage, WebRevision
from ops.tests.test_website import PNG, load, visitor


def test_a_page_made_in_the_app_waits_for_excon_to_publish_it():
    load()
    site = Site.objects.get(key="testweb")
    p = we.save_page(site, {"path": "news/new-clinic/", "kind": "post", "format": "md", "title": "A new clinic",
                            "body": "The **clinic** opens on [Monday](/taxis/).\n\n| a | b |\n|---|---|\n| 1 | 2 |",
                            "date": "2035-05-18T10:00"}, user="ana", via="mcp")
    assert p.status == "draft" and "<strong>clinic</strong>" in p.html and 'href="/__site__/taxis/"' in p.html
    assert "<table>" in p.html and p.edited_by == "ana"
    c = visitor()
    assert c.get("/web/testweb/news/new-clinic/").status_code == 404
    we.set_status(p, True, user="ana")
    assert "A new clinic" in c.get("/web/testweb/news/").content.decode()
    assert [r.action for r in WebRevision.objects.filter(page=p)] == ["publish", "create"]
    assert Audit.objects.filter(action="web_page_create", user="ana").exists()
    assert website.edited_since_import(Site.objects.get(key="testweb"))


def test_edits_are_checked_and_can_be_undone():
    load()
    site = Site.objects.get(key="testweb")
    taxis = WebPage.objects.get(site=site, path="taxis/")
    for bad, why in (({"path": "home/"}, "already a page"), ({"parent": "nowhere/"}, "parent"),
                     ({"featured": "img/none.png"}, "no file"), ({"format": "docx"}, "format"),
                     ({"path": "files/x/"}, "path")):
        with pytest.raises(website.SiteError, match=why):
            we.save_page(site, bad, page=taxis)
    we.save_page(site, {"title": "Cabs", "body": "<script>x</script>Call a cab."}, user="ana", page=taxis)
    taxis.refresh_from_db()
    assert taxis.title == "Cabs" and "script" not in taxis.html and taxis.status == "publish"
    we.restore(WebRevision.objects.filter(page=taxis).first(), user="ana")
    taxis.refresh_from_db()
    assert taxis.title == "Taxis" and "gallery" in taxis.source
    p = we.save_page(site, {"path": "extra/", "title": "Extra"})
    we.restore(WebRevision.objects.get(page=p, action="create"))
    assert not WebPage.objects.filter(site=site, path="extra/").exists()
    gov = WebPage.objects.get(site=site, path="home/government/")
    we.delete_page(gov)
    we.restore(WebRevision.objects.get(path="home/government/", action="delete"))
    assert WebPage.objects.filter(site=site, path="home/government/").exists()
    with pytest.raises(website.SiteError, match="front page"):
        we.delete_page(WebPage.objects.get(site=site, path="home/"))


def test_files_menus_and_a_new_site():
    load()
    site = Site.objects.get(key="testweb")
    f = we.add_file(site, "photos/valley.png", PNG, user="ana")
    assert WebFile.objects.get(id=f.id).content() == PNG
    we.save_page(site, {"featured": "photos/valley.png"}, page=WebPage.objects.get(site=site, path="taxis/"))
    with pytest.raises(website.SiteError, match="used by"):
        we.delete_file(f)
    we.set_menu(site, "primary", [{"title": "Cabs", "page": "taxis/"}, {"title": "Other", "url": "/@otherweb/"}])
    assert we.menu_tree(site, "primary") == [{"title": "Cabs", "page": "taxis/"}, {"title": "Other", "url": "/@otherweb/"}]
    new = we.create_site("newsweb", "Daily News", theme="news", user="ana")
    assert new.password == "" and WebPage.objects.get(site=new, path="home/").status == "draft"
    with pytest.raises(website.SiteError):
        we.create_site("search", "Nope")


def test_the_bundle_comes_back_and_an_upload_asks_before_replacing_edits():
    load()
    site = Site.objects.get(key="testweb")
    we.save_page(site, {"path": "extra/", "title": "Extra", "format": "md", "body": "See [reports](/@otherweb/reports/)."})
    data = we.export_bundle(Site.objects.get(key="testweb"))
    z = zipfile.ZipFile(io.BytesIO(data))
    b = json.loads(z.read("site.json"))
    extra = next(p for p in b["pages"] if p["path"] == "extra/")
    assert extra["status"] == "draft" and extra["body"] == "See [reports](/@otherweb/reports/)."
    assert z.read("files/img/flag.png") == PNG and b["menus"]["primary"][0]["page"] == "home/government/"
    with pytest.raises(website.SiteError, match="changed in the app"):
        load()
    # the exported bundle goes back in as it is
    bundle, zz, files = website.read_bundle(io.BytesIO(data))
    n = website.apply(bundle, zz, files, replace_edits=True)
    assert n["pages"] == 14 and WebPage.objects.get(site__key="testweb", path="extra/").status == "draft"
    load()  # uploaded since: no edits to lose


def test_excon_edits_a_site_on_the_websites_page(excon):
    from django.core.files.uploadedfile import SimpleUploadedFile
    load()
    assert b"New page" in excon.get("/websites/testweb/").content
    r = excon.post("/websites/testweb/pages/new/", {"title": "Clinic opens", "path": "clinic/", "kind": "post",
                                                    "format": "md", "body": "Open **today**.", "meta": "{}"})
    p = WebPage.objects.get(site__key="testweb", path="clinic/")
    assert r.status_code == 302 and r["Location"] == f"/websites/testweb/pages/{p.id}/" and p.status == "draft"
    assert b"Not saved" in excon.post("/websites/testweb/pages/new/", {"title": "x", "path": "clinic/", "meta": "{}"}).content
    assert b"JSON" in excon.post(f"/websites/testweb/pages/{p.id}/", {"title": "x", "path": "clinic/", "meta": "{"}).content
    excon.post(f"/websites/testweb/pages/{p.id}/", {"do": "publish"})
    assert WebPage.objects.get(id=p.id).status == "publish"
    excon.post("/websites/testweb/files/", {"folder": "photos", "file": SimpleUploadedFile("a.png", PNG)})
    assert WebFile.objects.filter(site__key="testweb", path="photos/a.png").exists()
    page = excon.get("/websites/testweb/").content.decode()
    assert "Changed here since its last upload" in page and "photos/a.png" in page
    excon.post("/websites/testweb/", {"menu": "social", "entries": '[{"title": "Clinic", "page": "clinic/"}]'})
    assert we.menu_tree(Site.objects.get(key="testweb"), "social") == [{"title": "Clinic", "page": "clinic/"}]
    r = excon.get("/websites/testweb/bundle/")
    assert r["Content-Type"] == "application/zip" and b"site.json" in r.content
    rev = WebRevision.objects.filter(page=p, action="publish").first()
    excon.post(f"/websites/testweb/changes/{rev.id}/restore/")
    assert WebPage.objects.get(id=p.id).status == "draft"
    excon.post(f"/websites/testweb/pages/{p.id}/", {"do": "delete"})
    assert not WebPage.objects.filter(id=p.id).exists()
    r = excon.post("/websites/", {"new_site": "1", "key": "radio", "name": "Radio One", "theme": "news"})
    assert r["Location"] == "/websites/radio/" and Site.objects.get(key="radio").theme == "news"
