from config.settings.oauth import oauth2_provider_settings

from .base import *  # noqa: F403 — settings modules compose by star-import, by convention
from .base import BASE_DIR, CHANNEL_LAYERS, PUBLIC_BASE_URL, Q_CLUSTER, STORAGES, env

DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "0.0.0.0"]

# Dev/tests: serve static files straight from the app static/ dirs without requiring
# `collectstatic` to populate WhiteNoise's hashed manifest. Manifest stays in prod.
# Copy instead of mutating: base.STORAGES is shared with every other settings
# module that imports base.
# Attachments (K85) without the ATTACHMENTS_S3_* variables: a local folder,
# out of git. The tests point it at a temporary directory (apps/conftest.py).
STORAGES = {
    "attachments": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": env("ATTACHMENTS_ROOT", default=str(BASE_DIR / ".attachments"))},
    },
    **STORAGES,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
# Let WhiteNoise serve from the app finders instead of STATIC_ROOT, which does
# not exist locally (no collectstatic). Also silences its "No directory at
# staticfiles/" warning in the test run.
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = True

# The admin is always on locally (K448); production needs DJANGO_ADMIN_ENABLED.
DJANGO_ADMIN_ENABLED = True

# Run async tasks inline so dev doesn't need a separate `qcluster` process.
# Requests block until the job finishes — fine locally.
Q_CLUSTER = {**Q_CLUSTER, "sync": True}

# Never send real email from the dev settings: messages go to stdout.
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.console.EmailBackend",
    },
}

# Without a local Redis, live updates still work in one dev process (and in
# the tests): the in-memory layer never crosses processes, so production
# never uses it.
if not CHANNEL_LAYERS:
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

# OAuth for /mcp on (K107) without configuring anything: runserver's address.
# Set PUBLIC_BASE_URL in .env when serving on another port.
PUBLIC_BASE_URL = PUBLIC_BASE_URL or "http://localhost:8000"
OAUTH2_PROVIDER = oauth2_provider_settings(PUBLIC_BASE_URL)

# Never send analytics from the dev settings (the tests run on them), even
# with a key in .env: events would mix with production's (K206).
AMPLITUDE_API_KEY = ""

# Public forms (K135.2): Cloudflare's test keys, which always pass, so a
# form works locally with no account. The tests never reach Cloudflare: they
# fake captcha_gateway (or serve siteverify themselves).
TURNSTILE_SITE_KEY = env("TURNSTILE_SITE_KEY", default="1x00000000000000000000AA")
TURNSTILE_SECRET_KEY = env(  # pragma: allowlist secret
    "TURNSTILE_SECRET_KEY", default="1x0000000000000000000000000000000AA"
)
