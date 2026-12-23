"""Regressions from the review of the newer apps (Messenger, the Assistant, the Drive, Files):
the desk's poll and a room a team opens, a read that isn't a room change, a late joiner and reply
quotes, a turn's Response after an edit or a deletion, uploads refused before they are read, the
Drive's Trash, the Assistant's answers left running and its limit at once, Word documents."""

import io
import xml.dom.minidom
import zipfile
from datetime import timedelta

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ops import ai, assistant, conf, docx_out, drive, file_index, messenger, simclock
from ops.models import (AssistantChat, AssistantFile, AssistantTurn, DriveFile, DriveFolder, DriveVersion, Mail, NpcReply,
                        PostAttachment, Response, Room, Team)
from ops.tests.test_assistant import Fake, on, world  # noqa: F401 (fixture)
from ops.tests.test_desk import desk_client
from ops.tests.test_leaders import leader
from ops.tests.test_messenger import F, poll, say
from ops.tests.test_messenger import on as chat_on
from ops.tests.test_messenger_desk import setup as desk_setup
from ops.tests.test_ops import participant


# --- Messenger ---------------------------------------------------------------------------------------

def test_the_desk_sees_a_chat_a_team_opens_while_its_rooms_are_cached(excon):
    desk_setup()
    dk = desk_client()
    pa, pb = participant("a", "Jane"), participant("b", "Bea")
    r0 = pb.post("/chat/new/", {"keys": ["p:wfp"]}, **F).json()["id"]
    say(pb, r0, "hi wfp")
    c0 = dk.get("/chat/desk/rooms/", **F).json()["c"]
    say(pb, r0, "more")
    c0 = poll(dk, c0, base="/chat/desk")["c"]  # the desk's room ids are cached from here
    rid = pa.post("/chat/new/", {"keys": ["p:mayor"]}, **F).json()["id"]
    say(pa, rid, "Hello Mayor, urgent")
    got = poll(dk, c0, base="/chat/desk")
    assert [r["id"] for r in got["rooms"]] == [rid] and got["rooms"][0]["section"] == "attention"


def test_a_read_by_someone_else_is_not_a_room_change_and_an_idle_poll_reads_little(excon):
    chat_on()
    pa, po = participant("a", "Jane"), participant("a", "Omar")
    pa.get("/chat/")
    po.get("/chat/")
    room = Room.objects.get(kind="team")
    p = say(pa, room.id, "Morning")
    c = pa.get("/chat/rooms/", **F).json()["c"]
    po.post(f"/chat/r/{room.id}/read/", {"upto": p["id"]}, **F)
    got = poll(pa, c, room.id)
    assert got["rooms"] == [] and got["unread"] is None and got["seen"][str(p["id"])] == 1
    # Omar's own read (on another device) does move his list.
    c2 = po.get("/chat/rooms/", **F).json()["c"]
    q = say(pa, room.id, "Again")
    po.post(f"/chat/r/{room.id}/read/", {"upto": q["id"]}, **F)
    mine = poll(po, c2, room.id)
    assert [r["unread"] for r in mine["rooms"]] == [0] and mine["unread"] == 0
    # Nothing new: a 204 before the room is looked up.
    with CaptureQueriesContext(connection) as queries:
        assert poll(po, mine["c"], room.id) is None
    assert not [x for x in queries.captured_queries if "ops_room" in x["sql"]]


def test_a_late_joiner_gets_no_quote_of_an_earlier_post(excon):
    chat_on()
    conf.put("chat_groups", "1")
    conf.put("chat_direct", "1")
    pa, po, pn = participant("a", "Jane"), participant("a", "Omar"), participant("a", "Nia")
    rid = pa.post("/chat/new/", {"keys": [f"m:{po.person.id}"], "title": "Plans"}, **F).json()["id"]
    first = say(pa, rid, "The password is tulip")
    pa.post(f"/chat/r/{rid}/settings/", {"act": "add", "keys": [f"m:{pn.person.id}"]}, **F)
    say(po, rid, "Noted", reply_to=first["id"])
    seen = pn.get(f"/chat/r/{rid}/posts/", **F).json()["posts"]
    assert "tulip" not in str(seen) and [p["reply"]["body"] for p in seen if p.get("reply")] == ["An earlier message"]
    theirs = po.get(f"/chat/r/{rid}/posts/", **F).json()["posts"]
    assert [p["reply"]["body"] for p in theirs if p.get("reply")] == ["The password is tulip"]


def test_a_turns_response_follows_edits_and_deletions(excon):
    desk_setup()
    pa = participant("a", "Jane")
    rid = pa.post("/chat/new/", {"keys": ["p:mayor"]}, **F).json()["id"]
    a = say(pa, rid, "Wrong chat, sorry")
    b = say(pa, rid, "Can we use the stadium?")
    r = Response.objects.get()
    assert pa.post(f"/chat/p/{a['id']}/edit/", {"body": "Dear Mayor"}, **F).status_code == 200
    r.refresh_from_db()
    assert r.text == "Dear Mayor\nCan we use the stadium?"
    pa.post(f"/chat/p/{a['id']}/delete/", {}, **F)
    r.refresh_from_db()
    assert r.text == "Can we use the stadium?" and r.status != "ignored"
    pa.post(f"/chat/p/{b['id']}/delete/", {}, **F)
    r.refresh_from_db()
    assert r.status == "ignored" and "stadium" not in r.text
    assert not NpcReply.objects.filter(response=r, status__in=["queued", "writing", "held"]).exists()


def test_the_same_send_twice_is_one_post_and_the_desk_opens_real_rooms_only(excon):
    desk_setup()
    pa = participant("a", "Jane")
    pa.get("/chat/")
    room = Room.objects.get(kind="team")
    v = messenger.ChatViewer(None, person=pa.person)
    one, new = messenger.post(v, room, "hello", client_key="k9")
    two, again = messenger.post(v, room, "hello", client_key="k9")
    assert new and not again and one.id == two.id
    dk = desk_client()
    ta = Team.objects.get(code="a")
    bad = [{"persona": "nobody", "key": f"t:{ta.id}"}, {"persona": "", "key": f"t:{ta.id}"},
           {"persona": "mayor", "key": "t:99999"}, {"persona": "mayor", "key": "m:99999"}]
    for data in bad:
        assert dk.post("/chat/desk/new/", data, **F).status_code == 400, data
    assert dk.post("/chat/desk/new/", {"persona": "mayor", "key": f"t:{ta.id}"}, **F).status_code == 200


# --- uploads ----------------------------------------------------------------------------------------

def test_uploads_over_the_limit_are_refused_before_they_are_read(excon, monkeypatch):
    chat_on()
    conf.put("drive_enabled", "1")
    conf.put("max_upload_mb", "1")
    assert conf.upload_limit() == 1024 * 1024
    pa = participant("a", "Jane")
    pa.get("/chat/")
    room = Room.objects.get(kind="team")
    big = lambda: SimpleUploadedFile("big.bin", b"x" * (1024 * 1024 + 1))  # noqa: E731
    r = pa.post(f"/chat/r/{room.id}/send/", {"body": "see", "files": big()}, **F)
    assert r.status_code == 400 and "1 MB" in r.json()["error"] and not PostAttachment.objects.exists()
    pa.post("/inbox/drive/act/", {"op": "upload", "files": big()})
    assert not DriveVersion.objects.exists()
    # Far too large a POST is answered before its body is read; ExCon's own uploads are not capped.
    monkeypatch.setattr("ops.middleware.UploadCap.FLOOR", 1024)  # the cap: ten files of the limit
    body = "x" * (10 * 1024 * 1024 + 1)
    r = pa.post(f"/chat/r/{room.id}/send/", {"body": body}, **F)
    assert r.status_code == 413 and r.json()["error"]
    assert pa.post("/inbox/drive/act/", {"op": "folder", "name": body}).status_code == 413
    assert excon.post("/assistants/settings/", {"assistant_prompt": body}).status_code == 302


# --- the Drive ---------------------------------------------------------------------------------------

def test_the_drives_trash_keeps_names_single_and_hides_what_is_in_a_trashed_folder(excon, on):  # noqa: F811
    conf.put("drive_enabled", "1")
    pa = participant("a", "Jane")
    ta = Team.objects.get(code="a")
    act = lambda **kw: pa.post("/inbox/drive/act/", kw, follow=True)  # noqa: E731
    up = lambda name, data=b"x", **kw: act(op="upload", files=SimpleUploadedFile(name, data), **kw)  # noqa: E731
    up("report.docx", b"v1")
    f1 = DriveFile.objects.get()
    act(op="trash", kind="file", id=f1.id)
    up("draft.docx", b"other")
    f2 = DriveFile.objects.get(name="draft.docx")
    act(op="rename", kind="file", id=f2.id, name="report.docx")
    r = act(op="restore", kind="file", id=f1.id)
    assert "rename one of them first" in r.content.decode()
    assert list(DriveFile.objects.filter(deleted_at__isnull=True).values_list("id", flat=True)) == [f2.id]
    # A new upload of that name is a version of the one there, not of the trashed namesake.
    up("report.docx", b"v2")
    assert f2.versions.count() == 2 and f1.versions.count() == 1
    # A folder in the Trash takes what is in it, however deep, out of search, Files and the Assistant.
    act(op="folder", name="Old")
    old = DriveFolder.objects.get(name="Old")
    act(op="folder", name="Sub", folder=old.id)
    sub = DriveFolder.objects.get(name="Sub")
    up("secret.txt", b"zzz", folder=sub.id)
    act(op="trash", kind="folder", id=old.id)
    assert drive.dead_folders(ta) == {old.id, sub.id}
    assert [f.name for f in drive.listing(ta, q="secret")[1]] == []
    assert "secret.txt" not in [f.name for f in assistant.Scope(pa.person).drive_files()]
    assert "secret.txt" not in [r["filename"] for r in file_index.rows("excon", file_index.Filters())]
    # Restoring the file brings its folders back.
    act(op="restore", kind="file", id=DriveFile.objects.get(name="secret.txt").id)
    assert drive.dead_folders(ta) == set()
    # Ids that aren't ids are a 404, not an error.
    assert pa.get("/inbox/drive/?folder=abc").status_code == 404
    assert pa.post("/inbox/drive/act/", {"op": "trash", "kind": "file", "id": "abc"}).status_code == 404


def test_files_never_gives_a_leader_a_draft_or_a_deleted_posts_file(excon):
    chat_on()
    pa = participant("a", "Jane")
    la = leader("a")
    ta = Team.objects.get(code="a")
    pa.get("/chat/")
    room = Room.objects.get(kind="team")
    p = say(pa, room.id, "see", files=SimpleUploadedFile("a.txt", b"abc"))
    a = PostAttachment.objects.get()
    assert file_index.visible("leader", ta, "c", a.id) is not None
    pa.post(f"/chat/p/{p['id']}/delete/", {}, **F)
    assert file_index.visible("leader", ta, "c", a.id) is None and file_index.visible("excon", None, "c", a.id)
    assert la.get(f"/inbox/files/c/{a.id}/").status_code == 404
    m = Mail.objects.create(team=ta, owner=pa.person, folder="drafts", thread="d1", subject="Draft")
    f = m.files.create(filename="d.txt", content_type="text/plain", size=1, data=b"d")
    assert file_index.visible("leader", ta, "m", f.id) is None and file_index.visible("desk", None, "m", f.id) is None


# --- the Assistant -----------------------------------------------------------------------------------

def test_an_answer_lost_with_its_thread_is_failed_after_its_last_beat(excon, on):  # noqa: F811
    w = world(excon)
    ai.set_client(Fake(["x"]))
    chat = AssistantChat.objects.create(person=w.pa.person, team=w.ta)
    now = timezone.now()
    t = AssistantTurn.objects.create(chat=chat, question="q", beat_at=now - assistant.STALE - timedelta(seconds=5),
                                     created_at=now - timedelta(hours=1))
    alive = AssistantTurn.objects.create(chat=AssistantChat.objects.create(person=w.pa.person, team=w.ta), question="q2",
                                         created_at=now - timedelta(hours=1), beat_at=now - timedelta(seconds=30))
    assert assistant.STALE < timedelta(minutes=20)  # was 28 minutes from the question, whatever it was doing
    got = w.pa.get(f"/assistant/turn/{t.id}/", headers={"x-requested-with": "fetch"}).json()["turn"]
    assert got["status"] == "failed" and "Ask again" in got["error"]
    alive.refresh_from_db()
    assert alive.status == "running"
    # Its person can stop a running answer even in a chat they deleted (it keeps them from asking).
    alive.chat.hidden_at = now
    alive.chat.save()
    assert w.pa.post(f"/assistant/turn/{alive.id}/stop/", headers={"x-requested-with": "fetch"}).status_code == 200
    alive.refresh_from_db()
    assert alive.status == "stopped"
    f = AssistantFile.objects.create(chat=alive.chat, filename="a.txt", size=1, data=b"a")
    assert w.pa.get(f"/assistant/file/{f.id}/").status_code == 404  # a deleted chat's file is gone for them


def test_the_assistant_is_busy_at_its_limit_and_a_refused_file_leaves_nothing(excon, on, monkeypatch):  # noqa: F811
    w = world(excon)
    ai.set_client(Fake(["x"]))
    other = participant("a", "Omar")
    chat = AssistantChat.objects.create(person=other.person, team=w.ta)
    AssistantTurn.objects.create(chat=chat, question="q", beat_at=timezone.now())
    monkeypatch.setattr(assistant, "MAX_RUNNING", 1)
    r = w.pa.post("/assistant/ask/", {"question": "Hello"}, headers={"x-requested-with": "fetch"})
    assert r.status_code == 503 and "busy" in r.json()["error"]
    monkeypatch.setattr(assistant, "MAX_RUNNING", 8)
    monkeypatch.setattr(assistant, "MAX_FILE_BYTES", 10)
    r = w.pa.post("/assistant/ask/", {"question": "Read", "files": [SimpleUploadedFile("ok.txt", b"tiny"),
                                                                   SimpleUploadedFile("big.txt", b"x" * 50)]},
                  headers={"x-requested-with": "fetch"})
    assert r.status_code == 400 and "big.txt" in r.json()["error"]
    assert not AssistantFile.objects.exists() and not AssistantChat.objects.filter(person=w.pa.person).exists()


def test_a_member_gets_scenario_times_from_the_assistant(excon, on):  # noqa: F811
    w = world(excon)
    ai.set_client(Fake(["x"]))
    conf.put("sim_anchor", "2031-03-14T09:00")
    conf.put("sim_enabled", "1")
    sc = assistant.Scope(w.pa.person)
    sim = simclock.parse("2031-03-14T15:30")
    assert sc.when(timezone.now(), sim) == "Fri 14 Mar 15:30"  # the exercise's time zone, not UTC
    assert sc.when(timezone.now(), None) == ""  # never the real date
    chat = AssistantChat.objects.create(person=w.pa.person, team=w.ta)
    AssistantTurn.objects.create(chat=chat, question="q", status="done", sim_at=sim)
    rows = w.pa.get("/assistant/chats/", headers={"x-requested-with": "fetch"}).json()["chats"]
    assert rows[0]["at"]["day"] == "Fri 14 Mar"


def test_code_in_an_answer_is_escaped_once():
    html = assistant.render_md("Use `<b>` and `a && b`:\n\n```\nif a < b & c:\n```\n\n<script>alert(1)</script>")
    assert "<code>&lt;b&gt;</code>" in html and "&amp;lt;" not in html and "&amp;amp;" not in html
    assert "<script" not in html and "&lt;script" in html


def test_word_documents_keep_underscores_and_survive_control_characters():
    xml_of = lambda md: zipfile.ZipFile(io.BytesIO(docx_out.build(md, "T\x0c"))).read("word/document.xml").decode()  # noqa: E731
    doc = xml_of("See needs_assessment_v2.xlsx at https://x.org/a_b_c and _this_ \x0c page \x01.")
    xml.dom.minidom.parseString(doc)
    assert "needs_assessment_v2.xlsx" in doc and "https://x.org/a_b_c" in doc
    assert '<w:i/></w:rPr><w:t xml:space="preserve">this</w:t>' in doc
    cache.clear()
