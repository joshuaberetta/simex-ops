"""Regression tests for the delivery-core review: Start afresh and idempotency keys, a backup
taken as one snapshot, odd inbound email, an idempotent fetch, disarming mid-send, the blob
sweep, Retry-After, recipient chunks and stranded pending Messages."""
import json
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from ops import backup, blobstore, conf, delivery, documents, inbound, mailer, render, reset
from ops.models import (Attachment, Blob, FileText, Inject, Mail, Message, Person, Response, ResponseAttachment,
                        Team)


def _inject(channel="email", **kw):
    t = Team.objects.filter(is_test=False, active=True).order_by("id").first()
    t.email = "teama@real.org"
    t.save()
    return Inject.objects.create(mel_id="RV-1", subject="S", body="B", sender_local="ocha", channel=channel,
                                 delivery="each_team", team_ids=[t.id], status="scheduled",
                                 send_at=timezone.now() - timedelta(seconds=5), **kw), t


# --- 1: Start afresh never reuses a rehearsal's idempotency keys ----------------------------------

def test_start_afresh_keeps_attempt_so_keys_differ():
    conf.put("live_armed", "1")
    inj, _ = _inject(reply_to="x@real.org")
    delivery.tick()
    sent = mailer.get().sent
    first = [k for _, k in sent]
    assert first == [f"live-{inj.id}-a1-0"]
    reset.start_afresh()
    inj.refresh_from_db()
    assert inj.status == "scheduled" and inj.attempt == 1
    delivery.tick()
    second = [k for _, k in sent[len(first):]]
    assert second == [f"live-{inj.id}-a2-0"]


# --- 6: an inject caught mid-send goes back on the schedule ---------------------------------------

def test_start_afresh_reschedules_a_sending_inject():
    conf.put("live_armed", "1")
    inj, _ = _inject(channel="inapp")
    Inject.objects.filter(pk=inj.pk).update(status="sending", attempt=1, send_at=timezone.now() + timedelta(hours=1))
    reset.start_afresh()
    inj.refresh_from_db()
    assert inj.status == "scheduled"
    delivery.tick()
    assert not Mail.objects.filter(inject=inj).exists()  # not before its time


# --- 2: the backup -----------------------------------------------------------------------------------

def test_backup_streams_and_restores():
    inj, _ = _inject(channel="inapp")
    documents.put_attachment(inj, "doc.txt", b"hello")
    chunks = backup.export_stream()
    head = next(chunks)  # a generator: nothing is built in memory first
    assert head.startswith('{"format"')
    data = json.loads(head + "".join(chunks))
    Inject.objects.all().delete()
    backup.restore(data)
    a = Attachment.objects.get(inject__mel_id="RV-1")
    assert a.content() == b"hello"


def test_backup_stream_closed_early_leaves_no_transaction_open():
    from django.db import connection
    was = connection.in_atomic_block
    chunks = backup.export_stream()
    next(chunks)
    chunks.close()
    assert connection.in_atomic_block == was
    assert Team.objects.exists()  # the connection is usable


# --- 3: odd inbound email ----------------------------------------------------------------------------

def test_inbound_long_and_nul_values_are_cut():
    d = {"from": f'"{"N" * 300}" <a@b.org>', "to": [f"ocha+{'x' * 40}@{settings.MAIL_DOMAIN}"],
         "subject": "hel\x00lo", "created_at": 12345}  # a created_at that is no string, too
    r = inbound._new_email("e-long", d)
    assert len(r.reply_token) == 20 and len(r.from_name) == 200 and r.subject == "hello"
    r2 = inbound._new_email("e-long2", {"from": "a@b.org", "to": [f"{'p' * 200}@{settings.MAIL_DOMAIN}"]})
    assert len(r2.persona) == 120


def test_sync_goes_on_after_an_email_it_cannot_take(monkeypatch):
    m = mailer.get()
    now = timezone.now().isoformat()
    to = [f"ocha@{settings.MAIL_DOMAIN}"]
    m.received["bad"] = {"from": "a@b.org", "to": to, "subject": "bad", "created_at": now}
    m.received["good"] = {"from": "a@b.org", "to": to, "subject": "good", "text": "t", "created_at": now}
    real = inbound._new_email

    def new(rid, item):
        if rid == "bad":
            raise ValueError("value too long")
        return real(rid, item)
    monkeypatch.setattr(inbound, "_new_email", new)
    added, _ = inbound.sync()
    assert added == 1 and Response.objects.filter(resend_id="good").exists()
    # ... and a fetch that fails doesn't stop the fetches after it
    Response.objects.filter(resend_id="good").update(received_at=timezone.now() - timedelta(minutes=5))
    r0 = Response.objects.create(channel="email", resend_id="gone", received_at=timezone.now() - timedelta(hours=1))
    inbound.sync()
    r0.refresh_from_db()
    assert not r0.fetched and r0.error
    assert Response.objects.get(resend_id="good").fetched


def test_fetch_strips_nul_and_long_message_id():
    m = mailer.get()
    m.received["e-nul"] = {"from": "a@b.org", "to": [f"ocha@{settings.MAIL_DOMAIN}"], "subject": "x",
                           "text": "a\x00b", "headers": {"x-a": "1\x002"}, "message_id": "<" + "m" * 600 + ">"}
    r = inbound._new_email("e-nul", m.received["e-nul"])
    inbound.fetch(r.id)
    r.refresh_from_db()
    assert r.fetched and r.text == "ab" and r.headers == {"x-a": "12"} and len(r.message_id_header) == 400


# --- 5: fetch is idempotent ----------------------------------------------------------------------------

def test_fetch_retry_keeps_one_copy_of_each_file():
    m = mailer.get()
    m.received["e1"] = {"from": "a@b.org", "to": [f"ocha@{settings.MAIL_DOMAIN}"], "subject": "x", "text": "t",
                        "attachments": [{"filename": "a.txt", "size": 3}, {"filename": "b.txt", "size": 3}]}
    r = inbound._new_email("e1", m.received["e1"])
    calls, orig = {"n": 0}, m.download

    def flaky(url, mx):
        calls["n"] += 1
        if url.endswith("b.txt") and calls["n"] < 5:
            raise RuntimeError("net")
        return orig(url, mx)
    m.download = flaky
    inbound.fetch(r.id)
    r.refresh_from_db()
    assert not r.fetched and "net" in r.error and not ResponseAttachment.objects.filter(response=r).exists()
    inbound.fetch(r.id)
    inbound.fetch(r.id)
    inbound.fetch(r.id)  # fetched already: nothing more
    r.refresh_from_db()
    assert r.fetched and r.error is None
    assert sorted(ResponseAttachment.objects.filter(response=r).values_list("filename", flat=True)) == ["a.txt", "b.txt"]


# --- 8: disarming stops a live inject part-way ------------------------------------------------------

def test_disarm_stops_live_messages_and_rearming_resumes():
    conf.put("live_armed", "1")
    inj, _ = _inject(channel="inapp")
    Inject.objects.filter(pk=inj.pk).update(status="sending", attempt=1)
    conf.put("live_armed", "0")
    delivery.process_live(inj.id)  # as a send in flight when ExCon disarms
    inj.refresh_from_db()
    assert inj.status == "sending" and not Mail.objects.filter(inject=inj).exists()
    assert set(Message.objects.filter(inject=inj).values_list("status", flat=True)) == {"pending"}
    conf.put("live_armed", "1")
    delivery.tick()
    inj.refresh_from_db()
    assert inj.status == "sent" and Mail.objects.filter(inject=inj).exists()


# --- 9: the sweep ----------------------------------------------------------------------------------------

def test_sweep_spares_a_blob_taken_again():
    inj, _ = _inject(channel="inapp")
    old = timezone.now() - timedelta(days=30)
    free = blobstore.put(b"nobody holds this")
    a = documents.put_attachment(inj, "doc.txt", b"held")
    Blob.objects.update(created_at=old)
    real = blobstore.referenced
    blobstore.referenced = lambda: set()  # as if doc.txt's row was saved after the list was made
    try:
        n = blobstore.sweep(grace_days=7)
    finally:
        blobstore.referenced = real
    assert n == 1 and not Blob.objects.filter(pk=free.pk).exists()
    assert not blobstore.store().exists(blobstore.key_of(free.sha256))
    a.refresh_from_db()
    assert a.content() == b"held"


# --- 10: Retry-After ------------------------------------------------------------------------------------

def test_retry_after_is_parsed_and_capped():
    assert mailer._retry_after("2", 1) == 2
    assert mailer._retry_after("3600", 1) == mailer.RETRY_AFTER_MAX
    assert mailer._retry_after("Wed, 21 Oct 2026 07:28:00 GMT", 4) == 4
    assert mailer._retry_after(None, 8) == 8
    assert mailer._retry_after("-5", 2) == 2 and mailer._retry_after("nan", 2) == 2


# --- 11: recipient chunks -------------------------------------------------------------------------------

def _draft(to, cc, bcc):
    return render.Draft(target="x", from_addr="a@b.org", reply_to=None, to=to, cc=cc, bcc=bcc, subject="s", body="b",
                        footer="", attachment_ids=[])


def test_chunks_fit_and_nothing_is_dropped():
    addrs = [f"p{i}@real.org" for i in range(120)]
    out = delivery.chunk([_draft(addrs[:10], addrs[10:12], addrs[12:])])
    assert all(len(d.to) + len(d.cc) + len(d.bcc) <= 50 for d in out)
    assert [a for d in out for a in d.bcc] == addrs[12:]
    whole = delivery.chunk([_draft(addrs[:60], [], [])])  # nothing to split: kept, with a warning
    assert len(whole) == 1 and len(whole[0].to) == 60 and whole[0].warnings
    assert len(delivery.chunk([_draft(addrs[:1], [], addrs[1:40])])) == 1


# --- 12: stranded pending Messages ----------------------------------------------------------------------

def _stranded(kind, age, **kw):
    t = Team.objects.filter(is_test=False, active=True).order_by("id").first()
    return Message.objects.create(kind=kind, channel="inapp", idem_key=f"strand-{kind}-{age}", from_addr='"OCHA" <ocha@x.org>',
                                  to=[t.name], subject="Left behind", body="b", persona="ocha", team=t, inbox_team=t,
                                  created_at=timezone.now() - age, **kw)


def test_tick_resumes_recent_stranded_messages_once():
    fresh = _stranded("desk", timedelta(seconds=5))
    stuck = _stranded("desk", timedelta(minutes=5))
    old = _stranded("reply", timedelta(days=2))
    login = _stranded("login", timedelta(minutes=5))  # sends itself (ops/logins.py): never resumed
    delivery.tick()
    delivery.tick()
    for m in (fresh, stuck, old, login):
        m.refresh_from_db()
    assert stuck.status == "sent" and Mail.objects.filter(message=stuck, folder="inbox", owner=None).count() == 1
    assert fresh.status == old.status == login.status == "pending"


def test_stranded_followup_waits_for_arming():
    m = _stranded("followup", timedelta(minutes=5))
    delivery.tick()
    m.refresh_from_db()
    assert m.status == "pending"
    conf.put("live_armed", "1")
    delivery.tick()
    m.refresh_from_db()
    assert m.status == "sent"


# --- 4 (the rest of it): a replaced document's text for search is read again ---------------------------

def test_replacing_a_document_drops_its_search_text():
    inj, _ = _inject(channel="inapp")
    a = documents.put_attachment(inj, "doc.txt", b"one")
    FileText.objects.create(attachment_id=a.id, text="one")
    documents.put_attachment(inj, "doc.txt", b"two")
    assert not FileText.objects.filter(attachment_id=a.id).exists()


def test_each_person_first_name_placeholder():
    conf.put("live_armed", "1")
    inj, t = _inject()
    Inject.objects.filter(pk=inj.pk).update(delivery="each_person", body="Dear {first_name}")
    p = Person.objects.participants().filter(team=t, active=True).exclude(email="").first() or Person.objects.create(
        name="Jane Doe", team=t, email="jane@real.org", role="member")
    inj.refresh_from_db()
    drafts, _ = render.build_email(inj, conf.get_all())
    mine = next(d for d in drafts if d.person_id == p.id)
    assert mine.body == f"Dear {p.first_name}"
