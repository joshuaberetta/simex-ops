"""Team trainers (ops/trainers.py, PRODUCT-495): their page, their team's mailboxes read-only,
attendance and the missed-meeting notice, feedback, messages to the team and ExCon."""
import re
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone

from ops import trainers
from ops.models import Attendance, CalendarAttendee, CalendarEvent, LearningFeedback, Mail, Message, Notice, Person, Team
from ops.tests.test_leaders import setup_exercise
from ops.tests.test_ops import deliver_now, participant


def trainer(code="a", name="Tess"):
    team = Team.objects.get(code=code)
    u = get_user_model().objects.create_user(f"trainer.{code}", password="pw")
    p = Person.objects.create(name=name, role="trainer", team=team, user=u)
    c = Client()
    assert c.login(username=u.username, password="pw")
    c.person = p
    return c


def test_trainer_reads_their_team_only(excon):
    setup_exercise(excon)
    deliver_now("1-15")
    tr = trainer("a")
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    assert tr.get("/")["Location"] == "/inbox/trainer/"
    assert tr.get("/inbox/")["Location"] == "/inbox/trainer/"
    assert tr.get("/inbox/trainer/").status_code == 200
    page = tr.get(f"/inbox/as/{ta.id}/")
    assert page.status_code == 200 and page.context["v"].readonly and not page.context["v"].sees_ai
    assert tr.get(f"/inbox/as/{tb.id}/").status_code == 403
    assert tr.get(f"/inbox/as/{ta.id}/calendar/").status_code == 200
    assert tr.get(f"/inbox/as/{ta.id}/drive/").status_code == 200
    m = Mail.objects.filter(team=ta, owner=None).first()
    assert tr.get(f"/inbox/as/{ta.id}/t/{m.thread}/").status_code == 200
    assert tr.post(f"/inbox/as/{ta.id}/send/", {"to": "p:x", "subject": "x", "body": "x"}).status_code == 403
    assert tr.get("/injects/").status_code == 403  # not ExCon's pages
    assert not Person.objects.participants().filter(pk=tr.person.pk).exists()


def test_attendance_and_missed_notice(excon):
    setup_exercise(excon)
    tr = trainer("a")
    ta = Team.objects.get(code="a")
    now = timezone.now()
    ev = CalendarEvent.objects.create(team=ta, organiser_key=f"t:{ta.id}", title="Coordination meeting",
                                      starts_at=now + timedelta(minutes=5), ends_at=now + timedelta(minutes=35))
    CalendarAttendee.objects.create(event=ev, team=ta, owner=None)
    page = tr.get("/inbox/trainer/")
    assert [m["title"] for m in page.context["meetings"]] == ["Coordination meeting"]
    tr.post("/inbox/trainer/attend/", {"event": ev.id, "status": "missed", "note": "nobody came"})
    a = Attendance.objects.get()
    assert (a.status, a.note, a.team) == ("missed", "nobody came", ta)
    assert Notice.objects.filter(key=f"missed:{ta.id}:e{ev.id}", title__contains="missed").exists()
    tr.post("/inbox/trainer/attend/", {"event": ev.id, "status": "attended"})
    assert Attendance.objects.get().status == "attended" and Attendance.objects.count() == 1
    assert trainers.attendance_figures(ta)["attended"] == 1
    tb = Team.objects.get(code="b")
    ev_b = CalendarEvent.objects.create(team=tb, organiser_key=f"t:{tb.id}", title="B only", starts_at=now, ends_at=now)
    CalendarAttendee.objects.create(event=ev_b, team=tb, owner=None)
    assert tr.post("/inbox/trainer/attend/", {"event": ev_b.id, "status": "missed"}).status_code == 404
    assert excon.get("/learning/trainers/").status_code == 200


def test_messages_and_feedback(excon):
    setup_exercise(excon)
    tr = trainer("a")
    ta = Team.objects.get(code="a")
    pa = participant("a", "Jane")
    tr.post("/inbox/trainer/message/", {"to": "team", "subject": "Briefing at 14:00", "body": "In the tent."})
    m = Message.objects.get(kind="trainer")
    assert m.inbox_team == ta and m.author == tr.person
    assert Mail.objects.filter(team=ta, owner=None, message=m).exists()
    assert Mail.objects.filter(owner=pa.person, subject="Briefing at 14:00").exists()  # every member's own too
    from ops import network
    assert any(e["id"] == f"g{m.id}" for e in network.sends("live")[0])
    tr.post("/inbox/trainer/message/", {"to": "excon", "body": "Team A needs a hand with the 3W."})
    assert Notice.objects.filter(title__contains="trainer").exists()
    tr.post("/inbox/trainer/feedback/", {"rating": "3", "comment": "Good briefing", "person": pa.person.id})
    f = LearningFeedback.objects.get()
    assert f.person == pa.person and f.team == ta and f.rating == 3


def test_trainer_pages_are_trainers_only():
    pa = participant("a")

    def walk(patterns, prefix=""):
        for p in patterns:
            if isinstance(p, URLResolver):
                yield from walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                yield prefix + str(p.pattern), p.callback
    n = 0
    for route, cb in walk(get_resolver().url_patterns):
        if not getattr(cb, "trainer_only", False):
            continue
        url = "/" + re.sub(r"<int:\w+>", "1", re.sub(r"<str:\w+>", "x", route))
        assert pa.get(url).status_code == 403, url
        assert Client().get(url).status_code == 302, url
        n += 1
    assert n >= 4
