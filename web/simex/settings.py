"""Django settings for SimexOS. Deployment config and secrets come from the environment;
everything ExCon changes during the exercise lives in the database (ops.conf)."""

import os
import re
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env(key, default=None):
    v = os.environ.get(key)
    return v if v not in (None, "") else default


PUBLIC_URL = env("PUBLIC_URL", "http://127.0.0.1:8000")  # production: https://ops.humex.org
PRODUCTION = PUBLIC_URL.startswith("https://")
SECRET_KEY = env("SECRET_KEY") or ("" if PRODUCTION else "dev-only-secret")
if not SECRET_KEY:
    raise SystemExit("SECRET_KEY must be set in production.")
DEBUG = not PRODUCTION and env("DEBUG", "1") == "1"  # never in production, whatever the environment says


def _hostname(url):
    return url.split("://", 1)[-1].split("/")[0].split(":")[0]


# Participants' SimexOS Mail on its own host, served by this same app (production:
# https://mail.humex.org; ops.middleware.MailHost splits the paths). Unset: all on PUBLIC_URL.
MAIL_URL = (env("MAIL_URL") or "").rstrip("/")
MAIL_HOST = _hostname(MAIL_URL) if MAIL_URL else ""
_host = _hostname(PUBLIC_URL)
ALLOWED_HOSTS = [h for h in env("ALLOWED_HOSTS", f"{_host},{MAIL_HOST}" + ("" if PRODUCTION else ",localhost,127.0.0.1,testserver")).split(",") if h]
# The app's old addresses, each sent on to its new one (ops.middleware.HostRename), e.g.
# "ops.simex.kobolabs.dev=ops.humex.org,mail.simex.kobolabs.dev=mail.humex.org": bookmarks, links
# in old mail and QR codes on printed login slips keep working; email webhooks are still served.
HOST_RENAMES = dict(p.strip().lower().split("=", 1) for p in (env("HOST_RENAMES") or "").split(",") if "=" in p)
ALLOWED_HOSTS += [h for h in HOST_RENAMES if h not in ALLOWED_HOSTS]
CSRF_TRUSTED_ORIGINS = [u for u in (PUBLIC_URL.rstrip("/"), MAIL_URL) if u]
# Scenario websites on hosts of their own (ops/website.py, Site.host; middleware.SiteHost), served by
# this same app: each must be a subdomain of the parent domain the session is shared on, so a site's
# password sticks there too.
WEB_HOSTS = [h.strip().lower() for h in (env("WEB_HOSTS") or "").split(",") if h.strip()]
ALLOWED_HOSTS += [h for h in WEB_HOSTS if h not in ALLOWED_HOSTS]
# (Never in CSRF_TRUSTED_ORIGINS: they serve uploaded pages. Their own forms post to themselves.)
# The public landing page (ops/views_landing.py; middleware.Landing), e.g. "humex.org,www.humex.org":
# the first is its address, the others are sent there. Nothing else of the app is served on them.
LANDING_HOSTS = [h.strip().lower() for h in (env("LANDING_HOSTS") or "").split(",") if h.strip()]
ALLOWED_HOSTS += [h for h in LANDING_HOSTS if h not in ALLOWED_HOSTS]

# The ExCon superuser created by `manage.py seed_simex` (and on every start in Docker).
APP_USERNAME = env("APP_USERNAME", "undac")
APP_PASSWORD = env("APP_PASSWORD", None if PRODUCTION else "nairobi2026")

# Email channel (optional): Resend, like the FastAPI app.
RESEND_API_KEY = env("RESEND_API_KEY")
RESEND_WEBHOOK_SECRET = env("RESEND_WEBHOOK_SECRET")
MAIL_DOMAIN = env("MAIL_DOMAIN", "simex.kobolabs.dev")
MAILER = env("MAILER", "resend" if RESEND_API_KEY else "log")
RESEND_MIN_INTERVAL = float(env("RESEND_MIN_INTERVAL", "0.6"))
TICK_SECONDS = float(env("TICK_SECONDS", "10"))

# The source code (AGPL-3.0, which asks that network users are offered it), linked in the app's footers.
SOURCE_URL = env("SOURCE_URL", "https://github.com/joshuaberetta/simex-ops")
# What the app is, for people and for the filters of corporate networks (ops/middleware.Crawlers):
# the privacy page (on the landing host when there is one) and security.txt's contact.
PRIVACY_URL = f"https://{LANDING_HOSTS[0]}/privacy/" if LANDING_HOSTS and PRODUCTION else "/privacy/"
PRIVACY_HOSTING = env("PRIVACY_HOSTING", "On servers in Frankfurt (EU), with DigitalOcean.")  # the privacy page's "Where it is kept"
SECURITY_CONTACT = env("SECURITY_CONTACT", SOURCE_URL.rstrip("/") + "/security/advisories/new")

# Push notifications for new SimexOS Mail (optional, ops/push.py): a VAPID key pair, made with
# `manage.py vapid_keys`. Only the private key is set; the public key is derived from it.
VAPID_PRIVATE_KEY = env("VAPID_PRIVATE_KEY")
VAPID_SUBJECT = env("VAPID_SUBJECT", f"mailto:excon@{MAIL_DOMAIN}")

# Claude analysis of replies (optional, ops/ai.py): "anthropic" (ANTHROPIC_API_KEY), "bedrock"
# (AWS credentials: AWS_BEARER_TOKEN_BEDROCK, or a profile / SSO session locally) or "off".
# Files' bytes (ops/blobstore.py): "s3" (DO Spaces, the SPACES_* below), "local" (BLOB_ROOT) or
# "db" (in the database, as before; the default until a store is set).
BLOB_STORE = env("BLOB_STORE", "db")
BLOB_ROOT = env("BLOB_ROOT", str(BASE_DIR / "blobs"))
# The folder of this instance's files in the store. Two instances sharing a bucket need their own
# (the sweep deletes whatever this instance's database doesn't hold): e.g. blobs-nbo27.
BLOB_PREFIX = env("BLOB_PREFIX", "blobs")
if not re.match(r"^[a-z0-9][a-z0-9._-]{0,62}$", BLOB_PREFIX):
    raise SystemExit("BLOB_PREFIX: lower-case letters, digits, dots, dashes and underscores.")
SPACES_KEY = env("SPACES_KEY")
SPACES_SECRET = env("SPACES_SECRET")
SPACES_BUCKET = env("SPACES_BUCKET", "")
SPACES_REGION = env("SPACES_REGION", "fra1")
SPACES_ENDPOINT = env("SPACES_ENDPOINT", "")
BLOB_REDIRECT = env("BLOB_REDIRECT", "0") == "1"  # downloads straight from Spaces (a link valid a few minutes)

ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
AI_PROVIDER = env("AI_PROVIDER") or ("anthropic" if ANTHROPIC_API_KEY else
                                     "bedrock" if env("AWS_BEARER_TOKEN_BEDROCK") else "off")
AI_REGION = env("AWS_REGION", "us-east-1")
AI_MODEL_FAST = env("AI_MODEL_FAST")  # default: Claude Haiku 5.5 (us.anthropic.claude-haiku-5-5 on Bedrock)
AI_MODEL_DEEP = env("AI_MODEL_DEEP")  # default: Claude Sonnet 5.5

# The public demo (ops/demo/, web/docs/DEMO_PLAN.md): a separate deployment where each visitor
# gets a sandbox of a made-up exercise. Off (production, the tests' defaults): nothing changes.
DEMO_MODE = env("DEMO_MODE", "0") == "1"
DEMO_MAX_SANDBOXES = int(env("DEMO_MAX_SANDBOXES", "40"))  # live at once
DEMO_POOL = int(env("DEMO_POOL", "6"))  # built ahead, waiting for a visitor
DEMO_IDLE_MINUTES = int(env("DEMO_IDLE_MINUTES", "60"))
DEMO_MAX_HOURS = float(env("DEMO_MAX_HOURS", "4"))
DEMO_AI_CALLS = int(env("DEMO_AI_CALLS", "60"))  # model calls per sandbox
DEMO_AI_DAILY_USD = float(env("DEMO_AI_DAILY_USD", "5"))  # the whole instance, per day
DEMO_PER_IP_HOUR = int(env("DEMO_PER_IP_HOUR", "12"))  # new sandboxes per IP address per hour (an office shares one)
DEMO_MAX_UPLOAD_MB = int(env("DEMO_MAX_UPLOAD_MB", "2"))
DEMO_SANDBOX_MB = int(env("DEMO_SANDBOX_MB", "25"))  # files per sandbox, in all
DEMO_TOOL_TURNS = int(env("DEMO_TOOL_TURNS", "4"))  # model turns of a tool loop
DEMO_ADMIN_PASSWORD = env("DEMO_ADMIN_PASSWORD")
# On production: the demo instance's start page, for the landing page's Try the demo ("" no button).
DEMO_URL = env("DEMO_URL", "")
# Before the names of the cookies set on the parent domain (the session, the logins remembered,
# signed out, the demo's sandbox), so another instance on a sibling host (the demo, demo_) doesn't
# fight production's. csrftoken and simex_light are host-only, never sent to a sibling: unprefixed.
COOKIE_PREFIX = env("COOKIE_PREFIX", "")
if not re.match(r"^[A-Za-z0-9_]*$", COOKIE_PREFIX):
    raise SystemExit("COOKIE_PREFIX: letters, digits and underscores only.")
LOGINS_COOKIE = COOKIE_PREFIX + "simex_logins"  # ops/accounts.py
SIGNED_OUT_COOKIE = COOKIE_PREFIX + "simex_signed_out"  # views_inbox.SIGNED_OUT
DEMO_COOKIE = COOKIE_PREFIX + "simex_demo"  # the visitor's sandbox (ops/demo/)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "ops",
]

MIDDLEWARE = [
    "ops.middleware.HealthCheck",
    "ops.demo.middleware.DemoSandbox",  # DEMO_MODE on Postgres only: the visitor's sandbox (ops/demo/)
    "ops.middleware.HostRename",
    "ops.demo.guard.Middleware",  # DEMO_MODE only: what the demo refuses (ops/demo/guard.py)
    "ops.middleware.Crawlers",  # robots.txt, security.txt, noindex outside the landing page
    "ops.reqcache.Middleware",  # a memo for one request (ops/reqcache.py)
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "ops.middleware.Sessions",  # Django's, but a dead session's request never deletes the cookie
    "django.middleware.common.CommonMiddleware",
    "ops.middleware.Landing",
    "ops.middleware.SiteHost",
    "ops.middleware.MailHost",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "ops.middleware.UploadCap",  # a POST far too large is refused before its body is read
    "ops.middleware.PrivatePages",  # a signed-in person's pages are never kept by a shared cache
    "ops.middleware.LastSeen",
    "ops.accounts.Middleware",  # the logins remembered in this browser (ops/accounts.py)
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "simex.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "ops.context.status",
        "ops.context.source",
        "ops.context.whatsnew",
        "ops.context.sim",
        "ops.context.accounts",
        "ops.context.one_app",
        "ops.context.demo",
    ]},
}]
WSGI_APPLICATION = "simex.wsgi.application"

DATABASES = {"default": dj_database_url.parse(env("DATABASE_URL", f"sqlite:///{BASE_DIR / 'simex-inbox.db'}"),
                                              conn_max_age=60)}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# "default" is each process's own memory; "shared" is seen by every gunicorn worker of the
# container (small files in its temp directory): who is writing an answer (ops/answered.py).
import tempfile  # noqa: E402
CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "shared": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
               "LOCATION": env("SHARED_CACHE_DIR", os.path.join(tempfile.gettempdir(), "simex-shared-cache")),
               "OPTIONS": {"MAX_ENTRIES": 2000}},
}
if DEMO_MODE:  # every cache key the current sandbox's own (ops/demo/)
    for _c in CACHES.values():
        _c["KEY_FUNCTION"] = "ops.demo.cache_key"

AUTH_PASSWORD_VALIDATORS = []  # exercise accounts; passwords are generated
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"

LANGUAGE_CODE = "en-gb"
TIME_ZONE = env("EXERCISE_TZ", "Africa/Nairobi")
USE_I18N = False
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {"staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage" if PRODUCTION
                            else "django.contrib.staticfiles.storage.StaticFilesStorage"}}

DATA_UPLOAD_MAX_MEMORY_SIZE = (DEMO_MAX_UPLOAD_MB + 1 if DEMO_MODE else 50) * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 5000

SESSION_COOKIE_AGE = 14 * 24 * 3600
# ops. and mail. share one session (cookie on their parent domain), so signing in on either works
# for both. Its own cookie name, so host-only cookies from before can't shadow it.
_parent = _host.split(".", 1)[-1]
SESSION_COOKIE_NAME = COOKIE_PREFIX + "sessionid"
if MAIL_HOST and MAIL_HOST.endswith("." + _host):  # the demo: demo.humex.org and mail.demo.humex.org
    SESSION_COOKIE_DOMAIN, SESSION_COOKIE_NAME = _host, COOKIE_PREFIX + "simex_session"
elif MAIL_HOST and MAIL_HOST != _host and _parent.count(".") and MAIL_HOST.endswith("." + _parent):
    SESSION_COOKIE_DOMAIN, SESSION_COOKIE_NAME = _parent, COOKIE_PREFIX + "simex_session"
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = PRODUCTION
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# Browsers keep to HTTPS (HSTS). HSTS_SUBDOMAINS=1 once every host under the parent domain is HTTPS.
SECURE_HSTS_SECONDS = int(env("HSTS_SECONDS", "31536000" if PRODUCTION else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env("HSTS_SUBDOMAINS", "0") == "1"
X_FRAME_OPTIONS = "SAMEORIGIN"  # email previews are sandboxed iframes on our own pages

LOGGING = {"version": 1, "disable_existing_loggers": False,
           "handlers": {"console": {"class": "logging.StreamHandler"}},
           "root": {"handlers": ["console"], "level": "INFO"}}
