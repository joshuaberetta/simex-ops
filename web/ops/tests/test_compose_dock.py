"""Compose windows kept from page to page (PRODUCT-485, static/ops/compose_dock.js): the page has
the script and the window it copies; the service worker keeps the script; and the server side of
a window made again on the next page: the draft saved as the page went (a keepalive request,
without the draft's id) and the next page's save are one draft, and its send is once."""

from ops.models import Mail
from ops.tests.test_desk import FETCH, setup
from ops.tests.test_ops import deliver_now, participant
from ops.views_inbox import MAIL_ASSETS

KEY = "0b7c1f6e-2a3d-4e5f-8a9b-1c2d3e4f5a6b"


def test_mailbox_pages_have_the_dock(excon):
    setup(excon)
    pa = participant("a")
    html = pa.get("/inbox/").content.decode()
    assert "ops/compose_dock" in html and 'id="compose"' in html
    assert html.index("ops/mail.js") < html.index("ops/compose_dock")  # it needs window.SimexMail
    assert "ops/compose_dock.js" in MAIL_ASSETS
    assert "compose_dock" in pa.get("/inbox/sw.js").content.decode()


def test_a_draft_saved_as_the_page_goes_and_again_on_the_next_is_one(excon):
    setup(excon)
    deliver_now("3-13")
    pa = participant("a")
    draft = {"to": "p:donotreply", "subject": "Notes", "body": "First lines", "draft_key": KEY, "draft_id": ""}
    one = pa.post("/inbox/draft/", draft, headers=FETCH).json()  # the keepalive save as the page goes
    two = pa.post("/inbox/draft/", {**draft, "body": "First lines, and more"}, headers=FETCH).json()  # the next page's
    assert one["id"] == two["id"]
    d = Mail.objects.get(team__code="a", folder="drafts")
    assert d.body == "First lines, and more" and d.draft_key == KEY
    sent = pa.post("/inbox/send/", {**draft, "draft_id": d.id, "body": "Done"}, headers=FETCH).json()
    again = pa.post("/inbox/send/", {**draft, "body": "Done"}, headers=FETCH).json()  # a second tab's window
    assert sent["ok"] and again["ok"] and again["again"]
    assert Mail.objects.filter(team__code="a", owner=None, folder="sent", subject="Notes").count() == 1
    assert not Mail.objects.filter(team__code="a", folder="drafts").exists()
    # A window's late save (from a page that went before the send's answer) makes no new draft.
    late = pa.post("/inbox/draft/", draft, headers=FETCH)
    assert late.status_code == 410 and not Mail.objects.filter(team__code="a", folder="drafts").exists()
