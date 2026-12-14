"""The landing page's and the manual's pictures, taken from the demo's seed by a script
(web/docs/DEMO_PLAN.md §12): `manage.py screenshots [name ...]`, by a developer, locally, never on
the demo instance or production. Needs Playwright (a dev dependency: `uv pip install playwright`,
then `python -m playwright install chromium`).

1. The seed is built into a fresh SQLite database of its own (DEMO_MODE, no sandboxes) around a
   fixed moment (AT), with SimexOS AI's frozen readings: no model call.
2. The app runs on it (runserver, in a process of its own) with its clock frozen at AT
   (SIMEX_SHOT_NOW, ops/demo/clock.py), and so does the browser's.
3. For each shot (ops/demo/shots.py): sign in as its role, open its page, do its steps, wait,
   take the picture with animations, the caret and the demo bar hidden, crop it to its size and
   write it as WebP over the old one.
4. Print which pictures changed (by a perceptual hash, so antialiasing isn't a change)."""

import io
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import shots as S

AT = "2026-11-24T10:40"  # a Tuesday morning, exercise timezone
STATIC = Path(__file__).resolve().parent.parent / "static" / "ops"
WEB = Path(__file__).resolve().parent.parent.parent
STEADY_CSS = """*, *::before, *::after { animation: none !important; transition: none !important; caret-color: transparent !important; }
.dm-bar { display: none !important; }"""


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _env(db, port, tmp):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_", "ANTHROPIC", "AWS_", "MAIL_URL", "WEB_HOSTS"))}
    # SimexOS AI "configured" (so no page says it isn't) but never called: nothing is left to read
    # in the seed, and no scheduler runs
    env.update(DEMO_MODE="1", DATABASE_URL=f"sqlite:///{db}", DEBUG="1", AI_PROVIDER="anthropic",
               ANTHROPIC_API_KEY="screenshots-never-call", MAILER="log",
               PUBLIC_URL=f"http://127.0.0.1:{port}", SHARED_CACHE_DIR=str(tmp / "cache"), BLOB_STORE="db",
               SIMEX_SHOT_NOW="", PYTHONUNBUFFERED="1")
    return env


def build(tmp, port, out=print):
    """The seed in a fresh database; returns its path."""
    db = tmp / "shots.db"
    env = _env(db, port, tmp)
    manage = [sys.executable, str(WEB / "manage.py")]
    subprocess.run(manage + ["migrate", "-v0"], env=env, check=True, cwd=WEB)
    r = subprocess.run(manage + ["demo_seed", "--at", AT], env=env, check=True, cwd=WEB, capture_output=True, text=True)
    out(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "seed built")
    # the scheduler "ran" a moment ago (ExCon's status bar), at the frozen time
    from .. import simclock
    subprocess.run(manage + ["shell", "-c", "from ops import conf; conf.put('scheduler_tick', "
                             f"{(simclock.parse(AT)).isoformat()!r}); conf.put('recordings_enabled', '1')"],
                   env={**env, "SIMEX_SHOT_NOW": simclock.parse(AT).isoformat()}, check=True, cwd=WEB, capture_output=True)
    return db


def serve(db, port, tmp):
    from .. import simclock
    env = _env(db, port, tmp)
    env["SIMEX_SHOT_NOW"] = simclock.parse(AT).isoformat()
    p = subprocess.Popen([sys.executable, str(WEB / "manage.py"), "runserver", f"127.0.0.1:{port}", "--noreload"],
                         env=env, cwd=WEB, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return p
        except OSError:
            time.sleep(0.1)
    p.kill()
    raise RuntimeError("the app didn't start")


# --- the browser --------------------------------------------------------------------------------

def _context(browser, shot, base, size=None, scale=None, mobile=None):
    from .. import simclock
    w, h = size or shot.size
    mobile = shot.mobile if mobile is None else mobile
    ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=scale or shot.scale,
                              is_mobile=mobile, has_touch=mobile, base_url=base, locale="en-GB",
                              timezone_id="Africa/Nairobi", color_scheme="light")
    ctx.clock.set_fixed_time(simclock.parse(AT).timestamp())
    ctx.add_init_script("window.SIMEX_SHOT = true;")
    return ctx


def _sign_in(page, role):
    page.goto("/demo/roles/")
    page.click(f"form[action='/demo/as/{role}/'] button")


def _steps(page, steps, name):
    for step in steps:
        act, sel = step[0], step[1]
        loc = page.locator(sel).first if act != "goto" else None
        try:
            if act == "goto":  # a page of the seed's own (its ids are the same on every build)
                page.goto(sel)
            elif act == "goto_first":
                page.goto(loc.get_attribute("href", timeout=5000))
            elif act == "click":
                loc.click(timeout=5000)
            elif act == "type":
                loc.click(timeout=5000)
                page.keyboard.type(step[2])
            elif act == "hover":
                loc.hover(timeout=5000)
            elif act == "scroll":
                loc.scroll_into_view_if_needed(timeout=5000)
        except Exception as e:
            raise RuntimeError(f"shot {name}: step {act} {sel!r} found nothing ({e.__class__.__name__})") from e
        page.wait_for_timeout(300)


def _take(page, shot, path, steps, settle, clip=""):
    page.goto(path)
    page.add_style_tag(content=STEADY_CSS)
    _steps(page, steps, shot.name)
    page.add_style_tag(content=STEADY_CSS)
    if shot.wait:
        page.wait_for_selector(shot.wait, timeout=8000)
    page.evaluate("document.fonts.ready")
    for sel in shot.hide:
        page.add_style_tag(content=f"{sel} {{ visibility: hidden !important; }}")
    page.wait_for_timeout(int(settle * 1000))
    # the local server's address, wherever a page prints it (login slips, links): the app's own
    page.evaluate("""base => { const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let n; (n = w.nextNode());) if (n.nodeValue.includes(base)) n.nodeValue = n.nodeValue.split(base).join('https://ops.humex.org'); }""",
                  page.url.split("/", 3)[:3] and "/".join(page.url.split("/", 3)[:3]))
    target = page.locator(clip).first if clip else page
    return target.screenshot(type="png")


def _crop(png, size):
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = size
    if im.size != (w, h):
        im = im.crop((0, 0, min(w, im.width), min(h, im.height)))
        if im.size != (w, h):
            canvas = Image.new("RGB", (w, h), "white")
            canvas.paste(im, (0, 0))
            im = canvas
    return im


def _phones(browser, shot, base):
    """Phones side by side in simple drawn frames (never a phone maker's artwork)."""
    from PIL import Image, ImageDraw
    W, H = shot.out_size
    pad, gap = 60, 70
    pics = []
    for role, path, steps in shot.phones:
        ctx = _context(browser, shot, base, size=(390, 844), scale=2, mobile=True)
        page = ctx.new_page()
        _sign_in(page, role)
        pics.append(Image.open(io.BytesIO(_take(page, shot, path, steps, shot.settle))).convert("RGB"))
        ctx.close()
    inner_h = H - 2 * pad - 36
    ph = [p.resize((round(p.width * inner_h / p.height), inner_h)) for p in pics]
    frame_w = sum(p.width + 36 for p in ph) + gap * (len(ph) - 1)
    canvas = Image.new("RGB", (W, H), "#eef1f5")
    d = ImageDraw.Draw(canvas)
    x = (W - frame_w) // 2
    for p in ph:
        d.rounded_rectangle((x, pad, x + p.width + 36, pad + p.height + 36), radius=54, fill="#1f1f1f")
        mask = Image.new("L", p.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, p.width, p.height), radius=38, fill=255)
        canvas.paste(p, (x + 18, pad + 18), mask)
        x += p.width + 36 + gap
    return canvas


def _ahash(im, n=16):
    small = im.convert("L").resize((n, n))
    px = list(small.getdata())
    avg = sum(px) / len(px)
    return [p > avg for p in px]


def changed(old_path, new):
    from PIL import Image
    if not old_path.exists():
        return True
    old = Image.open(old_path)
    if old.size != new.size:
        return True
    a, b = _ahash(old), _ahash(new)
    return sum(x != y for x, y in zip(a, b)) > 6


def run(names=(), out=print, dry=False, into=None):
    """Take the shots (all, or those named), written over the old pictures (into: another folder,
    to look at them first; dry: nowhere). Returns {out: "changed" | "same" | "skipped: why"}."""
    from playwright.sync_api import sync_playwright
    todo = [s for s in S.SHOTS if not names or s.name in names]
    unknown = set(names) - {s.name for s in S.SHOTS}
    if unknown:
        raise SystemExit(f"no such shot: {', '.join(sorted(unknown))}")
    results = {}
    with tempfile.TemporaryDirectory(prefix="simex-shots-") as t:
        tmp, port = Path(t), _free_port()
        db = build(tmp, port, out)
        server = serve(db, port, tmp)
        base = f"http://127.0.0.1:{port}"
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                for shot in todo:
                    key = shot.out
                    if shot.needs:
                        results[key] = f"skipped: the seed needs {shot.needs}"
                        out(f"{key}: {results[key]}")
                        continue
                    try:
                        if shot.phones:
                            im = _phones(browser, shot, base)
                        else:
                            ctx = _context(browser, shot, base)
                            page = ctx.new_page()
                            _sign_in(page, shot.role)
                            try:
                                im = _crop(_take(page, shot, shot.path, shot.steps, shot.settle, shot.clip), shot.out_size)
                            finally:
                                ctx.close()
                    except Exception as e:  # one shot's failure never stops the others; the old picture stays
                        results[key] = f"failed: {e}".splitlines()[0]
                        out(f"{key}: {results[key]}")
                        continue
                    old = STATIC / shot.out
                    results[key] = "changed" if changed(old, im) else "same"
                    dest = Path(into) / shot.out if into else old
                    if not dry:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        im.save(dest, "WEBP", quality=82, method=6)
                    out(f"{key}: {results[key]}")
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=10)
    return results
