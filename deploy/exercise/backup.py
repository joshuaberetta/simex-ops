"""A backup of the exercise's database (deploy/exercise/RUNBOOK.md): pg_dump (custom format, files
included as BLOB_STORE=db keeps them in the database) streamed straight to the Spaces bucket as
backups/<instance>-<UTC time>.dump, nothing written on the droplet; then all but the newest KEEP
removed. Run by cron in the app's image: docker compose run --rm -T backup

Restore: download one, then
  docker compose exec -T postgres pg_restore -U simex -d simex --clean --if-exists < file.dump
"""

import datetime
import os
import subprocess
import sys

import boto3

KEEP = int(os.environ.get("BACKUP_KEEP", "120"))  # every 4 hours: 20 days


def main():
    bucket = os.environ["BACKUP_BUCKET"]
    name = os.environ.get("BACKUP_NAME", "exercise")
    region = os.environ.get("SPACES_REGION", "fra1")
    s3 = boto3.client("s3", region_name=region, endpoint_url=f"https://{region}.digitaloceanspaces.com",
                      aws_access_key_id=os.environ["BACKUP_KEY"],
                      aws_secret_access_key=os.environ["BACKUP_SECRET"])
    key = f"backups/{name}-{datetime.datetime.now(datetime.UTC):%Y%m%d-%H%M%S}.dump"
    dump = subprocess.Popen(["pg_dump", "--format=custom", "--no-owner", os.environ["DATABASE_URL"]],
                            stdout=subprocess.PIPE)
    s3.upload_fileobj(dump.stdout, bucket, key)
    if dump.wait() != 0:
        s3.delete_object(Bucket=bucket, Key=key)
        sys.exit(f"pg_dump failed ({dump.returncode}): nothing kept")
    size = s3.head_object(Bucket=bucket, Key=key)["ContentLength"]
    print(f"{key}: {size / 1e6:.1f} MB")
    old = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"backups/{name}-"):
        old += [o["Key"] for o in page.get("Contents", [])]
    for k in sorted(old)[:-KEEP]:
        s3.delete_object(Bucket=bucket, Key=k)
        print(f"removed {k}")


if __name__ == "__main__":
    main()
