"""AI personas → Memories (/memories/, ops/memory.py): what each persona remembers of each team,
for ExCon to read, correct, rebuild or forget."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from . import ai, conf, memory
from .access import excon_required
from .models import PersonaMemory, Sender, Team, audit


@excon_required
def page(request):
    if request.method == "POST":
        P = request.POST
        if "ai_memory_form" in P:
            conf.put("ai_memory", "1" if P.get("ai_memory") == "1" else "0")
            messages.success(request, "Persona memories are " + ("on." if conf.flag("ai_memory") else "off."))
            return redirect("/memories/")
        mem = get_object_or_404(PersonaMemory, pk=P.get("id"))
        back = f"/memories/?{request.GET.urlencode()}#m{mem.id}" if request.GET else f"/memories/#m{mem.id}"
        if P.get("act") == "save":
            memory.edit(mem, request.user.username, **{k: P.get(k, "") for k in
                                                       ("summary", "people", "told", "promised", "asked", "tone")})
            messages.success(request, "Memory saved: the next update keeps your changes unless the messages change them.")
        elif P.get("act") == "rebuild":
            memory.rebuild(mem)
            messages.success(request, "SimexOS AI will read the whole conversation again on its next pass (a minute or so).")
        elif P.get("act") == "forget":
            memory.forget(mem)
            messages.success(request, "Forgotten. A new memory starts with the next message.")
            back = "/memories/"
        audit(f"memory_{P.get('act')}", f"{mem.persona} / {mem.team.name}", request.user.username)
        return redirect(back)
    qs = PersonaMemory.objects.select_related("team").order_by("team__name", "persona")
    persona, team = request.GET.get("persona", ""), request.GET.get("team", "")
    if persona:
        qs = qs.filter(persona=persona)
    if team.isdigit():
        qs = qs.filter(team_id=int(team))
    mems = list(qs)
    names = {s.local_part.lower(): s.display_name for s in Sender.objects.all()}
    for m in mems:
        m.name = names.get(m.persona) or ai.persona_label(m.persona)
        m.people_text = "\n".join(p.get("name", "") + (f" ({p['known_as']})" if p.get("known_as") else "")
                                  + (f": {p['about']}" if p.get("about") else "") for p in m.people or [])
    return render(request, "ops/memories.html", {
        "tab": "npcs", "mems": mems, "persona": persona, "team": team, "on": conf.flag("ai_memory"),
        "ai_on": ai.enabled(), "teams": Team.objects.filter(active=True).order_by("name"),
        "personas": sorted({m.persona for m in PersonaMemory.objects.all()})})
