"""The demo's registry (web/docs/DEMO_PLAN.md §3): tables in the public schema, written in plain
SQL, never Django models (Django's tables live in each sandbox's schema, and migrate runs there).
Every name is schema-qualified (public.), as the connection's search_path is a sandbox's.

- demo_template_version: each template built (its schema, T0, complete or not)
- demo_sandbox: one row per sandbox (state building | ready | live | expired)
- demo_spend: SimexOS AI's spending per day, all sandboxes together"""

import hashlib
import secrets

from django.db import connection, transaction

TABLES = """
CREATE TABLE IF NOT EXISTS public.demo_template_version (
    version text PRIMARY KEY,
    schema text NOT NULL,
    t0 timestamptz,
    complete boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS public.demo_sandbox (
    id text PRIMARY KEY,
    secret_hash text NOT NULL DEFAULT '',
    state text NOT NULL DEFAULT 'building',
    template text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    claimed_at timestamptz,
    last_seen_at timestamptz,
    expires_at timestamptz,
    ip_hash text NOT NULL DEFAULT '',
    ai_calls integer NOT NULL DEFAULT 0,
    ai_usd numeric NOT NULL DEFAULT 0,
    bytes bigint NOT NULL DEFAULT 0,
    role text NOT NULL DEFAULT '',
    join_hash text NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS demo_sandbox_state ON public.demo_sandbox (state, created_at);
CREATE TABLE IF NOT EXISTS public.demo_spend (
    day date PRIMARY KEY,
    usd numeric NOT NULL DEFAULT 0);
"""

INIT_LOCK = 0x51DE0  # pg_advisory_xact_lock key of init()

COLUMNS = ("id", "secret_hash", "state", "template", "created_at", "claimed_at", "last_seen_at", "expires_at",
           "ip_hash", "ai_calls", "ai_usd", "bytes", "role", "join_hash")


def init():
    """Create the registry's tables if missing (manage.py demo_init; idempotent). Never migrate:
    public holds no Django tables. The web and the worker both run it at start, at the same time:
    CREATE TABLE IF NOT EXISTS isn't safe against that (a duplicate pg_type row), so one waits for
    the other on a lock."""
    with transaction.atomic(), connection.cursor() as c:
        c.execute("SELECT pg_advisory_xact_lock(%s)", [INIT_LOCK])
        c.execute(TABLES)


def new_id():
    """16 lower-case letters and digits (a schema name part, demo.schema checks it)."""
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(16))


def hash_secret(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def _rows(sql, args=()):
    with connection.cursor() as c:
        c.execute(sql, args)
        if c.description is None:
            return []
        names = [d[0] for d in c.description]
        return [dict(zip(names, r)) for r in c.fetchall()]


def _one(sql, args=()):
    rows = _rows(sql, args)
    return rows[0] if rows else None


# --- templates ----------------------------------------------------------------------------------

def template(version):
    return _one("SELECT * FROM public.demo_template_version WHERE version = %s", [version])


def current_template():
    return _one("SELECT * FROM public.demo_template_version WHERE complete ORDER BY created_at DESC LIMIT 1")


def templates():
    return _rows("SELECT * FROM public.demo_template_version ORDER BY created_at")


def start_template(version, schema):
    _rows("INSERT INTO public.demo_template_version (version, schema) VALUES (%s, %s) "
          "ON CONFLICT (version) DO UPDATE SET complete = false, created_at = now()", [version, schema])


def complete_template(version, t0):
    _rows("UPDATE public.demo_template_version SET complete = true, t0 = %s WHERE version = %s", [t0, version])


def forget_template(version):
    _rows("DELETE FROM public.demo_template_version WHERE version = %s", [version])


# --- sandboxes ----------------------------------------------------------------------------------

def add(sid, version):
    _rows("INSERT INTO public.demo_sandbox (id, template, state) VALUES (%s, %s, 'building')", [sid, version])


def get(sid):
    return _one("SELECT * FROM public.demo_sandbox WHERE id = %s", [sid])


def set_state(sid, state):
    _rows("UPDATE public.demo_sandbox SET state = %s WHERE id = %s", [state, sid])


def delete(sid):
    _rows("DELETE FROM public.demo_sandbox WHERE id = %s", [sid])


def sandboxes(state=None):
    if state:
        return _rows("SELECT * FROM public.demo_sandbox WHERE state = %s ORDER BY created_at", [state])
    return _rows("SELECT * FROM public.demo_sandbox ORDER BY created_at")


def counts():
    return {r["state"]: r["n"] for r in _rows("SELECT state, count(*) AS n FROM public.demo_sandbox GROUP BY state")}


def claim(secret, ip_hash, hours):
    """Take a ready sandbox for a visitor (two visitors never get the same one): live, its secret's
    hash kept, expiring in hours. Returns its row, or None when the pool is empty."""
    return _one("""
        UPDATE public.demo_sandbox SET state = 'live', secret_hash = %s, ip_hash = %s, claimed_at = now(),
               last_seen_at = now(), expires_at = now() + make_interval(secs => %s)
         WHERE id = (SELECT id FROM public.demo_sandbox WHERE state = 'ready'
                      AND template = (SELECT version FROM public.demo_template_version WHERE complete
                                       ORDER BY created_at DESC LIMIT 1)
                      ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
     RETURNING *""", [hash_secret(secret), ip_hash, float(hours) * 3600])


def live(sid, secret):
    """The live sandbox sid if secret is its own, else None."""
    row = get(sid)
    if not row or row["state"] != "live":
        return None
    h = hash_secret(secret)  # the computer's, and a phone's (views.join) after it
    return row if any(secrets.compare_digest(k, h) for k in row["secret_hash"].split(",") if k) else None


def seen(sid):
    _rows("UPDATE public.demo_sandbox SET last_seen_at = now() WHERE id = %s", [sid])


def claims_since(ip_hash, hours=1):
    return _one("SELECT count(*) AS n FROM public.demo_sandbox WHERE ip_hash = %s "
                "AND claimed_at > now() - make_interval(secs => %s)", [ip_hash, hours * 3600])["n"]


def expired(idle_minutes):
    """Live sandboxes past their time or unused for idle_minutes, and any left expired."""
    return _rows("""SELECT * FROM public.demo_sandbox
                     WHERE state = 'expired'
                        OR (state = 'live' AND (expires_at < now()
                            OR last_seen_at < now() - make_interval(secs => %s)))""", [idle_minutes * 60])


# --- SimexOS AI's spending, all sandboxes together ------------------------------------------------

def add_spend(day, usd, sid=None):
    _rows("INSERT INTO public.demo_spend (day, usd) VALUES (%s, %s) "
          "ON CONFLICT (day) DO UPDATE SET usd = public.demo_spend.usd + EXCLUDED.usd", [day, usd])
    if sid:
        _rows("UPDATE public.demo_sandbox SET ai_calls = ai_calls + 1, ai_usd = ai_usd + %s WHERE id = %s", [usd, sid])


def spent(day):
    row = _one("SELECT usd FROM public.demo_spend WHERE day = %s", [day])
    return float(row["usd"]) if row else 0.0
