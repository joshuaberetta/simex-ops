import os

os.environ.setdefault("MAILER", "log")
os.environ.setdefault("RESEND_API_KEY", "")
os.environ.setdefault("RESEND_WEBHOOK_SECRET", "whsec_dGVzdC1zZWNyZXQtMTIzNDU2")

import pytest  # noqa: E402
from django.core.management import call_command  # noqa: E402


@pytest.fixture(autouse=True)
def _setup(db, settings, tmp_path):
    # Files go to the blob store (ops/blobstore.py), a directory of the test's own here.
    settings.BLOB_STORE, settings.BLOB_ROOT = "local", str(tmp_path / "blobs")
    settings.RESEND_WEBHOOK_SECRET = "whsec_dGVzdC1zZWNyZXQtMTIzNDU2"
    settings.STORAGES = {"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}
    from ops import mailer
    mailer.set_mailer(mailer.LogMailer())
    settings.AI_PROVIDER = "off"  # never call a real model (a developer's AWS profile would work)
    from ops import ai
    ai.set_client(None)
    ai.RUN_INLINE = True
    from ops import documents
    documents.RUN_INLINE = True
    call_command("seed_simex", verbosity=0)
    # Most tests exercise each inject's own channel; the global switch has its own tests.
    from ops import conf
    conf.put("channel_mode", "per_inject")
    # SimexOS AI's reading of conversations (ops/mail_notes.py) adds model calls to every AI tick:
    # off here, on in its own tests (test_mail_notes.py).
    conf.put("mail_review", "0")
    # One SimexOS app on the home screen (ops/launcher.py) is on by default: off here, so that every
    # other test also shows that switching it off leaves the apps as they were; on in
    # test_launcher.py. SIMEX_TEST_ONE_APP=1 runs the whole suite with it on.
    conf.put("one_app", os.environ.get("SIMEX_TEST_ONE_APP", "0"))
    # Who is writing (ops/answered.py) is in a file cache: the test's own directory here.
    settings.CACHES = {**settings.CACHES, "shared": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
                                                    "LOCATION": str(tmp_path / "cache")}}


@pytest.fixture
def excon(client):
    client.login(username="undac", password="nairobi2026")
    return client


# Tests written for the SQLite mode of something that works differently on Postgres (the demo
# without sandboxes, the database dump's "not on SQLite" answer): skipped when the suite is run
# with DATABASE_URL=postgres://... (the Postgres side has its own tests, e.g. test_demo_pg.py).
ON_POSTGRES = __import__("django.conf").conf.settings.DATABASES["default"]["ENGINE"].endswith("postgresql")
sqlite_only = pytest.mark.skipif(ON_POSTGRES, reason="written for SQLite; Postgres has its own tests")
