"""One SimexOS app on the home screen (Settings `one_app`, off by default): in place of adding Mail,
Messenger and the Assistant one by one, people add one app, "SimexOS". It opens on the launcher
(views_launcher.home, /inbox/apps/): the app drawer's tiles for this login, full screen, with their
counts, and it takes every app's alerts, allowed once.

It lives under /inbox/, so Mail's service worker keeps it for offline and the mail host serves it
beside the apps (a page on another host would leave the installed app). Alerts: a device has one
subscription per service worker, Mail's (app "mail") and Messenger's (app "chat"), and each alert is
sent for one of them, so the one app takes both and hears nothing twice; the launcher turns both on.

Off, everything is as before: three installs, their manifests, setup pages and alerts; the icon of a
SimexOS app someone already added opens their own first page (views_launcher.home)."""

from . import conf

HOME = "/inbox/apps/"
SETUP = "/inbox/apps/setup/"
MANIFEST = "/inbox/apps/manifest.webmanifest"


def on():
    return conf.flag("one_app")


def has_chat(tiles):
    """Whether this login gets Messenger's alerts: a member's or leader's own Messenger (the persona
    desk's is alerted through the desk's own notifications)."""
    return any(t["url"] == "/chat/" for t in tiles)


def badge(tiles):
    """The number on the app's icon: what the tiles show, together."""
    return sum(t["n"] for t in tiles)
