"""The Assistant's pages (ops/assistant.py): the participants' app at /assistant/ (one page over JSON:
the chats, a question with its files, the answer as it streams, the documents it wrote) and ExCon's
/assistants/ (the figures, every chat read-only, the settings). A chat is its person's own: anyone
else's is a 404 there; ExCon reads them all here."""

from functools import wraps
from types import SimpleNamespace

from django.contrib import messages
from django.db.models import Max, Q
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_POST

from . import ai, answered, assistant_use, conf, demo, docx_out, drive
from . import assistant as asst
from .access import desk_of, excon_required, is_excon, leader_of, login_required_any, participant_of, rp_of
from .models import AssistantChat, AssistantFile, AssistantTurn, MailAction, Person, Site, Team, audit


def _err(msg, status=400):
    return JsonResponse({"error": msg}, status=status)


def assistant_view(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        person = asst.person_of(request.user)
        if not asst.enabled() or person is None:
            if request.headers.get("x-requested-with") == "fetch":
                return _err("The Assistant is off.", 403)
            if is_excon(request.user):
                return redirect("/assistants/")
            if desk_of(request.user):
                return redirect("/inbox/desk/")
            if rp_of(request.user):
                return redirect("/inbox/rp/")
            if participant_of(request.user) or leader_of(request.user):
                return render(request, "ops/assistant/off.html", {}, status=403)
            raise PermissionDenied("The Assistant is for the teams.")
        return view(request, person, *args, **kwargs)
    return login_required_any(wrapper)


def _chat(person, cid):
    return get_object_or_404(AssistantChat, pk=cid, person=person, hidden_at__isnull=True)


def _turn(person, tid):
    return get_object_or_404(AssistantTurn.objects.select_related("chat"), pk=tid, chat__person=person,
                             chat__hidden_at__isnull=True)


def mail_base(person):
    if person.role == "member" and answered.single_mailbox():
        return "/inbox/me"
    return "/inbox"


def _config(request, person, chat_id=None):
    return {"chat": chat_id, "uid": demo.offline_uid(request.user.id), "offline": conf.flag("offline_mail"), "sw": "/assistant/sw.js",
            "ideas": [{"label": a, "prompt": b} for a, b in asst.ideas(web=asst.flag("assistant_web"))], "me": person.name, "team": person.team.name, "maxMb": asst.MAX_FILE_BYTES // (1024 * 1024),
            "maxFiles": asst.MAX_FILES, "files": asst.flag("assistant_files"), "types": asst.FILE_TYPES,
            "drive": drive.enabled(), "limit": asst.daily_limit(), "off": asst.why_not(person),
            "web": asst.flag("assistant_web") and bool(asst.sites()), "mailBase": mail_base(person)}


def _page(request, person, chat_id=None):
    if chat_id is not None:
        _chat(person, chat_id)
    cfg = _config(request, person, chat_id)
    first = (person.known_as or person.name or "").split()[0] if (person.known_as or person.name) else ""
    return render(request, "ops/assistant/app.html", {"cfg": cfg, "person": person, "team": person.team,
                                                      "mail_base": cfg["mailBase"], "first": first})


@assistant_view
def app(request, person):
    return _page(request, person)


@assistant_view
def app_chat(request, person, cid):
    return _page(request, person, cid)


def service_worker(request):
    """The Assistant's service worker (scope /assistant/): its files, and the page and chats kept per login."""
    from django.templatetags.static import static
    assets = [static(f) for f in ("ops/assistant.css", "ops/assistant.js", "ops/accounts.js", "ops/assistant-192.png", "ops/apps.css",
                                  "ops/whatsnew.css", "ops/whatsnew.js", "ops/apps.js", "ops/icons.svg")]
    import hashlib
    version = hashlib.sha1("|".join(assets).encode()).hexdigest()[:12]
    resp = render(request, "ops/assistant/sw.js", {"assets": assets, "version": version},
                  content_type="application/javascript")
    resp["Cache-Control"] = "no-cache"
    resp["Service-Worker-Allowed"] = "/assistant/"
    return resp


def manifest(request):
    """The Assistant's own web app manifest: added to the home screen, it is an app of its own. Its
    start is the person's QR sign-in link (a home-screen app on an iPhone doesn't share Safari's
    cookies), as Mail's and Messenger's."""
    from django.templatetags.static import static

    from . import signin
    icons = [{"src": static(f"ops/assistant-{n}.png"), "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any"}
             for n in (192, 512)]
    icons.append({"src": static("ops/assistant-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"})
    start = signin.path(request.user) + "?app=assistant" if signin.can_use(request.user) else "/assistant/"
    resp = JsonResponse({"name": "SimexOS Assistant", "short_name": "Assistant", "id": "/assistant/", "start_url": start,
                         "scope": "/", "display": "standalone", "background_color": "#ffffff",
                         "theme_color": "#4b3bbd", "icons": icons}, content_type="application/manifest+json")
    resp["Cache-Control"] = "private, no-cache"
    return resp


@assistant_view
def chats(request, person):
    asst.expire()
    rows = AssistantChat.objects.filter(person=person, hidden_at__isnull=True).annotate(last_sim=Max("turns__sim_at"))[:200]
    return JsonResponse({"chats": [asst.chat_json(c, person, turns=False) for c in rows],
                         "left": max(0, asst.daily_limit() - asst.asked_today(person)) if asst.daily_limit() else None,
                         "off": asst.why_not(person)})


@assistant_view
def chat(request, person, cid):
    asst.expire()
    return JsonResponse({"chat": asst.chat_json(_chat(person, cid), person)})


@assistant_view
@require_POST
def ask(request, person):
    """A question (with files), in a chat or a new one: starts the answer."""
    question = (request.POST.get("question") or "").strip()
    uploads = request.FILES.getlist("files") if asst.flag("assistant_files") else []
    if not question and not uploads:
        return _err("Ask something.")
    why = asst.why_not(person)
    if why:
        return _err(why)
    asst.expire()
    if asst.running(person):
        return _err("SimexOS AI is still answering your last question.", 409)
    if asst.busy():
        return _err(asst.BUSY, 503)
    uploads = uploads[:asst.MAX_FILES]
    for f in uploads:  # before any of it is read
        if (f.size or 0) > asst.MAX_FILE_BYTES:
            return _err(f"“{f.name}” is over {asst.MAX_FILE_BYTES // (1024 * 1024)} MB.")
    cid = request.POST.get("chat")
    c = _chat(person, int(cid)) if cid and str(cid).isdigit() else None
    new = c is None
    if new:
        c = AssistantChat.objects.create(person=person, team=person.team)
    try:
        with transaction.atomic():  # all of the question's files, or none left behind in the chat
            files = asst.add_files(c, [(f.name, f.content_type, f.read()) for f in uploads])
    except ValueError as e:
        if new:
            c.delete()
        return _err(str(e))
    t = asst.start(c, question or "Read the attached file" + ("s" if len(files) > 1 else "") + ".", files)
    t.refresh_from_db()
    return JsonResponse({"chat": asst.chat_json(c, person, turns=False), "turn": asst.turn_json(t, person), "new": new})


@assistant_view
def turn(request, person, tid):
    """The page polls this while the answer is written."""
    t = _turn(person, tid)
    if asst.stale(t):
        asst.expire()
        t.refresh_from_db()
    return JsonResponse({"turn": asst.turn_json(t, person)})


@assistant_view
@require_POST
def stop(request, person, tid):
    # Also in a chat they deleted meanwhile: a running answer there still keeps them from asking.
    asst.stop(get_object_or_404(AssistantTurn, pk=tid, chat__person=person))
    return JsonResponse({"ok": True})


@assistant_view
@require_POST
def rename(request, person, cid):
    c = _chat(person, cid)
    c.title = " ".join((request.POST.get("title") or "").split())[:200] or c.title
    c.save(update_fields=["title"])
    return JsonResponse({"chat": asst.chat_json(c, person, turns=False)})


@assistant_view
@require_POST
def delete(request, person, cid):
    """A chat out of the person's list. ExCon keeps it (the figures and the chats list), as the app
    says before."""
    c = _chat(person, cid)
    c.hidden_at = timezone.now()
    c.save(update_fields=["hidden_at"])
    return JsonResponse({"ok": True})


def _doc(t, did):
    d = next((x for x in t.documents or [] if x.get("id") == did), None)
    if d is None:
        raise Http404
    return d


def _download(d, fmt):
    if fmt == "md":
        data, ctype, name = d["body"].encode(), "text/markdown; charset=utf-8", docx_out.filename(d["title"], "md")
    else:
        data, ctype, name = docx_out.build(d["body"], d["title"]), docx_out.CT, docx_out.filename(d["title"])
    r = HttpResponse(data, content_type=ctype)
    r["Content-Disposition"] = content_disposition_header(True, name)
    r["X-Content-Type-Options"] = "nosniff"
    return r


@assistant_view
def document(request, person, tid, did):
    t = _turn(person, tid)
    d = _doc(t, did)
    fmt = "md" if request.GET.get("format") == "md" else "docx"
    assistant_use.record(t, person, "download", {"doc": did, "format": fmt})
    return _download(d, fmt)


@assistant_view
@require_POST
def event(request, person, tid):
    """What the person did with an answer (assistant.js): opened a source, copied it, rated it."""
    t = _turn(person, tid)
    P = request.POST
    kind = P.get("kind") or ""
    if kind == "source":
        detail = {"url": (P.get("url") or "")[:500], "title": (P.get("title") or "")[:200],
                  "where": "text" if P.get("where") == "text" else "chip"}
    elif kind == "copy":
        detail = {"what": "doc" if P.get("what") == "doc" else "answer", "doc": (P.get("doc") or "")[:40]}
    elif kind == "rate":
        try:
            value = max(-1, min(1, int(P.get("value") or 0)))
        except ValueError:
            return _err("No such rating.")
        detail = {"value": value}
    else:
        return _err("No such event.")
    assistant_use.record(t, person, kind, detail)
    return JsonResponse({"ok": True, "rating": asst.ratings_of(person.id, [t.id]).get(t.id, 0)})


@assistant_view
@require_POST
def to_drive(request, person, tid, did):
    """A document saved to the team's Drive as Word (a new version if that name is there)."""
    if not drive.enabled():
        return _err("The Drive is off.")
    t = _turn(person, tid)
    d = _doc(t, did)
    v = SimpleNamespace(team=person.team, person=person, desk=False, peer=False, readonly=False)
    name = docx_out.filename(request.POST.get("name") or d["title"])
    try:
        done = drive.upload(v, None, [(name, docx_out.CT, docx_out.build(d["body"], d["title"]))],
                            note="Drafted with the Assistant")
    except drive.DriveError as e:
        return _err(str(e))
    f, new = done[0]
    t.saved = (t.saved or []) + [{"doc": did, "file": f.id, "at": timezone.now().isoformat()}]
    t.save(update_fields=["saved"])
    MailAction.objects.create(team=person.team, owner=None, person=person, action="drive_upload",
                              detail={"files": [f.id], "new": int(new), "via": "assistant", "turn": t.id})
    return JsonResponse({"ok": True, "file": f.id, "name": f.name, "new": new,
                         "url": f"{mail_base(person)}/drive/f/{f.id}/"})


@assistant_view
def file_get(request, person, fid):
    f = get_object_or_404(AssistantFile, pk=fid, chat__person=person, chat__hidden_at__isnull=True)
    return _serve(f)


def _serve(f):
    data = f.content()
    if data is None:
        raise Http404
    r = HttpResponse(data, content_type="application/octet-stream")
    r["Content-Disposition"] = content_disposition_header(True, f.filename)
    r["X-Content-Type-Options"] = "nosniff"
    return r


# --- ExCon --------------------------------------------------------------------------------------------

SWITCHES = ("assistant_enabled", "assistant_leaders", "assistant_web", "assistant_files", "assistant_drive",
            "assistant_mail")


def _settings_ctx():
    cfg = {k: asst.setting(k) for k in asst.KEYS}
    on = asst.teams_on()
    teams = list(Team.objects.filter(active=True).order_by("sort", "id"))
    chosen_sites = {k.strip() for k in cfg["assistant_sites"].split(",") if k.strip()}
    open_sites = list(Site.objects.filter(active=True).exclude(password=""))
    # with every setting: the page's base (ExCon's status bar) reads cfg too (live armed, paused...)
    return {"cfg": {**conf.get_all(), **cfg}, "teams": [(t, on is None or t.id in on) for t in teams],
            "sites": [(s, not chosen_sites or s.key in chosen_sites) for s in open_sites],
            "closed_sites": list(Site.objects.exclude(pk__in=[s.pk for s in open_sites])),
            "ai_available": ai.available(), "spent": asst.spent_today(), "builtin": asst.RULES,
            "default_ideas": "\n".join(f"{a} | {b}" for a, b, _ in asst.IDEAS)}


@excon_required
def excon(request):
    team = None
    if (request.GET.get("team") or "").isdigit():
        team = get_object_or_404(Team, pk=int(request.GET["team"]))
    u = asst.usage(team)
    use = assistant_use.figures(team)
    peak = max([d["questions"] for d in u["days"]] or [1])
    return render(request, "ops/assistants.html", {"tab": "dashboard", "u": u, "use": use, "team": team, "peak": peak,
                                                   "all_teams": Team.objects.filter(active=True).order_by("sort", "id"),
                                                   **_settings_ctx()})


@excon_required
@require_POST
def excon_settings(request):
    P = request.POST
    for k in SWITCHES:
        conf.put(k, "1" if P.get(k) == "1" else "0")
    conf.put("assistant_model", "fast" if P.get("assistant_model") == "fast" else "deep")
    for k in ("assistant_daily", "assistant_daily_usd"):
        try:
            v = max(0.0, float(P.get(k) or 0))
        except ValueError:
            v = 0.0
        conf.put(k, str(int(v)) if k == "assistant_daily" else f"{v:g}")
    conf.put("assistant_prompt", (P.get("assistant_prompt") or "").replace("\r\n", "\n").strip()[:8000])
    conf.put("assistant_ideas", (P.get("assistant_ideas") or "").replace("\r\n", "\n").strip()[:8000])
    ids = sorted({int(x) for x in P.getlist("teams") if x.isdigit()})
    all_ids = set(Team.objects.filter(active=True).values_list("id", flat=True))
    conf.put("assistant_teams", "" if set(ids) >= all_ids else ",".join(map(str, ids)) or "0")
    keys = sorted(set(P.getlist("sites")))
    open_keys = set(Site.objects.filter(active=True).exclude(password="").values_list("key", flat=True))
    conf.put("assistant_sites", "" if set(keys) >= open_keys else ",".join(keys) or "-")
    audit("assistant_settings", None, request.user.username)
    messages.success(request, "Assistant settings saved.")
    return redirect("/assistants/#settings")


@excon_required
def excon_chats(request):
    qs = AssistantChat.objects.select_related("person", "team").order_by("-updated_at")
    team = person = None
    if (request.GET.get("team") or "").isdigit():
        team = get_object_or_404(Team, pk=int(request.GET["team"]))
        qs = qs.filter(team=team)
    if (request.GET.get("person") or "").isdigit():
        person = get_object_or_404(Person, pk=int(request.GET["person"]))
        qs = qs.filter(person=person)
    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(turns__question__icontains=q) | Q(title__icontains=q)).distinct()
    rows = list(qs[:300])
    counts = {}
    for cid in AssistantTurn.objects.filter(chat__in=rows).values_list("chat_id", flat=True):
        counts[cid] = counts.get(cid, 0) + 1
    return render(request, "ops/assistant_chats.html", {
        "tab": "dashboard", "rows": [(c, counts.get(c.id, 0)) for c in rows], "team": team, "person": person, "q": q,
        "all_teams": Team.objects.filter(active=True).order_by("sort", "id")})


@excon_required
def excon_chat(request, cid):
    c = get_object_or_404(AssistantChat.objects.select_related("person", "team"), pk=cid)
    done = assistant_use.events(person=c.person)
    turns = [asst.turn_json(t, None, {}) | {"obj": t, "did": assistant_use.did(done.get(t.id, []))} for t in c.turns.prefetch_related("files")]
    return render(request, "ops/assistant_chat.html", {"tab": "dashboard", "c": c, "turns": turns})


@excon_required
def excon_document(request, tid, did):
    t = get_object_or_404(AssistantTurn, pk=tid)
    return _download(_doc(t, did), request.GET.get("format", "docx"))


@excon_required
def excon_file(request, fid):
    return _serve(get_object_or_404(AssistantFile, pk=fid))
