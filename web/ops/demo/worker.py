"""The demo's background work (web/docs/DEMO_PLAN.md §7): `manage.py run_scheduler --demo`.

run_scheduler assumes one exercise; here each active sandbox (live, used within
DEMO_IDLE_MINUTES) gets the same ticks in turn, in its own search_path, each in its own try so
one sandbox's error never stops the others. No email (no inbound loop), no blob migrate or sweep
(BLOB_STORE=db: a sandbox's files go with its schema).

- at start: the registry, the template for this version (built if new), the sandboxes of an
  older template dropped (a deploy that changed the migrations or the seed: their schemas can't
  be migrated in place; the start page says the demo was updated), the pool filled
- main loop, every TICK_SECONDS: delivery, role play, desk, Messenger, calendar, file text
- AI loop: AI personas first, then SimexOS AI's readings, round robin across sandboxes
- housekeeping, every minute: expire, top up the pool, drop orphans and unused templates"""

import logging
import threading
import time

from django.conf import settings
from django.db import close_old_connections, connection

from . import registry, sandbox, use

log = logging.getLogger("simex.demo")
HOUSEKEEPING_SECONDS = 60
AI_IDLE_SECONDS = 3  # AI personas' answers fall due within seconds in the demo: look often


def main_ticks():
    from .. import calendar, delivery, desk, messenger_desk, roleplay
    return (("delivery", delivery.tick), ("roleplay", roleplay.tick), ("desk", desk.tick),
            ("messenger", messenger_desk.tick), ("calendar", calendar.tick))


def active():
    """The ids of the live sandboxes someone used lately."""
    from datetime import timedelta
    from django.utils import timezone
    since = timezone.now() - timedelta(minutes=settings.DEMO_IDLE_MINUTES)
    return [r["id"] for r in registry.sandboxes("live") if r["last_seen_at"] and r["last_seen_at"] >= since]


def run_in(sid, label, fn):
    try:
        with use(sid):
            return fn() or 0
    except Exception:
        log.exception("demo sandbox %s: %s failed", sid, label)
        return 0


def main_tick():
    for sid in active():
        for label, fn in main_ticks():
            run_in(sid, label, fn)


def ai_tick(start=0):
    """One AI pass over the active sandboxes, starting at the start-th (round robin). Returns the
    model calls made."""
    from .. import ai, npc
    ids = active()
    if not ids:
        return 0
    ids = ids[start % len(ids):] + ids[:start % len(ids)]
    busy = 0
    from .. import file_text
    for sid in ids:  # the personas' answers first, for everyone: a visitor is waiting for those
        busy += run_in(sid, "AI personas", npc.tick)
    for sid in ids:
        busy += run_in(sid, "SimexOS AI", ai.tick)
        run_in(sid, "file text", file_text.tick)  # here, not with delivery: one slow file holds nobody's injects
    return busy


def outdated():
    """Drop the sandboxes of an older template (after a deploy that built a new one)."""
    cur = registry.current_template()
    n = 0
    for r in registry.sandboxes():
        if cur and r["template"] != cur["version"] and r["state"] in ("ready", "live"):
            sandbox.drop(r["id"])
            n += 1
    return n


def housekeeping():
    for r in registry.expired(settings.DEMO_IDLE_MINUTES):
        try:
            sandbox.drop(r["id"])
        except Exception:
            log.exception("demo sandbox %s: drop failed", r["id"])
    sandbox.drop_orphans()
    sandbox.drop_old_templates()
    fill_pool()


def fill_pool():
    counts = registry.counts()
    total = sum(counts.get(s, 0) for s in ("building", "ready", "live"))
    want = min(settings.DEMO_POOL - counts.get("ready", 0) - counts.get("building", 0),
               settings.DEMO_MAX_SANDBOXES - total)
    for _ in range(max(0, want)):
        try:
            sandbox.build()
        except Exception:
            log.exception("demo sandbox: build failed")
            break


def start(out=log.info):
    registry.init()
    sandbox.build_template(out=out)
    n = outdated()
    if n:
        out(f"{n} sandbox(es) of an older template dropped")
    housekeeping()


def _loop(stop, every, fn, name):
    while not stop["now"]:
        close_old_connections()
        busy = 0
        try:
            busy = fn()
        except Exception:
            log.exception("demo %s failed", name)
        time.sleep(0 if busy else every)
    connection.close()


def run(stop, ai_on=True):
    """The demo's scheduler, until stop["now"]."""
    start()
    if ai_on:
        rr = {"n": 0}

        def ai_pass():
            rr["n"] += 1
            return ai_tick(rr["n"])
        threading.Thread(target=_loop, args=(stop, AI_IDLE_SECONDS, ai_pass, "AI"), daemon=True, name="demo-ai").start()
    threading.Thread(target=_loop, args=(stop, HOUSEKEEPING_SECONDS, lambda: housekeeping() and 0, "housekeeping"),
                     daemon=True, name="demo-housekeeping").start()
    log.info("demo scheduler started (tick %ss)", settings.TICK_SECONDS)
    _loop(stop, settings.TICK_SECONDS, lambda: main_tick() and 0, "main")
