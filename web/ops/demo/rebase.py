"""Moving a whole exercise in time (web/docs/DEMO_PLAN.md §3): the demo's seed is written around
T0, the moment its template was built; a sandbox claimed at T is moved by T - T0, so its
history always reads "earlier today" and its scheduled injects fall due in the next minutes.
The screenshots (§12) move a seed to a fixed moment the same way.

Every DateTimeField of every model moves (found through the app registry, so a new model or
field is covered without anyone listing it), the exercise days' dates, and the Settings that
hold real times (SETTINGS). Scenario time (Mail.sim_at, Inject.scenario_dt, the clock's
sim_anchor) is not real time and stays: the clock's real anchor moves, so the scenario goes on
from where the seed left it."""

import json
from datetime import date, datetime, timedelta

from django.apps import apps
from django.db import models, transaction
from django.db.models import F

# conf keys holding real times, and how: "iso" a datetime, "days" rp_days ({weekday: date}).
SETTINGS = {"sim_anchor_real": "iso", "reset_at": "iso", "scheduler_tick": "iso", "rp_days": "days",
            "demo_seed_t0": "iso"}  # the seed's T0 (ops/demo/frozen.py): the claim, once moved
# conf keys that look like times but aren't real ones (tests/test_demo.py checks every
# time-like key of conf.DEFAULTS is in one of the two).
NOT_REAL = {"sim_anchor", "sim_enabled", "sim_rate", "sim_follow", "sim_pause_closed", "days_enabled",
            "grace_minutes", "desk_wait_minutes", "pace_window", "cal_lead", "chat_edit_minutes", "rp_lead",
            "assistant_daily", "assistant_daily_usd", "ai_daily_usd"}


# DateTimeFields that hold scenario time (the simulation clock's), not real time: they stay, as
# the docstring says, or every mail of the seed would read a day later for each day since the
# template was built.
SCENARIO_FIELDS = {"sim_at"}


def date_models():
    """(model, [DateTimeField names], [DateField names that are real days]) for every model."""
    out = []
    for model in apps.get_models():
        if model._meta.proxy or not model._meta.managed:
            continue
        dts = [f.name for f in model._meta.concrete_fields
               if isinstance(f, models.DateTimeField) and f.name not in SCENARIO_FIELDS]
        days = [f.name for f in model._meta.concrete_fields
                if isinstance(f, models.DateField) and not isinstance(f, models.DateTimeField)]
        if dts or days:
            out.append((model, dts, days))
    return out


def _shift_setting(kind, value, delta, days):
    if not value:
        return value
    if kind == "iso":
        try:
            return (datetime.fromisoformat(value) + delta).isoformat()
        except ValueError:
            return value
    if kind == "days":
        try:
            d = json.loads(value)
        except ValueError:
            return value
        out = {}
        for v in (d or {}).values():
            try:
                new = date.fromisoformat(v) + days
            except (TypeError, ValueError):
                continue
            out[new.strftime("%A").lower()] = new.isoformat()  # the day names follow the dates
        return json.dumps(out)
    return value


@transaction.atomic
def shift(delta, days=None):
    """Move every real time by delta (a timedelta), and the exercise days' dates by days (whole
    days; default: delta rounded). Returns the number of rows touched."""
    from .. import reqcache
    from ..models import Setting
    n = 0
    whole_days = timedelta(days=round(delta.total_seconds() / 86400) if days is None else days)
    for model, dts, day_fields in date_models():
        if model is Setting:
            continue
        if dts:  # a NULL stays NULL
            n += model._base_manager.update(**{f: F(f) + delta for f in dts})
        for f in day_fields if whole_days else ():
            # one row at a time, the far end first: a unique date (ExerciseDay) never meets the next
            qs = model._base_manager.exclude(**{f"{f}__isnull": True}).order_by(f if whole_days.days < 0 else f"-{f}")
            for pk in qs.values_list("pk", flat=True):
                model._base_manager.filter(pk=pk).update(**{f: F(f) + whole_days})
    for key, kind in SETTINGS.items():
        s = Setting.objects.filter(key=key).first()
        if s and s.value:
            new = _shift_setting(kind, s.value, delta, whole_days)
            if new != s.value:
                Setting.objects.filter(key=key).update(value=new)
    reqcache.clear()
    return n


def to(moment, t0):
    """Move an exercise built around t0 so that t0 becomes moment; the exercise days move by
    as many calendar days (exercise timezone) as t0 does."""
    from django.utils import timezone
    return shift(moment - t0, (timezone.localdate(moment) - timezone.localdate(t0)).days)
