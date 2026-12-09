"""ExCon's side menu (ops/excon_nav.py, templates/ops/_sidenav.html)."""
from ops import excon_nav


def test_current_is_the_longest_match_else_the_tab():
    assert excon_nav.current("/injects/12/") == "injects"
    assert excon_nav.current("/injects/drafts/") == "drafts"
    assert excon_nav.current("/dashboard/network/") == "network"
    assert excon_nav.current("/dashboard/") == "dashboard"
    assert excon_nav.current("/responses/3/", "replies") == "replies"


def test_every_item_opens(excon):
    for _, _, items in excon_nav.GROUPS:
        for key, _, href in items:
            if key == "desk":
                continue  # SimexOS Mail's persona desk, on its own host
            r = excon.get(href)
            assert r.status_code in (200, 302), (href, r.status_code)


def test_menu_marks_the_page_and_opens_its_group(excon):
    html = excon.get("/npcs/").content.decode()
    assert 'id="sidenav"' in html
    assert '<a href="/npcs/" class="on" aria-current="page">' in html
    assert 'data-sn="setup" data-here open' in html
    assert 'data-sn="watch">' in html  # folded: neither the page's group nor the first
    assert 'class="tabs"' not in html


def test_badge_for_new_replies_in_menu(excon):
    from ops.models import Response, Team
    Response.objects.create(team=Team.objects.first(), status="new", kind="live", subject="x")
    html = excon.get("/injects/").content.decode()
    assert '<a href="/replies/">Replies <span class="badge">1</span>' in html
