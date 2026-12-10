"""Who read what on the scenario websites (ops/website.py, views_website.py): a signed-in
participant's (member's or team leader's) page view, search or file download there is a
MailAction (web_page | web_search | web_file, team = theirs, owner None, `detail` the site, the
page and what was searched), for the debrief: what each team found, and when. Never ExCon's, the
desk's, a role player's or a trainer's, never a prefetch; the same page again within GAP counts
once. Left out of the reports' inbox figures (report.inbox_figures), shown in People & logins
activity (group `web`) and summed up by `figures` for the reports and by `site_reads` on ExCon's
page of a site."""

import hashlib
from collections import Counter

from django.core.cache import cache

from .access import is_excon, leader_of, participant_of
from .models import MailAction

ACTIONS = ("web_page", "web_search", "web_file")
GAP = 60  # seconds: a reload, or back and forth, is one view
MOST_READ = 12
SEARCHES = 30


def reader(request):
    """The member or team leader behind this request, if their reading on the websites is kept."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or is_excon(user):
        return None
    return participant_of(user) or leader_of(user)


def record(request, action, site=None, **detail):
    """Keeps one read on the websites (see the module); returns the MailAction or None."""
    if action not in ACTIONS or request.method != "GET" or request.headers.get("X-Simex-Prefetch"):
        return None
    person = reader(request)
    if person is None:
        return None
    detail = {k: v for k, v in {"site": site.key if site else "", "site_name": site.name if site else "", **detail}.items()
              if v not in (None, "")}
    for k in ("title", "q", "path", "file"):
        if isinstance(detail.get(k), str):
            detail[k] = detail[k][:200]
    sig = hashlib.sha256(repr(sorted(detail.items())).encode()).hexdigest()[:16]
    if not cache.add(f"webread:{person.id}:{action}:{sig}", 1, GAP):
        return None
    return MailAction.objects.create(team_id=person.team_id, owner=None, person=person, action=action, detail=detail)


def _reads(**filters):
    return MailAction.objects.filter(action__in=ACTIONS, **filters).select_related("person").order_by("at")


def figures(team):
    """The team's reading on the websites for the end-of-exercise reports (ops/report.py): counts,
    per site, the pages most read (with when the team first opened each), what was searched (no
    names) and per member by name (report.for_team numbers them). None when nobody read there."""
    acts = list(_reads(team=team))
    if not acts:
        return None
    pages = [a for a in acts if a.action == "web_page"]
    files = [a for a in acts if a.action == "web_file"]
    searches = [a for a in acts if a.action == "web_search"]
    first, views = {}, Counter()
    for a in pages:
        key = (a.detail.get("site_name") or a.detail.get("site", ""), a.detail.get("title") or a.detail.get("path", ""))
        views[key] += 1
        first.setdefault(key, a.at)
    by_person = {}
    for a in acts:
        if a.person is None:
            continue
        row = by_person.setdefault(a.person_id, {"name": a.person.name, "leader": a.person.role == "tl",
                                                 "pages": 0, "searches": 0, "downloads": 0})
        row[{"web_page": "pages", "web_search": "searches", "web_file": "downloads"}[a.action]] += 1
    return {
        "page_views": len(pages), "pages_read": len(views), "searches": len(searches), "downloads": len(files),
        "by_site": [{"site": s, "page_views": n} for s, n in
                    Counter(a.detail.get("site_name") or a.detail.get("site", "") for a in pages).most_common()],
        "most_read": [{"site": s, "page": t, "views": n, "first_opened": first[(s, t)].isoformat(timespec="minutes")}
                      for (s, t), n in views.most_common(MOST_READ)],
        "files_downloaded": sorted({a.detail.get("file", "") for a in files} - {""})[:MOST_READ],
        "searches_sample": [a.detail.get("q", "") for a in searches if a.detail.get("q")][:SEARCHES],
        "members_who_read": sum(1 for r in by_person.values() if not r["leader"]),
        "leader_read": any(r["leader"] for r in by_person.values()),
        "first_read": acts[0].at.isoformat(timespec="minutes"),
        "by_member": [{k: v for k, v in r.items() if k != "leader"} for r in by_person.values() if not r["leader"]],
    }


def site_reads(site):
    """ExCon's page of a site: per page, how many views and by which teams (first opened), most
    read first, and the searches made on it; None while nobody has read it."""
    acts = list(_reads(detail__site=site.key).select_related("team"))
    if not acts:
        return None
    pages = {}
    for a in acts:
        if a.action != "web_page":
            continue
        row = pages.setdefault(a.detail.get("path", ""), {"path": a.detail.get("path", ""),
                                                          "title": a.detail.get("title", ""), "views": 0, "teams": {}})
        row["views"] += 1
        row["teams"].setdefault(a.team.name, a.at)
    rows = sorted(pages.values(), key=lambda r: -r["views"])
    for r in rows:
        r["teams"] = sorted(r["teams"].items(), key=lambda x: x[1])
    return {"pages": rows, "views": sum(r["views"] for r in rows),
            "downloads": sum(1 for a in acts if a.action == "web_file"),
            "searches": [(a.team.name, a.detail.get("q", ""), a.at) for a in acts if a.action == "web_search"][-20:][::-1]}
