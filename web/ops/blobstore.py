"""Where files' bytes live (models.Blob, models.FileContent): each file once, by its sha256, in

- "s3": a private DO Spaces bucket (S3-compatible; SPACES_KEY, SPACES_SECRET, SPACES_BUCKET,
  SPACES_REGION, optional SPACES_ENDPOINT), production;
- "local": a directory (BLOB_ROOT), for development and the tests;
- "db": nowhere new: files stay in each row's data, as before (the default until a store is set).

settings.BLOB_STORE chooses. Rows already holding data keep working whatever the store
(content() reads either); `manage.py blobs migrate` moves them into the store, `blobs sweep`
deletes blobs no row holds any more (after a grace period, so a backup taken just before can
still be restored), `blobs verify` checks every blob is there with its hash. Every read goes
through the views' own checks: the bucket is never public."""

import hashlib
import os
import tempfile
from pathlib import Path

from django.conf import settings

def prefix():
    """This instance's folder in the store (settings.BLOB_PREFIX, default "blobs"): instances
    sharing a bucket never see, nor sweep, each other's files."""
    return getattr(settings, "BLOB_PREFIX", "") or "blobs"


def backend():
    return (getattr(settings, "BLOB_STORE", "db") or "db").lower()


def enabled():
    return backend() in ("local", "s3")


def key_of(sha):
    return f"{prefix()}/{sha[:2]}/{sha}"


# --- the stores -----------------------------------------------------------------------------------

class LocalStore:
    def __init__(self, root):
        self.root = Path(root)

    def _path(self, key):
        return self.root / key

    def exists(self, key):
        return self._path(key).exists()

    def write(self, key, data):
        path = self._path(key)
        if path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".up-")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)  # whole or not at all

    def read(self, key):
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            return None

    def delete(self, key):
        try:
            self._path(key).unlink()
        except FileNotFoundError:
            pass

    def keys(self):
        base = self.root / prefix()
        if base.exists():
            for p in base.glob("*/*"):
                if not p.name.startswith("."):
                    yield f"{prefix()}/{p.parent.name}/{p.name}"


class S3Store:
    """DO Spaces (or any S3): private objects, server-side encrypted at rest by Spaces."""

    def __init__(self):
        import boto3
        from botocore.config import Config
        region = settings.SPACES_REGION or "fra1"
        self.bucket = settings.SPACES_BUCKET
        self.client = boto3.client(
            "s3", region_name=region, endpoint_url=settings.SPACES_ENDPOINT or f"https://{region}.digitaloceanspaces.com",
            aws_access_key_id=settings.SPACES_KEY, aws_secret_access_key=settings.SPACES_SECRET,
            # Spaces doesn't take the checksums newer botocore adds by default to every request.
            config=Config(retries={"max_attempts": 5, "mode": "standard"}, connect_timeout=5, read_timeout=60,
                          request_checksum_calculation="when_required", response_checksum_validation="when_required"))

    def exists(self, key):
        from botocore.exceptions import ClientError
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def write(self, key, data):
        if self.exists(key):
            return
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ACL="private", ContentType="application/octet-stream")

    def read(self, key):
        from botocore.exceptions import ClientError
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def keys(self):
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix() + "/"):
            for o in page.get("Contents", []):
                yield o["Key"]

    def url(self, key, filename, content_type="application/octet-stream", inline=False, seconds=300):
        """A short-lived link to the object (for a download the view has already allowed)."""
        from django.utils.http import content_disposition_header
        return self.client.generate_presigned_url("get_object", ExpiresIn=seconds, Params={
            "Bucket": self.bucket, "Key": key, "ResponseContentType": content_type,
            "ResponseContentDisposition": content_disposition_header(not inline, filename)})


_stores = {}


def store():
    """The store in use (made once per process and setting)."""
    name = backend()
    if name == "local":
        root = str(getattr(settings, "BLOB_ROOT", "") or Path(settings.BASE_DIR) / "blobs")
        key = ("local", root)
        if key not in _stores:
            _stores[key] = LocalStore(root)
        return _stores[key]
    if name == "s3":
        key = ("s3", settings.SPACES_BUCKET, settings.SPACES_REGION, settings.SPACES_ENDPOINT)
        if key not in _stores:
            _stores[key] = S3Store()
        return _stores[key]
    raise RuntimeError("No blob store: settings.BLOB_STORE is 'db'.")


# --- blobs ----------------------------------------------------------------------------------------

def put(data):
    """The Blob holding these bytes: written to the store first (a row never points at nothing),
    once per sha256."""
    from .models import Blob
    data = bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    blob = Blob.objects.filter(sha256=sha).first()
    if blob is not None and store().exists(key_of(sha)):
        return blob
    store().write(key_of(sha), data)
    if blob is None:
        blob, _ = Blob.objects.get_or_create(sha256=sha, defaults={"size": len(data)})
    return blob


def read(blob):
    if blob is None or not enabled():
        return None if blob is None else _read_any(blob)
    return store().read(key_of(blob.sha256))


def _read_any(blob):
    """A blob read while BLOB_STORE is "db" (switched back): from wherever it can be found."""
    for name in ("s3", "local"):
        try:
            if name == "s3" and not getattr(settings, "SPACES_BUCKET", ""):
                continue
            s = S3Store() if name == "s3" else LocalStore(getattr(settings, "BLOB_ROOT", "") or Path(settings.BASE_DIR) / "blobs")
            data = s.read(key_of(blob.sha256))
            if data is not None:
                return data
        except Exception:  # noqa: BLE001 - not configured there
            continue
    return None


def write_raw(sha, data):
    """A restored blob's bytes (backup.restore), checked against their name."""
    data = bytes(data)
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f"Blob {sha[:12]}: its bytes don't match its hash.")
    store().write(key_of(sha), data)


def file_models():
    from . import models as m
    return [m.Attachment, m.MessageAttachment, m.MailAttachment, m.ResponseAttachment, m.RolePlayFile, m.PostAttachment, m.WebFile, m.DriveVersion, m.AssistantFile, m.Recording]


def referenced():
    """The ids of every blob some row holds."""
    ids = set()
    for model in file_models():
        ids.update(model.objects.filter(blob__isnull=False).values_list("blob_id", flat=True))
    return ids


def holder(obj):
    """The row whose blob holds obj's bytes: itself, or the inject document it links to."""
    if obj is None:
        return None
    if getattr(obj, "blob_id", None):
        return obj
    linked = getattr(obj, "attachment", None)
    return linked if linked is not None and linked.blob_id else None


def redirect(request, obj, filename):
    """A download the view has already allowed, straight from Spaces: a link valid for a few
    minutes (settings.BLOB_REDIRECT, store s3), so the web workers don't carry the bytes. None
    when the bytes should come from here: the setting off, not in Spaces, a picture shown in the
    page (its own headers), or the offline copy saving it (sw.js, X-Simex-Prefetch: it needs the
    bytes from this site)."""
    from django.http import HttpResponseRedirect
    if not getattr(settings, "BLOB_REDIRECT", False) or backend() != "s3":
        return None
    if request.GET.get("inline") or request.headers.get("X-Simex-Prefetch"):
        return None
    h = holder(obj)
    if h is None:
        return None
    resp = HttpResponseRedirect(store().url(key_of(h.blob.sha256), filename))
    resp["Cache-Control"] = "no-store"
    return resp


# --- maintenance (manage.py blobs) -------------------------------------------------------------------

def migrate(batch=50, limit=None, log=print):
    """Every row still holding its bytes in data: into the store, data emptied. Resumable (a row
    is moved in its own small transaction), and checked: the bytes read back match the hash."""
    from django.db import transaction
    if not enabled():
        raise RuntimeError("Set BLOB_STORE to s3 or local first.")
    moved, skipped = 0, 0
    for model in file_models():
        bad = []  # rows whose copy didn't match: left in the database, not tried again in this run
        while True:
            pks = list(model.objects.filter(data__isnull=False).exclude(pk__in=bad).order_by("pk")
                       .values_list("pk", flat=True)[:batch])
            if not pks:
                break
            for pk in pks:
                with transaction.atomic():
                    row = model.objects.select_for_update().filter(pk=pk).first()
                    if row is None or row.data is None:
                        continue
                    raw = bytes(row.data)
                    blob = put(raw)
                    if store().read(key_of(blob.sha256)) != raw:
                        skipped += 1
                        bad.append(pk)
                        log(f"{model.__name__} {pk}: the copy in the store doesn't match; left in the database")
                        continue
                    fields = {"blob": blob, "data": None}
                    if hasattr(row, "sha256"):
                        fields["sha256"] = blob.sha256
                    model.objects.filter(pk=pk).update(**fields)
                    moved += 1
                if limit and moved + skipped >= limit:
                    return moved, skipped
            log(f"{model.__name__}: {moved} moved so far")
    return moved, skipped


def sweep(grace_days=7, dry_run=False):
    """Blobs no row holds, older than grace_days: deleted, row and bytes. One at a time, the row
    first: a row that took the blob since the list was made (the same file uploaded again) keeps
    it (PROTECT refuses the delete), and its bytes are only removed once the row is gone."""
    from datetime import timedelta

    from django.db import transaction
    from django.db.models import ProtectedError
    from django.utils import timezone

    from .models import Blob
    held = referenced()
    old = Blob.objects.filter(created_at__lt=timezone.now() - timedelta(days=grace_days)).exclude(id__in=held)
    gone = list(old.values_list("id", "sha256"))
    if dry_run:
        return len(gone)
    n = 0
    for pk, sha in gone:
        try:
            with transaction.atomic():
                Blob.objects.filter(pk=pk).delete()
        except ProtectedError:
            continue  # in use again
        if enabled() and not Blob.objects.filter(sha256=sha).exists():  # not put again meanwhile
            store().delete(key_of(sha))
        n += 1
    return n


def verify(log=print):
    """Every blob in the store, its bytes matching its hash. Returns (ok, missing, bad)."""
    from .models import Blob
    ok = missing = bad = 0
    for blob in Blob.objects.order_by("id").iterator():
        data = store().read(key_of(blob.sha256))
        if data is None:
            missing += 1
            log(f"missing: {blob.sha256}")
        elif hashlib.sha256(data).hexdigest() != blob.sha256:
            bad += 1
            log(f"corrupt: {blob.sha256}")
        else:
            ok += 1
    return ok, missing, bad
