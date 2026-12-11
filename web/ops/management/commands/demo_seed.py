"""The public demo's made-up exercise (ops/demo/seed.py, web/docs/DEMO_PLAN.md §4), into an
empty database or the template schema being built. Only with DEMO_MODE=1."""

from django.core.management.base import BaseCommand, CommandError

from ops.demo import seed


class Command(BaseCommand):
    help = "Build the demo's made-up exercise (Cyclone Ilse) into an empty database. DEMO_MODE=1 only."

    def handle(self, *args, **opts):
        try:
            out = seed.build()
        except seed.Refused as e:
            raise CommandError(str(e))
        self.stdout.write(f"Demo seed v{seed.VERSION} built at {out['t0']:%Y-%m-%d %H:%M}: "
                          + ", ".join(f"{v} {k}" for k, v in out["counts"].items()))
