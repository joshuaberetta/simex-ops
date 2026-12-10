"""Injects → Pacing (/injects/pacing/, ops/pacing.py): how many injects reach each team hour by
hour, the bursts of injects needing an answer, and the two settings that define a burst."""

from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone

from . import conf, pacing
from .access import excon_required
from .models import audit


def _shade(n, peak):
    """A cell's background and ink by how many injects needing an answer it has."""
    if not n:
        return "", ""
    steps = [("#fef7e0", "#3c2f00"), ("#fde293", "#3c2f00"), ("#f9ab00", "#1f1600"), ("#e37400", "#fff"), ("#c5221f", "#fff")]
    return steps[min(len(steps) - 1, round((len(steps) - 1) * n / max(peak, 1)))]


@excon_required
def page(request):
    if request.method == "POST":
        for key in ("pace_window", "pace_max"):
            v = (request.POST.get(key) or "").strip()
            if v.isdigit():
                conf.put(key, v)
        window, most = pacing.settings()
        conf.put("pace_window", str(window))
        conf.put("pace_max", str(most))
        audit("pacing_settings", f"{window} min, {most}", request.user.username)
        messages.success(request, f"A burst is now more than {most} injects needing an answer within {window} minutes.")
        return redirect("/injects/pacing/")
    window, most = pacing.settings()
    grid = pacing.strip()
    days = []
    for i, h in enumerate(grid["hours"]):
        label = timezone.localtime(h).strftime("%a %d %b")
        if not days or days[-1]["label"] != label:
            days.append({"label": label, "n": 0})
        days[-1]["n"] += 1
    for row in grid["teams"]:
        for c in row["cells"]:
            c["bg"], c["ink"] = _shade(c["demanding"], max(grid["peak"], most + 1))
    found = pacing.bursts()
    return render(request, "ops/pacing.html", {
        "tab": "injects", "window": window, "most": most, "grid": grid, "days": days, "bursts": found,
        "unsent": sum(len(b["unsent"]) for b in found)})
