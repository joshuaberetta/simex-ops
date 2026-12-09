"""SimexOS Mail offline (templates/ops/mail/sw.js, static/ops/mail_offline.js): pages saved ahead
by the service worker mark nothing read and record nothing; an Outbox sending a message again
sends it once; where offline is on."""

import json

from ops import conf
from ops.models import Event, Mail, MailAttachment, Team
from ops.tests.test_desk import FETCH, setup
from ops.tests.test_ops import deliver_now, participant

AHEAD = {"HTTP_X_SIMEX_PREFETCH": "1"}


def config(page):
    html = page.content.decode()
    start = html.index('<script id="simex-config" type="application/json">') + len('<script id="simex-config" type="application/json">')
    return json.loads(html[start:html.index("</script>", start)])


def test_a_conversation_saved_ahead_is_not_read_until_opened(excon):
    setup(excon)
    deliver_now("3-13")
    pa = participant("a")
    got = Mail.objects.get(team__code="a", owner=None, folder="inbox")
    assert pa.get(f"/inbox/t/{got.thread}/", **AHEAD).status_code == 200
    got.refresh_from_db()
    assert got.read_at is None and not Event.objects.filter(type="read").exists()
    pa.get(f"/inbox/t/{got.thread}/")  # opened for real (online, or the Outbox once back online)
    got.refresh_from_db()
    assert got.read_at is not None and Event.objects.filter(type="read", person=pa.person).count() == 1


def test_a_file_saved_ahead_is_no_download(excon):
    setup(excon)
    deliver_now("3-13")
    pa = participant("a")
    got = Mail.objects.get(team__code="a", owner=None, folder="inbox")
    f = MailAttachment.objects.create(mail=got, filename="sitrep.pdf", content_type="application/pdf", size=4, data=b"%PDF")
    r = pa.get(f"/inbox/file/{f.id}/", **AHEAD)
    assert r.status_code == 200 and r.content == b"%PDF"
    assert not Event.objects.filter(type="download").exists()
    pa.get(f"/inbox/file/{f.id}/")
    assert Event.objects.filter(type="download").count() == 1


def test_the_outbox_sending_again_sends_once(excon):
    setup(excon)
    deliver_now("3-13")
    pa = participant("a")
    got = Mail.objects.get(team__code="a", owner=None, folder="inbox")
    msg = {"to": "p:donotreply", "subject": "Re: News", "body": "On our way.", "in_reply_to": got.id,
           "draft_key": "5f0c8a9e-1d2b-4c3d-8e9f-0a1b2c3d4e5f"}
    first = pa.post("/inbox/send/", msg, headers=FETCH).json()
    again = pa.post("/inbox/send/", msg, headers=FETCH).json()  # its answer never reached the device
    assert first["ok"] and again["ok"] and again["again"] and again["thread"] == first["thread"]
    assert Mail.objects.filter(team__code="a", owner=None, folder="sent").count() == 1
    # Another team's key is not this team's.
    pb = participant("b")
    gb = Mail.objects.get(team__code="b", owner=None, folder="inbox")
    r = pb.post("/inbox/send/", {**msg, "in_reply_to": gb.id}, headers=FETCH).json()
    assert r["ok"] and "again" not in r
    assert Mail.objects.filter(team__code="b", owner=None, folder="sent").count() == 1


def test_where_offline_is_on(excon):
    setup(excon)
    pa = participant("a")
    cfg = config(pa.get("/inbox/"))
    assert cfg["offline"] and cfg["uid"] == pa.person.user_id and cfg["prefetch"] == 20
    assert b"data-offline-bar" in pa.get("/inbox/").content and b"mail_offline.js" in pa.get("/inbox/").content
    ta = Team.objects.get(code="a")
    assert not config(excon.get(f"/inbox/as/{ta.id}/"))["offline"]  # ExCon's read-only views: never
    assert b"data-offline-bar" not in excon.get(f"/inbox/as/{ta.id}/").content
    conf.put("offline_mail", "0")
    assert not config(pa.get("/inbox/"))["offline"]


def test_the_service_worker_keeps_the_app_files(client):
    r = client.get("/inbox/sw.js")
    body = r.content.decode()
    assert r["Cache-Control"] == "no-cache" and r["Content-Type"].startswith("application/javascript")
    assert "/static/ops/mail_offline.js" in body and "/static/ops/mail.js" in body
    assert 'const VERSION = "' in body and "{{" not in body and "X-Simex-Prefetch" in body
    assert "/inbox/as/" in body or "as\\/" in body  # ExCon's views are never kept


def test_settings_save_offline(excon):
    excon.post("/settings/", {"footer": "x", "offline_prefetch": "500", "max_upload_mb": "10"})
    assert conf.get("offline_mail") == "0" and conf.get("offline_prefetch") == "200"
    excon.post("/settings/", {"footer": "x", "offline_mail": "1", "offline_prefetch": "5", "max_upload_mb": "10"})
    assert conf.get("offline_mail") == "1" and conf.get("offline_prefetch") == "5"


# --- SimexOS Messenger offline (templates/ops/chat/sw.js, messenger.js) ---------------------------------

def mx_config(page):
    html = page.content.decode()
    tag = '<script id="mx-config" type="application/json">'
    start = html.index(tag) + len(tag)
    return json.loads(html[start:html.index("</script>", start)])


def test_messenger_offline_for_members_and_leaders_only(excon):
    from ops.tests.test_leaders import leader
    from ops.tests.test_messenger import on
    on()
    pa = participant("a")
    cfg = mx_config(pa.get("/chat/"))
    assert cfg["offline"] and cfg["uid"] == pa.person.user_id
    assert b"data-net" in pa.get("/chat/").content and b"data-sheet" in pa.get("/chat/").content
    tl = leader("a")
    assert mx_config(tl.get("/chat/"))["offline"] and not mx_config(tl.get("/chat/team/"))["offline"]  # read-only: never kept
    conf.put("offline_mail", "0")
    assert not mx_config(pa.get("/chat/"))["offline"]


def test_messenger_service_worker_keeps_the_app(client):
    body = client.get("/chat/sw.js").content.decode()
    assert "/static/ops/messenger.js" in body and "{{" not in body
    assert "simex-chat-pages" in body and '"hello"' in body and '"clear"' in body


def test_messenger_resend_is_one_post(excon):
    from ops.tests.test_messenger import on
    on()
    pa = participant("a")
    pa.get("/chat/")
    rid = pa.get("/chat/rooms/", headers=FETCH).json()["rooms"][0]["id"]
    for _ in range(2):  # the outbox sending again after a lost answer
        r = pa.post(f"/chat/r/{rid}/send/", {"body": "Offline hello", "client_key": "k" * 32}, headers=FETCH)
        assert r.status_code == 200
    from ops.models import Post
    assert Post.objects.filter(body="Offline hello").count() == 1


def test_messenger_reaction_set_is_idempotent(excon):
    from ops.models import Post, PostReaction
    from ops.tests.test_messenger import on
    on()
    pa = participant("a")
    pa.get("/chat/")
    rid = pa.get("/chat/rooms/", headers=FETCH).json()["rooms"][0]["id"]
    pid = pa.post(f"/chat/r/{rid}/send/", {"body": "Road cut", "client_key": "r" * 32}, headers=FETCH).json()["post"]["id"]
    for _ in range(2):  # sent again by the outbox: still on, not toggled off
        assert pa.post(f"/chat/p/{pid}/react/", {"emoji": "👍", "set": "1"}, headers=FETCH).status_code == 200
    assert PostReaction.objects.filter(post_id=pid).count() == 1
    for _ in range(2):
        pa.post(f"/chat/p/{pid}/react/", {"emoji": "👍", "set": "0"}, headers=FETCH)
    assert not PostReaction.objects.filter(post_id=pid).exists()
    pa.post(f"/chat/p/{pid}/react/", {"emoji": "👍"}, headers=FETCH)  # no set: a toggle, as before
    assert PostReaction.objects.filter(post_id=pid).exists() and Post.objects.get(pk=pid)
