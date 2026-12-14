"""The seed's clock (ops/demo/seed.py): every step of the story happens at its own time, so the
app's own code stamps what it makes as it would have then.

The app reads the time only through django.utils.timezone.now() (looked up on the module at
each call), and models' `default=timezone.now` (the function itself, captured when the class
was made): both are pointed at this clock while it runs."""

from contextlib import contextmanager
from datetime import timedelta

from django.apps import apps
from django.utils import timezone

_real_now = timezone.now


class Clock:
    def __init__(self, t0):
        self.t0 = t0
        self.at = t0

    def now(self):
        return self.at

    def set(self, minutes):
        """Move to t0 + minutes (negative: before the template was built)."""
        self.at = self.t0 + timedelta(minutes=minutes)
        return self.at

    def real(self, minutes):
        return self.t0 + timedelta(minutes=minutes)


def _set_default(f, fn):
    f.default = fn
    f.__dict__.pop("_get_default", None)  # Django caches the field's default callable


@contextmanager
def running(clock):
    swapped = []
    for model in apps.get_models():
        for f in model._meta.concrete_fields:
            if getattr(f, "default", None) is _real_now:
                _set_default(f, clock.now)
                swapped.append(f)
    timezone.now = clock.now
    try:
        yield clock
    finally:
        timezone.now = _real_now
        for f in swapped:
            _set_default(f, _real_now)


def freeze_from_env():
    """The screenshots' server (ops/demo/screenshots.py): with DEMO_MODE and SIMEX_SHOT_NOW (an ISO
    time) the app's clock stands still there, so "12 min ago", the simulation clock and the
    calendar's today are the same on every run. Never set elsewhere."""
    import os
    from datetime import datetime
    from django.conf import settings
    at = os.environ.get("SIMEX_SHOT_NOW")
    if not (settings.DEMO_MODE and at):
        return
    fixed = Clock(datetime.fromisoformat(at))
    timezone.now = fixed.now
    for model in apps.get_models():
        for f in model._meta.concrete_fields:
            if getattr(f, "default", None) is _real_now:
                _set_default(f, fixed.now)
