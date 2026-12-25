"""SimexOS AI's limits in the public demo (web/docs/DEMO_PLAN.md §6), read by ai.refused(purpose),
the one check every model call goes through:

1. per sandbox, settings.DEMO_AI_CALLS model calls in all (each sandbox has its own AiCall
   table: a plain count), the last NPC_RESERVE kept for the AI personas' answers, so a visitor
   who spends everything on the Assistant still sees the personas answer;
2. per sandbox per purpose (CAPS), so one feature can't eat the rest;
3. per day, settings.DEMO_AI_DAILY_USD for the whole instance: every AiCall's cost is added to
   the registry's demo_spend (with sandboxes, on Postgres); on SQLite, this database's spending
   (conf ai_daily_usd is held at the same value, ops/demo/guard.py).

The seed's own readings are frozen (ops/demo/frozen.py): no AiCall, so a visitor starts at 0."""

from django.conf import settings

# Purposes (AiCall.purpose) that share a cap, and the caps.
GROUPS = {"assistant": ("assistant",), "chat": ("chat",), "suggest": ("suggest", "suggest_tl")}
# In model calls: an answer that looks things up is up to DEMO_TOOL_TURNS calls, so these are about
# five questions each (ten calls ended the Assistant at its second or third question).
CAPS = {"assistant": 20, "chat": 20, "suggest": 20}
# What SimexOS AI reads by itself (each reply, grade, inject, document...): never out of the
# visitor's "AI answers left", which is what they ask for; it has a budget of its own.
BACKGROUND = ("reply", "grade", "inject", "document", "review", "memory", "desk", "recording")
BACKGROUND_CALLS = 60
NPC = {"npc"}  # the AI personas' answers
NPC_RESERVE = 10

USED = "This demo's AI answers are used up: start over to get more."
RESTING = ("SimexOS AI is resting for today (the demo's daily limit). The personas are back with the persona desk: "
           "you can still answer as them.")


def group_of(purpose):
    return next((g for g, ps in GROUPS.items() if purpose in ps), "")


def used(purposes=None):
    """Model calls made in this sandbox: for purposes, else every one the visitor asked for
    (BACKGROUND readings are counted apart)."""
    from ..models import AiCall
    qs = AiCall.objects.all()
    return (qs.filter(purpose__in=purposes) if purposes else qs.exclude(purpose__in=BACKGROUND)).count()


def left():
    """Model calls left in this sandbox."""
    return max(0, settings.DEMO_AI_CALLS - used())


def check(purpose, extra=0):
    """Why the demo refuses a model call for purpose now ("" if it doesn't). extra: calls of this
    sandbox on their way, not yet counted (ai._demo_guarded)."""
    if purpose in BACKGROUND:
        return USED if used(BACKGROUND) + extra >= BACKGROUND_CALLS else ""
    n, total = used() + extra, settings.DEMO_AI_CALLS
    if n >= total or (purpose not in NPC and n >= total - NPC_RESERVE):
        return USED
    g = group_of(purpose)
    if g and used(GROUPS[g]) >= CAPS[g]:
        return USED
    return ""


def daily_spent():
    """SimexOS AI's spending today, every sandbox together (this database's on SQLite)."""
    from django.db import connection
    from django.utils import timezone
    from .. import ai
    if connection.vendor == "postgresql":
        from . import registry
        try:
            return registry.spent(timezone.localdate())
        except Exception:  # no registry (a single exercise on Postgres with DEMO_MODE)
            return ai.spent_today()
    return ai.spent_today()


def resting():
    return daily_spent() >= settings.DEMO_AI_DAILY_USD


def _counted(sender, instance, created, **kwargs):
    """Every model call's cost into the instance's daily total and the sandbox's figures."""
    from django.db import connection
    from . import current, registry
    if not created or not settings.DEMO_MODE or connection.vendor != "postgresql" or not current.get():
        return
    from django.utils import timezone
    try:
        registry.add_spend(timezone.localdate(), float(instance.cost_usd or 0), current.get())
    except Exception:
        pass  # the figures are the operator's; never fail the call for them


def connect():
    from django.db.models.signals import post_save
    from ..models import AiCall
    post_save.connect(_counted, sender=AiCall, dispatch_uid="demo-ai-spend")
