from django.apps import AppConfig


class OpsConfig(AppConfig):
    name = "ops"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import accounts, activity  # noqa: F401  (auth signals: sign-in log, logins remembered here)
        from . import reqcache
        reqcache.connect()
        from . import demo
        demo.connect()  # the public demo: a new connection starts in the current sandbox (ops/demo/)
        from .demo import guard
        guard.connect()  # ... and its role logins stay as the seed made them
        from .demo import limits
        limits.connect()  # ... and SimexOS AI's spending counted across its sandboxes
        from .demo import clock
        clock.freeze_from_env()  # the screenshots' server only (SIMEX_SHOT_NOW)
        from .demo import teammates
        teammates.connect()  # the demo's AI teammates in Messenger (DEMO_MODE only)  # a request's memo empties when a Setting, Sender, Team or Person changes
