"""ExCon's Practice page (/practice/, from Settings → Practice): practice mode on or off, the
built-in practice messages sent to the teams, who has tried it, clearing the practice mail, and
the glossary shown on SimexOS Mail's help page (ops/practice.py, ops/glossary.py)."""

from django.contrib import messages
from django.shortcuts import redirect, render

from . import glossary, practice
from .access import excon_required
from .models import Team


def _u(request):
    return request.user.get_username()


@excon_required
def page(request):
    if request.method == "POST":
        P, do = request.POST, request.POST.get("do")
        if do == "mode":
            practice.set_mode(P.get("on") == "1", _u(request))
            messages.success(request, "Practice is on: send the practice messages below." if practice.on()
                             else "Practice is off. The practice mail stays until you clear it (or Start afresh).")
        elif do == "ai":
            practice.set_ai(P.get("ai") == "1")
            messages.success(request, "Saved.")
        elif do == "send":
            ids = [int(x) for x in P.getlist("teams") if x.isdigit()]
            teams = list(Team.objects.filter(active=True, pk__in=ids))
            try:
                msgs = practice.send(teams, P.getlist("keys"), _u(request))
            except practice.PracticeError as e:
                messages.error(request, str(e))
            else:
                failed = [m for m in msgs if m.status != "sent"]
                (messages.warning if failed else messages.success)(
                    request, f"Sent {len(msgs) - len(failed)} practice message{'s' if len(msgs) != 1 else ''} to "
                             f"{', '.join(t.name for t in teams)}." + (f" {len(failed)} not delivered." if failed else ""))
        elif do == "clear":
            if (P.get("confirm") or "").strip().upper() != "CLEAR":
                messages.error(request, "Type CLEAR to remove the practice mail.")
            else:
                n = practice.clear(_u(request))
                messages.success(request, f"Practice mail removed ({n} mails).")
        elif do == "glossary":
            text = (P.get("glossary") or "").replace("\r\n", "\n").strip()
            from . import conf
            conf.put("glossary", "" if P.get("default") == "1" or text == glossary.DEFAULT.strip() else text)
            messages.success(request, "Glossary saved." if P.get("default") != "1" else "Glossary back to the default list.")
            return redirect("/practice/#glossary")
        return redirect("/practice/")
    s = practice.sender()
    return render(request, "ops/practice.html", {
        "tab": "settings", "on": practice.on(), "persona": s, "ai_on": practice.ai_on(), "ai_answers": practice.ai_answers(),
        "items": practice.MESSAGES, "teams": practice.teams(), "rows": practice.progress(),
        "glossary_text": glossary.text(), "glossary_n": len(glossary.terms()),
        "glossary_default": not glossary.conf.get("glossary")})
