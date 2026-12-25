"""The teams' Drive (views_drive.py, templates/ops/mail/drive/): a shared space per team for its
products (situation reports, assessments, maps, plans) and working files, like a shared drive.

Folders, files and their versions (models.DriveFolder / DriveFile / DriveVersion; the bytes in
the blob store, ops/blobstore.py): a file uploaded where one of the same name is becomes its new
version. Who made and changed what, when (members see the simulation time only). A file can be
marked a product: the team's deliverable, listed for ExCon (/drive/) and in the Files lists. Deleted
things go to the Trash and can be put back. ExCon reads every team's Drive read-only through
/inbox/as/<team>/drive/ and comments (for ExCon only, or shown to the team: DriveComment).

Mounted on the mailboxes (views_inbox.mail_patterns, drive/): a member's (team inbox or own) and
the leader's are the same team Drive; never the persona desk's, another team's or a peer's.
Teams never cross: every query goes through team_of(v)."""

from django.db.models import Count, F, Max, Q
from django.utils import timezone

from . import conf, simclock
from .models import DriveComment, DriveFile, DriveFolder, DriveVersion

NAME_MAX = 200


class DriveError(Exception):
    pass


def enabled():
    return conf.flag("drive_enabled")


def team_of(v):
    """The team whose Drive this mailbox view shows, or None (the desk, a peer's mailbox)."""
    if v.desk or getattr(v, "peer", False) or not v.team:
        return None
    return v.team


def can_write(v):
    return team_of(v) is not None and not v.readonly and bool(v.person)


def can_comment(v):
    from .access import is_excon
    return team_of(v) is not None and v.readonly and is_excon(v.user)


def _clean(name, what="name"):
    name = " ".join((name or "").replace("/", " ").replace("\\", " ").split())[:NAME_MAX]
    if not name or name in (".", ".."):
        raise DriveError(f"Give it a {what}.")
    return name


# --- reading ---------------------------------------------------------------------------------------

def folder_of(team, fid):
    if not fid:
        return None
    f = DriveFolder.objects.filter(team=team, pk=fid).first()
    if f is None:
        raise DriveError("That folder isn't there.")
    return f


def dead_folders(team=None):
    """The ids of the folders in the Trash or inside one that is (a team's, or every team's):
    a folder is trashed alone, so what is in it is found through it."""
    qs = DriveFolder.objects.all() if team is None else DriveFolder.objects.filter(team=team)
    rows = {i: (parent, gone) for i, parent, gone in qs.values_list("id", "parent_id", "deleted_at")}
    dead = set()
    for i in rows:
        seen, at = [], i
        while at is not None and at in rows and at not in seen and len(seen) < 60:
            seen.append(at)
            if rows[at][1] is not None or at in dead:
                dead.update(seen)
                break
            at = rows[at][0]
    return dead


def live_files(team=None):
    """The files a team has now (every team's for None): not in the Trash, nor in a folder that is."""
    qs = DriveFile.objects.filter(deleted_at__isnull=True)
    if team is not None:
        qs = qs.filter(team=team)
    dead = dead_folders(team)
    return qs.exclude(folder_id__in=dead) if dead else qs


def path(folder):
    """The folders from the root to folder, for the breadcrumb."""
    out = []
    while folder is not None and len(out) < 30:
        out.append(folder)
        folder = folder.parent
    return list(reversed(out))


def listing(team, folder=None, trash=False, products=False, q=""):
    """(folders, files) of a folder (None: the root), the Trash, the products or a search."""
    folders = DriveFolder.objects.filter(team=team)
    files = DriveFile.objects.filter(team=team).select_related("updated_by", "created_by")
    if trash:
        folders, files = folders.filter(deleted_at__isnull=False), files.filter(deleted_at__isnull=False)
    else:
        folders, files = folders.filter(deleted_at__isnull=True), files.filter(deleted_at__isnull=True)
        if products or q:
            folders = folders.none()
            if products:
                files = files.filter(product=True)
            if q:
                files = files.filter(Q(name__icontains=q) | Q(versions__note__icontains=q)).distinct()
            files = files.exclude(folder_id__in=dead_folders(team))  # nor what is in a trashed folder
        else:
            folders = folders.filter(parent=folder)
            files = files.filter(folder=folder)
    files = files.annotate(n_versions=Count("versions"), last_version=Max("versions__id"))
    latest = {d.file_id: d for d in DriveVersion.objects.filter(id__in=[f.last_version for f in files if f.last_version])
              .defer("data").select_related("author")}
    files = list(files)
    for f in files:
        f.latest = latest.get(f.id)
    return list(folders), files


def when(v, at, sim_at=None):
    """The time to show: a member sees the simulation time only."""
    from .views_inbox import sees_sim_only
    return (sim_at or at) if sees_sim_only(v) and sim_at else at


def usage(team):
    vs = DriveVersion.objects.filter(file__team=team)
    return {"files": DriveFile.objects.filter(team=team, deleted_at__isnull=True).count(),
            "products": DriveFile.objects.filter(team=team, deleted_at__isnull=True, product=True).count(),
            "versions": vs.count()}


# --- changing ----------------------------------------------------------------------------------------

def new_folder(v, parent, name):
    team = team_of(v)
    name = _clean(name, "folder name")
    if DriveFolder.objects.filter(team=team, parent=parent, name__iexact=name, deleted_at__isnull=True).exists():
        raise DriveError(f"There is already a folder “{name}” here.")
    return DriveFolder.objects.create(team=team, parent=parent, name=name, created_by=v.person)


def upload(v, folder, uploads, note="", target=None):
    """Each upload (name, content type, bytes): a new file, or a new version of the file of that
    name in that folder (a deleted one comes back), or of target (a file's own page: whatever the
    upload is called, the file keeps its name). Returns [(DriveFile, new_file)]."""
    team = team_of(v)
    if target is not None and (target.team_id != team.id or len(uploads) != 1):
        raise DriveError("Upload one file as its new version.")
    limit = conf.upload_limit()
    out = []
    for name, ctype, data in uploads:
        name = _clean(name, "file name")
        if len(data) > limit:
            raise DriveError(f"“{name}” is over {limit // (1024 * 1024)} MB.")
        f = target or DriveFile.objects.filter(team=team, folder=folder, name__iexact=name).order_by(
            F("deleted_at").asc(nulls_first=True), "-id").first()  # the one there now before a trashed namesake
        new = f is None
        now = timezone.now()
        if new:
            f = DriveFile.objects.create(team=team, folder=folder, name=name, created_by=v.person, updated_by=v.person,
                                         created_at=now, updated_at=now)
        else:
            f.deleted_at, f.updated_by, f.updated_at = None, v.person, now
            f.save(update_fields=["deleted_at", "updated_by", "updated_at"])
        DriveVersion.objects.create(file=f, filename=name, content_type=(ctype or "application/octet-stream")[:120],
                                    size=len(data), data=data, author=v.person, created_at=now, sim_at=simclock.now(),
                                    note=(note or "")[:300])
        out.append((f, new))
    return out


def rename(v, obj, name):
    name = _clean(name)
    siblings = (DriveFolder.objects.filter(team=obj.team, parent=obj.parent) if isinstance(obj, DriveFolder)
                else DriveFile.objects.filter(team=obj.team, folder=obj.folder))
    if siblings.filter(name__iexact=name, deleted_at__isnull=True).exclude(pk=obj.pk).exists():
        raise DriveError(f"There is already “{name}” here.")
    obj.name = name
    fields = ["name"]
    if isinstance(obj, DriveFile):
        obj.updated_by, obj.updated_at = v.person, timezone.now()
        fields += ["updated_by", "updated_at"]
    obj.save(update_fields=fields)


def move(v, f, folder):
    if folder is not None and folder.team_id != f.team_id:
        raise DriveError("That folder isn't there.")
    if DriveFile.objects.filter(team=f.team, folder=folder, name__iexact=f.name, deleted_at__isnull=True).exclude(pk=f.pk).exists():
        raise DriveError(f"There is already “{f.name}” there.")
    f.folder, f.updated_by, f.updated_at = folder, v.person, timezone.now()
    f.save(update_fields=["folder", "updated_by", "updated_at"])


def trash(v, obj, back=False):
    if back:  # never two of one name in a folder
        is_file = isinstance(obj, DriveFile)
        twins = (DriveFile.objects.filter(team=obj.team, folder=obj.folder) if is_file
                 else DriveFolder.objects.filter(team=obj.team, parent=obj.parent))
        if twins.filter(name__iexact=obj.name, deleted_at__isnull=True).exclude(pk=obj.pk).exists():
            raise DriveError(f"There is already “{obj.name}” there: rename one of them first.")
    obj.deleted_at = None if back else timezone.now()
    obj.save(update_fields=["deleted_at"])
    if back:  # the folders it is in come back with it
        up, n = (obj.folder if isinstance(obj, DriveFile) else obj.parent), 0
        while up is not None and n < 60:
            if up.deleted_at:
                up.deleted_at = None
                up.save(update_fields=["deleted_at"])
            up, n = up.parent, n + 1


def set_product(v, f, on):
    f.product = bool(on)
    f.product_at, f.product_by = (timezone.now(), v.person) if on else (None, None)
    f.save(update_fields=["product", "product_at", "product_by"])


def comment(v, f, body, team_sees=False):
    body = (body or "").strip()[:4000]
    if not body:
        raise DriveError("Write the comment first.")
    name = (v.user.get_full_name() or v.user.get_username()) if v.user else "ExCon"
    return DriveComment.objects.create(file=f, version=f.current(), user=v.user, author_name=name[:150],
                                       team_sees=bool(team_sees), body=body)


def comments(v, f):
    qs = f.comments.select_related("version")
    return list(qs if can_comment(v) else qs.filter(team_sees=True))  # "ExCon only" ones: never the desk or a trainer


def clear(team=None):
    """A team's Drive (or every team's): Start afresh, Clear mailboxes."""
    files = DriveFile.objects.all() if team is None else DriveFile.objects.filter(team=team)
    files.delete()  # with versions and comments; the blobs go with the sweep
    (DriveFolder.objects.all() if team is None else DriveFolder.objects.filter(team=team)).delete()


# --- the Files lists (ops/file_index.py) and SimexOS AI's readings (ops/ai_docs.py) -----------------------

def _file_rows(ctx, flt):
    from .file_index import file_type
    qs = (DriveVersion.objects.filter(file__deleted_at__isnull=True).select_related("file", "file__team", "author")
          .defer("data"))
    dead = dead_folders(ctx.team if ctx.who == "leader" else flt.team)
    if dead:
        qs = qs.exclude(file__folder_id__in=dead)
    if ctx.who == "leader":
        qs = qs.filter(file__team=ctx.team)
    elif flt.team:
        qs = qs.filter(file__team=flt.team)
    if not flt.test:
        qs = qs.filter(file__team__is_test=False)
    newest = dict(DriveFile.objects.filter(id__in=qs.values("file_id")).annotate(m=Max("versions__id")).values_list("id", "m"))
    for d in qs.order_by("-id")[:20000]:
        if newest.get(d.file_id) != d.id:
            continue  # the file as it is now, its older versions on its page
        f = d.file
        base = "/inbox" if ctx.who == "leader" else f"/inbox/as/{f.team_id}"
        yield {
            "group_key": ("d", f.id), "src": "d", "fid": d.id, "source": "drive", "filename": f.name,
            "content_type": d.content_type, "size": d.size, "sha": d.sha256, "type": file_type(f.name, d.content_type),
            "team_id": f.team_id, "direction": "internal", "sender": d.author.name if d.author_id else "",
            "sender_key": f"m:{d.author_id}" if d.author_id else "", "colour": "", "to": "Drive" + (" · product" if f.product else ""),
            "at": d.created_at, "sim_at": d.sim_at, "inject_id": None, "inject": "", "subject": f"Drive: {f.name}",
            "box": "Drive", "url": f"{base}/drive/f/{f.id}/", "thread": f"d:{f.id}", "desk_copy": False,
            "is_inject_doc": False}


def team_files():
    """(team id, sha256, values) of every Drive version, for SimexOS AI's document readings."""
    from .models import HAS_FILE
    rows = (DriveVersion.objects.filter(HAS_FILE, file__deleted_at__isnull=True, author__isnull=False).exclude(sha256="")
            .exclude(file__folder_id__in=dead_folders()).order_by("id").values("id", "sha256", "filename", "content_type", "size", "author_id", "file__team_id",
                                   "file__team__is_test", "created_at"))
    for d in rows:
        yield d["file__team_id"], d["sha256"], {
            "drive_version_id": d["id"], "filename": d["filename"], "content_type": d["content_type"], "size": d["size"],
            "person_id": d["author_id"], "sent_at": d["created_at"], "inject_id": None,
            "kind": "test" if d["file__team__is_test"] else "live"}


def _register():
    from . import file_index
    file_index.register(_file_rows)


_register()
