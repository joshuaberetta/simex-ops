"""The public landing page (humex.org, settings.LANDING_HOSTS): what SimexOS is, with screenshots
of a made-up exercise, the feature list and the roadmap. Static: no database, no session."""

from django.conf import settings
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

# What is coming, from the SimexOS project's backlog. Plain words for the public page.
DEMO_URL = "https://demo.humex.org/demo/"

ROADMAP = [
    ("Next", [
        ("Run it by voice", "Run the exercise from a conversation with your own AI app: what needs attention, "
                            "injects, persona answers and notifications, within what your login allows and with "
                            "a check before anything is sent."),
        ("Run it at the venue", "A local server for exercises with no reliable internet: the whole system on one "
                                "machine in the training room."),
        ("Story library", "A library of stories and curveballs, and a composer that helps script writers build "
                          "a MEL from them."),
        ("Simpler passwords", "Passwords participants can type on a phone."),
        ("Calls inside SimexOS", "Phone and video calls to personas from within SimexOS, recorded by design."),
    ]),
    ("Later", [
        ("A living scenario", "A stakeholder model of the government, agencies and organisations and how they "
                              "relate, and a simulated population whose needs change over time."),
        ("The scenario map", "A live map of the affected areas and events. Click a place to inject an event and "
                             "see it ripple through the stories that depend on it."),
        ("Boards as products", "Photos of the OSOCC's boards and whiteboards captured as team products, read and "
                               "reviewed like any document."),
        ("AI characters in Messenger", "AI characters participants chat with, such as an interviewer who "
                                       "questions a team."),
    ]),
]


@require_safe
@cache_control(public=True, max_age=600)
def landing(request):
    # No request in the context: the app's context processors (which read the database) stay out.
    return HttpResponse(render_to_string("ops/landing.html", {
        "roadmap": ROADMAP, "SOURCE_URL": settings.SOURCE_URL,
        # the public demo's start page (DEMO_PLAN.md §11): the page's only way in; exercises sign in
        # at their own addresses, never linked from here
        "demo_url": getattr(settings, "DEMO_URL", "") or DEMO_URL,
    }))


@require_safe
@cache_control(public=True, max_age=600)
def privacy(request):
    """What SimexOS keeps about the people in an exercise: on the landing host and on the app's
    own (settings.PRIVACY_URL), linked from every sign-in page. Static, like the landing page."""
    return HttpResponse(render_to_string("ops/privacy.html", {
        "SOURCE_URL": settings.SOURCE_URL, "hosting": settings.PRIVACY_HOSTING, "home": "/" if getattr(request, "landing", False) else None,
    }))
