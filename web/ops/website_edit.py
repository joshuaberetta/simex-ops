"""Changing a scenario website in the app (ops/website.py has the sites themselves): ExCon's page
editor on the Websites page and the AI apps' MCP (ops/mcp.py) both call these. Every change to a
page keeps what it was (WebRevision, restore() undoes it) and goes in the audit trail; pages made
here start as drafts, so nothing reaches participants until ExCon publishes it. A site changed
here is marked (Site.edited_at): its next bundle upload asks first, and export_bundle() gives the
bundle back, to keep in the exercise repository.

Fields of a page, as in a bundle (website.check_page): path, kind, format (html | md | wp), title,
status, body, date, excerpt, featured, order, parent, release {at, serial}, meta."""

import io
import json
import posixpath
import re
import zipfile

from django.db import transaction
from django.utils import timezone

from . import website
from .models import Site, WebFile, WebMenuItem, WebPage, WebRevision, audit
from .website import SiteError

FIELDS = ("path", "kind", "format", "title", "status", "body", "date", "excerpt", "featured", "order", "parent",
          "release", "meta")


def _iso(d):
    return timezone.localtime(d).strftime("%Y-%m-%dT%H:%M") if d else ""


def page_fields(p):
    """A page's fields as a bundle has them (links site-relative, times in the exercise's zone)."""
    rel = {k: v for k, v in (("at", _iso(p.release_at)), ("serial", p.release_serial)) if v}
    return {"path": p.path, "kind": p.kind, "format": p.format, "title": p.title, "status": p.status,
            "body": p.source, "date": _iso(p.published_at), "excerpt": "" if p.excerpt == website._words(p.text, 55) else p.excerpt,
            "featured": p.featured.path if p.featured_id else "", "order": p.menu_order,
            "parent": p.parent.path if p.parent_id else "", "release": rel, "meta": p.meta or {}}


def _mark(site, user):
    site.edited_at = timezone.now()
    Site.objects.filter(id=site.id).update(edited_at=site.edited_at)


def _revision(site, page, action, before, user, via):
    WebRevision.objects.create(site=site, page=page, path=page.path if page else before.get("path", ""),
                               action=action, before=before, by=str(user or ""), via=via)
    audit(f"web_page_{action}", json.dumps({"site": site.key, "path": page.path if page else before.get("path", ""),
                                            "via": via}), user)


def _render(p, files=None):
    files = files if files is not None else set(WebFile.objects.filter(site=p.site).values_list("path", flat=True))
    p.html = website.render(p.source, p.format, files)
    p.text = website.to_text(p.html)


def _check_files(site, page):
    have = set(WebFile.objects.filter(site=site).values_list("path", flat=True))
    missing = [x.get("file") for x in (page["meta"].get("files") or []) if isinstance(x, dict) and x.get("file") not in have]
    if page["featured"] and page["featured"] not in have:
        missing.append(page["featured"])
    if missing:
        raise SiteError(f"no file {', '.join(map(str, missing))} on the site (upload it first)")
    return have


def _checked(site, data, page):
    """(the fields merged over the page's, checked; the page's fields before; files; parent)."""
    data = {k: v for k, v in (data or {}).items() if k in FIELDS}
    before = page_fields(page) if page else {}
    merged = {**before, **data}
    pg = website.check_page(merged, "the page", status="draft")
    other = WebPage.objects.filter(site=site, path=pg["path"]).exclude(id=page.id if page else None).first()
    if other:
        raise SiteError(f"there is already a page at /{pg['path']} ({other.title or 'no title'})")
    files = _check_files(site, pg)
    parent = None
    if pg["parent"]:
        parent = WebPage.objects.filter(site=site, path=pg["parent"]).exclude(id=page.id if page else None).first()
        if not parent:
            raise SiteError(f"no page /{pg['parent']} to be its parent")
    return merged, pg, before, files, parent


@transaction.atomic
def save_page(site, data, user="", via="web", page=None):
    """Create a page (page None: a draft unless data says publish) or change one (only the fields
    data gives). Returns the page. Raises SiteError."""
    merged, pg, before, files, parent = _checked(site, data, page)
    p = page or WebPage(site=site)
    p.path, p.kind, p.format, p.title, p.status = pg["path"], pg["kind"], pg["format"], pg["title"], pg["status"]
    p.source, p.published_at, p.menu_order, p.meta = pg["body"], pg["date"], pg["order"], pg["meta"]
    p.release_at, p.release_serial, p.parent = pg["release_at"], pg["serial"], parent
    p.featured = WebFile.objects.filter(site=site, path=pg["featured"]).first() if pg["featured"] else None
    _render(p, files)
    p.excerpt = website.to_text(website.clean(pg["excerpt"])) if pg["excerpt"].strip() else website._words(p.text, 55)
    p.edited_at, p.edited_by = timezone.now(), str(user or "")
    p.save()
    _revision(site, p, "edit" if page else "create", before, user, via)
    _mark(site, user)
    return p


def propose(page, data, user="", via="mcp"):
    """A change to a published page, held for ExCon (WebPage.pending): checked now, applied by
    approve(). A second proposal replaces the first. Returns the page."""
    merged, pg, before, files, parent = _checked(page.site, {**(page.pending or {}), **(data or {})}, page)
    page.pending = {k: merged.get(k) for k in FIELDS}
    page.pending_by, page.pending_at = str(user or ""), timezone.now()
    page.save(update_fields=["pending", "pending_by", "pending_at", "updated_at"])
    audit("web_page_propose", json.dumps({"site": page.site.key, "path": page.path, "via": via}), user)
    return page


def pending_changes(page):
    """[(field, now, proposed)] of a page's pending change."""
    if not page.pending:
        return []
    now = page_fields(page)
    return [(k, now.get(k), page.pending.get(k)) for k in FIELDS if page.pending.get(k) != now.get(k)]


@transaction.atomic
def approve(page, user="", via="web"):
    """The pending change goes live (a revision keeps the page as it was)."""
    if not page.pending:
        raise SiteError("nothing is waiting on this page")
    data = dict(page.pending)
    WebPage.objects.filter(id=page.id).update(pending={}, pending_by="", pending_at=None)
    page.pending = {}
    return save_page(page.site, data, user, via, page=page)


def discard(page, user="", via="web"):
    if page.pending:
        audit("web_page_discard", json.dumps({"site": page.site.key, "path": page.path, "via": via}), user)
    WebPage.objects.filter(id=page.id).update(pending={}, pending_by="", pending_at=None)
    page.pending = {}


@transaction.atomic
def set_status(page, publish, user="", via="web"):
    before = page_fields(page)
    page.status = "publish" if publish else "draft"
    page.edited_at, page.edited_by = timezone.now(), str(user or "")
    page.save(update_fields=["status", "edited_at", "edited_by", "updated_at"])
    _revision(page.site, page, "publish" if publish else "unpublish", before, user, via)
    _mark(page.site, user)
    return page


@transaction.atomic
def delete_page(page, user="", via="web"):
    site, before = page.site, page_fields(page)
    if site.front == page.path:
        raise SiteError("that is the site's front page: choose another front page first")
    WebMenuItem.objects.filter(page=page).delete()
    _revision(site, None, "delete", before, user, via)
    page.delete()
    _mark(site, user)


@transaction.atomic
def restore(rev, user="", via="web"):
    """Undo a change: the page as it was before it (a page that didn't exist yet: deleted)."""
    site = rev.site
    page = rev.page or WebPage.objects.filter(site=site, path=rev.path).first()
    if not rev.before:
        if page:
            delete_page(page, user, via)
        return None
    before = dict(rev.before)
    clash = WebPage.objects.filter(site=site, path=website.page_path(before.get("path"))).exclude(
        id=page.id if page else None).first()
    if clash:
        page = clash
    p = save_page(site, before, user, via, page=page)
    WebRevision.objects.filter(id=WebRevision.objects.filter(site=site, page=p).values("id")[:1]).update(action="restore")
    return p


@transaction.atomic
def add_file(site, path, data, user="", via="web", title="", max_side=None):
    """A picture or document on the site at files/<path> (replacing the one there); a picture too
    big for a page made to fit (web_media.fit). Returns it, with .fitted saying what was done."""
    from . import web_media
    data, fitted = web_media.fit(data, max_side or web_media.FIT_SIDE) if data else (data, "")
    p = website.safe_path(path)
    if not p:
        raise SiteError(f"{path!r} is not a usable file path (letters, digits, - _ . / only)")
    if not data:
        raise SiteError("the file is empty")
    if len(data) > website.MAX_FILE:
        raise SiteError(f"the file is larger than {website.MAX_FILE // (1024 * 1024)} MB")
    f = WebFile.objects.filter(site=site, path=p).defer("data").first()
    if f:
        f.data, f.sha256, f.size, f.content_type = data, "", len(data), website.content_type(p)
    else:
        f = WebFile(site=site, path=p, title=title or posixpath.basename(p), content_type=website.content_type(p),
                    size=len(data))
        f.data = data
    f.save()
    audit("web_file_add", json.dumps({"site": site.key, "path": p, "via": via, "bytes": len(data)}), user)
    _mark(site, user)
    f.fitted = fitted
    return f


@transaction.atomic
def delete_file(f, user="", via="web"):
    site = f.site
    used = [p.path for p in WebPage.objects.filter(site=site, featured=f)]
    used += [p.path for p in WebPage.objects.filter(site=site).only("path", "meta")
             if any(isinstance(x, dict) and x.get("file") == f.path for x in (p.meta or {}).get("files") or [])]
    if used:
        raise SiteError(f"{f.path} is used by {', '.join('/' + u for u in used[:5])}")
    audit("web_file_delete", json.dumps({"site": site.key, "path": f.path, "via": via}), user)
    f.delete()
    _mark(site, user)


@transaction.atomic
def create_site(key, name, theme="portal", tagline="", user="", via="web"):
    """A new, empty site, ExCon's only until it has a password, with a draft front page."""
    key = str(key or "").strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9-]{0,39}$", key) or key in website.RESERVED_KEYS:
        raise SiteError("the key must be lower-case letters, digits and dashes, and not one of "
                        + ", ".join(sorted(website.RESERVED_KEYS)))
    if Site.objects.filter(key=key).exists():
        raise SiteError(f"there is already a site {key}")
    if not str(name or "").strip():
        raise SiteError("the site needs a name")
    site = Site.objects.create(key=key, name=str(name).strip()[:200], tagline=str(tagline or "")[:300],
                               theme=theme if theme in website.THEMES else "portal", password="", front="home/",
                               order=(Site.objects.order_by("-order").values_list("order", flat=True).first() or 0) + 1)
    save_page(site, {"path": "home/", "title": site.name, "format": "md", "body": f"Welcome to {site.name}."}, user, via)
    audit("web_site_create", json.dumps({"site": key, "via": via}), user)
    return site


def menu_tree(site, name):
    """A menu as a bundle has it: [{title, page | url, children}]."""
    items = list(WebMenuItem.objects.filter(site=site, menu=name).select_related("page").order_by("order"))

    def kids(parent):
        out = []
        for m in (m for m in items if m.parent_id == parent):
            e = {"title": m.title} if m.title else {}
            if m.page_id:
                e["page"] = m.page.path
            else:
                url = m.url
                if url.startswith(website.WEB):
                    url = "/@" + url[len(website.WEB):]
                elif url.startswith(website.SITE):
                    url = "/" + url[len(website.SITE):]
                e["url"] = url
            c = kids(m.id)
            if c:
                e["children"] = c
            out.append(e)
        return out

    return kids(None)


@transaction.atomic
def set_menu(site, name, entries, user="", via="web"):
    """Replace one of the site's menus (primary, social, ...)."""
    if not re.match(r"^[a-z0-9_-]{1,40}$", str(name or "")):
        raise SiteError("a menu's name is lower-case letters, digits, - and _")
    WebMenuItem.objects.filter(site=site, menu=name).delete()
    pages = {p.path: p for p in WebPage.objects.filter(site=site).only("id", "path")}
    n = website.build_menu(site, name, entries, pages)
    audit("web_menu_set", json.dumps({"site": site.key, "menu": name, "entries": n, "via": via}), user)
    _mark(site, user)
    return n


def _unmark(text):
    """Stored markers back to a bundle's links."""
    return (text or "").replace(website.WEB, "/@").replace(website.SITE, "/")


def export_bundle(site):
    """The site as a bundle (a zip of website.FORMAT): what the exercise repository's folder
    should be after changes made in the app. Returns bytes."""
    menus = sorted(set(WebMenuItem.objects.filter(site=site).values_list("menu", flat=True)))
    pages = [page_fields(p) for p in WebPage.objects.filter(site=site).select_related("featured", "parent")
             .order_by("path")]
    for p in pages:
        for k in ("excerpt", "date", "featured", "parent", "release", "meta"):
            if not p[k]:
                p.pop(k)
    data = {"format": website.FORMAT, "key": site.key, "name": site.name, "tagline": site.tagline, "theme": site.theme,
            "front": site.front, "order": site.order, "colour": site.colour, "icon": site.icon,
            "css": "site.css" if site.css else "", "menus": {m: menu_tree(site, m) for m in menus}, "pages": pages}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("site.json", json.dumps(data, ensure_ascii=False, indent=1))
        if site.css:
            z.writestr("site.css", _unmark(site.css))
        for f in WebFile.objects.filter(site=site).select_related("blob").order_by("path"):
            b = f.content()
            if b is not None:
                z.writestr("files/" + f.path, b, compress_type=zipfile.ZIP_STORED
                           if f.content_type.startswith("image/") or f.content_type == "application/pdf" else None)
    return buf.getvalue()
