"""The scenario website at /web/ (ops/website.py): a clone of the exercise's old WordPress site,
open to whoever knows its shared password (Settings `web_password`, set on ExCon's Website page)
and to ExCon, who also previews unpublished pages. ExCon loads it at /website/ from WordPress's
exports."""

import hashlib
from functools import wraps

from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import conf, website
from .access import excon_required, is_excon
from .models import WebFile, WebPage

SESSION = "web_access"
TRIES = 20  # wrong passwords per address in 10 minutes


def _token():
    pw = conf.get("web_password")
    return hashlib.sha256(f"web:{pw}".encode()).hexdigest()[:24] if pw else ""


def _allowed(request):
    if is_excon(request.user):
        return True
    t = _token()
    return bool(t) and constant_time_compare(request.session.get(SESSION, ""), t)


def gated(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not _allowed(request):
            return redirect(f"/web/enter/?next={request.get_full_path()}")
        return view(request, *args, **kwargs)
    wrapper.web_gated = True
    return wrapper


def _ctx(request, **kw):
    excon = is_excon(request.user)
    primary, social = website.menus()
    return {"site": {"title": conf.get("web_title") or "Website", "tagline": conf.get("web_tagline")},
            "nav": website.menu(primary, excon) if primary else [],
            "social": website.menu(social, excon) if social else [],
            "excon": excon, "q": request.GET.get("s", ""), **kw}


def enter(request):
    """The site's password page."""
    nxt = request.GET.get("next") or request.POST.get("next") or "/web/"
    if not (nxt.startswith("/web/") and url_has_allowed_host_and_scheme(nxt, None)):
        nxt = "/web/"
    if _allowed(request):
        return redirect(nxt)
    ip = (request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or "").split(",")[0].strip()
    key, error = f"web-fail:{ip}", ""
    if request.method == "POST":
        pw = conf.get("web_password")
        if cache.get(key, 0) >= TRIES:
            error = "Too many attempts. Try again in a few minutes."
        elif pw and constant_time_compare(request.POST.get("password", ""), pw):
            request.session[SESSION] = _token()
            cache.delete(key)
            return redirect(nxt)
        else:
            cache.set(key, cache.get(key, 0) + 1, 600)
            error = "That password isn't right."
    return render(request, "ops/website/enter.html", {
        "site": {"title": conf.get("web_title") or "Website"}, "next": nxt, "error": error,
        "closed": not conf.get("web_password")}, status=403 if error else 200)


@require_POST
def leave(request):
    request.session.pop(SESSION, None)
    return redirect("/web/enter/")


@gated
def page(request, path=""):
    excon = is_excon(request.user)
    if "s" in request.GET:
        q = request.GET.get("s", "").strip()
        results = website.search(q, excon) if q else []
        return render(request, "ops/website/search.html", _ctx(request, results=results, title=f"Search results for “{q}”"))
    path = path or conf.get("web_front")
    p = WebPage.objects.select_related("featured").filter(path=path).first() if path else None
    if p is None and path and not path.endswith("/"):
        return redirect(f"/web/{path}/")
    if p is None or (p.status != "publish" and not excon):
        if not path:
            return render(request, "ops/website/page.html", _ctx(request, page=None, title=""))
        moved = website.guess(path, excon)
        if moved:
            return redirect(website.page_url(moved))
        return render(request, "ops/website/404.html", _ctx(request, title="Page not found"), status=404)
    if p.kind == "page" and p.path == conf.get("web_front") and request.path != "/web/":
        return redirect("/web/")
    posts = None
    if p.kind == "page" and p.path == conf.get("web_posts"):
        qs = WebPage.objects.filter(kind="post").select_related("featured").defer("source", "html").order_by("-published_at")
        if not excon:
            qs = qs.filter(status="publish")
        posts = Paginator(qs, 10).get_page(request.GET.get("page"))
    return render(request, "ops/website/page.html", _ctx(request, page=p, title=p.title, posts=posts,
                                                         hero=p.featured.url if p.featured else ""))


@gated
def file(request, path):
    f = WebFile.objects.filter(path=path).select_related("blob").first()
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


@excon_required
def admin(request):
    """ExCon's Website page: load the WordPress exports, set the password, the front and news
    pages, see every page (published or not)."""
    if request.method == "POST":
        P = request.POST
        if request.FILES.get("xml"):
            up = request.FILES["xml"]
            try:
                site = website.read(up.read())
                media = request.FILES.get("media")
                n = website.apply(site, media.file if media else None)
            except website.WebImportError as e:
                messages.error(request, f"Not imported: {e}.")
                return redirect("/website/")
            messages.success(request, f"Imported {up.name}: {n['pages']} pages and {n['posts']} posts "
                                      f"({n['drafts']} not published), {n['menus']} menu entries"
                                      + (f", {n['files']} files ({n['files_new']} new)" if media else "")
                                      + (f"; {n['removed']} no longer in the export removed" if n["removed"] else "") + ".")
            if not conf.get("web_password") and P.get("password"):
                conf.put("web_password", P["password"].strip())
            return redirect("/website/")
        if "password" in P:
            conf.put("web_password", P.get("password", "").strip())
            for k in ("web_front", "web_posts", "web_title"):
                if k in P:
                    conf.put(k, P[k].strip())
            messages.success(request, "Website settings saved." + ("" if conf.get("web_password") else
                                                                     " With no password, only ExCon can open the site."))
            return redirect("/website/")
        if P.get("rerender"):
            website.rerender()
            messages.success(request, "Every page rendered again.")
            return redirect("/website/")
    pages = WebPage.objects.defer("source", "html", "text").order_by("kind", "path")
    return render(request, "ops/website_admin.html", {
        "tab": "injects", "stats": website.stats(), "pages": pages, "password": conf.get("web_password"),
        "front": conf.get("web_front"), "posts": conf.get("web_posts"), "title": conf.get("web_title"),
        "choices": WebPage.objects.filter(kind="page").order_by("path").values_list("path", "title")})
