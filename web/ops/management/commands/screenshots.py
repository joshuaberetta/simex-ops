"""Retake the landing page's and the manual's pictures from the demo's seed (ops/demo/screenshots.py,
the list in ops/demo/shots.py). Locally only; needs Playwright. `manage.py screenshots` (all) or
`manage.py screenshots inbox network` (some); --into DIR to look at them before they replace the old."""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Retake the landing page's and the manual's screenshots from the demo's seed (needs Playwright)."

    def add_arguments(self, parser):
        parser.add_argument("names", nargs="*", help="shot names (ops/demo/shots.py); none: all")
        parser.add_argument("--into", help="write the pictures under this folder instead of ops/static/ops/")
        parser.add_argument("--dry", action="store_true", help="take them, write nothing, say what changed")

    def handle(self, *args, **opts):
        try:
            import playwright  # noqa: F401
        except ImportError:
            self.stderr.write("Playwright is a dev dependency: uv pip install playwright && "
                              "python -m playwright install chromium")
            return
        from ops.demo import screenshots
        res = screenshots.run(opts["names"], out=self.stdout.write, dry=opts["dry"], into=opts["into"])
        n = sum(1 for v in res.values() if v == "changed")
        self.stdout.write(f"{n} of {len(res)} changed. Look at them before committing (git diff --stat ops/static/ops/).")
