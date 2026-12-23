"""Recordings of calls, VTCs and meetings (ops/recordings.py): the recorder for role players
(a sitting's Record page) and team trainers (a meeting or sitting of their team), and ExCon's
Recordings page (/recordings/): listen, read the transcript and SimexOS AI's reading, correct the
transcript, add a recording or the notes of a call, delete."""

from datetime import datetime

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from . import ai, conf, push, recordings, roleplay, transcribe
from .access import excon_required, rp_required, trainer_required
from .models import CalendarEvent, Recording, RolePlaySlot, Team, audit


def _started(value):
    try:
        dt = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if timezone.is_aware(dt) else timezone.make_aware(dt)


def _too_large(size):
    return (f"The recording is too large ({size // (1024 * 1024)} MB, at most "
            f"{recordings.MAX_BYTES // (1024 * 1024)} MB).")


def _pk(value):
    """An id from the address or the form, or a 404."""
    try:
        return int(value)
    except (TypeError, ValueError):
        raise Http404


def _upload(request, team, person, slot=None, event=None, kind="call"):
    """The recorder's POST (recorder.js, by XHR): the audio and the form; JSON back."""
    if not recordings.enabled():
        return JsonResponse({"error": "Recording is switched off (ExCon: Recordings)."}, status=403)
    f = request.FILES.get("audio")
    if f is None:
        return JsonResponse({"error": "No recording came with it."}, status=400)
    if f.size > recordings.MAX_BYTES:  # before it is read into memory
        return JsonResponse({"error": _too_large(f.size)}, status=400)
    try:
        rec = recordings.save(f.read(), f.name, f.content_type, team=team, person=person, slot=slot, event=event,
                              kind=request.POST.get("kind") or kind, title=request.POST.get("title", ""),
                              seconds=int(request.POST.get("seconds") or 0) if (request.POST.get("seconds") or "0").isdigit() else 0,
                              started_at=_started(request.POST.get("started_at")),
                              consent=request.POST.get("consent") == "1")
    except ValueError as e:
        return JsonResponse({"error": str(e)}, status=400)
    audit("recording_add", f"{recordings.label(rec)} ({rec.size // 1024} KB)", request.user.username)
    return JsonResponse({"ok": True, "id": rec.id, "status": rec.status})


def _mine(request, **where):
    return Recording.objects.filter(person=getattr(request.user, "person", None), **where).defer("data", "transcript")


def _ctx(request, **kw):
    return {"notice": recordings.notice(), "on": recordings.enabled(), "kinds": recordings.KINDS,
            "max_mb": recordings.MAX_BYTES // (1024 * 1024), "transcribing": transcribe.available(),
            "vapid": push.public_key(), "v": roleplay.version(), **kw}


@rp_required
def rp_record(request, sid):
    person = request.rp_person
    s = get_object_or_404(RolePlaySlot.objects.select_related("play"), pk=sid)
    if person not in roleplay.players_of(s):
        raise Http404
    teams = list(s.teams.all()) or list(Team.objects.filter(active=True, is_test=False).order_by("name"))
    kind = recordings.kind_of(s.play.method)
    if request.method == "POST":
        team = next((t for t in teams if str(t.id) == request.POST.get("team")), None)
        if team is None:
            return JsonResponse({"error": "Choose the team."}, status=400)
        return _upload(request, team, person, slot=s, kind=kind)
    start = timezone.localtime(s.start) if s.start else None
    title = f"{s.play.role or 'Role play'}{start and f', {start:%a %H:%M}' or ''}"
    return render(request, "ops/recordings/record.html", _ctx(
        request, me=person, leader=person.role == "tl", tab="home", teams=teams, kind=kind, title=title,
        back="/inbox/rp/", what=f"{s.play.serial} · {title}", done=_mine(request, slot=s)))


@trainer_required
def trainer_record(request):
    tr = request.trainer
    team = tr.team
    event = slot = None
    if request.GET.get("event") or request.POST.get("event"):
        # their own team's meetings only (as views_trainer.attend)
        event = get_object_or_404(CalendarEvent.objects.filter(attendees__team=team).distinct(),
                                  pk=_pk(request.GET.get("event") or request.POST.get("event")))
    elif request.GET.get("slot") or request.POST.get("slot"):
        slot = get_object_or_404(RolePlaySlot, pk=_pk(request.GET.get("slot") or request.POST.get("slot")))
        if slot.teams.exists() and not slot.teams.filter(pk=team.pk).exists():
            raise Http404
    kind = "meeting" if event else "f2f"
    if request.method == "POST":
        return _upload(request, team, tr, slot=slot, event=event, kind=kind)
    if event:
        start = timezone.localtime(event.starts_at)
        title = f"{event.title}, {start:%a %H:%M}"
    elif slot:
        start = timezone.localtime(slot.start) if slot.start else None
        title = f"Role play{start and f', {start:%a %H:%M}' or ''}"
    else:
        title = f"{team.name} meeting, {timezone.localtime():%a %H:%M}"
    return render(request, "ops/recordings/record.html", _ctx(
        request, me=tr, trainer=True, team=team, teams=[team], kind=kind, title=title, back="/inbox/trainer/",
        what=title, event=event, slot=slot, done=_mine(request, **({"event": event} if event else {"slot": slot} if slot else {}))))


# --- ExCon ------------------------------------------------------------------------------------------

@excon_required
def page(request):
    if request.method == "POST":
        P = request.POST
        if "settings" in P:
            conf.put("recordings_enabled", "1" if P.get("recordings_enabled") == "1" else "0")
            conf.put("recording_notice", (P.get("recording_notice") or "").strip()[:1000])
            messages.success(request, "Recordings are " + ("on." if recordings.enabled() else "off."))
            return redirect("/recordings/")
        team = get_object_or_404(Team, pk=P.get("team"))
        kind = P.get("kind") if P.get("kind") in recordings.KINDS else "call"
        when = _started(P.get("started_at")) or timezone.now()
        f = request.FILES.get("audio")
        if f is not None and f.size > recordings.MAX_BYTES:  # before it is read into memory
            messages.error(request, _too_large(f.size))
            return redirect("/recordings/")
        if f is not None:
            try:
                rec = recordings.save(f.read(), f.name, f.content_type, team=team, author=request.user.username,
                                      kind=kind, title=P.get("title", ""), started_at=when, consent=P.get("consent") == "1",
                                      seconds=int(P.get("minutes") or 0) * 60 if (P.get("minutes") or "0").isdigit() else 0)
            except ValueError as e:
                messages.error(request, str(e))
                return redirect("/recordings/")
        elif (P.get("transcript") or "").strip():
            rec = Recording.objects.create(filename="", size=0, team=team, author_name=request.user.username, kind=kind,
                                           title=(P.get("title") or "").strip()[:200], started_at=when, consent=True,
                                           status="manual",
                                           seconds=int(P.get("minutes") or 0) * 60 if (P.get("minutes") or "0").isdigit() else 0)
            recordings.set_transcript(rec, P["transcript"], request.user.username)
        else:
            messages.error(request, "Add a recording or the notes of the conversation.")
            return redirect("/recordings/")
        audit("recording_add", recordings.label(rec), request.user.username)
        return redirect(f"/recordings/{rec.id}/")
    qs = Recording.objects.select_related("team").defer("data", "segments")
    team = request.GET.get("team", "")
    if team.isdigit():
        qs = qs.filter(team_id=int(team))
    rows = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "ops/recordings.html", {
        "tab": "roleplay", "rows": rows, "team": team, "teams": Team.objects.filter(active=True).order_by("name"),
        "on": recordings.enabled(), "notice": recordings.notice(), "kinds": recordings.KINDS,
        "service": transcribe.service(), "ai_on": ai.enabled(), "totals": recordings.totals(),
        "now": timezone.localtime().strftime("%Y-%m-%dT%H:%M")})


@excon_required
def detail(request, rid):
    rec = get_object_or_404(Recording.objects.select_related("team", "slot__play", "event"), pk=rid)
    if request.method == "POST":
        act = request.POST.get("act")
        if act == "transcript":
            recordings.set_transcript(rec, request.POST.get("transcript", ""), request.user.username)
            if ai.enabled():
                recordings.start_read(rec)
            messages.success(request, "Transcript saved" + (": SimexOS AI reads it again." if ai.enabled() else "."))
        elif act == "title":
            rec.title = (request.POST.get("title") or "").strip()[:200]
            rec.save(update_fields=["title"])
        elif act == "again" and rec.has_file and transcribe.available():
            rec.status, rec.attempts, rec.error = "queued", 0, ""
            rec.save(update_fields=["status", "attempts", "error"])
            messages.success(request, "Queued to be transcribed again.")
        elif act == "read" and ai.enabled() and rec.transcript:
            recordings.start_read(rec)
            messages.success(request, "SimexOS AI is reading it again.")
        elif act == "delete":
            audit("recording_delete", recordings.label(rec), request.user.username)
            rec.delete()
            messages.success(request, "Recording deleted.")
            return redirect("/recordings/")
        return redirect(f"/recordings/{rec.id}/")
    return render(request, "ops/recording.html", {"tab": "roleplay", "r": rec, "label": recordings.label(rec),
                                                  "kinds": recordings.KINDS, "service": transcribe.service(),
                                                  "ai_on": ai.enabled(), "has_file": rec.has_file,
                                                  "play_key": rec.slot.play.key if rec.slot_id else ""})


@excon_required
def audio(request, rid):
    rec = get_object_or_404(Recording, pk=rid)
    data = rec.content()
    if data is None:
        raise Http404
    r = HttpResponse(data, content_type=rec.content_type if rec.content_type.startswith(recordings.AUDIO) else "application/octet-stream")
    r["Content-Disposition"] = f'{"attachment" if request.GET.get("download") else "inline"}; filename="{(rec.filename or "recording").replace(chr(34), "")}"'
    r["X-Content-Type-Options"] = "nosniff"
    r["Content-Security-Policy"] = "default-src 'none'; media-src 'self'; sandbox"
    r["Accept-Ranges"] = "none"
    r["Cache-Control"] = "private, max-age=3600"
    return r
