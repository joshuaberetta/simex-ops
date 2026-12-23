"""Regressions from the review of SimexOS Mail's server side (views_inbox.py and around it)."""

from django.core.cache import caches
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ops import addresses, conf, desk, mail_search, push
from ops.models import Mail, PushSubscription, Team
from ops.tests.test_leaders import leader, setup_exercise
from ops.tests.test_ops import deliver_now, participant

AJAX = {"HTTP_X_REQUESTED_WITH": "fetch"}


def _inject(code="a"):
    deliver_now("1-15")
    return Mail.objects.get(team__code=code, owner=None, folder="inbox")


def _draft(c, m, body, key):
    r = c.post("/inbox/draft/", {"to": "p:undac-a-tl", "subject": "Re", "body": body, "in_reply_to": m.id,
                                 "draft_key": key}, **AJAX)
    return r.json()["id"]


def test_discarding_drafts_leaves_a_teammates_draft_of_the_same_conversation(excon):
    setup_exercise(excon)
    pa, po = participant("a", "Jane"), participant("a", "Omar")
    m = _inject()
    jane, omar = _draft(pa, m, "jane's", "abcdefgh12"), _draft(po, m, "omar's", "abcdefgh13")
    rows = po.get("/inbox/?folder=drafts").context["rows"]
    assert {r["thread"] for r in rows} == {m.thread} and len(rows) == 2  # both drafts, one conversation
    # The toolbar's Discard with script: the ticked draft's id (mail.js).
    po.post("/inbox/action/", {"action": "discard", "threads": m.thread, "draft_ids": omar})
    assert list(Mail.objects.filter(folder="drafts").values_list("id", flat=True)) == [jane]
    # Without script (the conversation only): the viewer's own drafts, never a teammate's.
    omar = _draft(po, m, "omar's again", "abcdefgh14")
    po.post("/inbox/action/", {"action": "discard", "threads": m.thread})
    assert list(Mail.objects.filter(folder="drafts").values_list("id", flat=True)) == [jane]


def test_trashing_a_conversation_keeps_the_reply_being_written(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    m = _inject()
    did = _draft(pa, m, "half written", "abcdefgh12")
    pa.post("/inbox/action/", {"action": "trash", "threads": m.thread}, **AJAX)
    assert Mail.objects.get(pk=m.pk).trashed_at and Mail.objects.get(pk=did).trashed_at is None
    assert len(pa.get("/inbox/?folder=drafts").context["rows"]) == 1
    assert [r["latest"].folder for r in pa.get("/inbox/?folder=trash").context["rows"]] == ["inbox"]


def test_a_draft_never_sent_adds_nobody_to_the_address_book(excon):
    setup_exercise(excon)
    conf.put("personal_mailboxes", "1")
    pa, po = participant("a", "Jane"), participant("a", "Omar")
    pa.post("/inbox/draft/", {"to": f"m:{po.person.id}", "subject": "x", "body": "hello", "draft_key": "abcdefgh12"}, **AJAX)
    assert pa.get("/inbox/").context["simex_js"]["book"] == []


def test_push_endpoint_is_a_push_service(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    bad = ["https://evil.example?x.push.apple.com", "https://evil.example#.push.apple.com",
           "https://10.0.0.5:8080?a=fcm.googleapis.com", "https://user@fcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x",
           "https://evilfcm.googleapis.com.evil.example/x", "http://fcm.googleapis.com/x", "https://evil.example\\@web.push.apple.com/x",
           "https://notfcm.googleapis.com/x"]
    for ep in bad:
        assert not push.endpoint_ok(ep), ep
        assert pa.post("/inbox/push/", {"endpoint": ep, "p256dh": "x", "auth": "y"}).status_code == 400
    good = ["https://fcm.googleapis.com/fcm/send/abc", "https://web.push.apple.com/QGk", "https://updates.push.services.mozilla.com/wpush/v2/x",
            "https://db5p.notify.windows.com/w/?token=x", "https://fcm.googleapis.com:443/x"]
    for ep in good:
        assert push.endpoint_ok(ep), ep
    assert pa.post("/inbox/push/", {"endpoint": good[0], "p256dh": "x", "auth": "y"}).status_code == 200
    assert list(PushSubscription.objects.values_list("endpoint", flat=True)) == [good[0]]


def test_odd_numbers_in_the_address_are_not_errors(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    assert pa.get("/inbox/?folder=l²").status_code == 200
    assert pa.get("/inbox/?folder=l" + "9" * 40).status_code == 200
    assert pa.post("/inbox/action/", {"action": "label_add", "threads": "x", "label": "²"}, **AJAX).status_code == 200
    assert pa.post("/inbox/action/", {"action": "move", "threads": "x", "to": "²"}, **AJAX).status_code == 200
    assert pa.post("/inbox/action/", {"action": "discard", "draft_ids": "²"}, **AJAX).status_code == 200
    assert pa.get("/inbox/?q=after:0001-01-01").status_code == 200
    assert mail_search.parse("after:0001-01-01").after is None and mail_search.parse("before:9999-12-31").before is None
    assert mail_search.parse("after:2026-03-05").after is not None
    la = leader("a")
    m = _inject()
    assert la.post(f"/inbox/team/t/{m.thread}/notes/", {"act": "add", "mail": "abc", "body": "x"}).status_code == 404
    assert la.post(f"/inbox/team/t/{m.thread}/notes/", {"act": "delete", "note": "²"}).status_code == 404
    excon.get("/inbox/desk/?own=²&p=²&t=²")
    assert excon.get("/inbox/desk/?folder=o²").status_code == 200 and excon.get("/inbox/desk/?folder=a²").status_code == 200


def test_senders_cost_no_query_each(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    ta = Team.objects.get(code="a")

    def queries(url):
        with CaptureQueriesContext(connection) as c:
            assert pa.get(url).status_code == 200
        return len(c)
    Mail.objects.create(team=ta, folder="inbox", from_name="P", from_addr="p0@x.org", persona="p0", subject="S", body="b")
    few = queries("/inbox/")
    for i in range(1, 40):
        Mail.objects.create(team=ta, folder="inbox", from_name=f"P{i}", from_addr=f"p{i}@x.org", persona=f"p{i}",
                            subject="S", body="b", thread="t")
    assert queries("/inbox/") <= few + 2
    assert queries("/inbox/t/t/") <= few + 20
    # The table itself: a team's address (now and under the first default), a member's, a persona's.
    conf.put("personal_mailboxes", "1")
    assert addresses.key_of(addresses.team_address(ta)) == f"t:{ta.id}"
    assert addresses.key_of(addresses.member_addresses()[pa.person.id].upper()) == f"m:{pa.person.id}"
    assert addresses.key_of("p0@x.org") is None and addresses.team_by_address("nobody@x.org") is None


def test_list_rows_keep_their_snippet_and_the_thread_view_its_neighbours(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    ta = Team.objects.get(code="a")
    for i in range(5):
        Mail.objects.create(team=ta, folder="inbox", from_name="P", from_addr="p@x.org", persona="p", subject=f"S{i}",
                            body=f"text number {i}", thread=f"t{i}")
    Mail.objects.create(team=ta, folder="sent", from_name="A", from_addr="a@x.org", persona="p", subject="S2",
                        body="our answer", thread="t2")
    page = pa.get("/inbox/")
    rows = page.context["rows"]
    assert [r["thread"] for r in rows] == ["t4", "t3", "t2", "t1", "t0"]
    assert b"text number 4" in page.content and b"text number 0" in page.content
    with CaptureQueriesContext(connection) as c:
        assert [r["latest"].body for r in rows] == [f"text number {i}" for i in (4, 3, 2, 1, 0)]  # read with the page
    assert len(c) == 0
    t = pa.get("/inbox/t/t3/").context
    assert (t["prev_t"], t["next_t"], t["pos"], t["total"]) == ("t4", "t2", 2, 5)
    t = pa.get("/inbox/t/t2/?folder=sent").context
    assert (t["prev_t"], t["next_t"], t["pos"], t["total"]) == (None, None, 1, 1)
    # A search and a row filter narrow the neighbours as they narrow the list.
    t = pa.get("/inbox/t/t3/?q=number").context
    assert (t["prev_t"], t["next_t"], t["total"]) == ("t4", "t2", 5)
    t = pa.get("/inbox/t/t0/?q=answered:yes").context  # the conversation read is kept in its list
    assert t["total"] == 2 and {t["prev_t"], t["next_t"]} == {"t2", None}
    Mail.objects.filter(thread="t1").update(starred=True)
    t = pa.get("/inbox/t/t1/?f=starred").context
    assert (t["prev_t"], t["next_t"], t["total"]) == (None, None, 1)


def test_a_send_still_going_is_not_sent_again(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    m = _inject()
    data = {"to": "p:undac-a-tl", "subject": "Re", "body": "once", "in_reply_to": m.id, "draft_key": "abcdefgh12"}
    lock = f"sending:{m.team_id}:abcdefgh12"
    caches["shared"].add(lock, 1, 60)  # another request holds this compose session
    r = pa.post("/inbox/send/", data, **AJAX)
    assert r.status_code == 503 and r.json()["sending"] and not Mail.objects.filter(author=pa.person).exists()
    caches["shared"].delete(lock)
    assert pa.post("/inbox/send/", data, **AJAX).json()["ok"]
    assert caches["shared"].get(lock) is None  # released
    again = pa.post("/inbox/send/", data, **AJAX).json()
    assert again["ok"] and again["again"] and Mail.objects.filter(author=pa.person, folder="sent").count() == 1
    caches["shared"].add(lock, 1, 60)  # sent, the lock not yet gone: answered as sent
    assert pa.post("/inbox/send/", data, **AJAX).json()["again"]


def test_desk_presence_is_shared_by_every_worker(excon):
    setup_exercise(excon)
    assert desk.presence("thread1", 1, "Ann", replying=True) == []
    assert desk.presence("thread1", 2, "Bo") == [{"name": "Ann", "replying": True}]
    assert caches["shared"].get("desk-presence:thread1")  # the file cache, not the per-process one
    assert desk.on_now(["thread1", "thread2"], 2) == {"thread1": [{"name": "Ann", "replying": True}]}
    assert desk.on_now(["thread2"], 2) == {}


def test_team_members_tab_counts(excon):
    setup_exercise(excon)
    conf.put("personal_mailboxes", "1")
    la, pa, po = leader("a"), participant("a", "Jane"), participant("a", "Omar")
    m = _inject()
    pa.get(f"/inbox/me/t/{m.thread}/")  # Jane read it
    with CaptureQueriesContext(connection) as c:
        people = {p.name: p for p in la.get("/inbox/members/").context["people"]}
    assert (people["Jane"].read, people["Jane"].unread, people["Omar"].read, people["Omar"].unread) == (1, 0, 0, 1)
    assert people["Jane"].wrote == 0 and not people["Jane"].alerts
    n = len(c)
    participant("a", "Zed"), participant("a", "Yan")
    with CaptureQueriesContext(connection) as c:
        la.get("/inbox/members/")
    assert len(c) <= n + 1  # not per member
