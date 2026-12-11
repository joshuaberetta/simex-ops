"""The public demo (web/docs/DEMO_PLAN.md): on a deployment of its own with DEMO_MODE=1, each
visitor gets a private sandbox of a made-up exercise, a Postgres schema of its own (sbx_<id>).

`current` is the sandbox the code running now belongs to (None: no sandbox, as always outside
the demo). The web's middleware sets it per request; ops/threads.py carries it into threads; the
scheduler sets it per sandbox. With it set, the database connection's search_path is that
sandbox's schema, so every query of the app reads and writes only that sandbox.

Off (DEMO_MODE=0, production and the tests' defaults) nothing here touches the connection."""

import re
from contextlib import contextmanager
from contextvars import ContextVar

from django.conf import settings

current = ContextVar("simex_demo_sandbox", default=None)

SCHEMA_PREFIX = "sbx_"
_ID = re.compile(r"^[a-z0-9]{8,32}$")


def schema(sid):
    """The schema of sandbox sid (ids are lower-case letters and digits: never quoted wrong)."""
    if not _ID.match(sid or ""):
        raise ValueError(f"not a sandbox id: {sid!r}")
    return SCHEMA_PREFIX + sid


def active():
    return bool(settings.DEMO_MODE)


def apply(connection=None):
    """Point the connection's search_path at the current sandbox (public with none, which holds
    no Django tables: a query that slips through fails instead of reading another sandbox). Only
    with DEMO_MODE on Postgres; a connection not open yet gets it when it opens (connect())."""
    if not active():
        return
    from django.db import connection as default
    conn = connection or default
    if conn.vendor != "postgresql" or conn.connection is None:
        return
    sid = current.get()
    with conn.cursor() as c:
        c.execute(f"SET search_path TO {schema(sid)}" if sid else "SET search_path TO public")


@contextmanager
def use(sid):
    """Run the block in sandbox sid (None: none), then put back what was current."""
    token = current.set(sid)
    apply()
    try:
        yield
    finally:
        current.reset(token)
        apply()


def _on_connect(sender, connection, **kwargs):
    if active() and connection.vendor == "postgresql":
        sid = current.get()
        with connection.cursor() as c:
            c.execute(f"SET search_path TO {schema(sid)}" if sid else "SET search_path TO public")


def connect():
    """A connection opened mid-request or in a thread starts in the current sandbox (apps.ready)."""
    from django.db.backends.signals import connection_created
    connection_created.connect(_on_connect, dispatch_uid="simex-demo-search-path")
