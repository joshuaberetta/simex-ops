"""Files in the blob store (ops/blobstore.py, models.Blob / FileContent): once per sha256 however
many copies, read the same as before, moved out of the database by `blobs migrate`, kept in
backups, swept when nothing holds them."""

import json
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from ops import backup, blobstore
from ops.models import Attachment, Blob, Inject, Mail, MailAttachment, Team
from ops.tests.test_desk import FETCH, setup
from ops.tests.test_ops import deliver_now, participant

PDF = b"%PDF-1.7 sitrep " + b"x" * 2000


def test_copies_of_a_file_are_one_blob(excon):
    setup(excon)
    deliver_now("3-13")
    pa = participant("a")
    got = Mail.objects.get(team__code="a", owner=None, folder="inbox")
    from django.core.files.uploadedfile import SimpleUploadedFile
    r = pa.post("/inbox/send/", {"to": "p:donotreply", "subject": "Re: News", "body": "Our sitrep.", "in_reply_to": got.id,
                                 "files": [SimpleUploadedFile("sitrep.pdf", PDF, content_type="application/pdf")]}, headers=FETCH)
    assert r.json()["ok"]
    copies = MailAttachment.objects.filter(filename="sitrep.pdf")
    assert copies.count() >= 2  # the team's Sent, the desk's Inbox (and members' own)
    assert Blob.objects.count() == 1 and {c.blob_id for c in copies} == {Blob.objects.get().id}
    assert all(c.data is None and c.content() == PDF and c.sha256 == Blob.objects.get().sha256 for c in copies)
    sent = copies.get(mail__team__code="a", mail__owner=None, mail__folder="sent")
    assert pa.get(f"/inbox/file/{sent.id}/").content == PDF  # served as before


def test_the_database_store_still_works_and_migrate_moves_it(excon, settings):
    settings.BLOB_STORE = "db"
    inj = Inject.objects.create(mel_id="9-99", subject="x", body="y")
    a = Attachment.objects.create(inject=inj, filename="map.pdf", data=PDF, size=len(PDF))
    a.refresh_from_db()
    assert a.blob_id is None and bytes(a.data) == PDF and a.content() == PDF
    settings.BLOB_STORE = "local"
    out = StringIO()
    call_command("blobs", "migrate", stdout=out)
    a.refresh_from_db()
    assert a.data is None and a.blob_id and a.content() == PDF and "Moved 1 file" in out.getvalue()
    call_command("blobs", "verify", stdout=StringIO())
    call_command("blobs", "migrate", stdout=out)  # again: nothing left to move
    assert Blob.objects.count() == 1


def test_a_backup_carries_the_files_and_restores_them(excon, settings, tmp_path):
    inj = Inject.objects.create(mel_id="9-98", subject="x", body="y")
    Attachment.objects.create(inject=inj, filename="map.pdf", data=PDF, size=len(PDF))
    data = json.loads("".join(backup.export_stream()))
    assert [o for o in data["objects"] if o.get("blob")][0]["blob"] == Blob.objects.get().sha256
    rows_only = json.loads("".join(backup.export_stream(files=False)))
    assert not [o for o in rows_only["objects"] if o.get("blob")]
    settings.BLOB_ROOT = str(tmp_path / "elsewhere")  # a new server, an empty store
    assert Attachment.objects.get().content() is None
    counts = backup.restore(data)
    assert counts["blob files"] == 1 and Attachment.objects.get().content() == PDF


def test_sweep_deletes_only_blobs_nothing_holds_after_the_grace(excon):
    inj = Inject.objects.create(mel_id="9-97", subject="x", body="y")
    keep = Attachment.objects.create(inject=inj, filename="a.pdf", data=PDF, size=len(PDF))
    gone = Attachment.objects.create(inject=inj, filename="b.pdf", data=b"other", size=5)
    old = gone.blob
    gone.delete()
    assert blobstore.sweep(grace_days=7) == 0  # too recent: a backup taken just before may still need it
    Blob.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=8))
    Blob.objects.filter(pk=keep.blob_id).update(created_at=timezone.now() - timedelta(days=8))
    assert blobstore.sweep(grace_days=7) == 1
    assert not Blob.objects.filter(pk=old.pk).exists() and blobstore.read(keep.blob) == PDF
    assert not blobstore.store().exists(blobstore.key_of(old.sha256))


def test_forward_and_copies_keep_the_file_without_reading_it(excon):
    setup(excon)
    deliver_now("3-13")
    pa = participant("a")
    ta = Team.objects.get(code="a")
    got = Mail.objects.get(team=ta, owner=None, folder="inbox")
    MailAttachment.objects.create(mail=got, filename="brief.pdf", content_type="application/pdf", size=len(PDF), data=PDF)
    r = pa.post("/inbox/send/", {"to": "p:donotreply", "subject": "Fwd: News", "body": "FYI", "forward_of": got.id}, headers=FETCH)
    assert r.json()["ok"]
    assert Blob.objects.count() == 1
    assert all(f.content() == PDF for f in MailAttachment.objects.filter(filename="brief.pdf"))


class FakeS3:
    """The few S3 calls S3Store makes, in memory."""

    def __init__(self):
        self.objects = {}

    def head_object(self, Bucket, Key):
        from botocore.exceptions import ClientError
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {}

    def put_object(self, Bucket, Key, Body, **kw):
        assert kw.get("ACL") == "private"
        self.objects[Key] = bytes(Body)

    def get_object(self, Bucket, Key):
        from io import BytesIO

        from botocore.exceptions import ClientError
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": BytesIO(self.objects[Key])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def generate_presigned_url(self, op, ExpiresIn, Params):
        return f"https://spaces.example/{Params['Key']}?expires={ExpiresIn}"


def test_spaces_store(excon, settings, monkeypatch):
    settings.BLOB_STORE, settings.SPACES_BUCKET = "s3", "simex-test"
    fake = FakeS3()
    monkeypatch.setattr(blobstore.S3Store, "__init__", lambda self: (setattr(self, "client", fake), setattr(self, "bucket", "simex-test"))[0])
    blobstore._stores.clear()
    inj = Inject.objects.create(mel_id="9-96", subject="x", body="y")
    a = Attachment.objects.create(inject=inj, filename="map.pdf", data=PDF, size=len(PDF))
    key = blobstore.key_of(a.blob.sha256)
    assert fake.objects[key] == PDF and a.content() == PDF and key.startswith("blobs/")
    assert "expires=300" in blobstore.store().url(key, "map.pdf")
    blobstore._stores.clear()


def test_downloads_straight_from_spaces_when_asked(excon, settings, monkeypatch):
    from ops.models import Event
    setup(excon)
    deliver_now("3-13")
    pa = participant("a")
    settings.BLOB_STORE, settings.SPACES_BUCKET, settings.BLOB_REDIRECT = "s3", "simex-test", True
    fake = FakeS3()
    monkeypatch.setattr(blobstore.S3Store, "__init__", lambda self: (setattr(self, "client", fake), setattr(self, "bucket", "simex-test"))[0])
    blobstore._stores.clear()
    got = Mail.objects.get(team__code="a", owner=None, folder="inbox")
    f = MailAttachment.objects.create(mail=got, filename="sitrep.pdf", content_type="application/pdf", size=len(PDF), data=PDF)
    r = pa.get(f"/inbox/file/{f.id}/")
    assert r.status_code == 302 and r["Location"].startswith("https://spaces.example/blobs/") and r["Cache-Control"] == "no-store"
    assert Event.objects.filter(type="download").count() == 1  # still counted
    assert pa.get(f"/inbox/file/{f.id}/", HTTP_X_SIMEX_PREFETCH="1").content == PDF  # the offline copy: from here
    assert participant("b").get(f"/inbox/file/{f.id}/").status_code == 404  # the checks first, as ever
    settings.BLOB_REDIRECT = False
    assert pa.get(f"/inbox/file/{f.id}/").content == PDF
    blobstore._stores.clear()


def test_the_scheduler_moves_files_a_few_at_a_time(excon, settings):
    settings.BLOB_STORE = "db"
    inj = Inject.objects.create(mel_id="9-95", subject="x", body="y")
    for i in range(3):
        Attachment.objects.create(inject=inj, filename=f"{i}.pdf", data=PDF + bytes([i]), size=len(PDF) + 1)
    settings.BLOB_STORE = "local"
    assert blobstore.migrate(batch=2, limit=2, log=lambda m: None) == (2, 0)
    assert Attachment.objects.filter(data__isnull=False).count() == 1
    assert blobstore.migrate(batch=2, limit=2, log=lambda m: None) == (1, 0)
    assert blobstore.migrate(batch=2, limit=2, log=lambda m: None) == (0, 0)  # all moved: the scheduler stops asking


def test_instances_sharing_a_store_keep_to_their_own_folder(excon, settings):
    """Two instances on one bucket: each writes, lists and sweeps only its BLOB_PREFIX."""
    blobstore._stores.clear()
    inj = Inject.objects.create(mel_id="9-97", subject="x", body="y")
    settings.BLOB_PREFIX = "blobs-other"
    other = Attachment.objects.create(inject=inj, filename="other.pdf", data=PDF + b"other", size=1)
    other_key = blobstore.key_of(other.blob.sha256)
    assert other_key.startswith("blobs-other/") and blobstore.store().exists(other_key)
    settings.BLOB_PREFIX = "blobs"
    assert not any(k.startswith("blobs-other/") for k in blobstore.store().keys())
    # this instance forgets the file: its sweep deletes its own copy, never the other folder's
    mine = Attachment.objects.create(inject=inj, filename="mine.pdf", data=PDF + b"other", size=1)
    mine_key = blobstore.key_of(mine.blob.sha256)
    assert mine_key.startswith("blobs/") and mine_key != other_key
    Attachment.objects.all().delete()
    Blob.objects.update(created_at=timezone.now() - timedelta(days=8))
    blobstore.sweep()
    assert not blobstore.store().exists(mine_key) and blobstore.store().exists(other_key)
