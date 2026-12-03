from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP
from psycopg_pool import ConnectionPool

from config.settings.lifecycle import lifecycle_emails_start
from config.settings.oauth import oauth2_provider_settings, public_base_url

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    WEBHOOK_ALLOW_PRIVATE_HOSTS=(bool, False),
    ALLOWED_HOSTS=(list, []),
)


def find_env_file(base_dir: Path) -> Path | None:
    """Locate the .env file: base_dir/.env, or, when base_dir is a git worktree
    created under <repo>/.claude/worktrees/<name>/, the main checkout's .env —
    so worktrees inherit it without a copy or symlink.

    Never looks further up: a stray .env in a parent folder (e.g. ~/.env) must
    not silently configure this project.
    """
    primary = base_dir / ".env"
    if primary.exists():
        return primary
    worktrees_dir = base_dir.parent
    if worktrees_dir.name == "worktrees" and worktrees_dir.parent.name == ".claude":
        main_checkout_env = worktrees_dir.parent.parent / ".env"
        if main_checkout_env.exists():
            return main_checkout_env
    return None


_env_file = find_env_file(BASE_DIR)
if _env_file is not None:
    environ.Env.read_env(_env_file)

# Required in every environment: django-environ raises ImproperlyConfigured
# when the variable is absent, so a process without a SECRET_KEY or a
# DATABASE_URL never gets as far as serving a request. prod.py adds the
# production-only requirements on top (ALLOWED_HOSTS, no wildcards).
SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_q",
    "oauth2_provider",
    "apps.accounts",
    "apps.analytics",
    "apps.agents",
    "apps.boards",
    "apps.dispatches",
    "apps.integrations",
    "apps.lifecycle",
    "apps.oauth",
    "apps.playbooks",
    "apps.tasks",
    "apps.workspaces",
    "core",
]

# django-q2: ORM broker (Postgres) so we don't need a separate Redis service.
# The web service enqueues; a second Railway service runs `python manage.py qcluster`
# (see scripts/worker.sh) to consume.
Q_CLUSTER = {
    "name": "kanban",
    "workers": 2,
    # 5-minute ceiling per job. Outbound webhook dispatches are short; a wedged
    # worker must not hold a slot forever. `retry` MUST stay above `timeout` —
    # otherwise the broker re-enqueues a still-running job and the same
    # dispatch fires twice.
    "timeout": 300,
    "retry": 360,
    # Failed jobs are recorded, not retried automatically. Reprocessing is a
    # deliberate action (`manage.py failed_jobs --requeue`) and must be idempotent — see
    # CLAUDE.md § "Idempotency".
    "max_attempts": 1,
    "ack_failures": True,
    "queue_limit": 50,
    "bulk": 10,
    "orm": "default",
    "catch_up": False,
}

# Live board updates (K38): a committed change tells every open board of
# the workspace over WebSocket (Django Channels), and the page re-reads
# /live. The web processes share the message through Redis. Without
# REDIS_URL there is no channel layer: the WebSocket route is not mounted,
# nothing is sent, and open boards keep their 8 s poll (tasks/live.js).
REDIS_URL = env("REDIS_URL", default=None)
CHANNEL_LAYERS = (
    {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            # A Redis that cannot be reached must cost a write (and the slot
            # it holds in the request limiter) a second, not 5: the signal
            # is best effort. Reads wait longer than channels-redis's own 5 s
            # blocking read (brpop_timeout), or every socket would drop.
            "CONFIG": {
                "hosts": [{"address": REDIS_URL, "socket_connect_timeout": 1, "socket_timeout": 10}]
            },
        }
    }
    if REDIS_URL
    else {}
)

# Caches (K135.2). "default" is Django's own per-process memory cache, as
# before. "ratelimit" holds the public forms' counters (ADR-003): in the
# Redis that already carries the channel layer when there is one, so every
# web process counts together; else per process (dev, tests). A Redis that
# cannot be reached must cost a sending a second at most: the form falls
# back to a per-form count in the database (send_form).
CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "ratelimit": (
        {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "ratelimit",
            "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
        }
        if REDIS_URL
        else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "ratelimit"}
    ),
}

# Public forms' spam check (K135.2, ADR-003): Cloudflare Turnstile keys of
# this instance. Without both a form takes nothing ("Needs spam check").
# dev.py defaults them to Cloudflare's test keys.
TURNSTILE_SITE_KEY = env("TURNSTILE_SITE_KEY", default="")
TURNSTILE_SECRET_KEY = env("TURNSTILE_SECRET_KEY", default="")

# The request header (META name) the proxy puts the client's IP in; empty:
# the socket's peer (REMOTE_ADDR), right when nothing sits in front. Only
# the public forms' rate limit reads it (ADR-003, "Client IP").
CLIENT_IP_HEADER = env("CLIENT_IP_HEADER", default="")

# Requests of one web process running at once; the rest wait their turn
# (core/middleware.py). Each running request may hold one Postgres
# connection, so the web uses at most WEB_CONCURRENCY x this many.
WEB_MAX_CONCURRENT_REQUESTS = env.int("WEB_MAX_CONCURRENT_REQUESTS", default=8)

# K243: an /mcp request still running after this many seconds, counting the
# wait for a slot above, gets a 503 the agent retries (core/middleware.py).
MCP_REQUEST_TIMEOUT_SECONDS = env.float("MCP_REQUEST_TIMEOUT_SECONDS", default=30.0)

# K361: images only from the app itself. A Mermaid label is HTML (it wraps
# inside its box only then), and HTML can hold an <img>, a url() or an
# <image> that the browser fetches while the library draws: this policy is
# what stops that. data: and blob: are what the library and the attachment
# viewer use. Nothing in the app shows an image from elsewhere (core/rich_text.py
# turns an outside image into a link). A view that sets its own
# Content-Security-Policy (attachments, OAuth consent, public form) keeps it:
# the middleware does not overwrite one already on the response.
SECURE_CSP = {"img-src": [CSP.SELF, "data:", "blob:"]}

MIDDLEWARE = [
    # First (K246): www.<PUBLIC_BASE_URL host> gets a 301 to PUBLIC_BASE_URL
    # before the Host check (www is not in ALLOWED_HOSTS) and without a slot.
    "core.middleware.CanonicalHostMiddleware",
    # Before the slot (K243): the /mcp deadline counts the wait for one too.
    "core.middleware.McpTimeoutMiddleware",
    # Then: a request waiting for a slot holds nothing yet.
    "core.middleware.ConcurrencyLimitMiddleware",
    # Right after it: times everything the request does once it has a slot.
    "core.middleware.ServerTimingMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # K361: SECURE_CSP below on every response that has no policy of its own.
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Secure by default: every view requires a signed-in person unless it is
    # marked @login_not_required (healthz, login). A new view cannot be left
    # public by forgetting a mixin.
    # htmx requests get HX-Redirect instead of the 302 (K214.2).
    "core.middleware.HtmxLoginRequiredMiddleware",
    # Right after the sign-in (K395.4): an id on a board the person does
    # not open is 404 before any view runs (core/reach.py).
    "core.middleware.BoardReachMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # K157.5: a write refused because its board is archived goes to the
    # board's settings instead of a 500.
    "core.middleware.BoardArchivedMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "core" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.current_person",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": env.db("DATABASE_URL")}

# Connection pool per process (K84.1): without it every request opens and
# closes its own Postgres connection (5-12 ms locally, more with TLS in
# production). Off unless DB_POOL_MAX_SIZE is set: scripts/entrypoint.sh
# turns it on for the web; the django-q worker forks its processes, which a
# pool (its background threads and open sockets) does not survive, so
# scripts/worker.sh keeps it off. The web uses at most WEB_CONCURRENCY x
# DB_POOL_MAX_SIZE connections; that must fit Postgres' max_connections.
DB_POOL_MAX_SIZE = env.int("DB_POOL_MAX_SIZE", default=0)
if DB_POOL_MAX_SIZE < 0:
    raise ImproperlyConfigured("DB_POOL_MAX_SIZE must be 0 (no pool) or a positive size")
if DB_POOL_MAX_SIZE:
    # min_size 1: an idle process holds one connection, not psycopg's 4.
    # check: a pooled connection can die while idle (a Postgres restart or
    # failover, the network dropping it); the pool tests it before handing
    # it out and opens a new one instead, so the request does not get a 500.
    # timeout: getconn()'s single deadline, the check included. It must exceed
    # prod's tcp_user_timeout + connect_timeout (10 + 5 s), so a check stuck
    # on a dead socket still leaves time to open a fresh connection (SYMBAN-8).
    DATABASES["default"]["OPTIONS"] = {
        **DATABASES["default"].get("OPTIONS", {}),
        "pool": {
            "min_size": 1,
            "max_size": DB_POOL_MAX_SIZE,
            "check": ConnectionPool.check_connection,
            "timeout": 30,
        },
    }

LOGIN_URL = "core:login"
LOGIN_REDIRECT_URL = "core:my_boards"
LOGOUT_REDIRECT_URL = "core:signed_out"

# K214: an expired form gets Symban's page, rendered without the request.
CSRF_FAILURE_VIEW = "core.views.csrf_failure_view"

# /login/ signs people in by email (EmailBackend); the admin keeps Django's
# username login (ModelBackend). See core/auth_backends.py for why the two
# never answer each other's credentials.
AUTHENTICATION_BACKENDS = [
    "core.auth_backends.EmailBackend",
    "django.contrib.auth.backends.ModelBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# UI is English only for now; no `locale/` and no translation catalogs yet.
LANGUAGE_CODE = "en"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# No STATICFILES_DIRS: core is an installed app, so core/static is already
# found by AppDirectoriesFinder.

# Task attachments (K85) have their own storage alias, so `default` stays
# as it is. With the four ATTACHMENTS_S3_* variables they go to a private
# S3-compatible bucket (Cloudflare R2, approval #38): no public ACL, no
# signed URLs (the app streams every download after its own access check),
# keys that are ids only, so nothing is ever overwritten. Without them
# base.py defines no alias: attachments are off, which production reports
# through a deploy check (apps/tasks/checks.py) and dev.py replaces with a
# local folder. Never local disk in production: the container's disk is
# read-only and gone on every deploy.
ATTACHMENTS_S3_VARIABLES = (
    "ATTACHMENTS_S3_BUCKET",
    "ATTACHMENTS_S3_ENDPOINT_URL",
    "ATTACHMENTS_S3_ACCESS_KEY_ID",
    "ATTACHMENTS_S3_SECRET_ACCESS_KEY",
)
_attachments_s3 = {name: env(name, default="") for name in ATTACHMENTS_S3_VARIABLES}
if any(_attachments_s3.values()) and not all(_attachments_s3.values()):
    _missing = [name for name, value in _attachments_s3.items() if not value]
    raise ImproperlyConfigured(
        f"Attachments need all four ATTACHMENTS_S3_* variables or none; missing {_missing}"
    )
_ATTACHMENTS_STORAGE = (
    {
        "attachments": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "bucket_name": _attachments_s3["ATTACHMENTS_S3_BUCKET"],
                "endpoint_url": _attachments_s3["ATTACHMENTS_S3_ENDPOINT_URL"],
                "access_key": _attachments_s3["ATTACHMENTS_S3_ACCESS_KEY_ID"],
                "secret_key": _attachments_s3["ATTACHMENTS_S3_SECRET_ACCESS_KEY"],
                "region_name": "auto",
                "signature_version": "s3v4",
                "default_acl": None,
                "querystring_auth": False,
                "file_overwrite": True,
            },
        }
    }
    if all(_attachments_s3.values())
    else {}
)

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    **_ATTACHMENTS_STORAGE,
}
# WhiteNoise's own type table has no .vtt and falls back to octet-stream;
# browsers ignore a captions <track> served with any type but text/vtt (K273).
WHITENOISE_MIMETYPES = {".vtt": "text/vtt"}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Passwords and confirmation tokens marked with Django's sensitive_variables
# / sensitive_post_parameters stay out of error reports in DEBUG too
# (core.reporting). Django's own filter turns that off when DEBUG is on.
DEFAULT_EXCEPTION_REPORTER_FILTER = "core.reporting.SensitiveReporterFilter"

# Email to a board (K136): Resend receives on in.symban.app, in the same
# account as password reset (approval #55), and posts each email's metadata
# to /hooks/email/resend/, signed with the webhook's `whsec_` secret. The
# worker reads the body with the API key (Full access: reading received
# email is not "Sending access"). Without both, receiving is off and
# `check --deploy` says so (integrations.I001).
RESEND_INBOUND_API_KEY = env("RESEND_INBOUND_API_KEY", default="")
RESEND_INBOUND_WEBHOOK_SECRET = env("RESEND_INBOUND_WEBHOOK_SECRET", default="")

# Email (K117): password reset links, sent through Resend's HTTPS API by
# our own backend (K127, apps/accounts/gateways/resend_backend.py; standard
# library, no new dependency). It replaced the SMTP relay of approval #45:
# the host's outbound network never reached port 587. Django 6.1 configures
# sending in MAILERS and refuses the old EMAIL_* settings next to it, so the
# Resend API key is read from the env into the mailer's OPTIONS. The
# variable keeps its SMTP-era name, EMAIL_HOST_PASSWORD: renaming it would
# mean touching production's variables. Both variables or neither: a key
# without a sender (or the other way round) is a typo that would only show
# on the first reset, so it refuses to boot. Neither: no mailer, password
# reset is off, and `check --deploy` says so (accounts.I001). dev.py prints
# mail to the console; the test runner swaps every mailer for locmem.
EMAIL_VARIABLES = ("EMAIL_HOST_PASSWORD", "DEFAULT_FROM_EMAIL")
_email = {name: env(name, default="") for name in EMAIL_VARIABLES}
if any(_email.values()) and not all(_email.values()):
    _missing_email = [name for name, value in _email.items() if not value]
    raise ImproperlyConfigured(
        f"Email needs both EMAIL_HOST_PASSWORD and DEFAULT_FROM_EMAIL or neither; "
        f"missing {_missing_email}"
    )
MAILERS = (
    {
        "default": {
            "BACKEND": "apps.accounts.gateways.resend_backend.EmailBackend",
            "OPTIONS": {
                "api_key": _email["EMAIL_HOST_PASSWORD"],
                # A job slot, not a request, waits on it; still short, so an
                # API that hangs fails the job instead of holding the slot.
                "timeout": 10,
            },
        }
    }
    if all(_email.values())
    else {}
)
DEFAULT_FROM_EMAIL = _email["DEFAULT_FROM_EMAIL"] or "Symban <no-reply@symban.app>"
# A reset link works once (Django's token changes with the password) and for
# an hour (approval #45, decision 5): Django's 3 days is a long window for a
# link sitting in an inbox.
PASSWORD_RESET_TIMEOUT = 3600

# Inviting people to a workspace by email (K141.2). Off until K143 ships
# (a removed person's workspace and agent tokens are revoked with them):
# without it, someone invited and later removed would keep the tokens they
# saw. Off, the Members page shows no invite form and the invite URLs,
# the accept page included, 404.
INVITATIONS_ENABLED = env.bool("INVITATIONS_ENABLED", default=False)
# How many invitation emails an owner may ask to send, and how many a
# workspace may, counting a new invite and a resend together (K145).
# Rolling windows, the same kind of knob as OAUTH_DCR_MAX_PER_HOUR.
# Small on purpose: the message leaves our domain with the workspace name
# and the inviter's name as free text. K437 (the owner, approval 626) raised
# them so one owner can paste a list of up to 50 addresses (the cap of one
# invite) in one go, and a second owner can do the same in that hour.
# Raise the variables when a workspace needs more.
INVITATION_OWNER_MAX_PER_HOUR = env.int("INVITATION_OWNER_MAX_PER_HOUR", default=50)
INVITATION_OWNER_MAX_PER_DAY = env.int("INVITATION_OWNER_MAX_PER_DAY", default=100)
INVITATION_WORKSPACE_MAX_PER_HOUR = env.int("INVITATION_WORKSPACE_MAX_PER_HOUR", default=100)
INVITATION_WORKSPACE_MAX_PER_DAY = env.int("INVITATION_WORKSPACE_MAX_PER_DAY", default=200)

# Public sign-up (K166): anyone can ask for an account by email. Off by
# default, so it opens only when wanted and closes again during an abuse
# wave. Off, no sign-up email is sent (queued jobs are discarded) and no
# account is created. It also needs email and the Turnstile keys.
SIGNUP_ENABLED = env.bool("SIGNUP_ENABLED", default=False)

# The Django admin (K448): off unless the variable says true, so a server
# that never heard of it serves no /admin/ at all (config/urls.py does not
# register the route: 404). Any value that is not a true one ("yes?", a
# typo) also leaves it off: failing closed beats refusing to boot. Staff
# chores are manage.py commands (createsuperuser, changepassword,
# failed_jobs). Turning it on = set the variable and deploy.
DJANGO_ADMIN_ENABLED = env.bool("DJANGO_ADMIN_ENABLED", default=False)

# Activation and reactivation emails to new owners (K322, apps/lifecycle).
# Off until the owner approves Growth's texts. On, only people who signed up
# from LIFECYCLE_EMAILS_START on get them (refuses to boot without it), and
# never the owners of the internal workspaces listed (the owner's is 1). The
# delays are in apps/lifecycle/domain/timing.py, not here.
LIFECYCLE_EMAILS_ENABLED = env.bool("LIFECYCLE_EMAILS_ENABLED", default=False)
LIFECYCLE_EMAILS_START = lifecycle_emails_start(
    env("LIFECYCLE_EMAILS_START", default=""), enabled=LIFECYCLE_EMAILS_ENABLED
)
LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES = tuple(
    env.list("LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES", cast=int, default=[1])
)

# Onboarding events (K326.5): each external sign-up and its workspace's
# first milestones are POSTed, signed with the secret, to this URL: the
# public URL of a generic JSON integration (/hooks/<public_id>/), as any
# outside system would send them. https only (http to localhost in
# development). Without both nothing is recorded, so turning them on later
# sends no old events; `check --deploy` warns when only one is set.
# INTERNAL_USER_IDS (comma-separated user ids) are the team's own people:
# their sign-ups, and anyone joining a workspace one of them owns, send
# nothing.
ONBOARDING_EVENTS_URL = env("ONBOARDING_EVENTS_URL", default="")
ONBOARDING_EVENTS_SECRET = env("ONBOARDING_EVENTS_SECRET", default="")
INTERNAL_USER_IDS = env.list("INTERNAL_USER_IDS", cast=int, default=[])

# Webhook URLs must point to public hosts: loopback, private and link-local
# addresses are refused on save and on every send (SSRF). True lets a local
# receiver (http://localhost:8765/) be used in development; prod.py refuses
# to boot with it on.
WEBHOOK_ALLOW_PRIVATE_HOSTS = env("WEBHOOK_ALLOW_PRIVATE_HOSTS")

# OAuth for /mcp (K107). The origin the app is reached at, e.g.
# https://kanban.example.com: the OAuth issuer and the /mcp token audience,
# so it must not follow the request's Host (D6). Unset, Railway's injected
# domain is used; with neither, OAuth is off and `check --deploy` says so
# (oauth.I001). dev.py defaults it to http://localhost:8000.
PUBLIC_BASE_URL = public_base_url(
    env("PUBLIC_BASE_URL", default=""), env("RAILWAY_PUBLIC_DOMAIN", default="")
)
OAUTH2_PROVIDER = oauth2_provider_settings(PUBLIC_BASE_URL)
# The toolkit's default, spelled out: its Application is swappable, and a
# migration with a foreign key to it (agents 0014) needs the setting to exist.
# Not swapped (D2).
OAUTH2_PROVIDER_APPLICATION_MODEL = "oauth2_provider.Application"
# Dynamic client registration is open to anyone (an MCP client has no
# account yet): this caps it globally per hour (K107 D16).
OAUTH_DCR_MAX_PER_HOUR = env.int("OAUTH_DCR_MAX_PER_HOUR", default=60)
# The official MCP registry's HTTP domain check (K327): the record lines
# served at /.well-known/mcp-registry-auth. Public key only; the private key
# stays with whoever runs `mcp-publisher`. Empty: that path is a 404.
MCP_REGISTRY_AUTH = env.str("MCP_REGISTRY_AUTH", default="")

# Product analytics (K206): events go to Amplitude's HTTP API from the
# worker. The key is set only on the web and worker services in production,
# never in a file or a card. Empty: no event is recorded nor sent, and
# `check --deploy` says so (analytics.I001). dev.py forces it empty, so dev
# and the tests never send.
AMPLITUDE_API_KEY = env("AMPLITUDE_API_KEY", default="")

# Error reporting (K128). Read everywhere so `check --deploy` can say when it
# is off (observability.I001); only prod.py turns Sentry on, and only with it.
SENTRY_DSN = env("SENTRY_DSN", default="")

# Console is the primary sink: Railway collects stdout/stderr.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
    },
}
