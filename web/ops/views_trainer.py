"""A team trainer's page in SimexOS Mail (/inbox/trainer/, ops/trainers.py): the day's meetings and
attendance, the learning activities and products, feedback, and messages to the team or ExCon.
Every view @trainer_required, for the trainer's own team only. ExCon's overview of the trainers
and attendance is /learning/trainers/ (@excon_required)."""
from datetime import date, timedelta

from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import cards, learning, push, roleplay, signin, trainers, recordings
from .access import excon_required, trainer_required
from .models import Attendance, CalendarEvent, LearningActivity, LearningFeedback, LearningObjective, Person, RolePlaySlot, audit


def _day(request):
    try:
        return date.fromisoformat(request.GET.get("day") or "")
    except ValueError:
        return timezone.localdate()


@trainer_required
def home(request):
    me = request.trainer
    team = me.team
    day = _day(request)
    rows = learning.team_view(team)
    fb = list(LearningFeedback.objects.filter(team=team).select_related("activity", "objective", "person")[:30])
    for f in fb:
        f.rating_name = learning.RATING_NAMES.get(f.rating, "")
    return render(request, "ops/trainer/home.html", {
        "me": me, "team": team, "day": day, "prev": day - timedelta(days=1), "next": day + timedelta(days=1),
        "today": timezone.localdate(), "meetings": trainers.meetings(team, day), "statuses": trainers.STATUSES,
        "activities": rows, "ratings": learning.RATINGS, "objectives": LearningObjective.objects.filter(active=True),
        "members": Person.objects.participants().filter(team=team, active=True), "feedback": fb,
        "root": f"/inbox/as/{team.id}", "vapid": push.public_key(),
        "app_url": signin.path(request.user) + "?app=1" if signin.can_use(request.user) else "",
        "attendance": trainers.attendance_figures(team), "recording_on": recordings.enabled(),
        "plays_roles": roleplay.has_role_plays(me), "cards": cards.deck(team)})


@trainer_required
@require_POST
def attend(request):
    team = request.trainer.team
    P = request.POST
    ev = sl = None
    if P.get("event"):
        ev = get_object_or_404(CalendarEvent.objects.filter(attendees__team=team).distinct(), pk=P["event"])
    elif P.get("slot"):
        sl = get_object_or_404(RolePlaySlot, pk=P["slot"])
        if sl.teams.exists() and not sl.teams.filter(pk=team.id).exists():
            raise Http404
    else:
        return redirect("/inbox/trainer/")
    try:
        trainers.mark(team, request.user, P.get("status"), event=ev, slot=sl, note=P.get("note", ""))
    except ValueError as e:
        messages.error(request, str(e))
    audit("attendance", f"{team.name} {P.get('status')}", request.user.get_username())
    nxt = P.get("next") or ""
    return redirect(nxt if nxt.startswith("/inbox/trainer/") else "/inbox/trainer/")  # never off the site


@trainer_required
@require_POST
def feedback(request):
    team = request.trainer.team
    P = request.POST
    a = LearningActivity.objects.filter(pk=P.get("activity") or 0).first()
    o = LearningObjective.objects.filter(pk=P.get("objective") or 0).first()
    person = Person.objects.participants().filter(team=team, pk=P.get("person") or 0).first()
    try:
        learning.add_feedback(team, request.user, P.get("rating"), P.get("comment"), activity=a, objective=o, person=person)
        messages.success(request, "Feedback saved.")
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("/inbox/trainer/#feedback")


@trainer_required
@require_POST
def message(request):
    me = request.trainer
    try:
        if request.POST.get("to") == "excon":
            trainers.message_excon(me, request.POST.get("body"))
            messages.success(request, "Sent to ExCon (their notifications).")
        else:
            trainers.message_team(me, request.POST.get("subject"), request.POST.get("body"))
            messages.success(request, f"Sent to {me.team.name}: in their inbox.")
        audit("trainer_message", request.POST.get("to") or "team", request.user.get_username())
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("/inbox/trainer/#message")


@trainer_required
@require_POST
def card(request):
    """The trainer hands a challenge card to their team (op use: way sent | paper), or marks one
    used (op mark: answered, hotwash)."""
    from . import cards
    from .models import CardUse, ChallengeCard
    me, P = request.trainer, request.POST
    c = get_object_or_404(ChallengeCard, pk=P.get("card"), active=True)
    try:
        if P.get("op") == "mark":
            u = get_object_or_404(CardUse, card=c, team=me.team)
            cards.mark(u, answered=P.get("answered") == "1", hotwash=P.get("hotwash") == "1")
            messages.success(request, f"{c.code}: saved.")
        else:
            cards.use(c, me.team, P.get("way", "sent"), me)
            messages.success(request, f"{c.code} {'sent to' if P.get('way', 'sent') == 'sent' else 'handed out on paper to'} {me.team.name}.")
        audit(f"card_{P.get('op') or 'use'}", f"{c.code} {me.team.name}", request.user.get_username())
    except cards.CardError as e:
        messages.error(request, str(e))
    return redirect("/inbox/trainer/#cards")


@excon_required
def overview(request):
    """ExCon: every team's trainer and the attendance they marked, missed ones first."""
    people = Person.objects.filter(role="trainer").select_related("team", "user").order_by("team__sort", "team__name")
    marks = Attendance.objects.select_related("team", "event", "slot__play").order_by("-at")[:300]
    missed = [a for a in marks if a.status == "missed"]
    return render(request, "ops/trainers.html", {"tab": "learning", "trainers": people, "marks": marks, "missed": missed,
                                                  "names": dict(trainers.STATUSES)})
