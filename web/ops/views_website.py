"""Scenario websites (ops/website.py): each Site at /web/<key>/ and, with a host of its own, at
that host's root (middleware.SiteHost routes the host to urls_site.py). A site opens to whoever
enters its password (Site.password; a new one signs everyone out of it; none: ExCon only) and to
ExCon, who also previews what isn't on the site yet. ExCon manages them at /websites/."""

import hashlib
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_POST

from . import website
from .access import excon_required, is_excon
from .models import Site, WebFile, WebPage

TRIES = 20  # wrong passwords per address and site in 10 minutes


def _token(site):
    return hashlib.sha256(f"web:{site.key}:{site.password}".encode()).hexdigest()[:24] if site.password else ""


def _allowed(request, site):
    if is_excon(request.user):
        return True
    t = _token(site)
    return bool(t) and site.active and constant_time_compare(request.session.get(f"web:{site.key}", ""), t)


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


def _ctx(request, site, base, **kw):
    excon = is_excon(request.user)
    return {"site": site, "base": base, "excon": excon, "q": request.GET.get("s", ""),
            "nav": website.menu(site, "primary", base, excon), "social": website.menu(site, "social", base, excon),
            "site_css": website.display(site.css, base), **kw}


def index(request):
    """/web/: the sites (straight to the one if there is only one)."""
    sites = list(Site.objects.all() if is_excon(request.user) else Site.objects.filter(active=True))
    if len(sites) == 1:
        return redirect(f"/web/{sites[0].key}/")
    return render(request, "ops/website/index.html", {"sites": sites})


@site_view
def enter(request, site, base):
    nxt = request.GET.get("next") or request.POST.get("next") or base
    if not nxt.startswith(base) or nxt.startswith("//"):
        nxt = base
    if _allowed(request, site):
        return redirect(nxt)
    ip = (request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or "").split(",")[0].strip()
    key, error = f"web-fail:{site.key}:{ip}", ""
    if request.method == "POST":
        if cache.get(key, 0) >= TRIES:
            error = "Too many attempts. Try again in a few minutes."
        elif site.password and site.active and constant_time_compare(request.POST.get("password", ""), site.password):
            request.session[f"web:{site.key}"] = _token(site)
            cache.delete(key)
            return redirect(nxt)
        else:
            cache.set(key, cache.get(key, 0) + 1, 600)
            error = "That password isn't right."
    return render(request, "ops/website/enter.html", {"site": site, "base": base, "next": nxt, "error": error,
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
        return render(request, "ops/website/search.html", _ctx(request, site, base, results=results,
                                                               title=f"Search results for “{q}”"))
    path = path or site.front
    p = website.visible(site, excon).select_related("featured").filter(path=path).first() if path else None
    if p is None and path and not path.endswith("/"):
        return redirect(f"{base}{path}/")
    if p is None:
        if not path:
            return render(request, "ops/website/page.html", _ctx(request, site, base, page=None, title=""))
        moved = website.guess(site, path, excon)
        if moved:
            return redirect(website.page_url(moved, base, site))
        return render(request, "ops/website/404.html", _ctx(request, site, base, title="Page not found"), status=404)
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
    return render(request, "ops/website/page.html", _ctx(
        request, site, base, page=p, title=p.title, html=website.display(p.html, base), listing=lst, items=items,
        attached=attached, tags=tags, details=details, hidden=website.why_hidden(p) if excon else "",
        hero=f"{base}files/{p.featured.path}" if p.featured else ""))


@site_view
def file(request, site, base, path):
    f = WebFile.objects.filter(site=site, path=path).select_related("blob").first()
    data = f.content() if f else None
    if data is None:
        raise Http404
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
    if request.method == "POST" and request.FILES.get("bundle"):
        up = request.FILES["bundle"]
        try:
            bundle, z, files = website.read_bundle(up.file)
            n = website.apply(bundle, z, files)
        except website.SiteError as e:
            messages.error(request, f"{up.name} not imported: {e}.")
            return redirect("/websites/")
        s = n["site"]
        messages.success(request, f"{s.name} imported from {up.name}: {n['pages']} pages ({n['unreleased']} not on the "
                                  f"site yet), {n['menus']} menu entries, {n['files']} files ({n['files_new']} new"
                                  + (f", {n['files_removed']} removed" if n["files_removed"] else "") + ")."
                                  + ("" if s.password else " Set its password to open it."))
        return redirect(f"/websites/{s.key}/")
    sites = [(s, website.stats(s)) for s in Site.objects.all()]
    return render(request, "ops/websites.html", {"tab": "injects", "sites": sites})


@excon_required
def admin_site(request, key):
    site = get_object_or_404(Site, key=key)
    if request.method == "POST":
        P = request.POST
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
        if P.get("front") and WebPage.objects.filter(site=site, path=P["front"]).exists():
            site.front = P["front"]
        site.save()
        messages.success(request, "Saved." + ("" if site.password else " With no password, only ExCon can open it."))
        return redirect(f"/websites/{key}/")
    pages = WebPage.objects.filter(site=site).defer("source", "html", "text").order_by("kind", "path")
    shown = set(website.visible(site).values_list("id", flat=True))
    return render(request, "ops/website_site.html", {
        "tab": "injects", "site": site, "stats": website.stats(site), "WEB_HOSTS": settings.WEB_HOSTS,
        "rows": [(p, p.id in shown, website.why_hidden(p)) for p in pages],
        "choices": WebPage.objects.filter(site=site, kind="page").order_by("path").values_list("path", "title")})
