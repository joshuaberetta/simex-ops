"""Second pass of the review: what the first round of fixes left or broke."""

from django.test import Client

from ops import conf, delivery
from ops.models import Inject, Message, Sender, Team

from .conftest import *  # noqa: F401,F403


def _live(n=2):
    conf.put("channel_mode", "inapp")
    Sender.objects.get_or_create(local_part="ocha", defaults={"display_name": "OCHA"})
    teams = list(Team.objects.filter(is_test=False)[:n])
    inj = Inject.objects.create(mel_id="S-1", subject="Hello", body="Body", sender_local="ocha", status="sending",
                                team_ids=[t.id for t in teams], attempt=1)
    for t in teams:
        Message.objects.create(inject=inj, kind="live", team=t, inbox_team=t, channel="inapp", status="pending",
                               subject="Hello", text="Body", from_addr="OCHA <ocha@example.org>",
                               idem_key=f"live-{inj.id}-a1-t{t.id}")
    return inj


def test_a_send_held_by_disarming_can_be_stopped_for_good(excon):
    inj = _live()
    first = Message.objects.filter(inject=inj).first()
    Message.objects.filter(pk=first.pk).update(status="sent")
    conf.put("live_armed", "1")
    assert delivery.in_flight() and not delivery.stop(inj)  # armed: it may be going out right now
    r = excon.post(f"/injects/{inj.id}/status/", {"action": "stop"})
    inj.refresh_from_db()
    assert r.status_code == 302 and inj.status == "sending"
    conf.put("live_armed", "0")
    assert not delivery.in_flight()
    assert b"Stop this send" in excon.get(f"/injects/{inj.id}/").content
    excon.post(f"/injects/{inj.id}/status/", {"action": "stop"})
    inj.refresh_from_db()
    assert inj.status == "partial"
    assert set(Message.objects.filter(inject=inj).values_list("status", flat=True)) == {"sent", "failed"}
    conf.put("live_armed", "1")
    delivery.tick()  # arming again sends nothing of it
    assert Message.objects.filter(inject=inj, status="sent").count() == 1


def test_a_wrong_password_elsewhere_does_not_lock_the_username_here(db, django_user_model):
    from django.core.cache import caches
    caches["shared"].clear()
    django_user_model.objects.create_user("jane", password="right-horse-battery")
    bad = Client(HTTP_DO_CONNECTING_IP="203.0.113.9")
    for _ in range(12):
        bad.post("/login/", {"username": "jane", "password": "nope"})
    assert b"locked" in bad.post("/login/", {"username": "jane", "password": "right-horse-battery"}, follow=True).content
    mine = Client(HTTP_DO_CONNECTING_IP="198.51.100.4")
    r = mine.post("/login/", {"username": "jane", "password": "right-horse-battery"})
    assert r.status_code == 302 and "/login" not in r["Location"]
    caches["shared"].clear()
