"""ExCon's side menu (templates/ops/_sidenav.html): its pages in groups that fold.

The page open is the item whose address is the longest start of the request's path, else the
view's `tab` (pages such as a reply's, /responses/<id>/, that live under another tab). Its group is
always open; the others open or fold as the browser remembers (app.js, localStorage)."""

GROUPS = [
    ("run", "Run the exercise", [
        ("injects", "Injects", "/injects/"),
        ("pacing", "Pacing", "/injects/pacing/"),
        ("replies", "Replies", "/replies/"),
        ("compose", "Compose", "/compose/"),
        ("log", "Log", "/log/"),
    ]),
    ("teams", "Teams", [
        ("inboxes", "Team inboxes", "/inboxes/"),
        ("desk", "Persona desk", "/inbox/desk/"),
        ("meetings", "Meetings", "/meetings/"),
        ("chats", "Messenger", "/chats/"),
        ("drive", "Drive", "/drive/"),
        ("files", "Files", "/files/"),
        ("notes", "Notes on the mail", "/notes/"),
    ]),
    ("watch", "Analysis", [
        ("dashboard", "Dashboard", "/dashboard/"),
        ("network", "Network", "/dashboard/network/"),
        ("assistant", "Assistant", "/assistants/"),
        ("documents", "Documents", "/documents/"),
        ("reports", "Reports", "/reports/"),
        ("days", "Exercise days", "/days/"),
    ]),
    ("train", "Role play & learning", [
        ("roleplay", "Role play", "/roleplay/"),
        ("learning", "Learning", "/learning/"),
        ("cards", "Challenge cards", "/learning/cards/"),
        ("recordings", "Recordings", "/recordings/"),
    ]),
    ("content", "Scenario content", [
        ("import", "Import", "/import/"),
        ("drafts", "Draft with AI", "/injects/drafts/"),
        ("library", "Library", "/library/"),
        ("websites", "Websites", "/websites/"),
    ]),
    ("setup", "Setup", [
        ("people", "People & logins", "/people/"),
        ("senders", "Senders", "/senders/"),
        ("npcs", "AI personas", "/npcs/"),
        ("memories", "Persona memories", "/memories/"),
        ("tests", "Test runs", "/tests/"),
        ("practice", "Practice", "/practice/"),
        ("settings", "Settings", "/settings/"),
    ]),
]


def current(path, tab=""):
    """The key of the item open at this path (or by the view's tab), or ""."""
    best, n = "", 0
    for _, _, items in GROUPS:
        for key, _, href in items:
            if path.startswith(href) and len(href) > n:
                best, n = key, len(href)
    return best or (tab or "")


# Items shown only while something is on (as on the pages that link to them).
def _ai_on():
    from . import ai
    return ai.enabled()


def _not_demo():  # refused in the public demo (ops/demo/guard.py)
    from django.conf import settings
    return not settings.DEMO_MODE


WHEN = {"drafts": _ai_on, "recordings": _not_demo}


def menu(path, tab="", badges=None):
    """The groups for the template: [{key, label, here, items: [{key, label, href, on, badge}]}]."""
    on, badges = current(path, tab), badges or {}
    out = []
    for gkey, glabel, items in GROUPS:
        rows = [{"key": k, "label": label, "href": href, "on": k == on, "badge": badges.get(k)}
                for k, label, href in items if k == on or k not in WHEN or WHEN[k]()]
        out.append({"key": gkey, "label": glabel, "items": rows, "here": any(r["on"] for r in rows)})
    return out
