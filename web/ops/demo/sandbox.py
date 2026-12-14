"""The demo's template and sandboxes (web/docs/DEMO_PLAN.md §3): one Postgres database, a schema per
sandbox, every table of the app in each, so the app's code doesn't change: it runs with another
search_path (ops/demo/__init__.py).

- the template (demo_tpl_<version>): migrate into a fresh schema, then the seed; never served
- a sandbox (sbx_<id>): each table copied from the template (CREATE TABLE ... LIKE ... INCLUDING
  ALL, then INSERT ... SELECT), the identity sequences moved past the copied rows and the foreign
  keys copied (NOT VALID: the rows were valid in the template), all in one transaction
- claiming one: moving the whole exercise from the template's T0 to the visitor's now (rebase)
- dropping one: DROP SCHEMA ... CASCADE, then its registry row"""

import hashlib
from pathlib import Path
import logging

from django.core.management import call_command
from django.db import connection, transaction
from django.utils import timezone

from .. import push
from . import in_schema, registry, schema, seed, use

log = logging.getLogger(__name__)


def version():
    """The template's version: every app's migrations, the seed's VERSION and its content files.
    A deploy changing any of them builds a new template (and ends the sandboxes of the old one)."""
    from django.db.migrations.loader import MigrationLoader
    h = hashlib.sha256(f"seed{seed.VERSION}".encode())
    for app, name in sorted(MigrationLoader(None, ignore_no_migrations=True).disk_migrations):
        h.update(f"{app}.{name};".encode())
    for p in sorted(seed.CONTENT.iterdir()):
        if p.is_file():
            h.update(p.name.encode() + p.read_bytes())
    here = Path(__file__).resolve().parent  # the code that builds it too: a changed seed builds anew
    for name in ("seed.py", "files.py", "frozen.py", "clock.py"):
        h.update(name.encode() + (here / name).read_bytes())
    return h.hexdigest()[:12]


def template_schema(v):
    return f"demo_tpl_{v}"


def _schemas(prefix):
    with connection.cursor() as c:
        c.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE %s", [prefix.replace("_", r"\_") + "%"])
        return [r[0] for r in c.fetchall()]


# --- the template -------------------------------------------------------------------------------

def build_template(out=print):
    """Build the current version's template unless it is there already. Returns its row."""
    registry.init()
    v = version()
    row = registry.template(v)
    if row and row["complete"]:
        return row
    name = template_schema(v)
    with connection.cursor() as c:
        c.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
        c.execute(f"CREATE SCHEMA {name}")
    registry.start_template(v, name)
    with in_schema(name):
        out(f"Template {v}: migrating {name}")
        call_command("migrate", interactive=False, verbosity=0)
        out(f"Template {v}: the seed")
        with push.quiet():  # as demo_seed builds it: ai.json's fingerprint counts RoomState's pushes
            built = seed.build(out=out)
    registry.complete_template(v, built["t0"])
    out(f"Template {v} complete: {built['counts']}; AI readings: {built['ai']}")
    return registry.template(v)


def drop_old_templates():
    """Templates no sandbox (live or in the pool) uses any more, but the current one."""
    cur = registry.current_template()
    used = {r["template"] for r in registry.sandboxes() if r["state"] in ("building", "ready", "live")}
    for t in registry.templates():
        if cur and t["version"] != cur["version"] and t["version"] not in used:
            with connection.cursor() as c:
                c.execute(f"DROP SCHEMA IF EXISTS {t['schema']} CASCADE")
            registry.forget_template(t["version"])
    known = {t["schema"] for t in registry.templates()}
    for name in _schemas("demo_tpl_"):
        if name not in known:
            with connection.cursor() as c:
                c.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")


# --- a sandbox ----------------------------------------------------------------------------------

def _copy(src, dst):
    """Every table of schema src into the new schema dst, with its rows, identities and keys."""
    with connection.cursor() as c:
        c.execute("SELECT tablename FROM pg_tables WHERE schemaname = %s ORDER BY tablename", [src])
        tables = [r[0] for r in c.fetchall()]
        c.execute(f"CREATE SCHEMA {dst}")
        for t in tables:
            c.execute(f'CREATE TABLE {dst}."{t}" (LIKE {src}."{t}" INCLUDING ALL)')
            c.execute(f'INSERT INTO {dst}."{t}" OVERRIDING SYSTEM VALUE SELECT * FROM {src}."{t}"')
        # identity columns: LIKE gives each its own sequence, starting at 1
        c.execute("""SELECT table_name, column_name FROM information_schema.columns
                      WHERE table_schema = %s AND is_identity = 'YES'""", [dst])
        for t, col in c.fetchall():
            c.execute(f"""SELECT setval(pg_get_serial_sequence('{dst}."{t}"', %s),
                                        COALESCE((SELECT max("{col}") FROM {dst}."{t}"), 0) + 1, false)""", [col])
        # foreign keys (LIKE leaves them out), as the template has them, pointing into dst
        c.execute(f"SET LOCAL search_path TO {src}")
        c.execute("""SELECT cl.relname, con.conname, pg_get_constraintdef(con.oid)
                       FROM pg_constraint con JOIN pg_class cl ON cl.oid = con.conrelid
                       JOIN pg_namespace n ON n.oid = cl.relnamespace
                      WHERE n.nspname = %s AND con.contype = 'f'""", [src])
        keys = c.fetchall()
        c.execute(f"SET LOCAL search_path TO {dst}")
        for t, name, definition in keys:
            c.execute(f'ALTER TABLE {dst}."{t}" ADD CONSTRAINT "{name}" {definition} NOT VALID')


def build(template_row=None):
    """A new sandbox copied from the current template, in the pool (state ready). Returns its id."""
    tpl = template_row or registry.current_template()
    if not tpl:
        raise RuntimeError("No demo template yet: manage.py demo_build.")
    sid = registry.new_id()
    registry.add(sid, tpl["version"])
    try:
        with transaction.atomic():
            _copy(tpl["schema"], schema(sid))
    except Exception:
        log.exception("demo sandbox %s: copy failed", sid)
        registry.delete(sid)
        raise
    registry.set_state(sid, "ready")
    return sid


def claim(secret, ip_hash, hours):
    """A sandbox for a visitor, its exercise moved to now. Returns its id or None (pool empty)."""
    from . import rebase
    row = registry.claim(secret, ip_hash, hours)
    if not row:
        return None
    tpl = registry.template(row["template"])
    with use(row["id"]):
        rebase.to(timezone.now(), tpl["t0"])
    return row["id"]


def drop(sid):
    """The sandbox and everything in it, then its registry row."""
    registry.set_state(sid, "expired")
    with connection.cursor() as c:
        c.execute(f"DROP SCHEMA IF EXISTS {schema(sid)} CASCADE")
    registry.delete(sid)


def drop_orphans():
    """sbx_ schemas with no registry row (a crash between the steps)."""
    known = {r["id"] for r in registry.sandboxes()}
    n = 0
    for name in _schemas("sbx_"):
        if name[4:] not in known:
            with connection.cursor() as c:
                c.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
            n += 1
    return n
