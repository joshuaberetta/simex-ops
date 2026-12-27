"""The demo bar's content (templates/ops/demo/_bar.html, context `demo_bar` from ops.context.demo):
who you are, time and AI answers left, the tour ticked from what is already recorded."""

from django.conf import settings
from django.db import connection
from django.utils import timezone


def _t0():
    """The start of the visitor's demo: the seed's T0, moved to the claim (rebase)."""
    from datetime import datetime
    from .. import conf
    from .frozen import T0_KEY
    try:
        return datetime.fromisoformat(conf.get(T0_KEY))
    except (TypeError, ValueError):
        return timezone.now()


def tour(t0):
    from ..models import AssistantTurn, ExerciseReport, LoginEvent, Message, Post, Response
    member = Response.objects.filter(team__code="a", received_at__gte=t0).exists()
    persona = (Message.objects.filter(npc=True, created_at__gte=t0).exists()
               or Post.objects.filter(created_at__gte=t0, persona__gt="").exists())
    desk = Message.objects.filter(author__role="desk", created_at__gte=t0).exists()
    leader = LoginEvent.objects.filter(username="demo-a-tl", kind="signin", at__gte=t0).exists()
    from django.contrib.auth import get_user_model
    excon = (get_user_model().objects.filter(username="demo-excon", last_login__gte=t0).exists()  # looked around as ExCon
             or ExerciseReport.objects.filter(created_at__gte=t0).exclude(user="seed").exists())  # not the story's own
    assistant = AssistantTurn.objects.filter(created_at__gte=t0).exclude(saved=[]).exists()
    return [("As a team member: reply to the newest message from a persona.", member),
            ("Wait for the persona's answer, or chat with a persona in Messenger.", persona),
            ("As the persona desk: answer a team yourself, as a persona.", desk),
            ("As the team leader: read the team's inbox with SimexOS AI's reading.", leader),
            ("As ExCon: open the Network, the Dashboard and the reports.", excon),
            ("Ask the Assistant for a situation report and save it to the Drive.", assistant)]


def context(request):
    from . import limits
    from .views import ROLES
    user = request.user
    role = next((k for k, _l, u, *_ in ROLES if u == user.username), "")
    out = {"role": role, "roles": [(k, label) for k, label, *_ in ROLES], "ai_left": limits.left(),
           "resting": limits.resting(), "tour": tour(_t0()), "minutes_left": None, "sandboxes": False}
    sid = getattr(request, "demo_sandbox", None)
    if sid and connection.vendor == "postgresql":
        from . import registry
        row = registry.get(sid)
        if row and row["expires_at"]:
            out["minutes_left"] = max(0, int((row["expires_at"] - timezone.now()).total_seconds() // 60))
        out["sandboxes"] = True
    out["public"] = settings.PUBLIC_URL.rstrip("/")
    return out
