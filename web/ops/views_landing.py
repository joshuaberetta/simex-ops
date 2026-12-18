"""The public landing page (humex.org, settings.LANDING_HOSTS): what SimexOS is, with screenshots
of a made-up exercise, the feature list and the roadmap. Static: no database, no session."""

from django.conf import settings
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

# What is coming, from the SimexOS project's backlog. Plain words for the public page.
ROADMAP = [
    ("Next", [
        ("Run it at the venue", "A local server for exercises with no reliable internet: the whole system on one "
                                "machine in the training room."),
        ("Calls and VTCs on the record", "Record and transcribe the phone calls, video calls and meetings role "
                                         "players have with the teams, so they count in the review like the mail."),
        ("Memory for people and personas", "AI personas that remember what each participant told them and keep "
                                           "their story straight across days."),
        ("Pacing check", "A warning before too many urgent injects reach one team in the same hour."),
        ("Story library", "A library of stories and curveballs, and a composer that helps script writers build "
                          "a MEL from them."),
        ("Signatures and simpler passwords", "Email signatures in SimexOS Mail, and passwords participants can "
                                             "type on a phone."),
    ]),
    ("Later", [
        ("A living scenario", "A stakeholder model of the government, agencies and organisations and how they "
                              "relate, and a simulated population whose needs change over time."),
        ("The scenario map", "A live map of the affected areas and events. Click a place to inject an event and "
                             "see it ripple through the stories that depend on it."),
        ("Boards as products", "Photos of the OSOCC's boards and whiteboards captured as team products, read and "
                               "reviewed like any document."),
        ("AI inside the exercise", "An assistant participants can use as they would in a real deployment, and "
                                   "AI characters in Messenger, such as an interviewer who questions a team."),
    ]),
]


@require_safe
@cache_control(public=True, max_age=600)
def landing(request):
    # No request in the context: the app's context processors (which read the database) stay out.
    return HttpResponse(render_to_string("ops/landing.html", {
        "roadmap": ROADMAP, "SOURCE_URL": settings.SOURCE_URL,
        "excon_url": settings.PUBLIC_URL.rstrip("/") + "/login/",
        "mail_url": (settings.MAIL_URL or settings.PUBLIC_URL.rstrip("/") + "/inbox") + "/",
    }))


@require_safe
@cache_control(public=True, max_age=600)
def privacy(request):
    """What SimexOS keeps about the people in an exercise: on the landing host and on the app's
    own (settings.PRIVACY_URL), linked from every sign-in page. Static, like the landing page."""
    return HttpResponse(render_to_string("ops/privacy.html", {
        "SOURCE_URL": settings.SOURCE_URL, "home": "/" if getattr(request, "landing", False) else None,
    }))
