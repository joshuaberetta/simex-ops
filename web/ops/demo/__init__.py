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


# A schema other than a sandbox's, for building a template (ops/demo/template.py) only.
_schema = ContextVar("simex_demo_schema", default=None)


def search_path():
    """The schema the code running now works in: the template being built, else the current
    sandbox's, else public (which holds no Django tables: a query that slips through fails
    instead of reading another sandbox)."""
    sid = current.get()
    return _schema.get() or (schema(sid) if sid else "public")


def _set(conn):
    with conn.cursor() as c:
        c.execute(f"SET search_path TO {search_path()}")


def apply(connection=None):
    """Point the connection's search_path at search_path(). Only with DEMO_MODE on Postgres; a
    connection not open yet gets it when it opens (connect())."""
    if not active():
        return
    from django.db import connection as default
    conn = connection or default
    if conn.vendor == "postgresql" and conn.connection is not None:
        _set(conn)


@contextmanager
def use(sid):
    """Run the block in sandbox sid (None: none), then put back what was current."""
    token = current.set(sid)
    try:
        apply()
        yield
    finally:
        current.reset(token)
        apply()


@contextmanager
def in_schema(name):
    """Run the block in schema name (a template being built: demo_tpl_...)."""
    if not re.match(r"^demo_tpl_[a-z0-9]{6,32}$", name or ""):
        raise ValueError(f"not a template schema: {name!r}")
    token = _schema.set(name)
    apply()
    try:
        yield
    finally:
        _schema.reset(token)
        apply()


def _on_connect(sender, connection, **kwargs):
    if active() and connection.vendor == "postgresql":
        _set(connection)


def cache_key(key, key_prefix, version):
    """CACHES' KEY_FUNCTION in the demo: every key is the current sandbox's own."""
    return f"{key_prefix}:{version}:{current.get() or '-'}:{key}"


def offline_uid(user_id):
    """The login's key for the browser's offline copies (simex_js.uid): in the demo the sandbox's
    too, as two sandboxes have the same user ids (the service workers wipe another uid's copies)."""
    sid = current.get()
    return f"{sid}:{user_id}" if active() and sid and user_id is not None else user_id


def connect():
    """A connection opened mid-request or in a thread starts in the current sandbox (apps.ready)."""
    from django.db.backends.signals import connection_created
    connection_created.connect(_on_connect, dispatch_uid="simex-demo-search-path")
