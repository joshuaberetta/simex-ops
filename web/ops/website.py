"""Scenario websites: the exercise's simulated sites (a government portal, a news site, a reports
portal, a data portal), each a Site with its pages (WebPage), files (WebFile) and menus
(WebMenuItem), served by views_website.py at /web/<key>/ or at the root of its own host, behind
the site's password.

The content never lives in this repository: it is exercise material, kept in the private exercise
repository, which exports each site as a bundle (a zip, format FORMAT) that ExCon uploads on Injects
→ Websites. read_bundle() checks it, apply() makes the site what the bundle says (pages, menus and
files replaced; the password, host and switch kept). A bundle is

    site.json   {"format": "simex-site/1", "key", "name", "tagline", "theme", "front", "css",
                 "menus": {"primary": [{"title", "page" | "url", "children": [...]}], ...},
                 "pages": [{"path", "kind", "title", "status", "format", "body", "date",
                            "featured", "excerpt", "order", "parent", "release": {"at", "serial"},
                            "meta": {...}}]}
    files/...   every file the pages use, by path

Pages' links and pictures are site-relative ("/welcome/", "/files/2017/05/flag.jpg"); they are
stored as "/__site__/..." and given the site's address when shown (display()). format "wp" is
WordPress's classic text (from a site converted from a WordPress export): render() does what
WordPress does on display (captions, galleries, wpautop's paragraphs). Every page is cleaned from
an allowlist: a bundle is untrusted input, served beside SimexOS Mail.

A page's meta (all optional):
    tags     {"source": "OCHA", "country": ["Epeigonia"], ...}  facets, shown on the page
    details  [["Published", "19 May 2035"], ...]                 shown beside the text
    files    [{"file": "reports/sitrep-3.pdf", "name", "format", "description"}]  attachments, a dataset's resources
    list     {"kind": "report", "facets": ["source", "country"], "per_page": 20}  makes it a listing page

A page is on the site while its status is publish, its release time has passed and the inject
release_serial (a MEL serial) has been delivered live; ExCon sees everything, marked."""

import hashlib
import html as htmlmod
import json
import mimetypes
import posixpath
import re
import zipfile
from datetime import datetime
from datetime import timezone as dt_timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from .models import Message, Site, WebFile, WebMenuItem, WebPage

FORMAT = "simex-site/1"
KINDS = ("page", "post", "report", "dataset")
FORMATS = ("html", "md", "wp")
THEMES = {"gov": "Government portal (an official banner, the national colour, sections as cards)",
          "portal": "Portal (a header menu and a dark title band)", "news": "News", "reports": "Reports",
          "data": "Data portal", "reliefweb": "Reports portal in the style of ReliefWeb",
          "hdx": "Data portal in the style of HDX"}
MAX_BUNDLE = 1024 * 1024 * 1024
MAX_FILE = 100 * 1024 * 1024
MAX_JSON = 50 * 1024 * 1024
SITE = "/__site__/"  # how a stored page refers to its own site
WEB = "/__web__/"  # ... and to the web's other sites (written /@<key>/... in a bundle)
RESERVED = ("files/", "enter/", "leave/", "__site__/", "__web__/")
RESERVED_KEYS = {"search", "enter", "leave", "signout", "files", "static", "web", "lucky"}  # the start page's own paths


class SiteError(Exception):
    pass


# ---------------------------------------------------------------------------- bundles

def safe_path(p):
    p = posixpath.normpath((p or "").replace("\\", "/")).lstrip("/") if p else ""
    if not p or p == "." or p.startswith("..") or "/../" in p or len(p) > 300 or not re.match(r"^[\w./ ()%+,~@-]+$", p):
        return ""
    return p


def page_path(p):
    """A page's path as stored: "welcome/government/" ("" for none)."""
    p = safe_path((p or "").strip("/"))
    return p + "/" if p and not p.startswith(RESERVED) else ""


def _when(value, tz=True):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if timezone.is_naive(d):  # a time without its zone is the exercise's
        d = d.replace(tzinfo=ZoneInfo(settings.TIME_ZONE))
    return d.astimezone(dt_timezone.utc)


def read_bundle(fileobj):
    """The bundle in a zip, checked: (site, {path: zip member name}). Raises SiteError."""
    try:
        z = zipfile.ZipFile(fileobj)
    except (zipfile.BadZipFile, OSError):
        raise SiteError("not a zip file")
    infos = {i.filename: i for i in z.infolist() if not i.is_dir()}
    if "site.json" not in infos or infos["site.json"].file_size > MAX_JSON:
        raise SiteError("no site.json in the bundle")
    if sum(i.file_size for i in infos.values()) > MAX_BUNDLE:
        raise SiteError("the bundle is too large")
    try:
        site = json.loads(z.read("site.json"))
    except ValueError as e:
        raise SiteError(f"site.json is not JSON ({e})")
    if not isinstance(site, dict) or site.get("format") != FORMAT:
        raise SiteError(f"site.json is not a {FORMAT} bundle")
    key = str(site.get("key") or "")
    if not re.match(r"^[a-z0-9][a-z0-9-]{0,39}$", key):
        raise SiteError("the site's key must be lower-case letters, digits and dashes")
    if key in RESERVED_KEYS:
        raise SiteError(f"the site's key can't be {key} (one of the start page's addresses)")
    if not str(site.get("name") or "").strip():
        raise SiteError("the site has no name")
    files = {}
    for name, info in infos.items():
        if name.startswith("files/") and info.file_size <= MAX_FILE:
            p = safe_path(name[len("files/"):])
            if p:
                files[p] = name
    pages, seen = [], set()
    for i, pg in enumerate(site.get("pages") or []):
        page = check_page(pg, f"page {i + 1}")
        if page["path"] in seen:
            raise SiteError(f"two pages at {page['path']}")
        seen.add(page["path"])
        pages.append(page)
    icon = safe_path(str(site.get("icon") or ""))
    css = ""
    if site.get("css"):
        name = str(site["css"])
        if name in infos and infos[name].file_size < 1024 * 1024:
            css = z.read(name).decode("utf-8", "replace")
    out = {"key": key, "name": str(site["name"])[:200], "tagline": str(site.get("tagline") or "")[:300],
           "theme": site.get("theme") if site.get("theme") in THEMES else "portal",
           "front": page_path(site.get("front")), "css": css, "menus": site.get("menus") or {}, "pages": pages,
           "order": _int(site.get("order")),
           "colour": str(site.get("colour") or "") if re.match(r"^#[0-9a-fA-F]{6}$", str(site.get("colour") or "")) else "",
           "icon": icon if icon in files and content_type(icon).startswith("image/") else ""}
    return out, z, files


def _int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def check_page(pg, where="the page", status="publish"):
    """A page as a bundle (or an edit in the app) gives it, checked and normalised; raises
    SiteError. `status` is the default when it says none."""
    if not isinstance(pg, dict):
        raise SiteError(f"{where} is not an object")
    path = page_path(pg.get("path"))
    if not path:
        raise SiteError(f"{where} ({pg.get('title', '')!r}) has no usable path")
    kind = pg.get("kind") or "page"
    fmt = pg.get("format") or "html"
    if kind not in KINDS or fmt not in FORMATS:
        raise SiteError(f"{path}: kind must be one of {', '.join(KINDS)} and format one of {', '.join(FORMATS)}")
    meta = pg.get("meta") or {}
    if not isinstance(meta, dict):
        raise SiteError(f"{path}: meta must be an object")
    rel = pg.get("release") or {}
    rel = rel if isinstance(rel, dict) else {}
    return {
        "path": path, "kind": kind, "format": fmt, "title": str(pg.get("title") or "")[:300],
        "status": "publish" if (pg.get("status") or status) == "publish" else "draft",
        "body": str(pg.get("body") or ""), "date": _when(pg.get("date")), "excerpt": str(pg.get("excerpt") or ""),
        "featured": safe_path(pg.get("featured") or ""), "order": _int(pg.get("order")),
        "parent": page_path(pg.get("parent")), "release_at": _when(rel.get("at")),
        "serial": str(rel.get("serial") or "")[:40], "meta": meta}


def content_type(path):
    t = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return "application/octet-stream" if t in ("image/svg+xml", "text/html", "application/xhtml+xml") else t


@transaction.atomic
def edited_since_import(site):
    """When the site was last changed in the app after its last bundle upload, or None."""
    if site and site.pk and site.edited_at and (not site.imported_at or site.edited_at > site.imported_at):
        return site.edited_at
    return None


def apply(bundle, z, files, replace_edits=False):
    """Make the site what the bundle says: pages, menus and files replaced (a file whose bytes
    are unchanged is kept as it is). The site's password, host and switch stay. Refuses a site
    changed in the app since its last upload (its bundle has those changes only once downloaded,
    website_edit.export_bundle) unless replace_edits. Returns counts."""
    site = Site.objects.filter(key=bundle["key"]).first() or Site(key=bundle["key"])
    when = edited_since_import(site)
    if when and not replace_edits:
        raise SiteError(f"{site.name} was changed in the app on {timezone.localtime(when):%-d %b %H:%M}, after its last "
                        "upload: download its bundle and put those changes in the exercise repository first, or tick "
                        "Replace the changes made in the app")
    site.name, site.tagline, site.theme = bundle["name"], bundle["tagline"], bundle["theme"]
    site.order, site.colour, site.icon = bundle.get("order", 0), bundle.get("colour", ""), bundle.get("icon", "")
    site.css, site.imported_at = clean_css(bundle["css"]), timezone.now()
    site.save()
    n = {"site": site, "pages": 0, "unreleased": 0, "files": 0, "files_new": 0, "files_removed": 0, "menus": 0}
    have = {f.path: f for f in WebFile.objects.filter(site=site).only("id", "path", "sha256")}
    for path, member in files.items():
        data = z.read(member)
        digest = hashlib.sha256(data).hexdigest()
        f = have.get(path)
        if f is None:
            WebFile(site=site, path=path, title=posixpath.basename(path), content_type=content_type(path),
                    size=len(data), data=data).save()  # FileContent: into the blob store
            n["files_new"] += 1
        elif f.sha256 != digest:
            f = WebFile.objects.defer("data").get(id=f.id)
            f.data, f.sha256, f.size, f.content_type = data, "", len(data), content_type(path)
            f.save()
        n["files"] += 1
    gone = [f.id for p, f in have.items() if p not in files]
    n["files_removed"] = len(gone)
    WebFile.objects.filter(id__in=gone).delete()
    fids = dict(WebFile.objects.filter(site=site).values_list("path", "id"))

    WebMenuItem.objects.filter(site=site).delete()
    WebPage.objects.filter(site=site).delete()
    pages = {}
    for pg in bundle["pages"]:
        pages[pg["path"]] = WebPage.objects.create(
            site=site, path=pg["path"], kind=pg["kind"], format=pg["format"], status=pg["status"], title=pg["title"],
            source=pg["body"], excerpt=pg["excerpt"], menu_order=pg["order"], featured_id=fids.get(pg["featured"]),
            published_at=pg["date"], release_at=pg["release_at"], release_serial=pg["serial"], meta=pg["meta"])
        n["pages"] += 1
        n["unreleased"] += pg["status"] != "publish" or bool(pg["release_at"] or pg["serial"])
    for pg in bundle["pages"]:
        if pg["parent"] in pages:
            WebPage.objects.filter(id=pages[pg["path"]].id).update(parent=pages[pg["parent"]])
    rerender(site)

    for name, entries in (bundle["menus"] if isinstance(bundle["menus"], dict) else {}).items():
        if re.match(r"^[a-z0-9_-]{1,40}$", str(name)):
            n["menus"] += build_menu(site, str(name), entries, pages)
    site.front = bundle["front"] if bundle["front"] in pages else (site.front if site.front in pages else next(iter(pages), ""))
    site.save()
    return n


def build_menu(site, name, entries, pages, parent=None):
    """A menu's entries ([{title, page | url, children}]) as WebMenuItems; pages {path: WebPage}.
    Returns how many."""
    n = 0
    for i, e in enumerate(entries if isinstance(entries, list) else []):
        if not isinstance(e, dict):
            continue
        page = pages.get(page_path(e.get("page"))) if e.get("page") else None
        url = "" if page else _url(str(e.get("url") or "")) or ""
        if not page and not url:
            continue
        item = WebMenuItem.objects.create(site=site, menu=name, title=str(e.get("title") or "")[:300], page=page,
                                          url=url[:500], parent=parent, order=i)
        n += 1 + build_menu(site, name, e.get("children") or [], pages, item)
    return n


def rerender(site):
    """Every page of the site rendered again from its source."""
    files = set(WebFile.objects.filter(site=site).values_list("path", flat=True))
    for p in WebPage.objects.filter(site=site).only("id", "source", "format", "excerpt"):
        h = render(p.source, p.format, files)
        text = to_text(h)
        excerpt = to_text(clean(p.excerpt)) if p.excerpt.strip() else _words(text, 55)
        WebPage.objects.filter(id=p.id).update(html=h, text=text, excerpt=excerpt)


def _words(text, n):
    words = text.split()
    return " ".join(words[:n]) + (" …" if len(words) > n else "")


def _css_escape(m):
    c = int(m.group(1), 16)
    if c < 0x20 or c > 0x10FFFF or 0xD800 <= c <= 0xDFFF or chr(c) in "\"'<>\\":
        return ""  # nothing that could end a string or the style element
    return chr(c)


def clean_css(css):
    """A bundle's stylesheet without anything that reaches outside the site: no @import, no
    url() but its own files (written url(/files/...)), none of the other ways CSS names an
    address (image-set(), image(), src()), no old IE expressions; never closes the style
    element. No backslashes are left: an escape spells any of those past a check ("u\72l(",
    "@\69mport"), so a hex escape becomes the character it stands for (an icon font's
    content:"\f105" keeps working) before the checks, and any other backslash goes."""
    css = re.sub(r"/\*.*?\*/", "", css or "", flags=re.S)[:200_000]
    css = re.sub(r"\\([0-9a-fA-F]{1,6})[ \t\n]?", _css_escape, css)  # "\201C" is its character from here on
    css = css.replace("\\", "").replace("\x00", "")
    strip = re.compile(r"(?i)@import[^;]*;?|expression\s*\(|behavior\s*:|-moz-binding|javascript:")
    while True:  # until nothing is left to take out: "@imp@import x;ort" is an @import once stripped
        out = strip.sub("", css)
        if out == css:
            break
        css = out

    def url(m):
        target = m.group(2).strip()
        p = safe_path(target[len("/files/"):]) if target.startswith("/files/") else ""
        return f'url("{SITE}files/{p}")' if p else "none"

    css = re.sub(r"""url\(\s*(['"]?)([^'")]*)\1\s*\)""", url, css, flags=re.I)
    css = re.sub(rf'(?i)url\s*\((?!"{re.escape(SITE)}files/)', "x-none(", css)  # any url( the line above didn't rewrite
    css = re.sub(r"(?i)\b(?:-webkit-)?image-set\s*\(|\bimage\s*\(|\bsrc\s*\(", "x-none(", css)
    return css.replace("<", "\\3c ")


def _file_marks(path):
    """How a page's stored HTML names a file of its own site: as written and percent-encoded."""
    from urllib.parse import quote
    esc = htmlmod.escape(path, quote=True)
    return {f"{SITE}files/{esc}", f"{SITE}files/{quote(path)}"}


def file_released(site, f):
    """Whether a visitor may have a file of the site: one that a page on the site now uses (its
    picture, an attachment, a link or picture in its text), or that no page uses at all (the
    site's icon, its stylesheet's pictures, a logo). A file only pages not on the site yet use
    (a draft, one waiting for its time or its inject) waits with them: its address is easy to
    guess from its neighbours'. Cached a few seconds per file."""
    key = f"web-file-ok:{site.id}:{hashlib.sha1(f.path.encode()).hexdigest()}"
    ok = cache.get(key)
    if ok is None:
        ok = _file_released(site, f)
        cache.set(key, ok, 60 if ok else 15)  # a file held back is asked about again soon: its page may be out
    return ok


def _file_released(site, f):
    if f.path == site.icon or f'{SITE}files/{f.path}"' in (site.css or ""):
        return True

    def uses(qs):
        text = Q()
        for mark in _file_marks(f.path):
            text |= Q(html__contains=mark)
        if qs.filter(Q(featured_id=f.id) | text).exists():
            return True
        return any(isinstance(x, dict) and x.get("file") == f.path
                   for meta in qs.exclude(meta={}).values_list("meta", flat=True).iterator()
                   for x in ((meta or {}).get("files") or [] if isinstance(meta, dict) else []))

    if uses(visible(site)):
        return True
    # A page of another site, on the web now, that links to it (/__web__/<key>/files/...)
    from urllib.parse import quote
    there = Q()
    for path in {htmlmod.escape(f.path, quote=True), quote(f.path)}:
        there |= Q(html__contains=f"{WEB}{site.key}/files/{path}")
    for other in Site.objects.exclude(pk=site.pk):
        if visible(other).filter(there).exists():
            return True
    return not uses(WebPage.objects.filter(site=site))


# ---------------------------------------------------------------------------- rendering

def render(source, fmt="html", files=()):
    """Safe HTML for a page: site-relative links and pictures to /__site__/, WordPress's display
    for format wp."""
    t = source or ""
    if fmt == "md":
        import markdown
        return clean(markdown.markdown(t, extensions=["tables", "fenced_code", "sane_lists"]))
    if fmt == "wp":
        blocks = []

        def hold(h):
            blocks.append(h)
            return f'\n\n<div data-wpsc="{len(blocks) - 1}"></div>\n\n'

        t = re.sub(r"\[caption([^\]]*)\](.*?)\[/caption\]", lambda m: hold(_caption(m.group(1), m.group(2))), t, flags=re.S)
        t = re.sub(r"\[gallery([^\]]*)\]", lambda m: hold(_gallery(m.group(1), files)), t)
        t = re.sub(r"^\s*(https?://(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/)[\w-]+\S*)\s*$",
                   lambda m: hold(f'<p><a href="{htmlmod.escape(m.group(1))}">{htmlmod.escape(m.group(1))}</a></p>'), t, flags=re.M)
        t = autop(t)
        t = re.sub(r'<div data-wpsc="(\d+)"></div>', lambda m: blocks[int(m.group(1))], t)
    return clean(t)


def _attrs(s):
    return {k.lower(): v for k, v in re.findall(r'(\w+)="([^"]*)"', htmlmod.unescape(s or ""))}


def _caption(attrs, inner):
    a = _attrs(attrs)
    m = re.match(r"\s*((?:<a\b[^>]*>\s*)?<img\b[^>]*>(?:\s*</a>)?)(.*)$", inner, flags=re.S)
    img, text = (m.group(1), m.group(2).strip()) if m else (inner, "")
    align = a.get("align", "alignnone") if re.match(r"^align\w+$", a.get("align", "")) else "alignnone"
    width = f' style="max-width: {int(a["width"])}px"' if a.get("width", "").isdigit() else ""
    cap = f'<figcaption class="wp-caption-text">{text}</figcaption>' if text else ""
    return f'<figure class="wp-caption {align}"{width}>{img}{cap}</figure>'


def _gallery(attrs, files):
    """[gallery files="2017/05/a.jpg,2017/05/b.jpg" type="rectangular"]"""
    a = _attrs(attrs)
    kind = a.get("type", "") if re.match(r"^\w+$", a.get("type", "")) else ""
    cells = []
    for p in (safe_path(x.strip()) for x in a.get("files", "").split(",")):
        if p and (not files or p in files):
            url = htmlmod.escape(f"/files/{p}")
            cells.append(f'<figure class="gallery-item"><a href="{url}"><img src="{url}" alt=""></a></figure>')
    return f'<div class="gallery gallery-{kind or "default"}">{"".join(cells)}</div>' if cells else ""


BLOCKS = ("table|thead|tfoot|caption|col|colgroup|tbody|tr|td|th|div|dl|dd|dt|ul|ol|li|pre|form|map|area|"
          "blockquote|address|math|style|p|h[1-6]|hr|fieldset|legend|section|article|aside|hgroup|header|"
          "footer|nav|figure|figcaption|details|menu|summary")


def autop(t):
    """WordPress's wpautop: blank lines make paragraphs, single newlines line breaks, around
    block-level tags neither."""
    if not t.strip():
        return ""
    pres = []

    def keep(m):
        pres.append(m.group(0))
        return f"<pre data-wppre=\"{len(pres) - 1}\"></pre>"

    t = re.sub(r"<pre[\s>].*?</pre>", keep, t, flags=re.S | re.I)
    t = t.replace("\r\n", "\n").replace("\r", "\n") + "\n"
    t = re.sub(r"<[^>]*>", lambda m: m.group(0).replace("\n", " "), t)  # newlines inside tags
    t = re.sub(r"<br\s*/?>\s*<br\s*/?>", "\n\n", t, flags=re.I)
    t = re.sub(rf"(<(?:{BLOCKS})[\s/>])", r"\n\n\1", t, flags=re.I)
    t = re.sub(rf"(</(?:{BLOCKS})>)", r"\1\n\n", t, flags=re.I)
    t = re.sub(r"\n\n+", "\n\n", t)
    t = "".join(f"<p>{p.strip(chr(10))}</p>\n" for p in re.split(r"\n\s*\n", t) if p.strip())
    t = re.sub(r"<p>\s*</p>", "", t)
    t = re.sub(r"<p>([^<]+)</(div|address|form)>", r"<p>\1</p></\2>", t)
    t = re.sub(rf"<p>\s*(</?(?:{BLOCKS})[^>]*>)\s*</p>", r"\1", t, flags=re.I)
    t = re.sub(r"<p>(<li.+?)</p>", r"\1", t)
    t = re.sub(r"<p><blockquote([^>]*)>", r"<blockquote\1><p>", t, flags=re.I)
    t = t.replace("</blockquote></p>", "</p></blockquote>")
    t = re.sub(rf"<p>\s*(</?(?:{BLOCKS})[^>]*>)", r"\1", t, flags=re.I)
    t = re.sub(rf"(</?(?:{BLOCKS})[^>]*>)\s*</p>", r"\1", t, flags=re.I)
    t = re.sub(r"(?<!<br />)\s*\n", "<br />\n", t)
    t = re.sub(rf"(</?(?:{BLOCKS})[^>]*>)\s*<br />", r"\1", t, flags=re.I)
    t = re.sub(r"<br />(\s*</?(?:p|li|div|dl|dd|dt|th|pre|td|ul|ol)[^>]*>)", r"\1", t, flags=re.I)
    t = re.sub(r"\n</p>$", "</p>", t)
    return re.sub(r'<pre data-wppre="(\d+)"></pre>', lambda m: pres[int(m.group(1))], t)


# ---------------------------------------------------------------------------- cleaning

TAGS = {"p", "div", "br", "span", "b", "strong", "i", "em", "u", "s", "strike", "del", "ins", "sub", "sup", "small",
        "mark", "abbr", "cite", "q", "code", "pre", "kbd", "ul", "ol", "li", "dl", "dt", "dd", "blockquote", "a",
        "img", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "table", "caption", "thead", "tbody", "tfoot", "tr", "td",
        "th", "colgroup", "col", "figure", "figcaption", "center", "address", "font"}
VOID = {"br", "img", "hr", "col"}
DROP = {"script", "style", "head", "title", "iframe", "object", "embed", "svg", "math", "template", "noscript",
        "textarea", "select", "option", "button", "form", "input", "video", "audio", "canvas", "frame", "frameset",
        "applet", "link", "meta", "base", "xml"}
ATTRS = {"a": {"href", "title", "name"}, "img": {"src", "alt", "width", "height", "title"},
         "td": {"colspan", "rowspan", "width", "align", "valign"}, "th": {"colspan", "rowspan", "width", "align", "valign"},
         "table": {"width", "border", "cellpadding", "cellspacing", "align"}, "col": {"width", "span"},
         "font": {"color", "size"}, "ol": {"start", "type"}, "ul": {"type"}, "abbr": {"title"}}
STYLES = {"color", "background-color", "background", "font-weight", "font-style", "font-size", "font-family",
          "text-decoration", "text-align", "text-indent", "text-transform", "line-height", "letter-spacing",
          "vertical-align", "white-space", "list-style-type", "float", "clear", "width", "max-width", "height",
          "margin", "margin-left", "margin-right", "margin-top", "margin-bottom", "padding", "padding-left",
          "padding-right", "padding-top", "padding-bottom", "border", "border-top", "border-bottom", "border-left",
          "border-right", "border-color", "border-width", "border-style", "border-collapse"}
STYLE_VALUE = re.compile(r"^[#a-zA-Z0-9\s,.%()'-]{1,100}$")
PLAIN = re.compile(r"^[\w%.#-]{1,40}$")
CLASS = re.compile(r"^[A-Za-z][\w-]{0,40}$")


def _style(value):
    out = []
    for part in (value or "").split(";"):
        if ":" not in part:
            continue
        prop, val = (x.strip() for x in part.split(":", 1))
        prop, low = prop.lower(), val.lower()
        if prop in STYLES and STYLE_VALUE.match(val) and not any(x in low for x in ("url", "expression", "var(", "image")):
            out.append(f"{prop}: {val}")
    return "; ".join(out)


def _url(value, image=False):
    """A link or picture kept: the web, or the site's own pages and files (site-relative, "/x",
    stored as /__site__/x); else None."""
    v = (value or "").strip()
    low = re.sub(r"[\s\x00-\x1f]+", "", v).lower()
    if low.startswith(("http://", "https://")):
        return v
    if low.startswith((SITE, WEB)):
        return v
    m = re.match(r"^/@([a-z0-9][a-z0-9-]{0,39})(/.*)?$", v)
    if m:  # another site of the web
        return f"{WEB}{m.group(1)}/{(m.group(2) or '/')[1:]}"
    if v.startswith("/") and not v.startswith("//") and "\\" not in v:
        return SITE + v[1:]
    if not image and (low.startswith(("mailto:", "tel:")) or re.match(r"^#[\w-]*$", v)):
        return v
    return None


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.open, self.drop = [], [], 0

    def handle_starttag(self, tag, attrs):
        if self.drop:
            self.drop += tag in DROP
            return
        if tag in DROP:
            self.drop = 1
            return
        if tag not in TAGS:
            return
        allowed, kept = ATTRS.get(tag, set()), []
        for k, v in attrs:
            k, v = k.lower(), v or ""
            if k == "style":
                v = _style(v)
            elif k == "class":
                v = " ".join(c for c in v.split() if CLASS.match(c))
            elif k not in allowed:
                continue
            elif k in ("href", "src"):
                v = _url(v, image=k == "src")
            elif k not in ("title", "alt", "name") and not PLAIN.match(v):
                continue
            if v:
                kept.append((k, v[:2000]))
        if tag == "img":
            if not any(k == "src" for k, _ in kept):
                return
            kept.append(("loading", "lazy"))
        if tag == "a" and any(k == "href" and not v.startswith((SITE, WEB, "#")) for k, v in kept):
            kept += [("target", "_blank"), ("rel", "noopener noreferrer")]
        self.out.append(f"<{tag}" + "".join(f' {k}="{htmlmod.escape(v, quote=True)}"' for k, v in kept) + ">")
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.open and self.open[-1] == tag and not self.drop:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.drop:
            self.drop -= tag in DROP
            return
        if tag not in TAGS or tag in VOID or tag not in self.open:
            return
        while self.open:
            t = self.open.pop()
            self.out.append(f"</{t}>")
            if t == tag:
                break

    def handle_data(self, data):
        if not self.drop:
            self.out.append(htmlmod.escape(data, quote=False))

    def result(self):
        self.close()
        return "".join(self.out) + "".join(f"</{t}>" for t in reversed(self.open))


def clean(value):
    p = _Cleaner()
    p.feed(value or "")
    return p.result().strip()


def to_text(cleaned):
    t = re.sub(r"<(br|/p|/div|/li|/h\d|/tr|/figcaption)[^>]*>", "\n", cleaned or "", flags=re.I)
    t = htmlmod.unescape(re.sub(r"<[^>]+>", " ", t)).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", t)).strip()



# ---------------------------------------------------------------------------- the site

def portal_host():
    """The web's own host: the first of settings.WEB_HOSTS no site has for itself ("" for none).
    Its root is the start page, each site at /<key>/."""
    taken = hosts()
    return next((h for h in getattr(settings, "WEB_HOSTS", []) if h not in taken), "")


def portal_url():
    """The start page's full address, for links from the other hosts (the app drawer's Web tile)."""
    h = portal_host()
    return f"{'https' if settings.PRODUCTION else 'http'}://{h}/" if h else settings.PUBLIC_URL.rstrip("/") + "/web/"


def open_to_teams():
    """Whether participants can open any site (switched on, with a password)."""
    from . import reqcache
    return reqcache.memo("web_open", lambda: Site.objects.filter(active=True).exclude(password="").exists())


def root_of(request):
    """Where the web's start page is, as this request reaches it: "/" on the web's own host,
    else /web/ (or the web's host, from a site on a host of its own)."""
    if getattr(request, "web_portal", False):
        return "/"
    if getattr(request, "web_site_key", ""):
        h = portal_host()
        return f"{'https' if request.is_secure() or settings.PRODUCTION else 'http'}://{h}/" if h else \
            settings.PUBLIC_URL.rstrip("/") + "/web/"
    return "/web/"


def base_of(site, request):
    """The site's address as this request reaches it: "/" on its own host, /<key>/ on the web's,
    else /web/<key>/."""
    if getattr(request, "web_site_key", "") == site.key:
        return "/"
    return f"{root_of(request)}{site.key}/"


def display(html, base, root="/web/"):
    """Stored HTML (or CSS) with the site's own address and the web's in place of the markers."""
    html = (html or "").replace(f'="{SITE}', f'="{base}').replace(f'"{SITE}', f'"{base}')
    return html.replace(f'="{WEB}', f'="{root}')


def page_url(page, base, site=None):
    site = site or page.site
    return base if page.path == site.front else f"{base}{page.path}"


def released_serials():
    """MEL serials of the injects delivered live: what a page released with a serial waits for."""
    return set(Message.objects.filter(kind="live", status="sent", inject__isnull=False)
               .values_list("inject__mel_id", flat=True).distinct())


def visible(site, excon=False):
    qs = WebPage.objects.filter(site=site)
    if excon:
        return qs
    return qs.filter(status="publish").filter(Q(release_at__isnull=True) | Q(release_at__lte=timezone.now())).filter(
        Q(release_serial="") | Q(release_serial__in=released_serials()))


def why_hidden(page):
    """For ExCon: why a page isn't on the site, or ""."""
    if page.status != "publish":
        return "Draft: not on the site"
    out = []
    if page.release_at and page.release_at > timezone.now():
        out.append(f"released at {timezone.localtime(page.release_at):%-d %b %H:%M}")
    if page.release_serial and page.release_serial not in released_serials():
        out.append(f"released with inject {page.release_serial}")
    return ("Not on the site yet: " + " and ".join(out)) if out else ""


def menu(site, name, base, excon=False, root="/web/"):
    """A menu's entries as a tree [{title, url, children}], leaving out pages not on the site."""
    shown = set(visible(site, excon).values_list("id", flat=True))
    nodes = {}
    for m in WebMenuItem.objects.filter(site=site, menu=name).select_related("page").order_by("order"):
        if m.page_id and m.page_id not in shown:
            continue
        url = page_url(m.page, base, site) if m.page else m.url
        web = url.startswith(WEB)
        url = root + url[len(WEB):] if web else url
        nodes[m.id] = {"title": m.title or (m.page.title if m.page else url), "url": url, "children": [],
                       "parent": m.parent_id, "local": bool(m.page_id) or web}
    roots = []
    for n in nodes.values():
        (nodes[n["parent"]]["children"] if n["parent"] in nodes else roots).append(n)
    return roots


def tag_values(value):
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    return [str(value)] if value not in (None, "") else []


def listing(site, spec, params, excon=False):
    """A listing page's items: {items, facets: [{key, label, values: [(value, count, on)]}], chosen}."""
    kind = spec.get("kind") if spec.get("kind") in KINDS else "post"
    qs = visible(site, excon).filter(kind=kind).select_related("featured").defer("source", "html")
    items = list(qs.order_by("-published_at", "title"))
    keys = [k for k in spec.get("facets") or [] if isinstance(k, str)][:6]
    chosen = {k: params.get(k) for k in keys if params.get(k)}
    q = (params.get("q") or "").strip().lower()

    def tags(p):
        return (p.meta or {}).get("tags") or {}

    def match(p, skip=None):
        t = tags(p)
        if q and q not in f"{p.title}\n{p.text}".lower():
            return False
        return all(v in tag_values(t.get(k)) for k, v in chosen.items() if k != skip)

    facets = []
    for k in keys:
        counts = {}
        for p in items:
            if match(p, skip=k):
                for v in tag_values(tags(p).get(k)):
                    counts[v] = counts.get(v, 0) + 1
        facets.append({"key": k, "label": k.replace("_", " ").capitalize(),
                       "values": [(v, c, chosen.get(k) == v) for v, c in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]})
    return {"kind": kind, "items": [p for p in items if match(p)], "facets": facets, "chosen": chosen, "q": q}


def guess(site, path, excon=False):
    """The page an old address meant (a page moved under another parent): the one page with the
    address's last segment, or None."""
    slug = path.strip("/").rsplit("/", 1)[-1]
    if not slug:
        return None
    found = [p for p in visible(site, excon).filter(path__endswith=f"/{slug}/")[:2]]
    found += list(visible(site, excon).filter(path=f"{slug}/")[:1])
    return found[0] if len(found) == 1 else None


def web_search(sites, q, excon=False, kind="", limit=200):
    """The start page's search engine: the pages of these sites (those the visitor may open) with
    every word of q, best first: [{page, site, score, snippet (safe HTML)}]."""
    words = [w for w in re.findall(r"[\w'’-]+", q or "")[:8] if len(w) > 1 or w.isdigit()]
    if not words or not sites:
        return []
    qs = WebPage.objects.none()
    for site in sites:
        qs = qs | visible(site, excon)
    if kind in KINDS:
        qs = qs.filter(kind=kind)
    for w in words:
        qs = qs.filter(Q(title__icontains=w) | Q(text__icontains=w))
    by_id = {s.id: s for s in sites}
    out = []
    for p in qs.defer("source", "html")[:2000]:
        title, text = p.title.lower(), p.text.lower()
        score = sum(10 * title.count(w.lower()) + min(text.count(w.lower()), 20) for w in words)
        score += 15 * (q.strip().lower() in title) + 3 * (p.kind != "page")
        out.append({"page": p, "site": by_id.get(p.site_id), "score": score, "snippet": snippet(p.text, words)})
    out.sort(key=lambda r: (-r["score"], r["page"].title))
    return out[:limit]


def snippet(text, words, width=230):
    """A piece of the text around the first word found, the words in bold (safe HTML)."""
    low = (text or "").lower()
    at = min((i for i in (low.find(w.lower()) for w in words) if i >= 0), default=0)
    start = max(0, at - 70)
    if start:
        start = (text.find(" ", start) + 1) or start
    piece = " ".join(text[start:start + width].split())
    piece = ("… " if start else "") + piece + (" …" if start + width < len(text) else "")
    out = htmlmod.escape(piece)
    for w in sorted({w for w in words}, key=len, reverse=True):
        out = re.sub(rf"(?i)(?<![\w>])({re.escape(htmlmod.escape(w))})", r"<b>\1</b>", out)
    return out


def search(site, q, excon=False):
    qs = visible(site, excon).defer("source", "html")
    for word in q.split()[:8]:
        qs = qs.filter(Q(title__icontains=word) | Q(text__icontains=word))
    return list(qs.order_by("title")[:100])


def hosts():
    """{host: site key} for the sites on hosts of their own (settings.WEB_HOSTS), cached."""
    m = cache.get("web-hosts")
    if m is None:
        allowed = set(getattr(settings, "WEB_HOSTS", []))
        renamed = getattr(settings, "HOST_RENAMES", {})  # a site set on an old host name is on its new one
        m = {}
        for h, k in Site.objects.exclude(host="").values_list("host", "key"):
            h = renamed.get(h.lower(), h.lower())
            if h in allowed:
                m[h] = k
        cache.set("web-hosts", m, 60)
    return m


def stats(site):
    kinds = dict(WebPage.objects.filter(site=site).values_list("kind").annotate(n=Count("id")).values_list("kind", "n"))
    return {"kinds": kinds, "pages": sum(kinds.values()),
            "shown": visible(site).count(), "files": WebFile.objects.filter(site=site).count(),
            "bytes": WebFile.objects.filter(site=site).aggregate(s=Sum("size"))["s"] or 0,
            "menus": WebMenuItem.objects.filter(site=site).count()}
