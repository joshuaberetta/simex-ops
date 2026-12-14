"""Write SimexOS AI's readings of the demo's seed (made by `demo_seed --with-ai`) to
ops/demo/content/ai.json (ops/demo/frozen.py). Commit the file; bump seed.VERSION."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from ops.demo import frozen


class Command(BaseCommand):
    help = "Freeze the AI readings of the demo's seed into ops/demo/content/ai.json."

    def handle(self, *args, **opts):
        if not settings.DEMO_MODE:
            raise CommandError("demo_freeze runs only with DEMO_MODE=1.")
        from ops import conf
        if not conf.get(frozen.FINGERPRINT_KEY):
            raise CommandError("No demo seed here: run demo_seed --with-ai first.")
        n = frozen.freeze()
        self.stdout.write(f"{n} rows written to {frozen.PATH}")
