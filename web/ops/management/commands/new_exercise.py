"""Clear the app for the next exercise (as Settings → New exercise): everything goes but ExCon's
own logins and, unless --reset-settings, the Settings. Take a backup first (manage.py backup).
    python manage.py new_exercise [--reset-settings] [--yes]"""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from ops import reset


class Command(BaseCommand):
    help = "Clear everything but ExCon's logins (and the Settings) for the next exercise."

    def add_arguments(self, p):
        p.add_argument("--reset-settings", action="store_true", help="Settings back to their defaults too")
        p.add_argument("--yes", action="store_true", help="Don't ask for confirmation")

    def handle(self, *args, **opts):
        db = connection.settings_dict
        if not opts["yes"]:
            answer = input(f"This deletes the whole exercise in {db.get('NAME')} on {db.get('HOST') or 'this machine'}, "
                           "all but ExCon's logins. Type NEW EXERCISE: ")
            if answer.strip().upper() != "NEW EXERCISE":
                raise CommandError("Nothing deleted.")
        n = reset.new_exercise(keep_settings=not opts["reset_settings"], user="manage.py")
        self.stdout.write(", ".join(f"{v} {k}" for k, v in n.items() if k != "kept")
                          + f" deleted; {n['kept']} ExCon login(s) kept.")
