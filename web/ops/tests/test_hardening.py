"""The security pass of December 2026: settings, backups, and who sees what."""

import pytest
from ops import backup, dbdump

from .conftest import *  # noqa: F401,F403


def test_a_backup_is_never_started_by_a_link(excon):
    assert excon.get("/settings/backup/").status_code == 405
    r = excon.post("/settings/backup/")
    assert r.status_code == 200 and r["Cache-Control"] == "no-store"
    assert b'action="/settings/backup/"' in excon.get("/settings/").content


def test_restore_takes_only_the_models_of_a_backup(db):
    data = {"format": backup.FORMAT, "objects": [
        {"model": "sessions.session", "pk": "x" * 32, "fields": {"session_data": "x", "expire_date": "2030-01-01T00:00:00Z"}}]}
    with pytest.raises(ValueError, match="sessions.session"):
        backup.restore(data)


def test_a_dump_leaves_the_sessions_out():
    assert "--exclude-table-data=django_session" in dbdump.command()


def test_a_signed_in_persons_pages_are_private(excon):
    assert excon.get("/injects/").headers["Cache-Control"] == "private, no-cache"


def test_scenario_site_hosts_are_not_trusted_origins(settings):
    assert not set(settings.WEB_HOSTS) & {o.split("://")[-1] for o in settings.CSRF_TRUSTED_ORIGINS}
