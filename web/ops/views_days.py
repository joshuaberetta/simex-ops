"""ExCon's Days (ops/days.py, Dashboard → Days, /days/): the exercise days and their hours, the
switches for what stops outside them, and each day's figures and wrap-up report. Every view is
excon_required."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import ai, conf, days, simclock
from .access import excon_required
from .models import DayReport, ExerciseDay, audit
from .views_excon import _u


def _ai():
    return {"ai_available": ai.available(), "ai_enabled": ai.enabled()}


@excon_required
def page(request):
    days.expire()
    if request.method == "POST":
        # The clock reads its time from its anchor through the days' hours (sim_pause_closed): changing
        # them would move it back or forward at once, so it keeps the time it reads now.
        before = simclock.now()
        errors = days.save_lines(request.POST.get("days", ""))
        if errors:
            for e in errors:
                messages.error(request, e)
            return render(request, "ops/days.html", {"tab": "dashboard", "lines": request.POST.get("days", ""),
                                                     "rows": days.summary_rows(), **_ai()})
        conf.put("days_enabled", "1" if request.POST.get("days_enabled") == "1" else "0")
        conf.put("sim_pause_closed", "1" if request.POST.get("sim_pause_closed") == "1" else "0")
        if before:
            simclock.set_clock(before, enabled_=conf.flag("sim_enabled"))
        audit("days_save", f"{len(days.all_days())} day(s)", _u(request))
        messages.success(request, "Exercise days saved.")
        return redirect("/days/")
    return render(request, "ops/days.html", {"tab": "dashboard", "lines": days.as_lines(), "rows": days.summary_rows(),
                                             "open_now": days.is_open(), "on": days.enabled(),
                                             "next": days.next_opening(), **_ai()})


@excon_required
def day_page(request, did):
    days.expire()
    day = get_object_or_404(ExerciseDay, pk=did)
    reports = list(day.reports.all()[:20])
    rid = request.GET.get("r")
    rep = next((r for r in reports if str(r.id) == rid), reports[0] if reports else None)
    s, e = days.window(day)
    return render(request, "ops/day.html", {
        "tab": "dashboard", "day": day, "n": days.number(day), "label": days.label(day), "start": s, "end": e, "figures": days.figures(day),
        "reports": reports, "rep": rep, "busy": bool(rep and rep.status in ("queued", "running")),
        "default_instructions": days.DEFAULT_INSTRUCTIONS, "all_days": days.all_days(), **_ai()})


@excon_required
@require_POST
def day_act(request, did):
    day = get_object_or_404(ExerciseDay, pk=did)
    op = request.POST.get("op")
    if op == "instructions":
        day.report_instructions = request.POST.get("instructions", "").replace("\r\n", "\n").strip()
        day.save(update_fields=["report_instructions"])
        messages.success(request, "The day's report instructions are saved.")
    elif op == "write":
        if request.POST.get("instructions") is not None:
            day.report_instructions = request.POST.get("instructions", "").replace("\r\n", "\n").strip()
            day.save(update_fields=["report_instructions"])
        days.expire()
        why = ai.refused("day_report") if ai.enabled() else ""
        if why:
            messages.error(request, why)
            return redirect(f"/days/{day.id}/")
        busy = DayReport.objects.filter(day=day, status__in=["queued", "running"]).first()
        if busy:
            messages.error(request, "This day's report is being written already.")
            return redirect(f"/days/{day.id}/?r={busy.id}")
        rep = days.start(day, _u(request))
        audit("day_report", f"{day} #{rep.id}", _u(request))
        return redirect(f"/days/{day.id}/?r={rep.id}")
    elif op == "edit":
        rep = get_object_or_404(DayReport, pk=request.POST.get("rid"), day=day)
        rep.text, rep.edited = request.POST.get("text", "").replace("\r\n", "\n").strip(), True
        rep.save(update_fields=["text", "edited", "updated_at"])
        messages.success(request, "Report saved.")
        return redirect(f"/days/{day.id}/?r={rep.id}")
    return redirect(f"/days/{day.id}/")


@excon_required
def day_print(request, did, rid):
    day = get_object_or_404(ExerciseDay, pk=did)
    rep = get_object_or_404(DayReport, pk=rid, day=day)
    return render(request, "ops/day_print.html", {"day": day, "n": days.number(day), "label": days.label(day), "rep": rep})
