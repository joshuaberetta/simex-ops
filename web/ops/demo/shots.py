"""The screenshots' list (web/docs/DEMO_PLAN.md §12; manage.py screenshots, ops/demo/screenshots.py):
one entry per picture of the landing page and the manual, data only, taken from the demo's seed.

- role: one of the demo's roles (ops/demo/views.py ROLES), signed in as by its fixed username
- path: the page; steps: what to do there first, each (action, selector[, text]):
  "click", "goto_first" (open the first matching link's address), "type", "hover", "scroll"
- size: the CSS viewport (w, h); scale: the device's pixel ratio. The picture is cropped to
  out_size (the file's own size, which the <img>'s width and height in landing.html must match:
  tests/test_demo_seed.py checks)
- wait: a selector to wait for; settle: seconds to let layouts and animations end; hide:
  selectors hidden first; clip: a selector to crop to
- needs: what the seed doesn't have yet for it (the shot is skipped, the old picture kept)
- phones: several phone shots side by side in drawn frames (compose)"""

import math
from dataclasses import dataclass


@dataclass
class Shot:
    name: str
    role: str = ""
    path: str = ""
    out: str = ""
    out_size: tuple = (2000, 1250)
    scale: int = 2
    steps: tuple = ()
    wait: str = ""
    settle: float = 0.6
    hide: tuple = ()
    clip: str = ""
    needs: str = ""
    phones: tuple = ()  # (role, path, steps) for each phone
    mobile: bool = False

    @property
    def size(self):
        w, h = self.out_size
        return math.ceil(w / self.scale), math.ceil(h / self.scale)


LANDING_SCALE = 2000 / 1440  # a 1440 px wide window, as the pictures were taken by hand


def landing(name, role, path, h, **kw):
    kw.setdefault("scale", LANDING_SCALE)
    return Shot(name, role, path, out=f"landing/{name}.webp", out_size=(2000, h), **kw)


def manual(name, role, path, size=(1600, 1000), **kw):
    kw.setdefault("scale", 1600 / 1280)  # a 1280 px wide window
    return Shot(name, role, path, out=f"manual/{name}.webp", out_size=size, **kw)


ROOM_A = (("click", "[data-rooms] li:has-text('Team A')"),)

SHOTS = [
    # --- the landing page (ops/templates/ops/landing.html) --------------------------------------
    landing("inbox", "member", "/inbox/", 778, wait="[data-row], .gm-row"),
    landing("leader", "leader", "/inbox/team/", 778),
    landing("desk", "desk", "/inbox/desk/", 1167),
    landing("assign", "desk", "/inbox/desk/assign/", 1250, settle=1.0),
    landing("dashboard", "excon", "/dashboard/", 847),
    landing("network", "excon", "/dashboard/network/?screen=1", 1222, settle=4.0),
    landing("chat", "member", "/chat/", 1139, steps=(("click", "button:has-text('OK')"),) + ROOM_A, settle=1.0),
    landing("calendar", "member", "/inbox/calendar/", 1194, settle=1.0),
    landing("drive", "member", "/inbox/drive/", 1389, steps=(("click", "text=Assessments"), ("click", "text=Situation report draft.docx"))),
    landing("injects", "excon", "/injects/", 1306),
    landing("learning", "excon", "/learning/", 889),
    landing("memories", "excon", "/memories/", 1250),
    landing("npcs", "excon", "/npcs/", 1056),
    landing("pacing", "excon", "/injects/pacing/", 1250),
    landing("reply", "excon", "/replies/", 972, steps=(("goto_first", "a[href^='/replies/'][href$='/']"),)),
    landing("report_c", "excon", "/reports/", 1056, steps=(("goto_first", "a[href^='/reports/'][href$='/']:not([href*='kind'])"),
                                                                 ("goto_first", "a[href^='/reports/part/'][href$='/']"))),
    landing("roleplay", "excon", "/roleplay/", 1222),
    landing("slips", "excon", "/people/slips/", 833),
    landing("gov", "excon", "/web/meca/", 1250),
    landing("doc_d", "excon", "/documents/", 1222, steps=(("goto_first", "a[href^='/documents/'][href$='/']"),)),
    landing("assistant", "member", "/assistant/", 1306, needs="an Assistant chat with a drafted report"),
    landing("suggest", "desk", "/inbox/desk/", 1333, needs="a Suggest a reply draft"),
    landing("hub", "excon", "/web/", 1250, needs="a reports portal site"),
    landing("recording", "excon", "/recordings/", 1250, needs="a recorded call"),
    Shot("phones", out="landing/phones.webp", out_size=(2512, 1380), phones=(
        ("member", "/inbox/", ()),
        ("member", "/chat/", (("click", "button:has-text('OK')"),) + ROOM_A),
        ("rp", "/inbox/rp/", ()),
    )),
    # --- the manual and guides (web/docs/*.md) ---------------------------------------------------
    manual("memories", "excon", "/memories/"),
    manual("pacing", "excon", "/injects/pacing/"),
    manual("signature", "member", "/inbox/signature/"),
    manual("desk_memory", "desk", "/inbox/desk/", steps=(("goto_first", "a[href^='/inbox/desk/t/']"),)),
    manual("recording", "excon", "/recordings/", needs="a recorded call"),
    manual("record", "rp", "/inbox/rp/", size=(585, 1266), scale=1.5, mobile=True, needs="a recording role play"),
    manual("assistant", "member", "/assistant/", size=(1600, 1044), needs="an Assistant chat"),
    manual("assistant_phone", "member", "/assistant/", size=(585, 1266), scale=1.5, mobile=True, needs="an Assistant chat"),
    manual("assistants", "excon", "/assistants/", size=(1600, 1222)),
    manual("assistants_chat", "excon", "/assistants/", size=(1600, 1222), needs="an Assistant chat"),
    manual("assistants_settings", "excon", "/assistants/settings/", size=(1600, 1222)),
]

BY_NAME = {}
for _s in SHOTS:
    BY_NAME.setdefault(_s.name, []).append(_s)
