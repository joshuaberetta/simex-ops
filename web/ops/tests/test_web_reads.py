"""Who read what on the scenario websites (ops/web_reads.py), on the made-up site of test_website."""

import pytest
from django.core.cache import cache

from ops import activity, report, web_reads
from ops.models import MailAction, Message, Site, Team
from ops.tests.test_ops import participant
from ops.tests.test_website import PASSWORD, load


@pytest.fixture(autouse=True)
def _fresh():
    cache.clear()
    load()


def opened(c):
    r = c.post("/web/testweb/enter/", {"password": PASSWORD})
    assert r.status_code == 302
    return c


def test_a_participants_reading_is_kept_once_and_summed_up(excon):
    pa = opened(participant("a", "Ann"))
    assert pa.get("/web/testweb/taxis/").status_code == 200
    assert pa.get("/web/testweb/taxis/").status_code == 200  # a reload is the same view
    assert pa.get("/web/testweb/?s=taxi").status_code == 200
    assert pa.get("/web/testweb/files/docs/sitrep-1.pdf").status_code == 200
    assert pa.get("/web/testweb/files/img/flag.png").status_code == 200  # a picture isn't a download
    assert pa.get("/web/testweb/taxis/", HTTP_X_SIMEX_PREFETCH="1").status_code == 200
    assert pa.get("/web/search/?q=floods").status_code == 200
    acts = list(MailAction.objects.filter(action__startswith="web_").order_by("id"))
    assert [a.action for a in acts] == ["web_page", "web_search", "web_file", "web_search"]
    assert acts[0].detail["title"] == "Taxis" and acts[0].owner is None and acts[0].person == pa.person
    assert acts[1].detail["q"] == "taxi" and acts[3].detail["q"] == "floods" and "site" not in acts[3].detail

    # ExCon's reading isn't kept
    excon.get("/web/testweb/news/")
    assert MailAction.objects.filter(action__startswith="web_").count() == 4

    team = Team.objects.get(code="a")
    f = web_reads.figures(team)
    assert f["page_views"] == 1 and f["searches"] == 2 and f["downloads"] == 1 and f["members_who_read"] == 1
    assert f["most_read"][0]["page"] == "Taxis" and f["searches_sample"] == ["taxi", "floods"]
    assert f["by_member"][0]["name"] == "Ann"
    assert web_reads.figures(Team.objects.get(code="b")) is None
    # the team's report numbers its members; the inbox figures leave the websites out
    fig = report.for_team({"websites": f, "inbox": {"members": []}}, False)
    assert fig["websites"]["by_member"][0]["name"] == "Member 1"
    assert "web_page" not in report.inbox_figures(team, "", Message.objects.none(), {}, {})["actions"]

    texts = [i["text"] for i in activity.timeline(pa.person, group="web")]
    assert "Opened “Taxis”" in texts and "Searched “floods”" in texts
    assert not [i for i in activity.timeline(pa.person, group="mail") if "Taxis" in i["text"]]

    s = web_reads.site_reads(Site.objects.get(key="testweb"))
    assert s["views"] == 1 and s["pages"][0]["teams"][0][0] == team.name and s["downloads"] == 1
    r = excon.get("/websites/testweb/")
    assert r.status_code == 200 and b"Read by the teams" in r.content and b"taxi" in r.content


def test_the_app_drawer_has_the_web_once_a_site_is_open():
    pa = participant("a")
    Site.objects.update(password="")
    assert b'data-app="web"' not in pa.get("/inbox/").content
    Site.objects.update(password=PASSWORD)
    assert b'data-app="web"' in pa.get("/inbox/").content
