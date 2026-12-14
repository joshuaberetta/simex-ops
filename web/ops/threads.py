"""Every thread the app starts goes through here (the scheduler's own loops aside), so it runs in
the sandbox of the code that started it (ops/demo/: the demo's private sandboxes; outside the
demo, `current` is None and nothing changes) and closes its database connection when done.

A thread starts with no context of its own (contextvars aren't inherited) and opens its own
connection: start() captures the sandbox now and sets it, and the connection's search_path, in
the thread. For a pool of worker threads fed by a queue (push.py, inbound.py), put bound(fn) on
the queue instead, so each job runs in the sandbox that queued it.

tests/test_demo.py fails if a threading.Thread( appears anywhere else in ops/."""

import threading
from contextlib import nullcontext

from . import demo


def bound(fn, close_db=False):
    """fn, to be run later (in another thread) in the sandbox (or the template) current now."""
    sid = demo.current.get()
    tpl = demo._schema.get()  # a template being built (the seed's pushes, threads): its schema too

    def run(*args, **kwargs):
        with demo.use(sid), (demo.in_schema(tpl) if tpl else nullcontext()):
            try:
                return fn(*args, **kwargs)
            finally:
                if close_db:
                    from django.db import connection
                    connection.close()
    return run


def start(target, *args, name=None, daemon=True, close_db=True):
    """Start target(*args) in a thread of its own, in the current sandbox; returns the thread."""
    t = threading.Thread(target=bound(target, close_db=close_db), args=args, daemon=daemon, name=name)
    t.start()
    return t
