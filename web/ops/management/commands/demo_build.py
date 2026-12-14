"""Build the demo's template for this version (migrations + seed) unless it is there, drop the
templates no sandbox uses any more, and optionally fill the pool (ops/demo/sandbox.py)."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from ops.demo import registry, sandbox


class Command(BaseCommand):
    help = "Build the demo's template (DEMO_MODE=1, Postgres); --pool N sandboxes ready too."

    def add_arguments(self, parser):
        parser.add_argument("--pool", type=int, default=0, help="sandboxes to have ready afterwards")

    def handle(self, *args, **opts):
        if not settings.DEMO_MODE or connection.vendor != "postgresql":
            raise CommandError("demo_build runs only with DEMO_MODE=1 on Postgres.")
        row = sandbox.build_template(out=self.stdout.write)
        sandbox.drop_old_templates()
        ready = len([r for r in registry.sandboxes("ready") if r["template"] == row["version"]])
        for _ in range(max(0, opts["pool"] - ready)):
            self.stdout.write(f"Sandbox {sandbox.build(row)} ready")
        self.stdout.write(f"Template {row['version']} ({row['schema']}); sandboxes: {registry.counts()}")
