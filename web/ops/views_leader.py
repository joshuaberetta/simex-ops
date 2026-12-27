"""A team leader's Dashboard (the Dashboard tab above their SimexOS Mail): their team's replies
and Claude's reading of them. The figures come from views_ai.dashboard_data, as ExCon's
Dashboard, for this team only and without grades. The AI personas tab shows the team's
conversations with them (ops/npc.py). Suggest a reply drafts their answer to a member's
message from what they may see (ops/suggest_leader.py). Every view is leader_required; a leader
never sees another team's inbox (only, read-only, the other team leaders' mailboxes)."""

from collections import Counter
from datetime import timedelta

from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from . import ai, assistant_use, conf, npc, push, suggest_leader
from .access import leader_required, leader_of
from .models import Event, LeaderSuggestion, Mail, NpcProfile, PushSubscription, Response
from .views_ai import dashboard_data
from .views_inbox import ai_band, box_theme, leader_tabs, member_address, member_locals, peer_teams, stub_js, team_members


@leader_required
def dashboard(request):
    lead = leader_of(request.user)
    team = lead.team
    data = dashboard_data("test" if team.is_test else "live", team=team)
    tile = data["tiles"][0] if data["tiles"] else None
    reps = data["reps"]
    for r in reps:
        r.band = ai_band(r.ai.ai_written) if r.ai else ""
        r.thread = r.mail.thread if r.mail_id and r.mail else ""
    for r in data["flagged"]:
        r.band = ai_band(r.ai.ai_written)
    by_member = Counter((r.person.name, r.person.team_role.name if r.person.team_role else "") if r.person
                        else (r.from_name or "?", "") for r in reps)
    # Replies per hour of the exercise, for a small bar strip.
    hours = []
    if reps:
        start = data["t0"].replace(minute=0, second=0, microsecond=0)
        n = int((max(r.received_at for r in reps) - start).total_seconds() // 3600) + 1
        counts = Counter(int((r.received_at - start).total_seconds() // 3600) for r in reps)
        top = max(counts.values())
        hours = [{"at": start + timedelta(hours=i), "n": counts.get(i, 0), "pct": round(100 * counts.get(i, 0) / top)}
                 for i in range(min(n, 24 * 21))]  # the whole exercise (three weeks at most)
    analysed = [r for r in reps if r.ai]
    likely = sum(1 for r in analysed if (r.ai.ai_written or 0) >= 70)
    possibly = sum(1 for r in analysed if 40 <= (r.ai.ai_written or 0) < 70)
    wpm = [r.ai.wpm for r in analysed if r.ai.wpm]
    ai_list = sorted([r for r in analysed if r.band], key=lambda r: -(r.ai.ai_written or 0))[:30]
    # A file the Assistant wrote says so, as on ExCon's Documents page: never an estimate beside it.
    docs = list(data["documents"])
    for d in docs:
        d.asst = assistant_use.made_document(d)
    return render(request, "ops/mail/dashboard.html", {
        "team": team, "me": lead, "base": "/inbox", "readonly": True, "leader_tabs": leader_tabs(lead, "dashboard"),
        "box": box_theme(kind="leader", title="Team leader", sub=f"{lead.name} · {team.name} · Dashboard"),
        "tile": tile, "reps": reps, "members": [(name, role, n) for (name, role), n in by_member.most_common()],
        "by_role": data["by_role"], "hours": hours,
        "analysed": len(analysed), "likely": likely, "possibly": possibly,
        "doc_likely": sum(1 for d in docs if not d.asst and (d.ai_written or 0) >= 70),
        "doc_possibly": sum(1 for d in docs if not d.asst and 40 <= (d.ai_written or 0) < 70),
        "mean_wpm": round(sum(wpm) / len(wpm)) if wpm else None, "ai_list": ai_list,
        "docs": sorted(docs, key=lambda d: (d.asst, -(d.ai_written or 0)))[:30],
        "flagged": data["flagged"], "commitments": data["commitments"], "asks": data["asks"],
        "t0": data["t0"], "t1": data["t1"], "ai_enabled": ai.enabled(), "now": timezone.now(),
        "simex_js": stub_js("/inbox", team.name, leader=True, vapid=push.public_key())})


@leader_required
def members(request):
    """The Team members tab: who is in the team, with their team roles, what each has done so
    far and (with personal mailboxes on) a read-only link to their own mailbox."""
    lead = leader_of(request.user)
    team = lead.team
    kind = "test" if team.is_test else "live"
    locs = member_locals()
    people = list(team_members(team).select_related("user"))

    def per_person(qs, field, what):  # {person id: count}, one query for the whole team
        return dict(qs.filter(**{f"{field}__in": people}).order_by().values_list(field).annotate(n=what))

    wrote = per_person(Response.objects.filter(kind=kind).exclude(status="ignored"), "person", Count("id"))
    to_team = per_person(Mail.objects.filter(team=team, folder="sent", persona=""), "owner", Count("id"))
    read = per_person(Event.objects.filter(type="read"), "person", Count("message_id", distinct=True))
    unread = per_person(Mail.objects.filter(team=team, folder="inbox", archived=False, read_at__isnull=True,
                                            trashed_at__isnull=True), "owner", Count("thread", distinct=True))
    alerts = set(PushSubscription.objects.filter(person__in=people).values_list("person_id", flat=True))
    for p in people:
        p.address = member_address(p, locs)
        p.wrote, p.to_team, p.read = wrote.get(p.id, 0), to_team.get(p.id, 0), read.get(p.id, 0)
        p.alerts, p.unread = p.id in alerts, unread.get(p.id, 0)
    people.sort(key=lambda p: (not p.active, p.team_role.sort if p.team_role else 1_000_000, p.name))
    return render(request, "ops/mail/members.html", {
        "team": team, "me": lead, "base": "/inbox", "readonly": True, "leader_tabs": leader_tabs(lead, "members"),
        "box": box_theme(kind="leader", title="Team leader", sub=f"{lead.name} · {team.name} · Team members"),
        "people": people, "personal": conf.flag("personal_mailboxes"),
        "simex_js": stub_js("/inbox", team.name, leader=True, vapid=push.public_key())})


@leader_required
def peers(request):
    """The Team leaders tab: the first other team leader's mailbox (the others are in its side bar)."""
    first = peer_teams(leader_of(request.user)).first()
    return redirect(f"/inbox/leaders/{first.id}/" if first else "/inbox/")


@leader_required
def npcs(request):
    """The AI personas tab: who the team can write to among them, and every conversation the team
    has had with one (both ways, with when the persona's answer is due), read-only."""
    lead = leader_of(request.user)
    team = lead.team
    personas = [p for p in NpcProfile.objects.select_related("sender").filter(enabled=True, sender__active=True)
                if npc.in_scope(team)]
    for p in personas:
        p.timing_text = npc.timing_text(p)
    return render(request, "ops/mail/npcs.html", {
        "team": team, "me": lead, "base": "/inbox", "readonly": True, "leader_tabs": leader_tabs(lead, "npcs"),
        "box": box_theme(kind="leader", title="Team leader", sub=f"{lead.name} · {team.name} · AI personas · read-only"),
        "personas": personas, "convs": npc.team_conversations(team), "now": timezone.now(),
        "simex_js": stub_js("/inbox", team.name, leader=True, vapid=push.public_key())})


@leader_required
def suggestion(request):
    """Suggest a reply in the leader's own mailbox. GET ?thread=: the latest suggestion for that
    conversation; POST thread, prompt: ask for a new one."""
    lead = leader_of(request.user)
    suggest_leader.expire()
    if request.method != "POST":
        s = suggest_leader.latest(lead, request.GET.get("thread") or "")
        return JsonResponse({"suggestion": suggest_leader.as_json(s) if s else None, "ai": suggest_leader.enabled()})
    thread = (request.POST.get("thread") or "")[:40]
    if not suggest_leader.enabled():
        return JsonResponse({"error": "Suggestions are off: ask ExCon."}, status=400)
    if not ai.under_cap("suggest_tl"):
        why = ai.refused("suggest_tl")
        return JsonResponse({"error": "Today's AI budget is spent: ask ExCon." if why == ai.CAP_REACHED else why}, status=400)
    mail = suggest_leader.target(lead, thread)
    if not mail:
        return JsonResponse({"error": "There is no message from your team in this conversation to answer."}, status=400)
    running = LeaderSuggestion.objects.filter(leader=lead, status="running").first()
    s = running or suggest_leader.start(lead, thread, mail, request.POST.get("prompt") or "")
    return JsonResponse({"suggestion": suggest_leader.as_json(s), "ai": True})


@leader_required
def suggestion_get(request, sid):
    s = get_object_or_404(LeaderSuggestion, pk=sid, leader=leader_of(request.user))
    suggest_leader.expire()
    s.refresh_from_db()
    return JsonResponse({"suggestion": suggest_leader.as_json(s), "ai": suggest_leader.enabled()})
