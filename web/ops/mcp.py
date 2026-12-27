"""The MCP server for the scenario websites (/mcp/): an ExCon admin's AI app (Claude, ChatGPT, any
MCP client) reads and changes the sites through it, with a key from Injects → Websites → AI apps
(McpToken, sent as "Authorization: Bearer <key>"). Streamable HTTP without streams: each POST is
one JSON-RPC message answered with JSON (initialize, tools/list, tools/call, ping); nothing is
pushed, so GET is refused.

Every change goes through website_edit.py, as ExCon's own edits on the Websites page do: checked
and cleaned like a bundle, a revision kept (undo_change), the audit trail written with the login
and "mcp". Pages made here are drafts: only publish_page puts one on the site, and the
instructions tell the app to call it only when its user asks."""

import base64
import binascii
import hashlib
import json
import secrets

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import mcp_sim, website, website_edit
from .access import is_excon
from .models import McpToken, Site, WebFile, WebPage, WebRevision

SCOPES = {"websites": "Read and change the scenario websites",
          "simulation": "Run the exercise: monitor it, write and send injects, answer teams as the personas"}

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_LIST = 300

INSTRUCTIONS = """You are helping an ExCon (exercise control) admin of a humanitarian simulation exercise (SIMEX) \
write the simulated websites participants browse during the exercise: a government portal, news, a reports portal \
like ReliefWeb, a data portal like HDX. Everything on them is fiction for training.

Rules:
- Only participant-facing content. Never put on a site expected outcomes, MEL/MIL rows, ExCon notes, role-play \
scripts or anything participants must not know yet, unless the page waits for its inject (release.serial).
- Keep to the scenario's facts the admin gives you, the sites already hold (search, get_page), the documents \
participants have (library) and the injects delivered so far (delivered_injects). Don't invent figures, officials' names or events without saying so to the admin.
- New pages are drafts; a change to a published page waits for approval while the site keeps showing the page \
as it was. Call publish_page (which publishes drafts and applies waiting changes) only when the admin asks.
- A page can wait: release.at (exercise time, "2035-05-19T08:00") or release.serial (an inject's MEL serial, \
shown once that inject has been delivered).
- Text: format "md" (Markdown) for new pages. Links to the same site's pages start with "/" ("/government/"), \
to another site of the web with "/@<key>/" ("/@reliefweb/reports/"), pictures and documents of the site are \
"/files/<path>" (upload_file first). Reports and datasets carry meta.tags (facets such as source, country, format), \
meta.details ([label, value] pairs) and meta.files (attachments: {"file", "name", "format", "description"}). \
A page with meta.list ({"kind": "report", "facets": ["source"]}) lists every page of that kind.
- After changes, give the admin the page's preview address (url) to check, and remind them that undo_change \
can put a page back."""


def _token_user(request):
    h = request.headers.get("Authorization", "")
    if not h.startswith("Bearer "):
        return None, None
    digest = hashlib.sha256(h[7:].strip().encode()).hexdigest()
    t = McpToken.objects.filter(digest=digest, revoked_at__isnull=True).select_related("user").first()
    if not t or (t.expires_at and t.expires_at < timezone.now()) or not scopes_of(t):
        return None, None
    if not t.last_used_at or (timezone.now() - t.last_used_at).total_seconds() > 60:
        McpToken.objects.filter(id=t.id).update(last_used_at=timezone.now())
    return t.user, t


def allowed_scopes(user):
    """The scopes this login may give a key: ExCon both, a persona desk member only the
    simulation (at the desk's level, mcp_sim.level), anyone else none."""
    if is_excon(user):
        return ["websites", "simulation"]
    return ["simulation"] if mcp_sim.level(user) else []


def scopes_of(t):
    """What a key opens now: its own scopes, within what its login may still give (a login that
    left ExCon or the desk opens nothing, whatever the key says)."""
    may = allowed_scopes(t.user)
    return [s for s in (t.scopes or "").split() if s in may]


def clean_scopes(user, asked):
    """The scopes to put on a new key: those asked for that the login may give; with none asked,
    the websites for ExCon (as before the simulation tools), the simulation for the desk."""
    may = allowed_scopes(user)
    got = [s for s in SCOPES if s in (asked or []) and s in may]
    return " ".join(got or may[:1])


def new_token(user, name="", scopes=("websites",)):
    """(the key, shown once; its McpToken)."""
    key = "smx_" + secrets.token_urlsafe(32)
    t = McpToken.objects.create(user=user, name=str(name or "")[:80], prefix=key[:10], scopes=clean_scopes(user, scopes),
                                digest=hashlib.sha256(key.encode()).hexdigest())
    return key, t


def endpoint_url():
    return settings.PUBLIC_URL.rstrip("/") + "/mcp/"


# ---------------------------------------------------------------------------- tools

class ToolError(Exception):
    pass


def _site(args):
    s = Site.objects.filter(key=str(args.get("site") or "")).first()
    if not s:
        raise ToolError(f"no site {args.get('site')!r}: list_sites gives their keys")
    return s


def _page(site, path):
    p = WebPage.objects.filter(site=site, path=website.page_path(path)).select_related("featured", "parent").first()
    if not p:
        raise ToolError(f"no page {path!r} on {site.key}: list_pages gives their paths")
    return p


def _url(site, path=""):
    host = website.portal_host()
    base = f"https://{host}/{site.key}/" if host else settings.PUBLIC_URL.rstrip("/") + f"/web/{site.key}/"
    if site.host:
        base = f"https://{site.host}/"
    return base + ("" if path == site.front else path)


def _summary(p, shown):
    return {"path": p.path, "title": p.title, "kind": p.kind, "status": p.status, "change_waiting": bool(p.pending),
            "on_site": p.id in shown, "not_on_site_because": "" if p.id in shown else website.why_hidden(p),
            "release": {k: v for k, v in (("at", website_edit._iso(p.release_at)), ("serial", p.release_serial)) if v},
            "changed_here": website_edit._iso(p.edited_at), "url": _url(p.site, p.path)}


def t_list_sites(user, a):
    out = []
    for s in Site.objects.all():
        st = website.stats(s)
        out.append({"key": s.key, "name": s.name, "tagline": s.tagline, "theme": s.theme, "front": s.front,
                    "switched_on": s.active, "has_password": bool(s.password), "pages": st["pages"],
                    "on_site": st["shown"], "files": st["files"], "url": _url(s),
                    "changed_here_since_upload": website_edit._iso(website.edited_since_import(s))})
    return {"sites": out, "themes": website.THEMES}


def t_list_pages(user, a):
    site = _site(a)
    qs = WebPage.objects.filter(site=site).defer("html", "source").order_by("kind", "path")
    if a.get("kind"):
        qs = qs.filter(kind=a["kind"])
    if a.get("status"):
        qs = qs.filter(status=a["status"])
    shown = set(website.visible(site).values_list("id", flat=True))
    return {"site": site.key, "front": site.front, "pages": [_summary(p, shown) for p in qs[:MAX_LIST]]}


def t_get_page(user, a):
    site = _site(a)
    p = _page(site, a.get("path"))
    shown = set(website.visible(site).filter(id=p.id).values_list("id", flat=True))
    out = {**website_edit.page_fields(p), **_summary(p, shown)}
    if p.pending:
        out["waiting_for_approval"] = {"by": p.pending_by, "at": website_edit._iso(p.pending_at),
                                       "fields": {k: new for k, _now, new in website_edit.pending_changes(p)}}
    return out


def t_search(user, a):
    sites = [_site(a)] if a.get("site") else list(Site.objects.all())
    res = website.web_search(sites, str(a.get("query") or ""), excon=True, kind=a.get("kind") or "", limit=40)
    return {"results": [{"site": r["site"].key, "path": r["page"].path, "title": r["page"].title, "kind": r["page"].kind,
                         "status": r["page"].status, "snippet": website.to_text(r["snippet"])} for r in res]}


def t_save_page(user, a):
    site = _site(a)
    path = website.page_path(a.get("path"))
    page = WebPage.objects.filter(site=site, path=path).first() if path else None
    data = {k: a[k] for k in website_edit.FIELDS if k in a and k not in ("path", "status")}
    data["path"] = a.get("new_path") or a.get("path")
    if page is None:
        data["status"] = "draft"
        data.setdefault("format", "md")
    if page is not None and page.status == "publish":  # a live page: held for approval
        p = website_edit.propose(page, data, user.username, via="mcp")
        shown = set(website.visible(site).filter(id=p.id).values_list("id", flat=True))
        return {"saved": "held for approval", **_summary(p, shown),
                "changes_waiting": [k for k, _now, _new in website_edit.pending_changes(p)],
                "note": "the page is published, so the site shows it unchanged until the change is approved: "
                        "publish_page when the admin asks, or Approve on the Websites page"}
    p = website_edit.save_page(site, data, user.username, via="mcp", page=page)
    shown = set(website.visible(site).filter(id=p.id).values_list("id", flat=True))
    return {"saved": "changed" if page else "created as a draft", **_summary(p, shown),
            "note": "on the site now" if p.id in shown else "not on the site yet (a draft until publish_page)"}


def t_publish_page(user, a):
    site = _site(a)
    p = _page(site, a.get("path"))
    publish = bool(a.get("publish", True))
    if p.pending and publish:
        p = website_edit.approve(p, user.username, via="mcp")
    elif p.pending:
        website_edit.discard(p, user.username, via="mcp")
    if (p.status == "publish") != publish:
        p = website_edit.set_status(p, publish, user.username, via="mcp")
    shown = set(website.visible(site).filter(id=p.id).values_list("id", flat=True))
    return _summary(p, shown)


def t_delete_page(user, a):
    site = _site(a)
    p = _page(site, a.get("path"))
    website_edit.delete_page(p, user.username, via="mcp")
    rev = WebRevision.objects.filter(site=site, path=p.path, action="delete").first()
    return {"deleted": p.path, "undo_change_id": rev.id if rev else None}


def t_list_changes(user, a):
    site = _site(a)
    qs = WebRevision.objects.filter(site=site)
    if a.get("path"):
        qs = qs.filter(path=website.page_path(a["path"]))
    return {"changes": [{"id": r.id, "at": website_edit._iso(r.at), "action": r.action, "path": r.path, "by": r.by,
                         "via": r.via} for r in qs[:int(a.get("limit") or 30)]]}


def t_undo_change(user, a):
    site = _site(a)
    rev = WebRevision.objects.filter(site=site, id=a.get("change_id")).first()
    if not rev:
        raise ToolError("no such change: list_changes gives their ids")
    p = website_edit.restore(rev, user.username, via="mcp")
    return {"restored": rev.path, "exists_now": bool(p)}


def t_list_files(user, a):
    site = _site(a)
    qs = WebFile.objects.filter(site=site).defer("data").order_by("path")
    if a.get("folder"):
        qs = qs.filter(path__startswith=website.safe_path(a["folder"]).rstrip("/") + "/")
    return {"files": [{"path": f.path, "link": f"/files/{f.path}", "type": f.content_type, "bytes": f.size}
                      for f in qs[:MAX_LIST]]}


def t_upload_file(user, a):
    from . import web_media
    site = _site(a)
    if a.get("url"):
        try:
            data, ctype = web_media.fetch(str(a["url"]))
        except web_media.FetchError as e:
            raise ToolError(f"{a['url']}: {e}")
        if not a.get("path"):
            raise ToolError("give the path to keep it at (e.g. photos/market.jpg)")
    elif a.get("text") is not None:
        data = str(a["text"]).encode("utf-8")
    else:
        try:
            data = base64.b64decode(str(a.get("data_base64") or ""), validate=True)
        except (binascii.Error, ValueError):
            raise ToolError("data_base64 isn't base64")
    info = web_media.image_info(data)
    ext = (a.get("path") or "").rsplit(".", 1)[-1].lower()
    if info and ext not in {"png": ("png",), "gif": ("gif",), "webp": ("webp",)}.get(info["type"], ("jpg", "jpeg")):
        raise ToolError(f"that's a {info['type'].upper()} picture: give the path the .{info['type'].replace('jpeg', 'jpg')} ending")
    try:
        side = min(max(int(a.get("max_width") or 0), 200), 4000) if a.get("max_width") else None
    except (TypeError, ValueError):
        side = None
    f = website_edit.add_file(site, a.get("path"), data, user.username, via="mcp", max_side=side)
    out = {"path": f.path, "link": f"/files/{f.path}", "bytes": f.size, "type": f.content_type}
    if info:
        kept = web_media.image_info(f.content() or b"") or info
        out["picture"] = {"width": kept["width"], "height": kept["height"]}
        if f.fitted:
            out["note"] = f.fitted
        elif web_media.advice(f.content() or b""):
            out["note"] = web_media.advice(f.content() or b"")
    return out


def t_delete_file(user, a):
    site = _site(a)
    f = WebFile.objects.filter(site=site, path=website.safe_path(a.get("path"))).first()
    if not f:
        raise ToolError("no such file: list_files gives their paths")
    website_edit.delete_file(f, user.username, via="mcp")
    return {"deleted": f.path}


def t_get_menu(user, a):
    site = _site(a)
    return {"menu": a.get("menu") or "primary", "entries": website_edit.menu_tree(site, a.get("menu") or "primary")}


def t_set_menu(user, a):
    site = _site(a)
    entries = a.get("entries")
    if not isinstance(entries, list):
        raise ToolError("entries must be a list")
    n = website_edit.set_menu(site, a.get("menu") or "primary", entries, user.username, via="mcp")
    return {"menu": a.get("menu") or "primary", "entries_saved": n}


def t_create_site(user, a):
    s = website_edit.create_site(a.get("key"), a.get("name"), a.get("theme") or "portal", a.get("tagline") or "",
                                 user.username, via="mcp")
    return {"key": s.key, "front": s.front, "url": _url(s),
            "note": "only ExCon can open it until it has a password (set on the Websites page)"}


def _given_docs():
    """The Library documents participants have now: background, from the start, or with an inject
    already delivered; never one kept back ("no")."""
    from django.db.models import Q
    from .models import KbDocument
    return KbDocument.objects.filter(Q(release__in=("all", "ref")) | Q(release="with", serial__in=website.released_serials()))


def t_library(user, a):
    from . import kb
    given = set(_given_docs().values_list("id", flat=True))
    hits = [(d, sc, ps) for d, sc, ps in kb.search(str(a.get("query") or ""), limit=40) if d.id in given][:10]
    return {"documents": [{"key": d.key, "title": d.title, "category": d.category,
                           "given": {"ref": "background guidance", "all": "from the start"}.get(d.release, f"with inject {d.serial}"),
                           "passages": ps[:3]} for d, _sc, ps in hits],
            "note": "only documents participants have now; read_library gives a document's whole text"}


def t_read_library(user, a):
    from . import kb
    d = _given_docs().filter(key=str(a.get("key") or "")).first()
    if not d:
        raise ToolError("no such document among those participants have (library gives their keys)")
    text, part, n = kb.read(d, int(a.get("part") or 1))
    return {"key": d.key, "title": d.title, "part": part, "parts": n, "text": text}


def t_delivered_injects(user, a):
    """What teams have been sent so far, once per inject: the scenario as participants know it."""
    from .models import Message
    seen, out = set(), []
    q = str(a.get("query") or "").lower()
    for m in (Message.objects.filter(kind="live", status="sent", inject__isnull=False).select_related("inject")
              .order_by("sent_at", "id")):
        if m.inject_id in seen:
            continue
        seen.add(m.inject_id)
        text = m.body or m.text
        if q and q not in f"{m.subject}\n{text}".lower():
            continue
        out.append({"serial": m.inject.mel_id, "sent": website_edit._iso(m.sent_at), "subject": m.subject,
                    "text": text[:4000]})
    return {"injects": out[-int(a.get("limit") or 60):],
            "note": "delivered live to at least one team; upcoming injects are never given here"}


_S = {"type": "string"}
_SITE = {"site": {"type": "string", "description": "The site's key (list_sites)"}}
_PATH = {"path": {"type": "string", "description": "The page's address under the site, e.g. government/health/"}}
PAGE_FIELDS = {
    "title": _S, "kind": {"type": "string", "enum": list(website.KINDS)},
    "format": {"type": "string", "enum": list(website.FORMATS), "description": "md (Markdown) for new pages"},
    "body": {"type": "string", "description": "The text, in its format"},
    "date": {"type": "string", "description": "The date shown on posts, reports and datasets: 2035-05-19T08:00 (exercise time)"},
    "excerpt": {"type": "string", "description": "The summary in lists (empty: the start of the text)"},
    "featured": {"type": "string", "description": "A file's path: the picture behind the title"},
    "parent": {"type": "string", "description": "The parent page's path"},
    "order": {"type": "integer"},
    "release": {"type": "object", "properties": {"at": _S, "serial": _S},
                "description": "On the site only from this exercise time and/or once this inject (MEL serial) is delivered"},
    "meta": {"type": "object", "description": "tags {name: value or [values]}, details [[label, value]], files "
                                             "[{file, name, format, description}], list {kind, facets, per_page}"}}

TOOLS = [
    ("list_sites", "The websites: key, name, theme, how many pages, whether they're open (password, switch).", {}, [],
     t_list_sites, True),
    ("list_pages", "A site's pages: path, title, kind, draft or published, on the site now or why not.",
     {**_SITE, "kind": {"type": "string", "enum": list(website.KINDS)}, "status": {"type": "string", "enum": ["publish", "draft"]}},
     ["site"], t_list_pages, True),
    ("get_page", "One page with all its fields (text as written, tags, attachments, release).", {**_SITE, **_PATH},
     ["site", "path"], t_get_page, True),
    ("search", "Search every site (or one) for pages with these words, drafts included.",
     {"query": _S, **_SITE, "kind": {"type": "string", "enum": list(website.KINDS)}}, ["query"], t_search, True),
    ("save_page", "Create a page (a draft) or change one: give only the fields to change; new_path moves it. A change "
                  "to a draft applies at once; a change to a published page waits for approval (publish_page applies it).",
     {**_SITE, **_PATH, "new_path": _S, **PAGE_FIELDS}, ["site", "path"], t_save_page, False),
    ("publish_page", "Put a draft, or a published page's waiting change, on the site (publish true); or take a page "
                     "off it and drop its waiting change (false). Only when the admin asks.",
     {**_SITE, **_PATH, "publish": {"type": "boolean"}}, ["site", "path"], t_publish_page, False),
    ("delete_page", "Delete a page (undo_change brings it back).", {**_SITE, **_PATH}, ["site", "path"], t_delete_page, False),
    ("list_changes", "Changes made in the app (by ExCon or AI apps), newest first, with ids for undo_change.",
     {**_SITE, **_PATH, "limit": {"type": "integer"}}, ["site"], t_list_changes, True),
    ("undo_change", "Put a page back as it was before a change (a page that change created is deleted).",
     {**_SITE, "change_id": {"type": "integer"}}, ["site", "change_id"], t_undo_change, False),
    ("list_files", "A site's pictures and documents, with the link to use in pages.",
     {**_SITE, "folder": _S}, ["site"], t_list_files, True),
    ("upload_file", "Put a picture or document on the site at files/<path> (replacing one there): data_base64 for "
                    "binary files (a picture you made), url for one on the public web (only if its licence allows), "
                    "or text for CSV and other text. Then use it as /files/<path>. A picture larger than max_width "
                    "(default 2000 px) is made smaller; JPEG for photos, PNG for maps and logos.",
     {**_SITE, "path": {"type": "string", "description": "e.g. photos/valley.jpg"}, "data_base64": _S, "text": _S,
      "url": {"type": "string", "description": "a public http(s) address to fetch the file from"},
      "max_width": {"type": "integer", "description": "a picture's largest side in px (default 2000; e.g. 800 for one in the text)"}},
     ["site", "path"], t_upload_file, False),
    ("delete_file", "Delete a file no page uses.", {**_SITE, "path": _S}, ["site", "path"], t_delete_file, False),
    ("get_menu", "A site's menu (primary: the header's; social: the footer's).", {**_SITE, "menu": _S}, ["site"],
     t_get_menu, True),
    ("set_menu", "Replace a site's menu: entries [{title, page (a path) or url, children: [...]}]; another site of "
                 "the web is url /@<key>/.",
     {**_SITE, "menu": _S, "entries": {"type": "array", "items": {"type": "object"}}}, ["site", "entries"], t_set_menu, False),
    ("library", "Search the documents participants have now (the Library: background guidance, documents given from "
                "the start or with an inject already delivered), for facts to keep pages consistent with.",
     {"query": _S}, ["query"], t_library, True),
    ("read_library", "The text of one of those documents, in parts.", {"key": _S, "part": {"type": "integer"}}, ["key"],
     t_read_library, True),
    ("delivered_injects", "The injects delivered to teams so far (subject and text), oldest first: what participants "
                          "know of the scenario now. Upcoming ones are never shown.",
     {"query": _S, "limit": {"type": "integer"}}, [], t_delivered_injects, True),
    ("create_site", "A new, empty site (ExCon only until it has a password) with a draft front page home/.",
     {"key": {"type": "string", "description": "lower-case letters, digits, dashes: its address /<key>/"}, "name": _S,
      "tagline": _S, "theme": {"type": "string", "enum": list(website.THEMES)}}, ["key", "name"], t_create_site, False),
]
BY_NAME = {t[0]: t for t in TOOLS}


def tool_list(user=None, scopes=("websites",)):
    """The tools this key and this login have now: the websites' with that scope, the
    simulation's with that scope and the login's level."""
    out = []
    if "websites" in scopes:
        out += [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": props, "required": req},
                 "annotations": {"readOnlyHint": ro, "destructiveHint": n in ("delete_page", "delete_file", "set_menu")}}
                for n, d, props, req, _fn, ro in TOOLS]
    if "simulation" in scopes:
        out += [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": props, "required": req},
                 "annotations": {"readOnlyHint": ro, "destructiveHint": kind == "now" and n != "confirm"}}
                for n, d, props, req, _fn, ro, _lv, kind in mcp_sim.tools_for(mcp_sim.level(user))]
    return out


def call(user, name, args, scopes=("websites",)):
    """(result dict, is_error). The key's scope and the login's level are checked here, on
    every call, whatever tools/list showed."""
    args = args if isinstance(args, dict) else {}
    if name in mcp_sim.BY_NAME and "simulation" in scopes:
        return mcp_sim.call(user, name, args)
    t = BY_NAME.get(name) if "websites" in scopes else None
    if not t:
        return {"error": f"no tool {name}"}, True
    try:
        return t[4](user, args), False
    except (ToolError, website.SiteError) as e:
        return {"error": str(e)}, True


def instructions(scopes):
    return "\n\n".join(x for x in (mcp_sim.INSTRUCTIONS if "simulation" in scopes else "",
                                   INSTRUCTIONS if "websites" in scopes else "") if x)


# ---------------------------------------------------------------------------- the endpoint

def _rpc(id_, result=None, error=None):
    out = {"jsonrpc": "2.0", "id": id_}
    out["error" if error else "result"] = error or result
    return JsonResponse(out)


def _cors(r):
    from .oauth import _cors as cors
    return cors(r)


@csrf_exempt
def endpoint(request):
    if request.method == "OPTIONS":
        return _cors(HttpResponse(status=204))
    return _cors(_endpoint(request))


def _endpoint(request):
    if request.method != "POST":
        r = HttpResponse("POST JSON-RPC messages here (MCP, streamable HTTP, no streams).", status=405,
                         content_type="text/plain")
        r["Allow"] = "POST"
        return r
    user, token = _token_user(request)
    scopes = scopes_of(token) if token else []
    if not user:
        r = JsonResponse({"error": "a key from SimexOS (Injects → Websites → AI apps) as 'Authorization: Bearer <key>'"},
                         status=401)
        from .oauth import resource_metadata_url
        r["WWW-Authenticate"] = f'Bearer realm="simex-websites", resource_metadata="{resource_metadata_url()}"'
        return r
    try:
        msg = json.loads(request.body or b"")
    except ValueError:
        return _rpc(None, error={"code": -32700, "message": "parse error"})
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _rpc(msg.get("id") if isinstance(msg, dict) else None, error={"code": -32600, "message": "invalid request"})
    method, params, id_ = msg["method"], msg.get("params") or {}, msg.get("id")
    if id_ is None:  # a notification (initialized, cancelled): nothing to answer
        return HttpResponse(status=202)
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _rpc(id_, {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": "simexos", "title": "SimexOS", "version": "2"},
                          "instructions": instructions(scopes)})
    if method == "ping":
        return _rpc(id_, {})
    if method == "tools/list":
        return _rpc(id_, {"tools": tool_list(user, scopes)})
    if method == "tools/call":
        result, err = call(user, params.get("name"), params.get("arguments") or {}, scopes)
        return _rpc(id_, {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=1)}],
                          "structuredContent": result, "isError": err})
    return _rpc(id_, error={"code": -32601, "message": f"no method {method}"})
