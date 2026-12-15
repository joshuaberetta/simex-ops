"""Learning objectives, activities and thematic areas (ops/learning.py, PRODUCT-498 / 494)."""
import io

from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from ops import learning
from ops.models import (DriveFile, Grade, Inject, LearningActivity, LearningFeedback, LearningObjective, Person, Response,
                        Sender, Team, ThematicArea)
from ops.tests.test_leaders import setup_exercise
from ops.tests.test_ops import deliver_now, participant


def _setup():
    im = ThematicArea.objects.create(name="Information management", code="IM")
    o = LearningObjective.objects.create(code="LO1", title="Produce a situation report", area=im)
    a = LearningActivity.objects.create(code="A1", title="First sitrep", area=im, outputs=["Situation report"])
    a.objectives.add(o)
    a.injects.add(Inject.objects.get(mel_id="1-15"))
    return im, o, a


def test_status_follows_the_team(excon):
    setup_exercise(excon)
    im, o, a = _setup()
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    cell = lambda t: learning.status_cells([a], [t])[(a.id, t.id)]  # noqa: E731
    assert cell(ta)["status"] == "not_started"
    deliver_now("1-15")
    assert cell(ta)["status"] == "prompted" and cell(tb)["status"] == "prompted"
    Response.objects.create(team=ta, inject=a.injects.first(), subject="Re", text="Working on it", kind="live")
    assert cell(ta)["status"] == "in_progress" and cell(tb)["status"] == "prompted"
    f = DriveFile.objects.create(team=ta, name="sitrep.docx", product=True)
    learning.link_product(f, f"{a.id}:Situation report")
    assert cell(ta)["status"] == "delivered" and cell(ta)["done"] == ["Situation report"]
    Grade.objects.create(inject=a.injects.first(), team=ta, scores={})
    assert cell(ta)["status"] == "assessed"
    learning.set_status(a, tb, "delivered", "on paper", "undac")
    c = cell(tb)
    assert c["status"] == "delivered" and c["auto"] == "prompted" and c["note"] == "on paper"
    # Late: due and not delivered.
    a.due_at = timezone.now() - timezone.timedelta(hours=1)
    a.save()
    tc = Team.objects.get(code="c")
    assert cell(tc)["late"] and not cell(ta)["late"]
    b = learning.board()
    assert b["objectives"][0]["objective"] == o and b["late"] >= 1
    assert [x["area"] for x in learning.by_area()] == ["Information management"]


def test_feedback_and_report_by_objective(excon):
    setup_exercise(excon)
    im, o, a = _setup()
    ta = Team.objects.get(code="a")
    learning.add_feedback(ta, get_user_model().objects.get(username="undac"), 3, "Clear and on time", activity=a)
    pa = participant("a", "Jane")
    learning.add_feedback(ta, None, 2, "Jane: more structure", activity=a, person=pa.person)
    rows = learning.by_objective(ta)
    assert rows[0]["code"] == "LO1" and rows[0]["mentor_rating"] == 3.0 and rows[0]["mentor_comments"] == ["Clear and on time"]
    assert learning.by_objective(ta, include_people=True)[0]["mentor_rating"] == 2.5
    assert learning.status_cells([a], [ta])[(a.id, ta.id)]["status"] == "assessed"
    try:
        learning.add_feedback(ta, None)
        assert False
    except ValueError:
        pass


def test_pages_and_setup(excon):
    setup_exercise(excon)
    for url in ("/learning/", "/learning/?view=activities", "/learning/setup/", "/learning/feedback/"):
        assert excon.get(url).status_code == 200, url
    excon.post("/learning/setup/save/", {"kind": "area", "name": "Assessment", "code": "ANA", "injects": "1-15"})
    ana = ThematicArea.objects.get(code="ANA")
    assert Inject.objects.get(mel_id="1-15").area == ana
    excon.post("/learning/setup/save/", {"kind": "objective", "code": "LO2", "title": "Run an assessment", "area": ana.id})
    o = LearningObjective.objects.get(code="LO2")
    r = excon.post("/learning/setup/save/", {"kind": "activity", "code": "A2", "title": "MIRA", "area": ana.id,
                                            "objectives": [o.id], "injects": "1-15, 9-99", "outputs": "MIRA report\nMap"})
    a = LearningActivity.objects.get(code="A2")
    assert a.outputs == ["MIRA report", "Map"] and list(a.injects.values_list("mel_id", flat=True)) == ["1-15"]
    assert r.status_code == 302
    for url in (f"/learning/a/{a.id}/", f"/learning/area/{ana.id}/", "/learning/", "/learning/?view=activities"):
        assert excon.get(url).status_code == 200, url
    ta = Team.objects.get(code="a")
    f = DriveFile.objects.create(team=ta, name="mira.pdf")
    excon.post(f"/learning/a/{a.id}/act/", {"team": ta.id, "op": "link", "file": f.id, "output": "Map"})
    f.refresh_from_db()
    assert (f.activity, f.output) == (a, "Map")
    excon.post(f"/learning/a/{a.id}/act/", {"team": ta.id, "op": "feedback", "rating": "4", "comment": "Great"})
    assert LearningFeedback.objects.get().rating == 4
    excon.post("/learning/feedback/", {"team": ta.id, "objective": o.id, "rating": "2"})
    assert LearningFeedback.objects.count() == 2
    # Participants never reach it.
    pa = participant("a")
    for url in ("/learning/", f"/learning/a/{a.id}/", "/learning/setup/", "/learning/feedback/"):
        assert pa.get(url).status_code in (302, 403), url


def test_spreadsheet_round_trip(excon):
    setup_exercise(excon)
    _setup()
    data = learning.export_xlsx()
    sheets = learning.read_xlsx(data)
    assert sheets["Activities"][0]["code"] == "A1" and sheets["Activities"][0]["injects"] == "1-15"
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Activities"
    ws.append(["code", "title", "objectives", "outputs", "injects"])
    ws.append(["A1", "", "", "Situation report; Annex", ""])  # empty cells keep values
    ws.append(["A9", "New one", "LO1, LO9", "", "1-15"])
    buf = io.BytesIO()
    wb.save(buf)
    r = excon.post("/learning/import/", {"file": io.BytesIO(buf.getvalue())})
    assert r.status_code == 302
    a1 = LearningActivity.objects.get(code="A1")
    assert a1.title == "First sitrep" and a1.outputs == ["Situation report", "Annex"]
    a9 = LearningActivity.objects.get(code="A9")
    assert list(a9.objectives.values_list("code", flat=True)) == ["LO1"]
    assert excon.get("/learning/export.xlsx").status_code == 200


def test_drive_product_for_an_activity(excon):
    setup_exercise(excon)
    _, _, a = _setup()
    deliver_now("1-15")
    pa = participant("a", "Jane")
    ta = Team.objects.get(code="a")
    f = DriveFile.objects.create(team=ta, name="sitrep.docx")
    pa.post("/inbox/drive/act/", {"op": "product", "kind": "file", "id": f.id, "on": "1", "next": "/inbox/drive/"})
    page = pa.get(f"/inbox/drive/f/{f.id}/")
    assert ("%d:Situation report" % a.id, "First sitrep: Situation report") in page.context["drive"]["product_for"]
    pa.post("/inbox/drive/act/", {"op": "product", "kind": "file", "id": f.id, "for": f"{a.id}:Situation report",
                                  "next": "/inbox/drive/"})
    f.refresh_from_db()
    assert f.product and f.activity == a
    assert learning.status_cells([a], [ta])[(a.id, ta.id)]["status"] == "delivered"
    pa.post("/inbox/drive/act/", {"op": "product", "kind": "file", "id": f.id, "on": "0", "next": "/inbox/drive/"})
    f.refresh_from_db()
    assert not f.product and f.activity is None


def test_focal_point_on_the_desk_sees_the_board(excon):
    setup_exercise(excon)
    im, _, _ = _setup()
    u = get_user_model().objects.create_user("desk.f", password="pw")
    Person.objects.create(name="Focal", role="desk", user=u)
    c = Client()
    c.login(username="desk.f", password="pw")
    assert c.get("/learning/").status_code == 403
    im.focal_points.add(u)
    assert c.get("/learning/").status_code == 200 and c.get(f"/learning/area/{im.id}/").status_code == 200
    assert c.get("/learning/setup/").status_code == 403  # setup is ExCon's
    Sender.objects.filter(pk__in=Sender.objects.values("pk")[:1]).update(area=im)
    assert c.get(f"/learning/area/{im.id}/").context["av"]["personas"]


def test_desk_defaults_follow_the_area(excon):
    setup_exercise(excon)
    im, _, _ = _setup()
    from ops.models import DeskDefault
    u = get_user_model().objects.create_user("desk.g", password="pw")
    Person.objects.create(name="Gabi", role="desk", user=u)
    im.focal_points.add(u)
    s = Sender.objects.filter(active=True).first()
    s.area = im
    s.save()
    r = excon.post(f"/learning/area/{im.id}/", {"op": "desk_defaults"})
    assert r.status_code == 302 and DeskDefault.objects.get(sender=s, team=None).user == u


def test_team_record_and_report_section(excon):
    setup_exercise(excon)
    im, o, a = _setup()
    ta = Team.objects.get(code="a")
    learning.add_feedback(ta, None, 3, "Solid", activity=a)
    pa = participant("a", "Jane")
    learning.add_feedback(ta, None, 1, "Jane quiet", activity=a, person=pa.person)
    page = excon.get(f"/learning/team/{ta.id}/")
    assert page.status_code == 200 and b"Jane quiet" in page.content and b"Solid" in page.content
    from ops import report
    figs = report.learning_figures(ta)
    assert figs["learning"][0]["code"] == "LO1" and "Jane quiet" not in str(figs)
    secs = report.to_sections({"learning_objectives": [{"code": "LO1", "objective": "Sitrep", "assessment": "Met it."}]})
    assert secs["learning"].startswith("**LO1 Sitrep**")


# --- expected outcomes: control-side, walled off (PRODUCT-526) ------------------------------------

def test_expected_outcomes_are_read_only_by_excon_focal_points_and_trainers():
    """Only the Learning model, its ExCon pages (and import/export) and the trainers' page read
    them: never a participant's or leader's page, SimexOS AI, the reports or the AI personas."""
    import pathlib
    import re
    here = pathlib.Path(__file__).resolve().parent.parent
    allowed = {"models.py", "learning.py", "views_learning.py"}
    for p in here.glob("*.py"):
        if p.name not in allowed:
            assert "expected_outcomes" not in p.read_text(), p.name
    for p in (here / "templates" / "ops").rglob("*.html"):
        rel = p.relative_to(here / "templates" / "ops").as_posix()
        if not (rel.startswith("learning/") or rel == "trainer/home.html"):
            assert "expected_outcomes" not in p.read_text(), rel
    assert re.search(r"expected_outcomes", (here / "templates/ops/trainer/home.html").read_text())


def test_expected_outcomes_from_the_workbook_shown_to_excon_and_the_trainer(excon):
    from django.contrib.auth import get_user_model
    from django.test import Client
    from ops import learning
    from ops.models import LearningActivity, Person, Team
    learning.apply_sheets({"Activities": [{"code": "HC05", "title": "Governor's visit", "outputs": "Talking points",
                                           "expected outcomes": "Team agrees key messages before the visit"}]})
    a = LearningActivity.objects.get(code="HC05")
    assert a.expected_outcomes == "Team agrees key messages before the visit"
    assert b"Team agrees key messages" in excon.get(f"/learning/a/{a.id}/").content
    team = Team.objects.get(code="a")
    u = get_user_model().objects.create_user("trainer.a", password="pw")
    Person.objects.create(name="Tess Trainer", role="trainer", team=team, user=u)
    t = Client()
    t.force_login(u)
    assert b"Team agrees key messages" in t.get("/inbox/trainer/").content
    assert "expected outcomes" in [c.lower() for c in learning.SHEETS["Activities"]]


# --- per-team timing and activities prompted in person (PRODUCT-528) -----------------------------

def test_each_team_has_its_own_due_time_and_is_late_by_it(excon):
    import datetime as dt
    from django.utils import timezone
    from ops import learning
    from ops.models import ActivityTeam, LearningActivity, Team
    a_, b_ = Team.objects.get(code="a"), Team.objects.get(code="b")
    n, warn = learning.apply_sheets({"Activities": [{"code": "HC04", "title": "Coordination meeting", "outputs": "Minutes",
                                                     "due": "2027-01-19 12:00", "due A": "2027-01-19 10:00",
                                                     "due Team B": "2027-01-20 16:00", "due Q": "2027-01-19 10:00"}]})
    assert any("no team Q" in w for w in warn)
    a = LearningActivity.objects.get(code="HC04")
    assert timezone.localtime(ActivityTeam.objects.get(activity=a, team=a_).due_at).hour == 10
    now = timezone.make_aware(dt.datetime(2027, 1, 19, 11, 0))
    cells = learning.status_cells([a], [a_, b_, Team.objects.get(code="c")], now)
    assert cells[(a.id, a_.id)]["late"] and not cells[(a.id, b_.id)]["late"]
    assert not cells[(a.id, Team.objects.get(code="c").id)]["late"]  # the activity's own 12:00
    ws = __import__("openpyxl").load_workbook(__import__("io").BytesIO(learning.export_xlsx()))["Activities"]
    assert "due A" in [c.value for c in ws[1]]


def test_a_role_play_sitting_that_started_prompts_the_activity_for_its_team(excon):
    import datetime as dt
    from django.utils import timezone
    from ops import learning
    from ops.models import LearningActivity, RolePlay, RolePlaySlot, Team
    a_, b_ = Team.objects.get(code="a"), Team.objects.get(code="b")
    play = RolePlay.objects.create(key="IMAA01-01", serial="IMAA01-01", title="Interception on arrival")
    start = timezone.make_aware(dt.datetime(2027, 1, 18, 9, 0))
    RolePlaySlot.objects.create(play=play, start=start, minutes=20).teams.set([a_])
    learning.apply_sheets({"Activities": [{"code": "IMAA01", "title": "Arrival", "injects": "IMAA01-01"}]})
    a = LearningActivity.objects.get(code="IMAA01")
    assert list(a.roleplays.all()) == [play]
    before = learning.status_cells([a], [a_, b_], start - dt.timedelta(minutes=1))
    after = learning.status_cells([a], [a_, b_], start + dt.timedelta(minutes=1))
    assert before[(a.id, a_.id)]["status"] == "not_started"
    assert after[(a.id, a_.id)]["status"] == "prompted" and after[(a.id, b_.id)]["status"] == "not_started"


# --- challenge cards (PRODUCT-525) -------------------------------------------------------------------

def test_challenge_cards_from_the_workbook_sent_by_the_trainer_prompt_their_activity(excon):
    from django.contrib.auth import get_user_model
    from django.test import Client
    from ops import cards, conf, learning, report
    from ops.models import CardUse, LearningActivity, Mail, Message, Person, Team, TeamRole
    from ops.tests.test_ops import participant
    conf.put("personal_mailboxes", "1")
    im = TeamRole.objects.create(name="IM")
    n, warn = learning.apply_sheets({
        "Activities": [{"code": "IMAA02", "title": "Data cleaning", "outputs": "Clean dataset"}],
        "Cards": [{"code": "IM-3", "title": "A duplicated district", "text": "Two districts share a P-code. What now?",
                   "activity": "IMAA02", "profiles": "IM"},
                  {"code": "HC-1", "title": "The minister calls", "text": "The minister wants a briefing in 10 minutes."}]})
    assert n["cards"] == 2 and not warn
    team = Team.objects.get(code="a")
    ann, bob = participant("a", "Ann"), participant("a", "Bob")
    ann.person.team_role = im
    ann.person.save()
    u = get_user_model().objects.create_user("trainer.a", password="pw")
    Person.objects.create(name="Tess Trainer", role="trainer", team=team, user=u)
    t = Client()
    t.force_login(u)
    page = t.get("/inbox/trainer/").content.decode()
    assert "IM-3" in page and "Challenge cards" in page
    a = LearningActivity.objects.get(code="IMAA02")
    assert learning.status_cells([a], [team])[(a.id, team.id)]["status"] == "not_started"
    from ops.models import ChallengeCard
    im3, hc1 = ChallengeCard.objects.get(code="IM-3"), ChallengeCard.objects.get(code="HC-1")
    assert t.post("/inbox/trainer/card/", {"card": im3.id, "way": "sent"}).status_code == 302
    got = Mail.objects.filter(message__kind="card")
    assert {(m.owner.name if m.owner else None) for m in got} == {"Ann"}  # only the IM, in her own mailbox
    assert learning.status_cells([a], [team])[(a.id, team.id)]["status"] == "prompted"
    t.post("/inbox/trainer/card/", {"card": hc1.id, "way": "paper"})
    assert CardUse.objects.get(card=hc1).message is None and Message.objects.filter(kind="card").count() == 1
    t.post("/inbox/trainer/card/", {"card": im3.id, "way": "sent"})  # once per team
    assert Message.objects.filter(kind="card").count() == 1
    t.post("/inbox/trainer/card/", {"card": im3.id, "op": "mark", "answered": "1", "hotwash": "1"})
    u3 = CardUse.objects.get(card=im3)
    assert u3.answered_at and u3.hotwash_at
    figs = report.learning_figures(team)["cards"]
    assert {c["code"] for c in figs} == {"IM-3", "HC-1"} and any(c["hotwash"] for c in figs)
    assert b"IM-3" in excon.get("/learning/cards/").content
    ws = __import__("openpyxl").load_workbook(__import__("io").BytesIO(learning.export_xlsx()))["Cards"]
    assert [c.value for c in ws[2]][:2] in (["HC-1", "The minister calls"], ["IM-3", "A duplicated district"])
    cards.clear()
    assert not CardUse.objects.exists() and ChallengeCard.objects.count() == 2
