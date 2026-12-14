"""SimexOS AI's limits in the public demo (web/docs/DEMO_PLAN.md §6), read by ai.refused(purpose),
the one check every model call goes through:

1. per sandbox, settings.DEMO_AI_CALLS model calls in all (each sandbox has its own AiCall
   table: a plain count), the last NPC_RESERVE kept for the AI personas' answers, so a visitor
   who spends everything on the Assistant still sees the personas answer;
2. per sandbox per purpose (CAPS), so one feature can't eat the rest;
3. per day, settings.DEMO_AI_DAILY_USD (conf ai_daily_usd is held at it, ops/demo/guard.py),
   for now per database; the whole instance's, across sandboxes, comes with the registry.

The seed's own readings are frozen (ops/demo/frozen.py): no AiCall, so a visitor starts at 0."""

from django.conf import settings

# Purposes (AiCall.purpose) that share a cap, and the caps.
GROUPS = {"assistant": ("assistant",), "chat": ("chat",), "suggest": ("suggest", "suggest_tl")}
CAPS = {"assistant": 10, "chat": 10, "suggest": 10}
NPC = {"npc"}  # the AI personas' answers
NPC_RESERVE = 10

USED = "This demo's AI answers are used up: start over to get more."
RESTING = ("SimexOS AI is resting for today (the demo's daily limit). The personas are back with the persona desk: "
           "you can still answer as them.")


def group_of(purpose):
    return next((g for g, ps in GROUPS.items() if purpose in ps), "")


def used(purposes=None):
    from ..models import AiCall
    qs = AiCall.objects.all()
    return (qs.filter(purpose__in=purposes) if purposes else qs).count()


def left():
    """Model calls left in this sandbox."""
    return max(0, settings.DEMO_AI_CALLS - used())


def check(purpose):
    """Why the demo refuses a model call for purpose now ("" if it doesn't)."""
    n, total = used(), settings.DEMO_AI_CALLS
    if n >= total or (purpose not in NPC and n >= total - NPC_RESERVE):
        return USED
    g = group_of(purpose)
    if g and used(GROUPS[g]) >= CAPS[g]:
        return USED
    return ""
