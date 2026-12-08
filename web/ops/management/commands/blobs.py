"""Files in the blob store (ops/blobstore.py):
    python manage.py blobs status              where the files are, how many and how big
    python manage.py blobs migrate [--batch 50] [--limit N]   move files from the database to the store
    python manage.py blobs verify              check every blob is in the store with its hash
    python manage.py blobs sweep [--days 7] [--dry-run]       delete blobs no row holds any more"""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Sum
from django.db.models.functions import Length

from ops import blobstore
from ops.models import Blob


class Command(BaseCommand):
    help = "Move files to the blob store, check it, and sweep blobs nothing holds."

    def add_arguments(self, p):
        p.add_argument("action", choices=["status", "migrate", "verify", "sweep"])
        p.add_argument("--batch", type=int, default=50)
        p.add_argument("--limit", type=int, default=None)
        p.add_argument("--days", type=int, default=7, help="sweep: only blobs older than this")
        p.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **o):
        act = o["action"]
        if act == "status":
            self.stdout.write(f"Store: {blobstore.backend()}")
            for model in blobstore.file_models():
                in_db = model.objects.filter(data__isnull=False)
                size = in_db.aggregate(n=Sum(Length("data")))["n"] or 0
                self.stdout.write(f"  {model.__name__:20} {in_db.count():6} in the database ({size / 1048576:.1f} MB), "
                                  f"{model.objects.filter(blob__isnull=False).count():6} in the store")
            total = Blob.objects.aggregate(n=Sum("size"))["n"] or 0
            self.stdout.write(f"  Blobs: {Blob.objects.count()} ({total / 1048576:.1f} MB), "
                              f"{Blob.objects.exclude(id__in=blobstore.referenced()).count()} held by no row")
            return
        if not blobstore.enabled():
            raise CommandError("BLOB_STORE is 'db': set it to s3 (DO Spaces) or local first.")
        if act == "migrate":
            moved, skipped = blobstore.migrate(batch=o["batch"], limit=o["limit"], log=self.stdout.write)
            self.stdout.write(f"Moved {moved} file(s) to the store; {skipped} left in the database.")
        elif act == "verify":
            ok, missing, bad = blobstore.verify(log=self.stdout.write)
            self.stdout.write(f"{ok} fine, {missing} missing, {bad} corrupt.")
            if missing or bad:
                raise CommandError("Some blobs are missing or corrupt.")
        else:
            n = blobstore.sweep(grace_days=o["days"], dry_run=o["dry_run"])
            self.stdout.write(f"{'Would delete' if o['dry_run'] else 'Deleted'} {n} blob(s) no row holds.")
