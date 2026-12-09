"""The websites' MCP server (ops/mcp.py), on the made-up site of test_website.py."""

import base64
import json

from django.contrib.auth.models import User
from django.test import Client

from ops import mcp
from ops.models import Audit, McpToken, WebFile, WebPage, WebRevision
from ops.tests.test_website import PNG, load, visitor


def rpc(c, key, method, params=None, id_=1):
    body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if id_ is not None:
        body["id"] = id_
    return c.post("/mcp/", json.dumps(body), content_type="application/json",
                  **({"HTTP_AUTHORIZATION": f"Bearer {key}"} if key else {}))


def tool(c, auth, tool_name, **args):
    r = rpc(c, auth, "tools/call", {"name": tool_name, "arguments": args}).json()["result"]
    return r["structuredContent"], r["isError"]


def excon_key():
    u = User.objects.get(username="undac")
    return mcp.new_token(u, "test")[0]


def test_only_an_excon_key_opens_it(excon):
    c = Client()
    assert rpc(c, None, "ping").status_code == 401
    assert rpc(c, "smx_wrong", "ping").status_code == 401
    assert c.get("/mcp/").status_code == 405
    key = excon_key()
    r = rpc(c, key, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}).json()
    assert r["result"]["protocolVersion"] == "2025-06-18" and "drafts" in r["result"]["instructions"].lower()
    assert rpc(c, key, "notifications/initialized", id_=None).status_code == 202
    names = {t["name"] for t in rpc(c, key, "tools/list").json()["result"]["tools"]}
    assert {"list_sites", "save_page", "publish_page", "upload_file", "undo_change", "create_site"} <= names
    McpToken.objects.update(revoked_at="2030-01-01T00:00Z")
    assert rpc(c, key, "ping").status_code == 401
    member = User.objects.create_user("someone", password="x")
    assert rpc(c, mcp.new_token(member)[0], "ping").status_code == 401  # not ExCon


def test_an_ai_app_writes_a_page_a_participant_sees_once_published(excon):
    load()
    c, key = Client(), excon_key()
    sites, err = tool(c, key, "list_sites")
    assert not err and sites["sites"][0]["key"] == "testweb"
    out, err = tool(c, key, "upload_file", site="testweb", path="photos/clinic.png",
                    data_base64=base64.b64encode(PNG).decode())
    assert not err and WebFile.objects.get(path="photos/clinic.png").content() == PNG
    out, err = tool(c, key, "save_page", site="testweb", path="news/clinic/", title="Clinic opens", kind="post",
                    body="Open **today**. ![Clinic](/files/photos/clinic.png)", date="2035-05-18T10:00",
                    release={"serial": "3-14"})
    assert not err and out["status"] == "draft" and out["saved"] == "created as a draft"
    p = WebPage.objects.get(path="news/clinic/")
    assert p.format == "md" and 'src="/__site__/files/photos/clinic.png"' in p.html and p.release_serial == "3-14"
    assert WebRevision.objects.get(page=p).via == "mcp" and Audit.objects.filter(user="undac", action="web_page_create").exists()
    out, err = tool(c, key, "save_page", site="testweb", path="news/clinic/", status="publish", featured="photos/none.png")
    assert err and "no file" in out["error"]
    tool(c, key, "save_page", site="testweb", path="news/clinic/", release={})
    out, _ = tool(c, key, "publish_page", site="testweb", path="news/clinic/", publish=True)
    assert out["on_site"] and "Clinic opens" in visitor().get("/web/testweb/news/").content.decode()
    found, _ = tool(c, key, "search", query="clinic")
    assert found["results"][0]["path"] == "news/clinic/"
    page, _ = tool(c, key, "get_page", site="testweb", path="news/clinic/")
    assert page["body"].startswith("Open **today**") and page["url"].endswith("/web/testweb/news/clinic/")
    changes, _ = tool(c, key, "list_changes", site="testweb", path="news/clinic/")
    assert [x["action"] for x in changes["changes"]] == ["publish", "edit", "create"]
    tool(c, key, "undo_change", site="testweb", change_id=changes["changes"][0]["id"])
    assert WebPage.objects.get(path="news/clinic/").status == "draft"
    out, _ = tool(c, key, "set_menu", site="testweb", menu="social", entries=[{"title": "Clinic", "page": "news/clinic/"}])
    assert out["entries_saved"] == 1
    out, err = tool(c, key, "create_site", key="radio", name="Radio One", theme="news")
    assert not err and out["key"] == "radio"
    out, err = tool(c, key, "get_page", site="nowhere", path="x/")
    assert err and "list_sites" in out["error"]


def test_excon_makes_and_revokes_keys(excon):
    r = excon.post("/websites/", {"mcp_new": "My laptop"})
    page = excon.get("/websites/").content.decode()
    t = McpToken.objects.get(name="My laptop")
    assert "smx_" in page and t.prefix in page
    assert "smx_" not in excon.get("/websites/").content.decode().replace(t.prefix, "")  # shown once
    excon.post("/websites/", {"mcp_revoke": t.id})
    assert McpToken.objects.get(id=t.id).revoked_at


def test_an_ai_apps_change_to_a_live_page_waits_for_approval(excon):
    load()
    c, key = Client(), excon_key()
    out, err = tool(c, key, "save_page", site="testweb", path="taxis/", title="Cabs and buses")
    assert not err and out["saved"] == "held for approval" and out["changes_waiting"] == ["title"]
    assert WebPage.objects.get(path="taxis/").title == "Taxis"
    assert "Taxis" in visitor().get("/web/testweb/taxis/").content.decode()
    page = excon.get(f"/websites/testweb/pages/{WebPage.objects.get(path='taxis/').id}/").content.decode()
    assert "waiting for approval" in page and "Cabs and buses" in page
    assert "1 change waiting" in excon.get("/websites/").content.decode()
    tool(c, key, "publish_page", site="testweb", path="taxis/", publish=True)
    p = WebPage.objects.get(path="taxis/")
    assert p.title == "Cabs and buses" and not p.pending and p.status == "publish"
    tool(c, key, "save_page", site="testweb", path="taxis/", title="Again")
    excon.post(f"/websites/testweb/pages/{p.id}/", {"do": "discard"})
    assert WebPage.objects.get(id=p.id).title == "Cabs and buses" and not WebPage.objects.get(id=p.id).pending
    tool(c, key, "save_page", site="testweb", path="taxis/", title="Third")
    excon.post(f"/websites/testweb/pages/{p.id}/", {"do": "approve"})
    assert WebPage.objects.get(id=p.id).title == "Third"


def test_pictures_are_sized_up_and_fetched_only_from_the_public_web(excon, monkeypatch):
    import struct
    from ops import web_media
    load()
    c, key = Client(), excon_key()
    big = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 4000, 3000) + b"0" * 40
    out, err = tool(c, key, "upload_file", site="testweb", path="photos/big.png", data_base64=base64.b64encode(big).decode())
    assert not err and out["picture"] == {"width": 4000, "height": 3000} and "1600 px" in out["note"]
    out, err = tool(c, key, "upload_file", site="testweb", path="photos/wrong.jpg", data_base64=base64.b64encode(big).decode())
    assert err and ".png" in out["error"]
    for url in ("http://127.0.0.1/x.png", "http://10.0.0.5/x.png", "http://169.254.169.254/latest", "file:///etc/passwd",
                "http://localhost:8000/x.png"):
        out, err = tool(c, key, "upload_file", site="testweb", path="photos/x.png", url=url)
        assert err, url
    monkeypatch.setattr(web_media, "fetch", lambda url: (PNG, "image/png"))
    out, err = tool(c, key, "upload_file", site="testweb", path="photos/web.png", url="https://example.org/x.png")
    assert not err and WebFile.objects.get(path="photos/web.png").content() == PNG
    assert web_media.image_info(b"\xff\xd8\xff\xc0\x00\x11\x08\x02\x58\x03\x20" + b"0" * 20) == {"type": "jpeg", "width": 800, "height": 600}


def test_the_app_reads_only_what_participants_have(excon):
    from ops.models import Inject, KbDocument, Message
    c, key = Client(), excon_key()
    KbDocument.objects.create(key="a", title="Country profile", text="The river Zed floods.", release="all")
    KbDocument.objects.create(key="b", title="Secret plan", text="The river Zed dam fails.", release="no")
    KbDocument.objects.create(key="c", title="Sitrep 3", text="The river Zed rose.", release="with", serial="3-14")
    out, _ = tool(c, key, "library", query="river Zed")
    assert [d["title"] for d in out["documents"]] == ["Country profile"]
    _, err = tool(c, key, "read_library", key="b")
    assert err
    inj = Inject.objects.create(mel_id="3-14")
    Inject.objects.create(mel_id="4-01")
    Message.objects.create(inject=inj, kind="live", idem_key="m1", from_addr="x", status="sent", subject="Floods rising",
                           body="The Zed is rising.")
    out, _ = tool(c, key, "library", query="river Zed")
    assert {d["title"] for d in out["documents"]} == {"Country profile", "Sitrep 3"}
    out, _ = tool(c, key, "delivered_injects")
    assert [i["serial"] for i in out["injects"]] == ["3-14"] and out["injects"][0]["subject"] == "Floods rising"


def test_a_big_picture_is_made_to_fit():
    import io

    import pytest
    Image = pytest.importorskip("PIL.Image")
    from ops import web_media
    buf = io.BytesIO()
    Image.new("RGB", (3000, 1500), (40, 120, 60)).save(buf, "JPEG", quality=95)
    data, note = web_media.fit(buf.getvalue())
    assert web_media.image_info(data)["width"] == 2000 and "2000×1000" in note
    small, note = web_media.fit(buf.getvalue(), max_side=800)
    assert web_media.image_info(small) == {"type": "jpeg", "width": 800, "height": 400}
    tiny = io.BytesIO()
    Image.new("RGB", (100, 50)).save(tiny, "PNG")
    assert web_media.fit(tiny.getvalue()) == (tiny.getvalue(), "")
