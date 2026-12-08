"""The scenario website: a clone of the exercise's old WordPress.com site (KlanndeWeb), served at
/web/ behind a shared password (views_website.py) so it can live beside SIMEX Mail.

It is loaded from WordPress's own exports (wp-admin → Tools → Export): the content file (WXR,
an RSS/XML file of every page, post, menu entry and attachment) and the media library (a tar or
zip of wp-content/uploads). read() parses the XML, apply() stores it: WebFile per file, WebPage per
page or post (published or not: only published ones are on the site), WebMenuItem per menu entry.
Re-importing replaces the pages and menus with the export's and adds or updates files.

WordPress's "classic" content is stored without paragraphs and with shortcodes; render() does what
WordPress does on display (captions, galleries, wpautop's paragraphs and line breaks), points the
site's own links and uploads at /web/, and cleans the result from an allowlist (the export is
untrusted input: it is served on the same site as SIMEX Mail). Nothing about the export's authors
(names, emails) is kept."""

import hashlib
import html as htmlmod
import io
import mimetypes
import posixpath
import re
import tarfile
import zipfile
from datetime import datetime, timezone as dt_timezone
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

from django.db import transaction
from django.db.models import Count, F, Q, Sum, Value
from django.db.models.functions import Concat
from django.utils import timezone

from . import conf
from .models import WebFile, WebMenuItem, WebPage

NS = {"wp": "http://wordpress.org/export/1.2/", "content": "http://purl.org/rss/1.0/modules/content/",
      "excerpt": "http://wordpress.org/export/1.2/excerpt/"}
KINDS = {"page", "post"}
MAX_XML = 50 * 1024 * 1024
MAX_FILE = 60 * 1024 * 1024  # one file of the media export
MAX_MEDIA = 1024 * 1024 * 1024  # all of them
POSTS_SLUGS = ("media", "news", "blog")  # the posts page, when ExCon hasn't chosen one


class WebImportError(Exception):
    pass


# ---------------------------------------------------------------------------- reading the export

def _t(el, tag):
    return (el.findtext(tag, namespaces=NS) or "").strip()


def _when(value):
    try:
        return timezone.make_aware(datetime.strptime(value, "%Y-%m-%d %H:%M:%S"), dt_timezone.utc)
    except (ValueError, TypeError):
        return None


def read(data):
    """The site in a WordPress export (WXR) as plain data: {title, tagline, base, items, menus,
    attachments}. Raises WebImportError if it isn't one."""
    if len(data) > MAX_XML:
        raise WebImportError("the file is too large for a WordPress export")
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data[:65536]:
        raise WebImportError("the file declares entities: not a WordPress export")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise WebImportError(f"not readable XML ({e})")
    ch = root.find("channel")
    if ch is None or ch.find("wp:wxr_version", NS) is None:
        raise WebImportError("not a WordPress export (no WXR channel)")
    base = (_t(ch, "wp:base_blog_url") or _t(ch, "link")).rstrip("/")
    site = {"title": _t(ch, "title"), "tagline": _t(ch, "description"), "base": base,
            "items": [], "menus": [], "attachments": []}
    for it in ch.findall("item"):
        kind = _t(it, "wp:post_type")
        meta = {_t(m, "wp:meta_key"): (m.findtext("wp:meta_value", namespaces=NS) or "") for m in it.findall("wp:postmeta", NS)}
        try:
            wp_id = int(_t(it, "wp:post_id"))
            parent = int(_t(it, "wp:post_parent") or 0)
            order = int(_t(it, "wp:menu_order") or 0)
        except ValueError:
            continue
        if kind in KINDS:
            thumb = meta.get("_thumbnail_id", "")
            site["items"].append({
                "wp_id": wp_id, "kind": kind, "status": _t(it, "wp:status") or "draft", "slug": _t(it, "wp:post_name"),
                "title": htmlmod.unescape(_t(it, "title")), "source": it.findtext("content:encoded", namespaces=NS) or "",
                "excerpt": it.findtext("excerpt:encoded", namespaces=NS) or "", "parent": parent, "order": order,
                "link": _t(it, "link"), "published_at": _when(_t(it, "wp:post_date_gmt")) or _when(_t(it, "wp:post_date")),
                "modified_at": _when(_t(it, "wp:post_modified_gmt")), "featured": int(thumb) if thumb.isdigit() else None,
                "password": bool(_t(it, "wp:post_password"))})
        elif kind == "nav_menu_item":
            menu = next((c.get("nicename") for c in it.findall("category") if c.get("domain") == "nav_menu"), "")
            obj = meta.get("_menu_item_object_id", "")
            par = meta.get("_menu_item_menu_item_parent", "0")
            site["menus"].append({
                "wp_id": wp_id, "menu": menu, "title": htmlmod.unescape(_t(it, "title")), "order": order,
                "type": meta.get("_menu_item_type", ""), "object": meta.get("_menu_item_object", ""),
                "object_id": int(obj) if obj.isdigit() else None, "url": meta.get("_menu_item_url", ""),
                "parent": int(par) if par.isdigit() else 0})
        elif kind == "attachment":
            url = _t(it, "wp:attachment_url")
            site["attachments"].append({"wp_id": wp_id, "title": htmlmod.unescape(_t(it, "title")),
                                        "path": upload_path(url, base), "url": url})
    return site


def upload_path(url, base=""):
    """The path of an upload under wp-content/uploads ("2017/05/flag.jpg") from any of the URLs
    WordPress.com gives it, or ""."""
    m = re.search(r"(?:/wp-content/uploads/|\.files\.wordpress\.com/|/files/)(\d{4}/\d{2}/[^?#\"'\s<>]+)", url or "")
    return safe_path(m.group(1)) if m else ""


def safe_path(p):
    p = posixpath.normpath((p or "").replace("\\", "/")).lstrip("/") if p else ""
    if not p or p == "." or p.startswith("..") or "/../" in p or len(p) > 300 or not re.match(r"^[\w./ ()%+,~-]+$", p):
        return ""
    return p


def media_files(fileobj):
    """(path, bytes) for each file of a media export (tar or zip), paths as under uploads/."""
    head = fileobj.read(4)
    fileobj.seek(0)
    total = 0
    if head.startswith(b"PK"):
        with zipfile.ZipFile(fileobj) as z:
            for info in z.infolist():
                if info.is_dir() or info.file_size > MAX_FILE:
                    continue
                total += info.file_size
                if total > MAX_MEDIA:
                    raise WebImportError("the media export is too large")
                p = _media_path(info.filename)
                if p:
                    yield p, z.read(info)
        return
    try:
        tf = tarfile.open(fileobj=fileobj, mode="r:*")
    except tarfile.TarError:
        raise WebImportError("the media file is neither a tar nor a zip")
    with tf:
        for member in tf:
            if not member.isreg() or member.size > MAX_FILE:
                continue
            total += member.size
            if total > MAX_MEDIA:
                raise WebImportError("the media export is too large")
            p = _media_path(member.name)
            f = tf.extractfile(member) if p else None
            if f:
                yield p, f.read()


def _media_path(name):
    name = name.replace("\\", "/")
    m = re.search(r"(\d{4}/\d{2}/[^/]+)$", name)  # exports put uploads at the root or under wp-content/uploads/
    return safe_path(m.group(1)) if m else ""


def content_type(path):
    t = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return "application/octet-stream" if t in ("image/svg+xml", "text/html", "application/xhtml+xml") else t


# ---------------------------------------------------------------------------- storing it

@transaction.atomic
def apply(site, media=None):
    """Store an export read by read(), with the media export's files (an open tar or zip) if
    given. Pages, posts and menus become the export's; files are added or updated, never removed.
    Returns counts."""
    n = {"files": 0, "files_new": 0, "pages": 0, "posts": 0, "drafts": 0, "menus": 0, "removed": 0}
    if media is not None:
        for path, data in media_files(media):
            digest = hashlib.sha256(data).hexdigest()
            f = WebFile.objects.filter(path=path).defer("data").first()
            if f is None:
                WebFile(path=path, title=posixpath.basename(path), content_type=content_type(path),
                        size=len(data), data=data).save()  # FileContent: into the blob store
                n["files_new"] += 1
            elif f.sha256 != digest:
                f.data, f.sha256, f.size, f.content_type = data, "", len(data), content_type(path)
                f.save()
            n["files"] += 1
    by_path = dict(WebFile.objects.values_list("path", "id"))
    WebFile.objects.filter(wp_id__isnull=False).update(wp_id=None)
    for a in site["attachments"]:
        if a["path"] in by_path:
            WebFile.objects.filter(id=by_path[a["path"]]).update(wp_id=a["wp_id"], title=a["title"][:300])

    items = {i["wp_id"]: i for i in site["items"]}
    paths = _paths(items, site["base"])
    keep = set(items)
    n["removed"] = WebPage.objects.exclude(wp_id__in=keep).count()
    WebMenuItem.objects.all().delete()
    WebPage.objects.exclude(wp_id__in=keep).delete()
    WebPage.objects.update(path=_tmp_path())  # paths move: free them before saving the new ones
    files = {f.wp_id: f for f in WebFile.objects.filter(wp_id__isnull=False).only("id", "wp_id", "path")}
    pages = {}
    for wp_id, i in items.items():
        p, _ = WebPage.objects.update_or_create(wp_id=wp_id, defaults=dict(
            kind=i["kind"], status=i["status"] if not i["password"] else "private", slug=i["slug"][:200],
            path=paths[wp_id], title=i["title"][:300], source=i["source"], menu_order=i["order"],
            featured_id=files[i["featured"]].id if i["featured"] in files else None,
            published_at=i["published_at"], modified_at=i["modified_at"], parent=None))
        pages[wp_id] = p
        n["posts" if i["kind"] == "post" else "pages"] += 1
        n["drafts"] += i["status"] != "publish"
    for wp_id, i in items.items():
        if i["parent"] in pages:
            WebPage.objects.filter(id=pages[wp_id].id).update(parent=pages[i["parent"]])
    rerender(site["base"])

    menus = {}
    for m in sorted(site["menus"], key=lambda m: (m["parent"] != 0, m["order"])):
        page = pages.get(m["object_id"]) if m["type"] == "post_type" else None
        menus[m["wp_id"]] = WebMenuItem.objects.create(
            wp_id=m["wp_id"], menu=m["menu"][:60], title=m["title"][:300], page=page,
            url="" if page else m["url"][:500], order=m["order"])
    for m in site["menus"]:
        if m["parent"] in menus and m["wp_id"] in menus:
            WebMenuItem.objects.filter(id=menus[m["wp_id"]].id).update(parent=menus[m["parent"]])
    n["menus"] = len(menus)

    conf.put("web_title", site["title"] or conf.get("web_title"))
    conf.put("web_tagline", site["tagline"])
    conf.put("web_base", site["base"])
    front = next((i["wp_id"] for i in items.values()
                  if i["kind"] == "page" and i["link"].rstrip("/") == site["base"]), None)
    if front and not WebPage.objects.filter(path=conf.get("web_front"), kind="page").exists():
        conf.put("web_front", paths[front])
    if not WebPage.objects.filter(path=conf.get("web_posts"), kind="page").exists():
        guess = WebPage.objects.filter(kind="page", slug__in=POSTS_SLUGS, status="publish").first()
        conf.put("web_posts", guess.path if guess else "")
    return n


def _tmp_path():
    return Concat(Value("~old-"), F("wp_id"), output_field=WebPage._meta.get_field("path"))


def _paths(items, base):
    """Each page's or post's URL path under /web/: as WordPress had it (from its link), else the
    parents' slugs; p/<id>/ for one with no slug (a draft)."""
    out, seen = {}, set()

    def tree(wp_id, depth=0):
        i = items[wp_id]
        parent = items.get(i["parent"])
        head = tree(i["parent"], depth + 1) if parent and parent["kind"] == "page" and depth < 20 else ""
        return f"{head}{i['slug']}/" if i["slug"] else ""

    for wp_id, i in items.items():
        link = i["link"]
        p = ""
        if i["status"] == "publish" and base and link.startswith(base + "/") and "?" not in link:
            p = safe_path(link[len(base) + 1:].strip("/"))
            p = p + "/" if p else ""
        if not p and i["slug"]:
            p = tree(wp_id) if i["kind"] == "page" else (
                f"{i['published_at']:%Y/%m/%d}/{i['slug']}/" if i["published_at"] else f"{i['slug']}/")
        if not p or p in seen or p.startswith(("files/", "enter/", "leave/", "~")):
            p = f"p/{wp_id}/"
        seen.add(p)
        out[wp_id] = p
    return out


def rerender(base=None):
    """Render every page's html, text and excerpt from its source again."""
    base = conf.get("web_base") if base is None else base
    files = Resolver()
    ids = {p.wp_id: p.path for p in WebPage.objects.only("wp_id", "path")}
    for p in WebPage.objects.only("id", "source", "excerpt"):
        h = render(p.source, base, files, ids)
        text = to_text(h)
        excerpt = to_text(clean(p.excerpt)) if p.excerpt.strip() else _words(text, 55)
        WebPage.objects.filter(id=p.id).update(html=h, text=text, excerpt=excerpt)


def _words(text, n):
    words = text.split()
    return " ".join(words[:n]) + (" …" if len(words) > n else "")


# ---------------------------------------------------------------------------- rendering

class Resolver:
    """Uploads by path and by attachment id, for links and galleries."""

    def __init__(self):
        rows = list(WebFile.objects.values_list("path", "wp_id"))
        self.paths = {p for p, _ in rows}
        self.ids = {i: p for p, i in rows if i}

    def path(self, p):
        """The stored file for an upload path, also for WordPress's resized copies (-300x200)."""
        if p in self.paths:
            return p
        orig = re.sub(r"-\d+x\d+(\.\w+)$", r"\1", p)
        if orig in self.paths:
            return orig
        return p


def render(source, base, files=None, ids=None):
    """Safe HTML for the site from a page's WordPress content."""
    files = files or Resolver()
    ids = ids or {}
    t = source or ""
    host = re.escape(re.sub(r"^https?://", "", base or "").rstrip("/"))
    if host:
        name = re.escape(host.split(".")[0])

        def upload(m):
            p = safe_path(m.group(1))
            return f"/web/files/{files.path(p)}" if p else m.group(0)

        t = re.sub(rf"(?:https?:)?//(?:{host}/(?:wp-content/uploads|files)|{name}\.files\.wordpress\.com)/(\d{{4}}/\d{{2}}/[^\"'\s?#<>\]]+)(?:\?[^\"'\s<>\]]*)?",
                   upload, t)

        def page_link(m):
            q = m.group(2) or ""
            pid = re.search(r"(?:^|[?&;])(?:p|page_id)=(\d+)", htmlmod.unescape(q))
            if pid and int(pid.group(1)) in ids:
                return f"/web/{ids[int(pid.group(1))]}"
            return "/web/" + (m.group(1) or "") + q

        t = re.sub(rf"(?:https?:)?//{host}/?([^\"'\s<>?#]*)(\?[^\"'\s<>#]*)?", page_link, t)
    blocks = []

    def hold(html):
        blocks.append(html)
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
    a = _attrs(attrs)
    kind = a.get("type", "") if re.match(r"^\w+$", a.get("type", "")) else ""
    cells = []
    for i in re.findall(r"\d+", a.get("ids", "")):
        p = files.ids.get(int(i))
        if p:
            url = htmlmod.escape(f"/web/files/{p}")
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
    v = (value or "").strip()
    low = re.sub(r"[\s\x00-\x1f]+", "", v).lower()
    if low.startswith(("http://", "https://")) or (low.startswith("/web/") and "//" not in low[1:]):
        return v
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
        if tag == "a" and any(k == "href" and not v.startswith(("/web/", "#")) for k, v in kept):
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

def page_url(page):
    if page.kind == "page" and page.path == conf.get("web_front"):
        return "/web/"
    return f"/web/{page.path}"


def menu(name="primary", excon=False):
    """The menu's entries as a tree: [{title, url, children}], leaving out unpublished pages."""
    items = list(WebMenuItem.objects.filter(menu=name).select_related("page").order_by("order"))
    nodes = {}
    for m in items:
        if m.page and m.page.status != "publish" and not excon:
            continue
        url = page_url(m.page) if m.page else m.url
        if not url:
            continue
        nodes[m.id] = {"title": m.title or (m.page.title if m.page else url), "url": url, "children": [],
                       "parent": m.parent_id, "page": m.page_id}
    roots = []
    for n in nodes.values():
        (nodes[n["parent"]]["children"] if n["parent"] in nodes else roots).append(n)
    return roots


def menus():
    """The site's menus' slugs: (primary, social), as the export named them."""
    names = list(WebMenuItem.objects.values_list("menu", flat=True).distinct())
    primary = next((n for n in names if "primary" in n or "main" in n or "header" in n), names[0] if names else "")
    social = next((n for n in names if "social" in n and n != primary), "")
    return primary, social


def guess(path, excon=False):
    """The page an old address meant (WordPress redirects a page moved under another parent or a
    post whose date changed): the one page or post with the address's last slug, or None."""
    slug = path.strip("/").rsplit("/", 1)[-1]
    if not slug:
        return None
    qs = WebPage.objects.filter(slug=slug)
    if not excon:
        qs = qs.filter(status="publish")
    found = list(qs[:2])
    return found[0] if len(found) == 1 else None


def search(q, excon=False):
    qs = WebPage.objects.defer("source", "html")
    if not excon:
        qs = qs.filter(status="publish")
    for word in q.split()[:8]:
        qs = qs.filter(Q(title__icontains=word) | Q(text__icontains=word))
    return list(qs.order_by("-kind", "title")[:100])


def stats():
    pages = dict(WebPage.objects.values_list("kind").annotate(n=Count("id")).values_list("kind", "n"))
    return {"pages": pages.get("page", 0), "posts": pages.get("post", 0),
            "unpublished": WebPage.objects.exclude(status="publish").count(),
            "files": WebFile.objects.count(), "bytes": WebFile.objects.aggregate(s=Sum("size"))["s"] or 0,
            "menus": WebMenuItem.objects.count()}
