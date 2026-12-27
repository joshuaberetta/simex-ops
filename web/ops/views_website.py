"""Scenario websites (ops/website.py): each Site at /web/<key>/, at /<key>/ on the web's own host
(urls_portal.py: its root is the start page, a bookmark per site and a search engine over them
all) and, with a host of its own, at that host's root (middleware.SiteHost routes the host to
urls_site.py). A site opens to whoever enters its password (Site.password; a new one signs
everyone out of it; none: ExCon only), and a password entered opens every site that has it; ExCon
opens them all and also previews what isn't on the sites yet. ExCon manages them at /websites/."""

import hashlib
from urllib.parse import quote, urlencode
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_POST

import json

from . import conf, web_reads, website, website_edit
from .access import excon_required, is_excon
from .views_inbox import SignOut
from django.utils import timezone

from .models import McpToken, Site, WebFile, WebPage, audit

TRIES = 20  # wrong passwords per address and site in 10 minutes
PER_PAGE = 10  # the search engine's results a page


def _token(site):
    return hashlib.sha256(f"web:{site.key}:{site.password}".encode()).hexdigest()[:24] if site.password else ""


def _allowed(request, site):
    if is_excon(request.user):
        return True
    t = _token(site)
    if settings.DEMO_MODE and t and site.active and request.user.is_authenticated:
        return True  # the public demo: nobody hands the visitor the scenario sites' password
    return bool(t) and site.active and constant_time_compare(request.session.get(f"web:{site.key}", ""), t)


def _open_with(request, password):
    """Opens (in this session) every site switched on with that password; returns them."""
    sites = [s for s in Site.objects.filter(active=True).exclude(password="")
             if constant_time_compare(password, s.password)]
    for s in sites:
        request.session[f"web:{s.key}"] = _token(s)
    return sites


def _openable(request):
    """The sites this visitor may open, in bookmark order."""
    if is_excon(request.user):
        return list(Site.objects.all())
    return [s for s in Site.objects.filter(active=True) if _allowed(request, s)]


def _try(request, scope, password):
    """(sites opened, error) for a password entered, wrong ones throttled per address
    (ops/throttle.py: the address the platform's proxy saw, counted for every worker)."""
    from . import throttle
    ip = throttle.client_ip(request)
    if throttle.blocked(f"web-fail:{scope}", ip, TRIES):
        return [], "Too many attempts. Try again in a few minutes."
    sites = _open_with(request, password) if password else []
    if sites:
        throttle.clear(f"web-fail:{scope}", ip)
        return sites, ""
    throttle.hit(f"web-fail:{scope}", ip)
    return [], "That password isn't right."


# Site pages carry a bundle's HTML and CSS (cleaned, website.clean / clean_css): nothing but the
# app's own scripts runs on them, and nothing loads from elsewhere but pictures.
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https: http:; "
            "font-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")


def _page(request, template, ctx, status=200):
    r = render(request, template, ctx, status=status)
    r["Content-Security-Policy"] = PAGE_CSP
    return r


def site_view(view):
    """Resolves the site (by its own host, else the key in the URL) and its address, and asks for
    its password first."""
    @wraps(view)
    def wrapper(request, key=None, **kwargs):
        key = getattr(request, "web_site_key", "") or key
        site = Site.objects.filter(key=key).first()
        if site is None or (not site.active and not is_excon(request.user)):
            raise Http404
        base = website.base_of(site, request)
        if view.__name__ != "enter" and not _allowed(request, site):
            return redirect(f"{base}enter/?next={request.get_full_path()}")
        return view(request, site, base, **kwargs)
    wrapper.web_site = True
    return wrapper


# Themes with templates of their own (templates/ops/website/<theme>/: header, page, footer) and
# a stylesheet of their own (static/ops/website_<theme>.css); the others are the portal's.
SKINS = {"gov", "reliefweb", "hdx"}


def _ctx(request, site, base, **kw):
    excon, root = is_excon(request.user), website.root_of(request)
    skin = site.theme if site.theme in SKINS else ""
    return {"site": site, "base": base, "root": root, "excon": excon, "q": request.GET.get("s", ""),
            "skin": skin, "skin_dir": f"ops/website/{skin}/" if skin else "",
            "nav": website.menu(site, "primary", base, excon, root),
            "social": website.menu(site, "social", base, excon, root),
            "site_css": website.display(site.css, base, root), **kw}


def _engine(request):
    return {"root": website.root_of(request), "engine": conf.get("web_search_name") or "Search",
            "engine_tagline": conf.get("web_search_tagline"), "excon": is_excon(request.user),
            "account": _account(request)}


def _app_url(path):
    """An app's address from the web's hosts: Mail's, Messenger's and sign-in on the mail host (but
    ExCon's views of a team), the rest on PUBLIC_URL (middleware.MailHost)."""
    if path.startswith(("http://", "https://")):
        return path
    if settings.MAIL_URL and path.startswith(("/inbox/", "/chat/", "/login/")) and not path.startswith(("/inbox/as/", "/inbox/file/")):
        return settings.MAIL_URL + path
    return settings.PUBLIC_URL.rstrip("/") + path


def _account(request):
    """The start page's top right, as on a search engine's: links to the visitor's mail and
    Messenger, the app drawer (views_inbox.apps, the same tiles as Mail's) and their
    account (sign out), or Sign in, which comes back here."""
    user = request.user
    if not user.is_authenticated:
        here = request.build_absolute_uri(website.root_of(request))
        return {"signin": f"{_app_url('/login/')}?next={quote(here, safe='')}"}
    from .views_inbox import apps
    from .models import ROLES
    tiles = apps(None, request)
    for t in tiles:
        t["url"], t["on"] = _app_url(t["url"]), False
    person = getattr(user, "person", None)
    name = (person.name if person else "") or user.get_full_name() or user.username
    if person and person.team_id:
        what = f"{person.team.name} · {ROLES.get(person.role, person.role).replace(' (ExCon)', '')}"
    elif person:
        what = ROLES.get(person.role, person.role).replace(" (ExCon)", "")
    else:
        what = "ExCon" if is_excon(user) else user.username
    mail = next((t for t in tiles if t["icon"].startswith("mail")), None)
    chat = next((t for t in tiles if t["key"] == "chat"), None)
    links = [{"name": "Mail", "url": mail["url"]}] if mail else []
    if chat:
        links.append({"name": "Messenger", "url": chat["url"]})
    if not links and is_excon(user):
        links.append({"name": "ExCon", "url": _app_url("/")})
    return {"name": name, "what": what, "username": user.username, "tiles": tiles, "links": links,
            "home": (mail or (tiles[0] if tiles else {"url": _app_url("/")}))["url"], "excon_sites": _app_url("/websites/"),
            "A": {"day": timezone.localtime().day}}


def _bookmarks(request, sites):
    out = []
    for s in sites:
        base = website.base_of(s, request)
        out.append({"site": s, "url": base, "icon": f"{base}files/{s.icon}" if s.icon else "",
                    "letter": (s.name[:1] or "?").upper(), "colour": s.colour or "#5f6368"})
    return out


def start(request):
    """The web's start page (/ on its own host, /web/ elsewhere): the search engine and a bookmark
    per site the visitor may open; a password box until they may open one."""
    sites = _openable(request)
    ctx = {**_engine(request), "bookmarks": _bookmarks(request, sites), "error": "", "next": ""}
    if not sites:
        ctx["closed"] = not Site.objects.filter(active=True).exclude(password="").exists()
        return render(request, "ops/website/door.html", ctx)
    return render(request, "ops/website/start.html", ctx)


def portal_enter(request):
    """The start page's password box: opens every site with that password."""
    root = website.root_of(request)
    nxt = request.POST.get("next") or request.GET.get("next") or root
    if not nxt.startswith(root) or nxt.startswith("//"):
        nxt = root
    if request.method != "POST":
        return redirect(root)
    sites, error = _try(request, "web", request.POST.get("password", ""))
    if sites:
        return redirect(nxt)
    ctx = {**_engine(request), "error": error, "next": nxt, "closed": False}
    return render(request, "ops/website/door.html", ctx, status=403)


class PortalSignOut(SignOut):
    """The start page's Sign out (the account menu): signs out of SimexOS like Mail's, then
    back to the start page (its password box)."""

    def get_default_redirect_url(self):
        return website.root_of(self.request)


portal_signout = PortalSignOut.as_view()


@require_POST
def portal_leave(request):
    for k in [k for k in request.session.keys() if k.startswith("web:")]:
        request.session.pop(k, None)
    return redirect(website.root_of(request))


def engine(request):
    """The search engine: every site the visitor may open."""
    sites = _openable(request)
    root = website.root_of(request)
    if not sites:
        return redirect(root)
    excon = is_excon(request.user)
    q, kind = request.GET.get("q", "").strip()[:200], request.GET.get("kind", "")
    results = website.web_search(sites, q, excon, kind)
    bases = {s.id: website.base_of(s, request) for s in sites}
    for r in results:
        r["url"] = website.page_url(r["page"], bases[r["site"].id], r["site"])
        r["crumbs"] = [r["site"].name] + [x for x in r["page"].path.strip("/").split("/") if x][:3]
        r["colour"] = r["site"].colour or "#5f6368"
        r["icon"] = f"{bases[r['site'].id]}files/{r['site'].icon}" if r["site"].icon else ""
    if q and not request.GET.get("page"):
        web_reads.record(request, "web_search", q=q, kind=kind, results=len(results))
    if request.GET.get("lucky") and results:
        return redirect(results[0]["url"])
    pages = Paginator(results, PER_PAGE).get_page(request.GET.get("page"))
    return render(request, "ops/website/results.html", {
        **_engine(request), "q": q, "kind": kind, "results": pages, "count": len(results),
        "kinds": [("", "All"), ("post", "News"), ("report", "Reports"), ("dataset", "Data")]})


start.web_site = engine.web_site = portal_enter.web_site = portal_leave.web_site = portal_signout.web_site = True


@site_view
def enter(request, site, base):
    nxt = request.GET.get("next") or request.POST.get("next") or base
    if not nxt.startswith(base) or nxt.startswith("//"):
        nxt = base
    if _allowed(request, site):
        return redirect(nxt)
    error = ""
    if request.method == "POST":
        opened, error = _try(request, site.key, request.POST.get("password", ""))
        if site in opened:
            return redirect(nxt)
        if opened:  # right for other sites, not this one
            error = "That password opens other sites, not this one."
    return render(request, "ops/website/enter.html", {"site": site, "base": base, "next": nxt, "error": error,
                                                      "root": website.root_of(request),
                                                      "closed": not (site.password and site.active)},
                  status=403 if error else 200)


@require_POST
@site_view
def leave(request, site, base):
    request.session.pop(f"web:{site.key}", None)
    return redirect(f"{base}enter/")


@site_view
def page(request, site, base, path=""):
    excon = is_excon(request.user)
    if "s" in request.GET:
        q = request.GET.get("s", "").strip()
        results = website.search(site, q, excon) if q else []
        if q:
            web_reads.record(request, "web_search", site, q=q, results=len(results))
        return _page(request, "ops/website/search.html", _ctx(request, site, base, results=results,
                                                               title=f"Search results for “{q}”"))
    path = path or site.front
    p = website.visible(site, excon).select_related("featured").filter(path=path).first() if path else None
    if p is None and path and not path.endswith("/"):
        return redirect(f"{base}{path}/")
    if p is None:
        if not path:
            return _page(request, "ops/website/page.html", _ctx(request, site, base, page=None, title=""))
        moved = website.guess(site, path, excon)
        if moved:
            return redirect(website.page_url(moved, base, site))
        return _page(request, "ops/website/404.html", _ctx(request, site, base, title="Page not found"), status=404)
    if p.path == site.front and request.path != base:
        return redirect(base)
    meta = p.meta or {}
    lst, items = None, None
    if isinstance(meta.get("list"), dict):
        lst = website.listing(site, meta["list"], request.GET, excon)
        try:
            per = max(5, min(int(meta["list"].get("per_page") or 10), 100))
        except (TypeError, ValueError):
            per = 10
        items = Paginator(lst["items"], per).get_page(request.GET.get("page"))
    wanted = [x for x in meta.get("files") or [] if isinstance(x, dict) and isinstance(x.get("file"), str)]
    files = {f.path: f for f in WebFile.objects.filter(site=site, path__in=[x["file"] for x in wanted]).defer("data")}
    attached = [{"name": x.get("name") or x["file"].rsplit("/", 1)[-1], "file": files[x["file"]],
                 "format": x.get("format") or x["file"].rsplit(".", 1)[-1].upper(), "description": x.get("description", "")}
                for x in wanted if x["file"] in files]
    tags = [(str(k).replace("_", " ").capitalize(), website.tag_values(v))
            for k, v in (meta.get("tags") or {}).items() if website.tag_values(v)] if isinstance(meta.get("tags"), dict) else []
    details = [d for d in meta.get("details") or [] if isinstance(d, list) and len(d) == 2]
    if lst and site.theme in SKINS:
        _facet_links(lst)
    if not excon:  # who read what, for the debrief (ops/web_reads.py)
        web_reads.record(request, "web_page", site, path=p.path, title=p.title, kind=p.kind,
                         page=items.number if items is not None and items.number > 1 else None)
    return _page(request, "ops/website/page.html", _ctx(
        request, site, base, page=p, title=p.title, html=website.display(p.html, base, website.root_of(request)),
        listing=lst, items=items, **(_around(site, p, excon) if site.theme in SKINS else {}),
        attached=attached, tags=tags, details=details, hidden=website.why_hidden(p) if excon else "",
        hero=f"{base}files/{p.featured.path}" if p.featured else ""))


def _around(site, p, excon):
    """Where a page sits, for the themes with templates of their own: its parents (crumbs, the
    front page left out: it is Home), its pages under it (subpages) or else the pages beside it
    (siblings, under `section`), and on the front page the latest news posts."""
    shown = website.visible(site, excon).defer("source", "html", "text")
    crumbs, seen, up = [], {p.id}, p.parent_id
    while up and up not in seen and len(crumbs) < 8:
        seen.add(up)
        parent = shown.filter(id=up).first()
        if parent is None:
            break
        if parent.path != site.front:
            crumbs.insert(0, parent)
        up = parent.parent_id
    order = ("menu_order", "title")
    subpages = list(shown.filter(parent=p, kind="page").order_by(*order)[:60])
    section, siblings = None, []
    if not subpages and p.parent_id and p.path != site.front:
        section = shown.filter(id=p.parent_id).first()
        if section is not None:
            siblings = list(shown.filter(parent=section, kind="page").order_by(*order)[:40])
    latest = list(shown.filter(kind="post").select_related("featured").order_by("-published_at")[:3]) \
        if p.path == site.front else []
    return {"crumbs": crumbs, "subpages": subpages, "section": section, "siblings": siblings, "latest": latest,
            "is_front": p.path == site.front,
            "lead": p.excerpt if p.excerpt and " ".join(p.excerpt.split()) not in " ".join((p.text or "").split()) else ""}


def _facet_links(lst):
    """A listing's filters as links (choosing a value, or taking it off again), keeping the others
    and the words searched for."""
    chosen, q = lst["chosen"], lst["q"]
    for f in lst["facets"]:
        links = []
        for v, c, on in f["values"]:
            params = {**{k: x for k, x in chosen.items() if k != f["key"]}, **({} if on else {f["key"]: v})}
            if q:
                params["q"] = q
            links.append({"value": v, "count": c, "on": on, "href": "?" + urlencode(params)})
        f["links"] = links
    lst["clear"] = "?" + urlencode({"q": q}) if q else "?"
    lst["clear_q"] = "?" + urlencode(chosen)


@site_view
def file(request, site, base, path):
    f = WebFile.objects.filter(site=site, path=path).select_related("blob").first()
    if f and not is_excon(request.user) and not website.file_released(site, f):
        raise Http404  # a file of pages not on the site yet: as hidden as they are
    data = f.content() if f else None
    if data is None:
        raise Http404
    if not f.content_type.startswith("image/"):  # a document downloaded, not a page's picture
        web_reads.record(request, "web_file", site, file=f.path)
    r = HttpResponse(data, content_type=f.content_type or "application/octet-stream")
    inline = f.content_type.startswith("image/") or f.content_type == "application/pdf"
    name = f.path.rsplit("/", 1)[-1].replace('"', "")
    r["Content-Disposition"] = f'{"inline" if inline else "attachment"}; filename="{name}"'
    r["X-Content-Type-Options"] = "nosniff"
    if f.content_type != "application/pdf":  # a sandboxed PDF won't open in Chrome's viewer
        r["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
    r["Cache-Control"] = "private, max-age=86400"
    return r


# ---------------------------------------------------------------------------- ExCon

@excon_required
def admin(request):
    """ExCon's Websites page: upload a site bundle, see the sites."""
    if request.method == "POST" and request.POST.get("start"):
        conf.put("web_search_name", request.POST.get("web_search_name", "").strip()[:40] or "Search")
        conf.put("web_search_tagline", request.POST.get("web_search_tagline", "").strip()[:200])
        messages.success(request, "Start page saved.")
        return redirect("/websites/")
    if request.method == "POST" and request.FILES.get("bundle"):
        up = request.FILES["bundle"]
        try:
            bundle, z, files = website.read_bundle(up.file)
            n = website.apply(bundle, z, files, replace_edits=request.POST.get("replace_edits") == "1")
        except website.SiteError as e:
            messages.error(request, f"{up.name} not imported: {e}.")
            return redirect("/websites/")
        s = n["site"]
        messages.success(request, f"{s.name} imported from {up.name}: {n['pages']} pages ({n['unreleased']} not on the "
                                  f"site yet), {n['menus']} menu entries, {n['files']} files ({n['files_new']} new"
                                  + (f", {n['files_removed']} removed" if n["files_removed"] else "") + ")."
                                  + ("" if s.password else " Set its password to open it."))
        return redirect(f"/websites/{s.key}/")
    if request.method == "POST" and request.POST.get("mcp_new") is not None:
        from . import mcp
        key, t = mcp.new_token(request.user, request.POST.get("mcp_new", "").strip() or "AI app",
                               ["websites"] + (["simulation"] if request.POST.get("mcp_sim") == "1" else []))
        audit("mcp_key_new", json.dumps({"name": t.name, "prefix": t.prefix, "scopes": t.scopes}), request.user.username)
        request.session["mcp_new_key"] = key
        return redirect("/websites/#ai-apps")
    if request.method == "POST" and request.POST.get("mcp_revoke"):
        t = McpToken.objects.filter(id=request.POST["mcp_revoke"], revoked_at__isnull=True).first()
        if t:
            McpToken.objects.filter(id=t.id).update(revoked_at=timezone.now())
            audit("mcp_key_revoke", json.dumps({"name": t.name, "prefix": t.prefix, "of": t.user.username}),
                  request.user.username)
            messages.success(request, f"The key {t.prefix}… ({t.name}) no longer works.")
        return redirect("/websites/#ai-apps")
    if request.method == "POST" and request.POST.get("new_site"):
        P = request.POST
        try:
            s = website_edit.create_site(P.get("key"), P.get("name"), P.get("theme"), P.get("tagline", ""),
                                         user=request.user.username)
        except website.SiteError as e:
            messages.error(request, f"Not created: {e}.")
            return redirect("/websites/")
        messages.success(request, f"{s.name} created, with a draft front page. Add pages, then set its password.")
        return redirect(f"/websites/{s.key}/")
    waiting = dict(WebPage.objects.exclude(pending={}).values_list("site_id").annotate(n=Count("id")).values_list("site_id", "n"))
    sites = [(s, {**website.stats(s), "waiting": waiting.get(s.id, 0)}) for s in Site.objects.all()]
    from . import mcp
    return render(request, "ops/websites.html", {
        "themes": website.THEMES, "mcp_url": mcp.endpoint_url(), "mcp_new_key": request.session.pop("mcp_new_key", ""),
        "mcp_keys": McpToken.objects.filter(revoked_at__isnull=True).select_related("user"),
        "tab": "injects", "sites": sites, "portal": website.portal_host(),
        "engine": conf.get("web_search_name"), "engine_tagline": conf.get("web_search_tagline")})


@excon_required
def admin_site(request, key):
    site = get_object_or_404(Site, key=key)
    if request.method == "POST":
        P = request.POST
        if P.get("menu"):
            try:
                n = website_edit.set_menu(site, P["menu"], json.loads(P.get("entries") or "[]"),
                                          user=request.user.username)
            except (ValueError, website.SiteError) as e:
                messages.error(request, f"Menu not saved: {e}.")
            else:
                messages.success(request, f"Menu {P['menu']} saved: {n} entries.")
            return redirect(f"/websites/{key}/#menus")
        if P.get("delete"):
            if P["delete"] != site.key:
                messages.error(request, "Type the site's key to delete it.")
                return redirect(f"/websites/{key}/")
            site.delete()
            messages.success(request, f"{site.name} deleted.")
            return redirect("/websites/")
        host = P.get("host", "").strip().lower()
        if host and host not in settings.WEB_HOSTS:
            messages.error(request, f"{host} isn't one of the app's website hosts (WEB_HOSTS: "
                                    f"{', '.join(settings.WEB_HOSTS) or 'none set'}).")
            return redirect(f"/websites/{key}/")
        if host and Site.objects.exclude(id=site.id).filter(host=host).exists():
            messages.error(request, f"Another site already uses {host}.")
            return redirect(f"/websites/{key}/")
        site.password, site.host, site.active = P.get("password", "").strip(), host, P.get("active") == "1"
        if P.get("theme") in website.THEMES:
            site.theme = P["theme"]
        if P.get("front") and WebPage.objects.filter(site=site, path=P["front"]).exists():
            site.front = P["front"]
        site.save()
        messages.success(request, "Saved." + ("" if site.password else " With no password, only ExCon can open it."))
        return redirect(f"/websites/{key}/")
    pages = WebPage.objects.filter(site=site).defer("source", "html", "text").order_by("kind", "path")
    shown = set(website.visible(site).values_list("id", flat=True))
    menus = sorted(set(site.menu_items.values_list("menu", flat=True)) | {"primary"})
    return render(request, "ops/website_site.html", {
        "themes": website.THEMES,
        "edited": website.edited_since_import(site),
        "files": WebFile.objects.filter(site=site).defer("data").order_by("path"),
        "revisions": site.revisions.select_related("page")[:30],
        "menus": [(m, json.dumps(website_edit.menu_tree(site, m), indent=1, ensure_ascii=False)) for m in menus],
        "tab": "injects", "site": site, "stats": website.stats(site), "WEB_HOSTS": settings.WEB_HOSTS,
        "portal": website.portal_host(),
        "rows": [(p, p.id in shown, website.why_hidden(p)) for p in pages], "reads": web_reads.site_reads(site),
        "choices": WebPage.objects.filter(site=site, kind="page").order_by("path").values_list("path", "title")})


# ---------------------------------------------------------------------------- ExCon: changing a site

def _who(request):
    return request.user.username


@excon_required
def admin_page(request, key, pid=None):
    """ExCon's page editor: a new page (a draft), or one of the site's."""
    site = get_object_or_404(Site, key=key)
    page = get_object_or_404(WebPage, site=site, id=pid) if pid else None
    if request.method == "POST":
        P = request.POST
        try:
            if P.get("do") == "delete" and page:
                website_edit.delete_page(page, _who(request))
                messages.success(request, f"{page.title or page.path} deleted (Recent changes can bring it back).")
                return redirect(f"/websites/{key}/")
            if P.get("do") in ("approve", "discard") and page:
                if P["do"] == "approve":
                    page = website_edit.approve(page, _who(request))
                    messages.success(request, "The waiting change is on the page now.")
                else:
                    website_edit.discard(page, _who(request))
                    messages.success(request, "The waiting change is dropped.")
                return redirect(f"/websites/{key}/pages/{page.id}/")
            if P.get("do") in ("publish", "unpublish") and page:
                website_edit.set_status(page, P["do"] == "publish", _who(request))
                messages.success(request, "Published: on the site now (once released)." if P["do"] == "publish"
                                 else "Back to draft: off the site.")
                return redirect(f"/websites/{key}/pages/{page.id}/")
            meta = json.loads(P.get("meta") or "{}")
            data = {"path": P.get("path", ""), "title": P.get("title", ""), "kind": P.get("kind", "page"),
                    "format": P.get("format", "md"), "body": P.get("body", ""), "date": P.get("date", ""),
                    "excerpt": P.get("excerpt", ""), "featured": P.get("featured", ""), "parent": P.get("parent", ""),
                    "order": P.get("order") or 0, "meta": meta,
                    "release": {"at": P.get("release_at", ""), "serial": P.get("release_serial", "").strip()}}
            if not page:
                data["status"] = "draft"
            page = website_edit.save_page(site, data, _who(request), page=page)
        except ValueError as e:
            messages.error(request, f"Not saved: the extra fields (meta) aren't valid JSON ({e}).")
            return render(request, "ops/website_page.html", _page_ctx(site, page, P))
        except website.SiteError as e:
            messages.error(request, f"Not saved: {e}.")
            return render(request, "ops/website_page.html", _page_ctx(site, page, P))
        messages.success(request, "Saved." + (" It's a draft: Publish puts it on the site." if page.status != "publish" else ""))
        return redirect(f"/websites/{key}/pages/{page.id}/")
    return render(request, "ops/website_page.html", _page_ctx(site, page))


def _page_ctx(site, page, posted=None):
    f = website_edit.page_fields(page) if page else {"format": "md", "kind": "page", "status": "draft", "release": {},
                                                       "meta": {}, "order": 0}
    if posted is not None:
        f = {**f, **{k: posted.get(k, "") for k in ("path", "title", "kind", "format", "body", "date", "excerpt",
                                                   "featured", "parent", "order")},
             "release": {"at": posted.get("release_at", ""), "serial": posted.get("release_serial", "")}}
        meta = posted.get("meta", "{}")
    else:
        meta = json.dumps(f.get("meta") or {}, indent=1, ensure_ascii=False)
    return {"tab": "injects", "site": site, "page": page, "f": f, "meta": meta, "kinds": website.KINDS,
            "formats": website.FORMATS, "hidden": website.why_hidden(page) if page else "",
            "files": WebFile.objects.filter(site=site).defer("data").order_by("path").values_list("path", flat=True),
            "parents": WebPage.objects.filter(site=site).exclude(id=page.id if page else None).order_by("path")
            .values_list("path", "title"),
            "revisions": page.revisions.all()[:20] if page else [],
            "pending": website_edit.pending_changes(page) if page else []}


@excon_required
@require_POST
def admin_files(request, key):
    site = get_object_or_404(Site, key=key)
    try:
        if request.POST.get("delete"):
            f = get_object_or_404(WebFile, site=site, path=request.POST["delete"])
            website_edit.delete_file(f, _who(request))
            messages.success(request, f"{f.path} deleted.")
        else:
            ups = request.FILES.getlist("file")
            folder = website.safe_path(request.POST.get("folder", "").strip("/"))
            for up in ups:
                website_edit.add_file(site, f"{folder}/{up.name}" if folder else up.name, up.read(), _who(request))
            messages.success(request, f"{len(ups)} file{'s' * (len(ups) != 1)} uploaded.")
    except website.SiteError as e:
        messages.error(request, f"{e}.")
    return redirect(f"/websites/{key}/#files")


@excon_required
@require_POST
def admin_restore(request, key, rid):
    site = get_object_or_404(Site, key=key)
    rev = get_object_or_404(site.revisions, id=rid)
    try:
        p = website_edit.restore(rev, _who(request))
    except website.SiteError as e:
        messages.error(request, f"Not restored: {e}.")
        return redirect(f"/websites/{key}/#changes")
    messages.success(request, f"/{rev.path} is back as it was before that change.")
    return redirect(f"/websites/{key}/pages/{p.id}/" if p else f"/websites/{key}/")


@excon_required
def admin_bundle(request, key):
    """The site as a bundle, to keep in the exercise repository."""
    site = get_object_or_404(Site, key=key)
    r = HttpResponse(website_edit.export_bundle(site), content_type="application/zip")
    r["Content-Disposition"] = f'attachment; filename="{site.key}.zip"'
    return r
