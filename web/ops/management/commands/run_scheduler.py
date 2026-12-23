"""The scheduler: overdue marking, due live injects, test-run items, role players' reminders. Runs
as its own process (the DO worker component). Safe to run alongside the web process: rows are
claimed with conditional UPDATEs (and SELECT ... FOR UPDATE SKIP LOCKED on Postgres).

The main loop does only what is quick and must be on time (MAIN_TICKS: deliveries, reminders,
notices). Everything that can be slow has a thread of its own, so it never holds up an inject:

- AI personas' answers (ops/npc.py): teams are waiting for them, so not behind the analysis
- SimexOS AI's readings (ops/ai.py): a model call can take minutes
- files (FILE_TICKS): the text of new files for search (untrusted files, read in code), files
  moved to the blob store, the sweep of blobs nothing holds
- received email the webhook missed, and recorded calls' transcripts

`--once` runs the same lists once each, in this thread. The public demo (`--demo`) has its own
loops over the sandboxes (ops/demo/worker.py)."""

import logging
import signal
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from ops import ai, blobstore, calendar, delivery, desk, file_text, inbound, messenger_desk, npc, roleplay, threads

log = logging.getLogger("simex.scheduler")
AI_IDLE_SECONDS = 15
INBOUND_SECONDS = 60
# Files moved from the database to the blob store per tick: gentle on the shared database (the
# Kenya exercise's 2,475 files take about 20 minutes); `manage.py blobs migrate` does it at once.
MIGRATE_BATCH = 20
SWEEP_SECONDS = 6 * 3600


class Blobs:
    """The blob store's housekeeping: files still in the database moved a few at a time, and
    blobs nothing holds any more deleted (a week on). once: `--once`, where both run now."""

    def __init__(self, once=False):
        self.moved_all = False  # files left in the database (BLOB_STORE switched to a store)
        self.swept = 0 if once else time.time()  # the first sweep a while after a start, not with every deploy

    def migrate(self):
        if not blobstore.enabled() or self.moved_all:
            return 0
        n, _ = blobstore.migrate(batch=MIGRATE_BATCH, limit=MIGRATE_BATCH, log=lambda m: None)
        if n:
            log.info("blob store: %s file(s) moved from the database", n)
        else:
            self.moved_all = True
            log.info("blob store: every file is in the store")
        return n

    def sweep(self):
        if not blobstore.enabled() or time.time() - self.swept <= SWEEP_SECONDS:
            return 0
        self.swept = time.time()
        n = blobstore.sweep(grace_days=7)
        if n:
            log.info("blob sweep: %s deleted", n)
        return n


# (what the log calls it, the tick). The loops below and --once run these same lists.
MAIN_TICKS = (
    ("scheduler", delivery.tick),
    ("role-play", roleplay.tick),  # role players' reminders, no-show notices
    ("desk", desk.tick),  # teams waiting too long on the persona desk: a notice
    ("messenger", messenger_desk.tick),  # SimexOS Messenger: quiet turns closed, for SimexOS AI to read
    ("calendar", calendar.tick),  # SimexOS Calendar's reminders, persona meetings nobody has
)
NPC_TICKS = (("AI persona", npc.tick),)  # honours pause and the exercise days itself (npc.tick)
AI_TICKS = (("AI", ai.tick),)


def file_ticks(once=False):
    blobs = Blobs(once)
    return (("file text", file_text.tick),  # the text of new files in SimexOS Mail, for search (ops/file_text.py)
            ("blob migrate", blobs.migrate), ("blob sweep", blobs.sweep))


def run(ticks):
    """Each tick once, each in its own try: one failing never stops the others. Returns what
    they did in all (0: nothing to do)."""
    busy = 0
    for name, fn in ticks:
        try:
            done = fn()
            busy += done if isinstance(done, int) else bool(done)
        except Exception:
            log.exception("%s tick failed", name)
    return busy


def loop(stop, ticks, idle, always=False):
    """A thread's loop over its ticks until stop: idle seconds of rest after a pass that did
    nothing (always: after every pass). No exception ends it."""
    while not stop["now"]:
        try:
            close_old_connections()
            busy = run(ticks)
        except Exception:  # the connection itself: try again after a rest
            log.exception("scheduler loop failed")
            busy = 0
        if always or not busy:
            time.sleep(idle)


def inbound_tick():
    """Received email the webhook missed, and failed fetches, without anyone pressing Sync."""
    added, _fetched = inbound.catch_up()
    if added:
        log.info("inbound catch-up: %s received email(s) the webhook missed", added)


class Command(BaseCommand):
    help = "Run the inject scheduler loop (and the AI, files and inbound threads)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run one tick and exit.")
        parser.add_argument("--no-ai", action="store_true", help="Don't run the AI analysis loop.")
        parser.add_argument("--demo", action="store_true",
                            help="The public demo: the ticks for each active sandbox (ops/demo/worker.py).")

    def handle(self, *args, **opts):
        stop = {"now": False}
        signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
        if opts["demo"]:
            if not settings.DEMO_MODE:
                raise SystemExit("--demo needs DEMO_MODE=1.")
            from ops.demo import worker
            return worker.run(stop, ai_on=not opts["no_ai"] and ai.available())
        if opts["once"]:
            run(MAIN_TICKS + file_ticks(once=True) + (() if opts["no_ai"] else NPC_TICKS + AI_TICKS))
            return
        tick = settings.TICK_SECONDS
        if not opts["no_ai"] and ai.available():
            log.info("AI loops started (provider %s)", ai.provider())
            threads.start(loop, stop, NPC_TICKS, AI_IDLE_SECONDS, name="npc")
            threads.start(loop, stop, AI_TICKS, AI_IDLE_SECONDS, name="ai")
        threads.start(loop, stop, file_ticks(), tick, True, name="files")
        threads.start(loop, stop, (("inbound catch-up", inbound_tick),), INBOUND_SECONDS, True, name="inbound")
        from ops import recordings, transcribe
        if transcribe.available():  # recorded calls and meetings: their transcripts (ops/recordings.py)
            threads.start(recordings.loop, stop, name="transcribe")
        log.info("scheduler started (tick %ss)", tick)
        loop(stop, MAIN_TICKS, tick, always=True)
