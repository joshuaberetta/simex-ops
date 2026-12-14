"""The public demo's made-up exercise (ops/demo/seed.py, web/docs/DEMO_PLAN.md §4), into an
empty database or the template schema being built. Only with DEMO_MODE=1.

--with-ai (a developer, locally, with a real key): SimexOS AI reads the whole seed; then
`manage.py demo_freeze` writes what it made to ops/demo/content/ai.json, which every later build
loads instead of calling the model."""

from django.core.management.base import BaseCommand, CommandError

from ops import push
from ops.demo import seed


class Command(BaseCommand):
    help = "Build the demo's made-up exercise (Cyclone Ilse) into an empty database. DEMO_MODE=1 only."

    def add_arguments(self, parser):
        parser.add_argument("--with-ai", action="store_true",
                            help="have SimexOS AI read the seed with the real model (then run demo_freeze)")
        parser.add_argument("--at", help="build it around this time (ISO, exercise timezone), not now: the screenshots")

    def handle(self, *args, **opts):
        try:
            t0 = None
            if opts["at"]:
                from ops import simclock
                t0 = simclock.parse(opts["at"])
            with push.quiet():  # the same build with or without a VAPID key (ai.json's fingerprint)
                out = seed.build(t0=t0, with_ai=opts["with_ai"], out=self.stdout.write)
        except seed.Refused as e:
            raise CommandError(str(e))
        self.stdout.write(f"Demo seed v{seed.VERSION} built at {out['t0']:%Y-%m-%d %H:%M}: "
                          + ", ".join(f"{v} {k}" for k, v in out["counts"].items()) + f"; AI readings: {out['ai']}")
