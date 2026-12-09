"""Low bandwidth (PRODUCT-486): a performance budget for SimexOS Mail's pages and polls, the poll's
204 when nothing changed, light mode."""
import gzip
import os

from django.conf import settings

from ops.models import Mail, MailAttachment, Team
from ops.tests.test_leaders import setup_exercise
from ops.tests.test_ops import deliver_now, participant

# Budgets: pages as they travel (gzip; Cloudflare compresses text on the way) and as the browser
# parses them; fail a change that makes them much heavier, so it is looked at.
LIST_KB, THREAD_KB, LIST_GZ_KB, THREAD_GZ_KB, POLL_BYTES, POLL_SAME = 200, 150, 30, 25, 1500, 0
STATIC_KB = {"mail.js": 90, "mail.css": 100, "mail_offline.js": 40, "rte.js": 40, "messenger.js": 90, "messenger.css": 45,
             "compose_dock.js": 25}


def _many(team, n=60):
    for i in range(n):
        Mail.objects.create(team=team, owner=None, folder="inbox", from_name=f"Persona {i}", from_addr=f"p{i}@x.org",
                            subject=f"Request number {i} about the assessment", body="Please send the figures. " * 20)


def test_page_and_poll_budgets(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    _many(Team.objects.get(code="a"))
    deliver_now("1-15")
    page = pa.get("/inbox/")
    assert len(page.content) < LIST_KB * 1024, len(page.content)
    assert len(gzip.compress(page.content)) < LIST_GZ_KB * 1024
    assert page.content.count(b"<path") < 20  # icons from the sprite, not in every row
    m = Mail.objects.filter(team__code="a", owner=None, subject__startswith="Request").first()
    page = pa.get(f"/inbox/t/{m.thread}/")
    assert len(page.content) < THREAD_KB * 1024, len(page.content)
    assert len(gzip.compress(page.content)) < THREAD_GZ_KB * 1024
    r = pa.get("/inbox/poll/?since=0")
    assert r.status_code == 200 and len(r.content) < POLL_BYTES, len(r.content)
    h = r.json()["h"]
    latest = r.json()["latest"]
    r2 = pa.get(f"/inbox/poll/?since={latest}&h={pa.get(f'/inbox/poll/?since={latest}').json()['h']}")
    assert r2.status_code == 204 and len(r2.content) == POLL_SAME
    Mail.objects.create(team=m.team, owner=None, folder="inbox", from_name="New", subject="New one", body="x")
    assert pa.get(f"/inbox/poll/?since={latest}&h={h}").status_code == 200  # something changed


def test_static_budget():
    root = os.path.join(settings.BASE_DIR, "ops", "static", "ops")
    for name, kb in STATIC_KB.items():
        size = os.path.getsize(os.path.join(root, name))
        assert size < kb * 1024, f"{name} is {size // 1024} KB (budget {kb} KB)"


def test_light_mode_keeps_pictures_back(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    ta = Team.objects.get(code="a")
    m = Mail.objects.create(team=ta, owner=None, folder="inbox", from_name="P", subject="Map", body="See the map",
                            html='<p>See the map</p><p><img src="cid:map1"></p>')
    MailAttachment.objects.create(mail=m, filename="map.png", content_type="image/png", size=3, data=b"png", cid="map1")
    page = pa.get(f"/inbox/t/{m.thread}/").content.decode()
    assert 'loading="lazy"' in page and "data-show-pics" not in page
    pa.cookies["simex_light"] = "1"
    page = pa.get(f"/inbox/t/{m.thread}/")
    html = page.content.decode()
    assert "data-src=" in html and "data-show-pics" in html and page.context["simex_js"]["prefetch"] == 0
    assert page.context["simex_js"]["light"]


def test_icon_sprite_is_up_to_date():
    from ops.templatetags.ops import icon, sprite
    path = os.path.join(settings.BASE_DIR, "ops", "static", "ops", "icons.svg")
    assert open(path).read() == sprite(), "regenerate static/ops/icons.svg: see ops.templatetags.ops.sprite"
    assert '<use href="/static/ops/icons.svg#archive"/>' in str(icon("archive"))
