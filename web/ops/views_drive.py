"""The teams' Drive (ops/drive.py) in SimexOS Mail: <mailbox base>/drive/ (the team inbox's, a
member's own and the team leader's are the same Drive; ExCon reads a team's at
/inbox/as/<team>/drive/), and ExCon's list of every team's Drive and products (/drive/)."""

import re

from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import conf, drive
from .access import excon_required
from .models import DriveFile, DriveFolder, DriveVersion, Team
from .views_files import file_response
from .views_inbox import _ctx, mailbox_view, sees_sim_only, track


def _team(v):
    team = drive.team_of(v)
    if team is None or not drive.enabled():
        raise Http404
    return team


def _id(value):
    """A posted or linked id, or a 404 for anything that isn't one."""
    value = (value or "").strip()
    if not value.isdigit() or len(value) > 15:
        raise Http404
    return int(value)


def _folder(team, fid):
    try:
        return drive.folder_of(team, _id(fid) if fid else None)
    except drive.DriveError:
        raise Http404


def _page_ctx(v, **extra):
    c = _ctx(v, folder="", **extra)
    c["drive_write"], c["drive_comment"] = drive.can_write(v), drive.can_comment(v)
    c["drive_base"] = f"{v.base}/drive"
    for tabs in ("leader_tabs", "member_tabs"):  # the tab bar: Drive on, not the mailbox
        if c.get(tabs):
            c[tabs] = {**c[tabs], "current": "drive"}
    return c


@mailbox_view
def page(request, v):
    team = _team(v)
    view = request.GET.get("view", "")
    view = view if view in ("trash", "products") else ""
    q = (request.GET.get("q") or "").strip()[:100]
    folder = None if view or q else _folder(team, request.GET.get("folder"))
    folders, files = drive.listing(team, folder, trash=view == "trash", products=view == "products", q=q)
    for f in files:
        f.shown = drive.when(v, f.latest.created_at, f.latest.sim_at) if f.latest else f.updated_at
    c = _page_ctx(v, drive={"team": team, "here": folder, "path": drive.path(folder), "view": view, "q": q,
                            "folders": folders, "files": files, "usage": drive.usage(team)})
    return render(request, "ops/mail/drive/page.html", c)


@mailbox_view
def file_page(request, v, fid):
    team = _team(v)
    f = get_object_or_404(DriveFile.objects.select_related("folder", "created_by", "product_by"), pk=fid, team=team)
    versions = list(f.versions.select_related("author").defer("data"))
    for d in versions:
        d.shown = drive.when(v, d.created_at, d.sim_at)
    moves = DriveFolder.objects.filter(team=team, deleted_at__isnull=True).order_by("name")
    from . import learning
    c = _page_ctx(v, drive={"team": team, "file": f, "path": drive.path(f.folder), "versions": versions,
                            "comments": drive.comments(v, f), "folders": moves,
                            "sim_only": sees_sim_only(v),  # a member never sees a real date
                            # the learning activities it can be the team's product for (ops/learning.py)
                            "product_for": learning.choices_for(team),
                            "product_value": f"{f.activity_id}:{f.output}" if f.activity_id else ""})
    return render(request, "ops/mail/drive/file.html", c)


@mailbox_view
def download(request, v, vid):
    team = _team(v)
    d = get_object_or_404(DriveVersion.objects.select_related("file"), pk=vid, file__team=team)
    name = re.sub(r"[\r\n]+", " ", d.file.name if d.id == d.file.current().id else d.filename)
    from . import blobstore, preview
    from .views_inbox import prefetching
    if preview.wanted(request):  # a preview in the page (ops/preview.py), never from Spaces
        data = d.content()
        if data is None:
            raise Http404
        if not prefetching(request):
            track(v, "drive_preview", [], file=d.file_id, version=d.id)
        return preview.respond(request, data, name)
    # attach=1: the composer's "From the Drive" fetching the file to attach it (mail.js): from the
    # app itself, as a page's script can't follow a redirect to the file store
    attach = request.GET.get("attach") == "1" and drive.can_write(v)
    if not prefetching(request):
        track(v, "drive_attach" if attach else "drive_download", [], file=d.file_id, version=d.id)
    direct = None if attach else blobstore.redirect(request, d, name)
    if direct is not None:
        return direct
    data = d.content()
    if data is None:
        raise Http404
    return file_response(request, data, name, strict=False)  # a version never changes: kept a day


@mailbox_view
def pick(request, v):
    """The team's files for the composer's "From the Drive" (mail.js): newest first, each with
    its current version's id, which drive/v/<id>/?attach=1 serves."""
    from django.db.models import Max
    from django.http import JsonResponse
    team = _team(v)
    if not drive.can_write(v):
        raise Http404
    files = list(drive.live_files(team).select_related("folder").annotate(last_version=Max("versions__id"))
                 .order_by("-updated_at", "-id")[:300])
    sizes = dict(DriveVersion.objects.filter(id__in=[f.last_version for f in files if f.last_version])
                 .values_list("id", "size"))
    return JsonResponse({"files": [
        {"v": f.last_version, "name": f.name, "size": sizes.get(f.last_version) or 0, "product": f.product,
         "where": " / ".join(x.name for x in drive.path(f.folder))}
        for f in files if f.last_version]})


@mailbox_view
@require_POST
def act(request, v):
    """Every change to the Drive, from its pages' forms; back to where it was done."""
    team = _team(v)
    if not drive.can_write(v):
        raise Http404
    P = request.POST
    op = P.get("op", "")
    back = P.get("next", "")
    if not back.startswith(f"{v.base}/drive/"):
        back = f"{v.base}/drive/"
    try:
        if op == "folder":
            parent = _folder(team, P.get("folder"))
            new = drive.new_folder(v, parent, P.get("name"))
            track(v, "drive_folder", [], folder=new.id)
            back = f"{v.base}/drive/?folder={new.id}"
        elif op == "upload":
            folder = _folder(team, P.get("folder"))
            target = get_object_or_404(DriveFile, pk=_id(P["file"]), team=team) if P.get("file") else None
            posted = request.FILES.getlist("files")
            if not posted:
                raise drive.DriveError("Choose a file to upload.")
            limit = conf.upload_limit()
            for f in posted:  # before any of it is read
                if (f.size or 0) > limit:
                    raise drive.DriveError(f"“{f.name}” is over {limit // (1024 * 1024)} MB.")
            ups = [(f.name, f.content_type, f.read()) for f in posted]
            done = drive.upload(v, target.folder if target else folder, ups, P.get("note", ""), target=target)
            track(v, "drive_upload", [], files=[f.id for f, _ in done], new=sum(1 for _, n in done if n))
            versions = [f.name for f, n in done if not n]
            messages.success(request, f"Uploaded {len(done)} file{'s' if len(done) != 1 else ''}"
                             + (f" (a new version of {', '.join(versions)})" if versions else "") + ".")
        elif op in ("rename", "trash", "restore", "move", "product"):
            kind = P.get("kind", "file")
            obj = get_object_or_404(DriveFolder if kind == "folder" else DriveFile, pk=_id(P.get("id")), team=team)
            if op == "rename":
                drive.rename(v, obj, P.get("name"))
            elif op == "trash":
                drive.trash(v, obj)
                messages.success(request, f"“{obj.name}” is in the Trash.")
            elif op == "restore":
                drive.trash(v, obj, back=True)
                messages.success(request, f"“{obj.name}” is back.")
            elif op == "move" and kind == "file":
                drive.move(v, obj, _folder(team, P.get("folder")))
            elif op == "product" and kind == "file":
                if P.get("on") in ("0", "1"):
                    drive.set_product(v, obj, P.get("on") == "1")
                if "for" in P:  # the learning activity and output it is the product for (ops/learning.py)
                    from . import learning
                    pick = P.get("for") or ""  # only what the file page offers this team (learning.choices_for)
                    ok = pick in {val for val, _ in learning.choices_for(team)}
                    learning.link_product(obj, pick if obj.product and ok else "")
                elif not obj.product and obj.activity_id:
                    from . import learning
                    learning.link_product(obj, "")
                messages.success(request, f"“{obj.name}” is {'marked as a product' if obj.product else 'no longer a product'}"
                                 + (f" for {obj.activity.title}{': ' + obj.output if obj.output else ''}" if obj.activity_id else "")
                                 + ".")
            track(v, f"drive_{op}", [], kind=kind, id=obj.id)
        else:
            raise Http404
    except drive.DriveError as e:
        messages.error(request, str(e))
    return redirect(back)


# --- ExCon ----------------------------------------------------------------------------------------

@excon_required
def excon_list(request):
    """Every team's Drive at a glance, and the products the teams marked."""
    rows = []
    for t in Team.objects.order_by("is_test", "name"):
        u = drive.usage(t)
        rows.append({"team": t, **u})
    products = (drive.live_files().filter(product=True).select_related("team", "product_by", "folder")
                .order_by("team__name", "-product_at"))
    return render(request, "ops/drive_excon.html", {"tab": "inboxes", "rows": rows, "products": products})


@excon_required
@require_POST
def excon_comment(request, fid):
    """ExCon's comment on a team's file: for ExCon, or shown to the team too."""
    f = get_object_or_404(DriveFile, pk=fid)

    class _V:  # what drive.comment needs of a viewer
        user = request.user
    try:
        drive.comment(_V, f, request.POST.get("body"), request.POST.get("team_sees") == "1")
        messages.success(request, "Comment added.")
    except drive.DriveError as e:
        messages.error(request, str(e))
    return redirect(f"/inbox/as/{f.team_id}/drive/f/{f.id}/")
