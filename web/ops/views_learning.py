"""ExCon's Learning tab (ops/learning.py, /learning/): the board of learning objectives and
activities by team, each activity's page (statuses, products, feedback), thematic areas and
their focal points, and the setup (forms, spreadsheet import and export). ExCon, and the focal
points of an area (ExCon or persona desk logins) for the board and their area's pages."""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import learning
from .access import desk_of, excon_required, is_excon
from .models import (ActivityTeam, DriveFile, ExerciseDay, Inject, LearningActivity, LearningFeedback, LearningObjective, Sender, Team,
                     ThematicArea, audit)


def _u(request):
    return request.user.get_username()


def focal_or_excon(view):
    """ExCon, or a persona desk login that is the focal point of a thematic area."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not (is_excon(request.user) or (desk_of(request.user) and learning.areas_of(request.user))):
            raise PermissionDenied("ExCon and thematic areas' focal points only.")
        return view(request, *args, **kwargs)
    wrapper.focal_only = True
    return wrapper


def _ctx(request, **kw):
    return {"tab": "learning", "my_areas": learning.areas_of(request.user), "areas": list(ThematicArea.objects.all()),
            "statuses": learning.STATUSES, "ratings": learning.RATINGS, "is_excon": is_excon(request.user), **kw}


@focal_or_excon
def board(request):
    areas = learning.areas_of(request.user)
    pick = request.GET.get("area", "")
    area = None
    if pick == "mine" and areas:
        area = areas[0]
    elif pick.isdigit():
        area = ThematicArea.objects.filter(pk=int(pick)).first()
    elif not is_excon(request.user) and areas:
        area = areas[0]
    test = request.GET.get("test") == "1"
    view = "activities" if request.GET.get("view") == "activities" else "objectives"
    b = learning.board(area, test)
    return render(request, "ops/learning/board.html", _ctx(request, b=b, area=area, test=test, view=view,
                                                          by_area=learning.by_area() if not area else None))


@focal_or_excon
def activity(request, aid):
    a = get_object_or_404(LearningActivity.objects.select_related("area", "focal", "day"), pk=aid)
    team_list = learning.teams(request.GET.get("test") == "1")
    cells = learning.status_cells([a], team_list)
    rows = []
    for t in team_list:
        fb = list(LearningFeedback.objects.filter(team=t, activity=a, person__isnull=True).select_related("drive_file"))
        for f in fb:
            f.rating_name = learning.RATING_NAMES.get(f.rating, "")
        rows.append({"team": t, "cell": cells[(a.id, t.id)], "feedback": fb,
                     "files": DriveFile.objects.filter(team=t, deleted_at__isnull=True).order_by("name")[:300]})
    from .models import ExerciseDay
    timing = {s.team_id: s for s in ActivityTeam.objects.filter(activity=a)}
    for r in rows:
        r["timing"] = timing.get(r["team"].id)
    return render(request, "ops/learning/activity.html", _ctx(request, a=a, rows=rows, due=learning._due(a),
                                                              days=ExerciseDay.objects.all()))


@focal_or_excon
@require_POST
def activity_act(request, aid):
    a = get_object_or_404(LearningActivity, pk=aid)
    team = get_object_or_404(Team, pk=request.POST.get("team"))
    op = request.POST.get("op")
    if op == "status":
        learning.set_status(a, team, request.POST.get("status", ""), request.POST.get("note"), _u(request))
        messages.success(request, f"{team.name}: saved.")
    elif op == "timing":
        from .models import ExerciseDay
        day = ExerciseDay.objects.filter(pk=request.POST.get("day") or 0).first()
        due = (request.POST.get("due") or "").strip()
        from . import simclock
        learning.set_timing(a, team, day, simclock.parse(due) if due else None, _u(request))
        messages.success(request, f"{team.name}: when it plays {a.code} saved.")
    elif op == "link":
        f = get_object_or_404(DriveFile, pk=request.POST.get("file"), team=team)
        learning.link_product(f, f"{a.id}:{request.POST.get('output', '')}")
        messages.success(request, f"“{f.name}” is {team.name}'s product for {a.code}.")
    elif op == "unlink":
        f = get_object_or_404(DriveFile, pk=request.POST.get("file"), team=team, activity=a)
        learning.link_product(f, "")
    elif op == "feedback":
        try:
            f = DriveFile.objects.filter(pk=request.POST.get("file") or 0, team=team).first()
            learning.add_feedback(team, request.user, request.POST.get("rating"), request.POST.get("comment"),
                                  activity=a, drive_file=f)
            messages.success(request, f"Feedback on {team.name} saved.")
        except ValueError as e:
            messages.error(request, str(e))
    audit(f"learning_{op}", f"{a.code} {team.name}", _u(request))
    return redirect(f"/learning/a/{a.id}/#t{team.id}")


@excon_required
def cards_page(request):
    """ExCon: the challenge cards, and which went to which team, how and when."""
    from . import cards as cd
    from .models import CardUse, ChallengeCard
    if request.method == "POST":
        P = request.POST
        c = get_object_or_404(ChallengeCard, pk=P.get("card"))
        team = get_object_or_404(Team, pk=P.get("team"))
        try:
            if P.get("op") == "mark":
                cd.mark(get_object_or_404(CardUse, card=c, team=team), answered=P.get("answered") == "1",
                        hotwash=P.get("hotwash") == "1")
            else:
                cd.use(c, team, P.get("way", "sent"), _u(request))
            audit(f"card_{P.get('op') or 'use'}", f"{c.code} {team.name}", _u(request))
        except cd.CardError as e:
            messages.error(request, str(e))
        return redirect(f"/learning/cards/#c{c.id}")
    team_list = learning.teams()
    uses = {(u.card_id, u.team_id): u for u in CardUse.objects.all()}
    rows = [{"card": c, "cells": [{"team": t, "use": uses.get((c.id, t.id))} for t in team_list]}
            for c in ChallengeCard.objects.select_related("area", "activity")]
    return render(request, "ops/learning/cards.html", _ctx(request, rows=rows, team_list=team_list, page="cards"))


@focal_or_excon
def area_page(request, area_id):
    area = get_object_or_404(ThematicArea, pk=area_id)
    if request.method == "POST" and request.POST.get("op") == "desk_defaults" and is_excon(request.user):
        n = learning.defaults_from_area(area, _u(request))
        if n:
            messages.success(request, f"The persona desk's default assignments: {n} persona{'s' if n != 1 else ''} of "
                                      f"{area.name} to its focal point (Assign → Default assignments).")
        else:
            messages.error(request, "Nothing set: the area needs personas and a focal point with a desk or ExCon login.")
        return redirect(f"/learning/area/{area.id}/")
    return render(request, "ops/learning/area.html", _ctx(request, area=area, av=learning.area_view(area)))


# --- setup ---------------------------------------------------------------------------------------

@excon_required
def setup(request):
    User = get_user_model()
    logins = [u for u in User.objects.filter(is_active=True).select_related("person").order_by("username")
              if is_excon(u) or (getattr(u, "person", None) and u.person.role == "desk")]
    return render(request, "ops/learning/setup.html", _ctx(
        request, objectives=LearningObjective.objects.select_related("area"),
        activities=LearningActivity.objects.select_related("area", "focal", "day").prefetch_related("objectives", "injects"),
        area_rows=ThematicArea.objects.prefetch_related("focal_points", "injects", "personas"), logins=logins,
        days=ExerciseDay.objects.all(), senders=Sender.objects.filter(active=True).order_by("display_name", "local_part")))


@excon_required
@require_POST
def setup_save(request):
    """One form per kind: an area, an objective or an activity, new (id empty) or changed; or deleted."""
    P = request.POST
    kind, oid = P.get("kind"), P.get("id") or ""
    if kind == "area":
        a = get_object_or_404(ThematicArea, pk=oid) if oid else ThematicArea()
        if P.get("delete") == "1" and a.pk:
            a.delete()
            messages.success(request, "Area deleted (its activities, injects and personas keep no area).")
            return redirect("/learning/setup/")
        a.name = (P.get("name") or "").strip()[:200] or "Area"
        a.code = (P.get("code") or "").strip()[:40]
        a.colour = (P.get("colour") or "").strip()[:20] or learning.AREA_COLOURS[ThematicArea.objects.count() % 8]
        a.save()
        a.focal_points.set(get_user_model().objects.filter(pk__in=P.getlist("focal")))
        Inject.objects.filter(area=a).exclude(mel_id__in=learning._split(P.get("injects"))).update(area=None)
        Inject.objects.filter(mel_id__in=learning._split(P.get("injects"))).update(area=a)
        Sender.objects.filter(area=a).exclude(pk__in=P.getlist("personas")).update(area=None)
        Sender.objects.filter(pk__in=P.getlist("personas")).update(area=a)
    elif kind == "objective":
        o = get_object_or_404(LearningObjective, pk=oid) if oid else LearningObjective()
        if P.get("delete") == "1" and o.pk:
            o.delete()
            messages.success(request, "Objective deleted.")
            return redirect("/learning/setup/")
        code = (P.get("code") or "").strip()[:40]
        if not code or LearningObjective.objects.filter(code__iexact=code).exclude(pk=o.pk).exists():
            messages.error(request, "Each objective needs a code of its own (e.g. LO1).")
            return redirect("/learning/setup/#objectives")
        o.code, o.title = code, (P.get("title") or "").strip() or code
        o.description = (P.get("description") or "").strip()
        o.area = ThematicArea.objects.filter(pk=P.get("area") or 0).first()
        o.save()
    elif kind == "activity":
        a = get_object_or_404(LearningActivity, pk=oid) if oid else LearningActivity()
        if P.get("delete") == "1" and a.pk:
            a.delete()
            messages.success(request, "Activity deleted.")
            return redirect("/learning/setup/")
        code = (P.get("code") or "").strip()[:40]
        if not code or LearningActivity.objects.filter(code__iexact=code).exclude(pk=a.pk).exists():
            messages.error(request, "Each activity needs a code of its own (e.g. A1).")
            return redirect("/learning/setup/#activities")
        a.code, a.title = code, (P.get("title") or "").strip()[:300] or code
        a.description = (P.get("description") or "").strip()
        a.expected_outcomes = (P.get("expected_outcomes") or "").strip()
        a.area = ThematicArea.objects.filter(pk=P.get("area") or 0).first()
        a.outputs = learning._split(P.get("outputs"), ";\n")
        a.focal = get_user_model().objects.filter(pk=P.get("focal") or 0).first()
        a.day = ExerciseDay.objects.filter(pk=P.get("day") or 0).first()
        due = (P.get("due") or "").strip()
        if due:
            from . import simclock
            a.due_at = simclock.parse(due)
        else:
            a.due_at = None
        a.save()
        a.objectives.set(LearningObjective.objects.filter(pk__in=P.getlist("objectives")))
        from .models import RolePlay
        injs, plays, missing = [], [], []
        for c in learning._split(P.get("injects")):  # MEL ids of injects, or role plays' serials
            x = Inject.objects.filter(mel_id__iexact=c).first()
            rp = None if x else RolePlay.objects.filter(key__iexact=c).first()
            (injs.append(x) if x else plays.append(rp) if rp else missing.append(c))
        a.injects.set(injs)
        a.roleplays.set(plays)
        if missing:
            messages.warning(request, f"No inject or role play {', '.join(missing)}.")
    else:
        return redirect("/learning/setup/")
    audit(f"learning_{kind}", oid or "new", _u(request))
    messages.success(request, "Saved.")
    return redirect(f"/learning/setup/#{kind}s")


@excon_required
def export(request):
    resp = HttpResponse(learning.export_xlsx(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="learning-{timezone.localdate():%Y%m%d}.xlsx"'
    return resp


@excon_required
@require_POST
def import_sheets(request):
    f = request.FILES.get("file")
    if not f:
        messages.error(request, "Choose a spreadsheet (.xlsx).")
        return redirect("/learning/setup/")
    try:
        sheets = learning.read_xlsx(f.read())
    except Exception as e:
        messages.error(request, f"That isn't a spreadsheet we can read ({type(e).__name__}).")
        return redirect("/learning/setup/")
    if not sheets:
        messages.error(request, "No sheet named Areas, Objectives or Activities in it. Download the spreadsheet for the layout.")
        return redirect("/learning/setup/")
    n, warn = learning.apply_sheets(sheets)
    for w in warn[:30]:
        messages.warning(request, w)
    audit("learning_import", f"{n}", _u(request))
    messages.success(request, f"Imported: {n['areas']} area(s), {n['objectives']} objective(s), {n['activities']} activit"
                              f"{'y' if n['activities'] == 1 else 'ies'}, {n['cards']} challenge card(s) (created or updated; nothing deleted).")
    return redirect("/learning/setup/")



@focal_or_excon
def feedback(request):
    """Mentors' quick feedback (good on a phone): a team, an activity or an objective, a rating and
    a comment; the latest below."""
    if request.method == "POST":
        P = request.POST
        team = get_object_or_404(Team, pk=P.get("team"))
        a = LearningActivity.objects.filter(pk=P.get("activity") or 0).first()
        o = LearningObjective.objects.filter(pk=P.get("objective") or 0).first()
        try:
            learning.add_feedback(team, request.user, P.get("rating"), P.get("comment"), activity=a, objective=o)
            messages.success(request, f"Feedback on {team.name} saved.")
        except ValueError as e:
            messages.error(request, str(e))
        return redirect(f"/learning/feedback/?team={team.id}")
    recent = list(LearningFeedback.objects.filter(person__isnull=True).select_related("team", "activity", "objective")[:60])
    for f in recent:
        f.rating_name = learning.RATING_NAMES.get(f.rating, "")
    return render(request, "ops/learning/feedback.html", _ctx(
        request, teams=learning.teams() + learning.teams(test=True), acts=learning.activities(),
        objectives=LearningObjective.objects.filter(active=True), recent=recent,
        team_id=int(request.GET["team"]) if (request.GET.get("team") or "").isdigit() else None))


@focal_or_excon
def team_record(request, tid):
    """A team's learning record: by objective (activities, products, grades' share, mentors'
    ratings and comments), attendance, and the feedback on its members (private: ExCon's eyes)."""
    from . import trainers
    from .models import Attendance
    team = get_object_or_404(Team, pk=tid)
    people = list(LearningFeedback.objects.filter(team=team, person__isnull=False).select_related("person", "activity", "objective"))
    for f in people:
        f.rating_name = learning.RATING_NAMES.get(f.rating, "")
    return render(request, "ops/learning/team.html", _ctx(
        request, team=team, rows=learning.by_objective(team), attendance=trainers.attendance_figures(team),
        marks=Attendance.objects.filter(team=team).select_related("event", "slot__play").order_by("-at"),
        people_fb=people if is_excon(request.user) else [], all_teams=learning.teams(),
        names=dict(trainers.STATUSES)))
