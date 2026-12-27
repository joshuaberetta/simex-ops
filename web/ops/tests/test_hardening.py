"""The security pass of December 2026: settings, backups, and who sees what."""

import pytest
from ops import backup, dbdump

from .conftest import *  # noqa: F401,F403
from .conftest import sqlite_only


def test_a_backup_is_never_started_by_a_link(excon):
    assert excon.get("/settings/backup/").status_code == 405
    r = excon.post("/settings/backup/")
    assert r.status_code == 200 and r["Cache-Control"] == "no-store"
    assert b'action="/settings/backup/"' in excon.get("/settings/").content


def test_restore_takes_only_the_models_of_a_backup(db):
    data = {"format": backup.FORMAT, "objects": [
        {"model": "sessions.session", "pk": "x" * 32, "fields": {"session_data": "x", "expire_date": "2030-01-01T00:00:00Z"}}]}
    with pytest.raises(ValueError, match="sessions.session"):
        backup.restore(data)


def test_a_dump_leaves_the_sessions_out():
    assert "--exclude-table-data=django_session" in dbdump.command()


def test_a_signed_in_persons_pages_are_private(excon):
    assert excon.get("/injects/").headers["Cache-Control"] == "private, no-cache"


def test_scenario_site_hosts_are_not_trusted_origins(settings):
    assert not set(settings.WEB_HOSTS) & {o.split("://")[-1] for o in settings.CSRF_TRUSTED_ORIGINS}


# --- received email --------------------------------------------------------------------------------

def _delivered(team, persona="ocha"):
    from django.utils import timezone
    from ops.models import Message, Sender
    Sender.objects.get_or_create(local_part=persona, defaults={"display_name": "OCHA"})
    return Message.objects.create(kind="live", team=team, channel="email", status="sent", subject="Roads",
                                  text="x", from_addr=f"OCHA <{persona}@simex.example>", persona=persona,
                                  idem_key=f"h-{team.id}", sent_at=timezone.now())


def test_a_strangers_email_is_never_filed_under_a_team(db):
    from django.utils import timezone
    from ops import inbound
    from ops.models import Person, Response, Team
    team = Team.objects.filter(is_test=False).first()
    _delivered(team)
    r = Response(channel="email", from_addr="mallory@evil.example", persona="ocha", subject="Roads",
                 received_at=timezone.now())
    inbound.match_email(r)
    assert r.team_id is None and r.message is None and r.match != "guess"
    # someone on the roster, writing afresh: still matched to their team's delivery
    p = Person.objects.create(name="Amina", email="amina@team.example", team=team, role="member")
    r = Response(channel="email", from_addr=p.email, persona="ocha", subject="Roads", received_at=timezone.now())
    inbound.match_email(r)
    assert r.team_id == team.id and r.match == "guess"


def test_bulk_mail_is_automatic():
    from ops import inbound
    assert inbound.is_auto_reply("Hello", {"Precedence": "bulk"})
    assert not inbound.is_auto_reply("Hello", {"Precedence": "normal"})


# --- files that unpack to far more than they are ---------------------------------------------------

def test_a_zip_bomb_is_not_unpacked():
    import io
    import zipfile
    from ops import docscan
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "<workbook/>")
        z.writestr("xl/sharedStrings.xml", b"<sst>" + b"<si><t>a</t></si>" * 5_000_000 + b"</sst>")
    data = buf.getvalue()
    assert len(data) < 1_000_000
    doc = docscan.read("big.xlsx", "", data)
    assert doc.kind == "none" and "unpacked" in doc.note


# --- exports ---------------------------------------------------------------------------------------

def test_exports_write_formulas_as_text():
    import io
    from ops import sheets
    buf = io.StringIO()
    sheets.writer(buf).writerow(['=HYPERLINK("https://x.example")', "+1", "-2", "@a", "plain", 5, -3])
    assert buf.getvalue().strip() == '"\'=HYPERLINK(""https://x.example"")",\'+1,\'-2,\'@a,plain,5,-3'


def test_markdown_links_never_run_script():
    from ops.templatetags.ops import md
    out = md("[x](javascript:alert(1)) [y](https://ok.example) [z](/help/)")
    assert "javascript:" not in out and 'href="https://ok.example"' in out and 'href="/help/"' in out


# --- the public demo -------------------------------------------------------------------------------

def test_the_demo_mailer_keeps_nothing(settings):
    from ops import mailer
    settings.DEMO_MODE = True
    mailer._demo = None
    m = mailer.get()
    m.send({"to": ["a@b.example"], "attachments": [{"content": "x" * 1000}]}, "k1")
    assert m.sent == []
    mailer._demo = None


def test_demo_model_calls_in_flight_count_towards_the_cap(db, settings):
    import threading
    from ops import ai
    settings.DEMO_MODE, settings.DEMO_AI_CALLS = True, 2
    go, started, refused = threading.Event(), [], []

    @ai._demo_guarded
    def slow():
        started.append(1)
        go.wait(5)

    ai._flight.clear()
    ai._flight["-"] = 2  # two calls of this sandbox already on their way
    try:
        slow()
    except ai.AiError as e:
        refused.append(str(e))
    assert refused and not started
    ai._flight.clear()
    go.set()
    slow()
    assert started and not ai._flight


@sqlite_only  # on Postgres a visitor without a sandbox is sent to /demo/ first
def test_demo_refuses_an_oversized_upload_even_from_excon(excon, settings):
    settings.DEMO_MODE, settings.DEMO_MAX_UPLOAD_MB = True, 2
    r = excon.post("/settings/", data=b"x", content_type="application/octet-stream", CONTENT_LENGTH=str(30 * 1024 * 1024))
    assert r.status_code == 413


@sqlite_only  # on Postgres a visitor without a sandbox is sent to /demo/ first
def test_demo_visitors_open_the_scenario_sites_without_the_password(db, settings):
    from django.test import Client
    from ops.tests.test_ops import participant
    from ops.tests.test_website import load
    load()
    pa = participant("a", "Ann")
    assert pa.get("/web/testweb/taxis/").status_code != 200  # asked for the password
    settings.DEMO_MODE = True
    assert pa.get("/web/testweb/taxis/").status_code == 200
    assert Client().get("/web/testweb/taxis/").status_code != 200  # signed in to nothing: still closed


# --- Suggest a reply: sources as the model writes them ---------------------------------------------

def test_a_suggestions_sources_are_read_however_they_are_written(db):
    from ops import suggest
    from ops.models import Inject, Team
    team = Team.objects.get_or_create(code="a", defaults={"name": "Team A"})[0]
    Inject.objects.create(mel_id="D1-29", subject="Fuel for the hospital", status="scheduled")
    tl = suggest.Timeline(team)
    for src in ("inject:D1-29", "inject:D1-29 (the tasking)", "Inject: D1-29", "D1-29", "conversation; inject:D1-29"):
        state, label = tl.ref(src)
        assert "unknown" not in label, src
        assert tl.title(src) == "Inject D1-29: Fuel for the hospital"
    assert tl.ref("the persona's profile")[0] == "known" and tl.ref("conversation")[0] == "known"
    assert tl.ref("inject:NOPE") == ("not_given", "unknown inject")
    assert tl.ref("somewhere else") == ("not_given", "unknown source")
    out = {"facts": [{"fact": "Fuel is short", "source": "inject D1-29"}], "hold_back": []}
    facts, warnings = suggest.check(out, tl)
    assert facts[0]["title"].startswith("Inject D1-29") and all("unknown" not in w and "inject D1-29:" not in w for w in warnings)


# --- each app names itself, alone, in the top bar ---------------------------------------------------

def test_drive_and_calendar_carry_their_own_name_not_mails(db):
    from ops import conf
    from ops.tests.test_ops import participant
    conf.put("drive_enabled", "1")
    pa = participant("a", "Ann")
    for path, name in (("/inbox/drive/", "Drive"), ("/inbox/calendar/", "Calendar")):
        html = pa.get(path).content.decode()
        assert f'aria-label="SimexOS {name}"' in html and 'aria-label="SimexOS Mail"' not in html, path
        assert html.count(f"SimexOS <b>{name}</b>") == 1 and f"SimexOS {name}</title>" in html
    assert 'aria-label="SimexOS Mail"' in pa.get("/inbox/").content.decode()


def test_the_demo_tour_doesnt_count_the_storys_own_reports(db):
    from django.utils import timezone
    from ops.demo import bar
    from ops.models import ExerciseReport
    t0 = timezone.now()
    ExerciseReport.objects.create(user="seed")
    assert not dict(bar.tour(t0))["As ExCon: open the Network, the Dashboard, and compile the reports."]
    ExerciseReport.objects.create(user="demo-excon")
    assert dict(bar.tour(t0))["As ExCon: open the Network, the Dashboard, and compile the reports."]
