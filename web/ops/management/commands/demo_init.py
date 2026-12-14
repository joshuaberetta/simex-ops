"""The public demo's registry tables in the public schema (ops/demo/registry.py). Idempotent;
run at the demo instance's start. Never migrates public: it holds no Django tables."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from ops.demo import registry


class Command(BaseCommand):
    help = "Create the demo's registry tables (DEMO_MODE=1, Postgres)."

    def handle(self, *args, **opts):
        if not settings.DEMO_MODE or connection.vendor != "postgresql":
            raise CommandError("demo_init runs only with DEMO_MODE=1 on Postgres.")
        registry.init()
        self.stdout.write("Demo registry ready.")
