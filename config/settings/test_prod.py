import importlib
import inspect
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

import environ
import psycopg
import pytest
from channels_redis.core import RedisChannelLayer
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import Client, override_settings
from django.urls import clear_url_caches
from psycopg_pool import ConnectionPool, PoolTimeout

import config.urls
from config.settings import base
from core import observability

SAFE_ENV_HOSTS = "localhost,127.0.0.1"

# Values base.py requires in every environment. The fixture sets them so the
# tests never depend on the developer's .env or on the CI job env.
REQUIRED_ENV_DEFAULTS = {
    # Strong enough for prod.py's guard (>= 50 chars, no insecure prefix).
    "SECRET_KEY": "test-only-secret-key-long-enough-for-the-prod-guard-0123456789",
    "DATABASE_URL": "postgres://x:x@localhost:5432/x",
}

# Optional inputs prod.py reads; cleared unless a test sets them explicitly.
OPTIONAL_ENV = (
    "ALLOWED_HOSTS",
    "RAILWAY_PUBLIC_DOMAIN",
    "WEBHOOK_ALLOW_PRIVATE_HOSTS",
    "REDIS_URL",
    "ATTACHMENTS_S3_BUCKET",
    "ATTACHMENTS_S3_ENDPOINT_URL",
    "ATTACHMENTS_S3_ACCESS_KEY_ID",
    "ATTACHMENTS_S3_SECRET_ACCESS_KEY",
    "DB_POOL_MAX_SIZE",
    "PUBLIC_BASE_URL",
    "EMAIL_HOST_PASSWORD",
    "DEFAULT_FROM_EMAIL",
    "SENTRY_DSN",
    "RAILWAY_GIT_COMMIT_SHA",
    "RAILWAY_ENVIRONMENT_NAME",
    "RAILWAY_SERVICE_NAME",
    "TURNSTILE_SITE_KEY",
    "TURNSTILE_SECRET_KEY",
    "CLIENT_IP_HEADER",
    "AMPLITUDE_API_KEY",
    "LIFECYCLE_EMAILS_ENABLED",
    "LIFECYCLE_EMAILS_START",
    "LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES",
    "DJANGO_ADMIN_ENABLED",
)


@pytest.fixture
def load_prod(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., ModuleType]]:
    """Import config.settings.prod from scratch under a fully controlled env.

    base is reloaded so it re-reads the env vars, and prod is dropped from
    sys.modules so its module-level code runs again (a plain import_module
    would return the cached module from a previous test). django-environ's
    .env loader is disabled for the duration so a local .env cannot fill in
    variables a test deliberately left unset.
    """

    def _load(
        allowed_hosts_env: str | None, *, unset: Iterable[str] = (), **extra_env: str
    ) -> ModuleType:
        values = {**REQUIRED_ENV_DEFAULTS, **extra_env}
        if allowed_hosts_env is not None:
            values["ALLOWED_HOSTS"] = allowed_hosts_env
        for name in unset:
            values.pop(name, None)
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        for name in (*OPTIONAL_ENV, *unset):
            if name not in values:
                monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(environ.Env, "read_env", lambda *args, **kwargs: None)
        importlib.reload(base)
        sys.modules.pop("config.settings.prod", None)
        return importlib.import_module("config.settings.prod")

    yield _load

    # Leave base as the rest of the suite expects it: real env, no leftovers.
    monkeypatch.undo()
    importlib.reload(base)
    sys.modules.pop("config.settings.prod", None)


@pytest.mark.unit
def test_prod_disables_debug(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.DEBUG is False


@pytest.mark.unit
def test_prod_allows_railway_healthcheck_host(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    assert "healthcheck.railway.app" in prod.ALLOWED_HOSTS


@pytest.mark.unit
def test_prod_appends_railway_public_domain(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, RAILWAY_PUBLIC_DOMAIN="kanban.up.railway.app")

    assert "kanban.up.railway.app" in prod.ALLOWED_HOSTS
    assert "https://kanban.up.railway.app" in prod.CSRF_TRUSTED_ORIGINS


@pytest.mark.unit
def test_prod_copies_allowed_hosts_instead_of_mutating_base(
    load_prod: Callable[..., ModuleType],
) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.ALLOWED_HOSTS is not base.ALLOWED_HOSTS
    assert base.ALLOWED_HOSTS == ["localhost", "127.0.0.1"]


@pytest.mark.unit
def test_prod_refuses_to_boot_without_allowed_hosts(
    load_prod: Callable[..., ModuleType],
) -> None:
    with pytest.raises(ImproperlyConfigured, match="ALLOWED_HOSTS is required"):
        load_prod(None)


@pytest.mark.unit
def test_prod_boots_with_only_the_railway_domain(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(None, RAILWAY_PUBLIC_DOMAIN="kanban.up.railway.app")

    assert prod.ALLOWED_HOSTS == ["kanban.up.railway.app", "healthcheck.railway.app"]


@pytest.mark.unit
@pytest.mark.parametrize("wildcard", ["*", ".example.com"])
def test_prod_rejects_wildcard_host_from_env(
    load_prod: Callable[..., ModuleType], wildcard: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match="ALLOWED_HOSTS"):
        load_prod(f"{SAFE_ENV_HOSTS},{wildcard}")


@pytest.mark.unit
@pytest.mark.parametrize("required", ["SECRET_KEY", "DATABASE_URL"])
def test_prod_refuses_to_boot_without_required_env(
    load_prod: Callable[..., ModuleType], required: str
) -> None:
    # base.py reads these without a default, so the process dies at import
    # time instead of answering requests with a broken configuration.
    with pytest.raises(ImproperlyConfigured, match=required):
        load_prod(SAFE_ENV_HOSTS, unset=(required,))


@pytest.mark.unit
def test_prod_exempts_healthz_from_ssl_redirect(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.SECURE_SSL_REDIRECT is True
    assert prod.SECURE_REDIRECT_EXEMPT == [r"^healthz$"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "weak_key",
    [
        pytest.param("x" * 49, id="shorter-than-50"),
        pytest.param("change-me-" + "x" * 60, id="change-me-prefix"),
        pytest.param("django-insecure-" + "x" * 60, id="django-insecure-prefix"),
    ],
)
def test_prod_refuses_to_boot_with_weak_secret_key(
    load_prod: Callable[..., ModuleType], weak_key: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match="SECRET_KEY is too weak"):
        load_prod(SAFE_ENV_HOSTS, SECRET_KEY=weak_key)


@pytest.mark.unit
def test_prod_boots_with_a_50_char_secret_key(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, SECRET_KEY="k" * 50)

    assert prod.SECRET_KEY == "k" * 50


@pytest.mark.unit
def test_prod_rejects_the_env_example_secret_key(load_prod: Callable[..., ModuleType]) -> None:
    # Copying .env.example into a production environment must not boot.
    env_example = Path(__file__).resolve().parents[2] / ".env.example"
    placeholder = environ.Env.parse_value(
        next(
            line.split("=", 1)[1]
            for line in env_example.read_text().splitlines()
            if line.startswith("SECRET_KEY=")
        ),
        str,
    )

    with pytest.raises(ImproperlyConfigured, match="SECRET_KEY is too weak"):
        load_prod(SAFE_ENV_HOSTS, SECRET_KEY=placeholder)


@pytest.mark.unit
def test_prod_silences_only_the_staged_hsts_warnings(load_prod: Callable[..., ModuleType]) -> None:
    # CI fails `check --deploy` on any warning; widening this list hides one.
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.SILENCED_SYSTEM_CHECKS == [
        "security.W005",
        "security.W021",
        "oauth2_provider.W008",
        "mail.W001",
    ]


@pytest.mark.unit
def test_prod_keeps_healthcheck_host_out_of_csrf_trusted_origins(
    load_prod: Callable[..., ModuleType],
) -> None:
    # The health check never POSTs; trusting it as an origin only widens CSRF.
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.CSRF_TRUSTED_ORIGINS == ["https://127.0.0.1"]


@pytest.mark.unit
def test_prod_keeps_private_webhook_hosts_refused_by_default(
    load_prod: Callable[..., ModuleType],
) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.WEBHOOK_ALLOW_PRIVATE_HOSTS is False


@pytest.mark.unit
def test_prod_refuses_to_boot_with_private_webhook_hosts_allowed(
    load_prod: Callable[..., ModuleType],
) -> None:
    # The SSRF escape is for local development only.
    with pytest.raises(ImproperlyConfigured, match="WEBHOOK_ALLOW_PRIVATE_HOSTS"):
        load_prod(SAFE_ENV_HOSTS, WEBHOOK_ALLOW_PRIVATE_HOSTS="true")


@pytest.mark.unit
def test_prod_without_redis_has_no_channel_layer(load_prod: Callable[..., ModuleType]) -> None:
    # K38.5: no REDIS_URL, no WebSocket; open boards keep polling.
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.CHANNEL_LAYERS == {}


@pytest.mark.unit
def test_prod_with_redis_shares_live_signals_through_it(
    load_prod: Callable[..., ModuleType],
) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, REDIS_URL="redis://redis.railway.internal:6379")

    assert prod.CHANNEL_LAYERS == {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {
                "hosts": [
                    {
                        "address": "redis://redis.railway.internal:6379",
                        "socket_connect_timeout": 1,
                        "socket_timeout": 10,
                    }
                ]
            },
        }
    }


@pytest.mark.unit
def test_prod_redis_reads_outlast_the_layers_blocking_read(
    load_prod: Callable[..., ModuleType],
) -> None:
    # A read timeout under channels-redis's blocking read drops every
    # socket after that long (seen at 1 s: no socket stayed open).
    prod = load_prod(SAFE_ENV_HOSTS, REDIS_URL="redis://redis.railway.internal:6379")

    [host] = prod.CHANNEL_LAYERS["default"]["CONFIG"]["hosts"]

    assert host["socket_timeout"] > RedisChannelLayer.brpop_timeout


@pytest.mark.unit
def test_prod_counts_form_sendings_in_the_redis_it_has(
    load_prod: Callable[..., ModuleType],
) -> None:
    # K135.2: every web process counts a form's sendings together.
    prod = load_prod(SAFE_ENV_HOSTS, REDIS_URL="redis://redis.railway.internal:6379")

    assert prod.CACHES["ratelimit"]["BACKEND"] == "django.core.cache.backends.redis.RedisCache"
    assert prod.CACHES["ratelimit"]["LOCATION"] == "redis://redis.railway.internal:6379"
    assert prod.CACHES["default"]["BACKEND"] == "django.core.cache.backends.locmem.LocMemCache"


@pytest.mark.unit
def test_prod_without_redis_counts_per_process(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.CACHES["ratelimit"]["BACKEND"] == "django.core.cache.backends.locmem.LocMemCache"


@pytest.mark.unit
def test_prod_has_no_spam_check_keys_unless_set(load_prod: Callable[..., ModuleType]) -> None:
    # K135.2: never Cloudflare's always-pass test keys (dev.py's default).
    prod = load_prod(SAFE_ENV_HOSTS)

    assert (prod.TURNSTILE_SITE_KEY, prod.TURNSTILE_SECRET_KEY) == ("", "")


@pytest.mark.unit
@pytest.mark.parametrize(
    "secret",
    [
        "1x0000000000000000000000000000000AA",  # pragma: allowlist secret
        "2x0000000000000000000000000000000AA",  # pragma: allowlist secret
        "3x0000000000000000000000000000000AA",  # pragma: allowlist secret
    ],
)
def test_prod_refuses_cloudflares_test_secrets(
    load_prod: Callable[..., ModuleType], secret: str
) -> None:
    # Review of #228: with a test secret every check passes, and
    # captcha_gateway skips the hostname and action checks.
    with pytest.raises(ImproperlyConfigured, match="TURNSTILE_SECRET_KEY"):
        load_prod(SAFE_ENV_HOSTS, TURNSTILE_SITE_KEY="0x4AAA", TURNSTILE_SECRET_KEY=secret)


@pytest.mark.unit
def test_prod_takes_a_real_turnstile_secret(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(
        SAFE_ENV_HOSTS,
        TURNSTILE_SITE_KEY="0x4AAA",
        TURNSTILE_SECRET_KEY="0x4AAAAAAAreal-secret",  # pragma: allowlist secret
    )

    assert prod.TURNSTILE_SECRET_KEY == "0x4AAAAAAAreal-secret"  # pragma: allowlist secret


@pytest.mark.unit
def test_prod_reads_the_client_ip_railway_sets(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.CLIENT_IP_HEADER == "HTTP_X_REAL_IP"


ATTACHMENTS_S3_ENV = {
    "ATTACHMENTS_S3_BUCKET": "kanban-ia-attachments",
    "ATTACHMENTS_S3_ENDPOINT_URL": "https://account.r2.cloudflarestorage.com",
    "ATTACHMENTS_S3_ACCESS_KEY_ID": "key-id",
    "ATTACHMENTS_S3_SECRET_ACCESS_KEY": "secret",  # pragma: allowlist secret
}


@pytest.mark.unit
def test_prod_without_the_bucket_has_no_attachments_storage(
    load_prod: Callable[..., ModuleType],
) -> None:
    # Attachments off (K85): the app still boots; the use cases raise
    # AttachmentsNotConfigured and `check --deploy` says so (tasks.I001).
    prod = load_prod(SAFE_ENV_HOSTS, unset=ATTACHMENTS_S3_ENV)

    assert "attachments" not in prod.STORAGES


@pytest.mark.unit
def test_prod_with_the_bucket_stores_attachments_privately_in_it(
    load_prod: Callable[..., ModuleType],
) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, **ATTACHMENTS_S3_ENV)

    storage = prod.STORAGES["attachments"]
    assert storage["BACKEND"] == "storages.backends.s3.S3Storage"
    assert storage["OPTIONS"] == {
        "bucket_name": "kanban-ia-attachments",
        "endpoint_url": "https://account.r2.cloudflarestorage.com",
        "access_key": "key-id",
        "secret_key": "secret",  # pragma: allowlist secret
        "region_name": "auto",
        "signature_version": "s3v4",
        "default_acl": None,
        "querystring_auth": False,
        "file_overwrite": True,
    }


@pytest.mark.unit
def test_prod_refuses_a_partial_bucket_configuration(
    load_prod: Callable[..., ModuleType],
) -> None:
    partial = dict(ATTACHMENTS_S3_ENV)
    del partial["ATTACHMENTS_S3_SECRET_ACCESS_KEY"]

    with pytest.raises(ImproperlyConfigured, match="ATTACHMENTS_S3_SECRET_ACCESS_KEY"):
        load_prod(SAFE_ENV_HOSTS, unset=["ATTACHMENTS_S3_SECRET_ACCESS_KEY"], **partial)


EMAIL_ENV = {
    "EMAIL_HOST_PASSWORD": "re_test_key",  # pragma: allowlist secret
    "DEFAULT_FROM_EMAIL": "Symban <no-reply@symban.app>",
}


@pytest.mark.unit
def test_prod_without_email_has_no_mailer(load_prod: Callable[..., ModuleType]) -> None:
    # Email off (K117): the app still boots, password reset is off and
    # `check --deploy` says so (accounts.I001).
    prod = load_prod(SAFE_ENV_HOSTS, unset=EMAIL_ENV)

    assert getattr(prod, "MAILERS", None) == {}


@pytest.mark.unit
def test_prod_with_email_sends_through_resend_https_api(
    load_prod: Callable[..., ModuleType],
) -> None:
    # K127: the HTTPS API, not the SMTP relay (its port timed out), with the
    # same two variables: EMAIL_HOST_PASSWORD is the Resend API key.
    prod = load_prod(SAFE_ENV_HOSTS, **EMAIL_ENV)

    assert getattr(prod, "MAILERS", None) == {
        "default": {
            "BACKEND": "apps.accounts.gateways.resend_backend.EmailBackend",
            "OPTIONS": {
                "api_key": "re_test_key",  # pragma: allowlist secret
                "timeout": 10,
            },
        }
    }
    assert prod.DEFAULT_FROM_EMAIL == "Symban <no-reply@symban.app>"


@pytest.mark.unit
@pytest.mark.parametrize("missing", sorted(EMAIL_ENV))
def test_prod_refuses_a_partial_email_configuration(
    load_prod: Callable[..., ModuleType], missing: str
) -> None:
    partial = {name: value for name, value in EMAIL_ENV.items() if name != missing}

    with pytest.raises(ImproperlyConfigured, match=missing):
        load_prod(SAFE_ENV_HOSTS, unset=[missing], **partial)


@pytest.mark.unit
def test_prod_reset_links_expire_in_an_hour(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    assert getattr(prod, "PASSWORD_RESET_TIMEOUT", None) == 3600


@pytest.mark.unit
def test_prod_without_pool_size_opens_a_connection_per_request(
    load_prod: Callable[..., ModuleType],
) -> None:
    # K84.1: the worker (django-q forks, which a pool does not survive) and
    # any process that does not ask for one keep Django's default.
    prod = load_prod(SAFE_ENV_HOSTS)
    assert "pool" not in prod.DATABASES["default"].get("OPTIONS", {})


@pytest.mark.unit
def test_prod_pools_connections_up_to_the_size_from_env(
    load_prod: Callable[..., ModuleType],
) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, DB_POOL_MAX_SIZE="10")
    assert prod.DATABASES["default"].get("OPTIONS", {}).get("pool") == {
        "min_size": 1,
        "max_size": 10,
        "check": ConnectionPool.check_connection,
        "timeout": 30,
    }
    # Django refuses a pool with persistent connections (CONN_MAX_AGE > 0).
    assert prod.DATABASES["default"].get("CONN_MAX_AGE", 0) == 0


@pytest.mark.unit
def test_prod_refuses_a_negative_pool_size(load_prod: Callable[..., ModuleType]) -> None:
    with pytest.raises(ImproperlyConfigured, match="DB_POOL_MAX_SIZE"):
        load_prod(SAFE_ENV_HOSTS, DB_POOL_MAX_SIZE="-1")


@pytest.mark.integration
@pytest.mark.django_db
def test_prod_pool_replaces_a_connection_that_died_while_idle(
    load_prod: Callable[..., ModuleType],
) -> None:
    # A Postgres restart, a failover or the network dropping an idle
    # connection must not cost the next request a 500: the pool checks a
    # connection before handing it out. Built with prod's own pool options,
    # against the test database.
    options = load_prod(SAFE_ENV_HOSTS, DB_POOL_MAX_SIZE="1").DATABASES["default"]["OPTIONS"]
    pool = ConnectionPool(kwargs=connection.get_connection_params(), open=True, **options["pool"])
    try:
        with pool.connection() as conn:
            pid = conn.info.backend_pid
        with psycopg.connect(**connection.get_connection_params()) as killer:
            killer.execute("SELECT pg_terminate_backend(%s)", [pid])

        with pool.connection() as conn:
            assert conn.execute("SELECT 1").fetchone() == (1,)
            assert conn.info.backend_pid != pid
    finally:
        pool.close()


# SYMBAN-8: the pool runs its check inside getconn()'s single deadline. A
# silently dead socket makes the check hang for tcp_user_timeout before it
# fails; the deadline must outlast that, or the pool gives up instead of
# opening a fresh connection. Prod's times are run at 1/10 so the test takes
# seconds; the pool's retry backoff (~1 s) is not scaled, which only makes
# the scaled run stricter than production.
SYMBAN_8_TIME_SCALE = 0.1


@pytest.mark.integration
@pytest.mark.django_db
def test_prod_pool_outlasts_a_dead_socket_and_serves_a_fresh_connection(
    load_prod: Callable[..., ModuleType],
) -> None:
    options = load_prod(SAFE_ENV_HOSTS, DB_POOL_MAX_SIZE="1").DATABASES["default"]["OPTIONS"]
    pool_options = dict(options["pool"])
    default_timeout = inspect.signature(ConnectionPool).parameters["timeout"].default
    pool_timeout = pool_options.pop("timeout", default_timeout) * SYMBAN_8_TIME_SCALE
    dead_socket_stall = options["tcp_user_timeout"] / 1000 * SYMBAN_8_TIME_SCALE
    real_check = pool_options.pop("check")
    dead_pid: int | None = None

    def check_over_a_dead_socket(conn: psycopg.Connection[Any]) -> None:
        # The idle connection's socket is gone without a reset: libpq only
        # notices after tcp_user_timeout, then the real check fails.
        if conn.info.backend_pid == dead_pid:
            time.sleep(dead_socket_stall)
        real_check(conn)

    pool = ConnectionPool(
        kwargs=connection.get_connection_params(),
        open=True,
        timeout=pool_timeout,
        check=check_over_a_dead_socket,
        **pool_options,
    )
    try:
        with pool.connection() as conn:
            dead_pid = conn.info.backend_pid
        with psycopg.connect(**connection.get_connection_params()) as killer:
            killer.execute("SELECT pg_terminate_backend(%s)", [dead_pid])

        try:
            with pool.connection() as conn:
                assert conn.execute("SELECT 1").fetchone() == (1,)
                assert conn.info.backend_pid != dead_pid
        except PoolTimeout as exc:
            pytest.fail(
                f"BUG: one dead idle socket costs the request a 500 ({exc}): the pool "
                f"timeout ({pool_timeout / SYMBAN_8_TIME_SCALE:.0f} s) does not outlast "
                f"tcp_user_timeout ({dead_socket_stall / SYMBAN_8_TIME_SCALE:.0f} s) "
                f"+ connect_timeout ({options['connect_timeout']} s)"
            )
    finally:
        pool.close()


# K243 (S2): libpq options that turn a silently dead socket into an error in
# seconds instead of the kernel's ~15 min. SYMBAN-8: tcp_user_timeout +
# connect_timeout stay below the pool's timeout.
DEAD_SOCKET_OPTIONS = {
    "connect_timeout": 5,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "tcp_user_timeout": 10000,
}


@pytest.mark.unit
@pytest.mark.parametrize("pool_size", [None, "10"])
def test_prod_gives_up_on_a_dead_database_socket_in_seconds(
    load_prod: Callable[..., ModuleType], pool_size: str | None
) -> None:
    env = {"DB_POOL_MAX_SIZE": pool_size} if pool_size else {}
    options = load_prod(SAFE_ENV_HOSTS, **env).DATABASES["default"].get("OPTIONS", {})

    assert {name: options.get(name) for name in DEAD_SOCKET_OPTIONS} == DEAD_SOCKET_OPTIONS
    # D5: no statement_timeout; the boot's migrate shares these settings.
    assert "options" not in options
    assert ("pool" in options) == bool(pool_size)


@pytest.mark.unit
def test_prod_leaves_base_database_options_alone(load_prod: Callable[..., ModuleType]) -> None:
    load_prod(SAFE_ENV_HOSTS)

    assert "keepalives" not in base.DATABASES["default"].get("OPTIONS", {})


@pytest.mark.integration
@pytest.mark.django_db
def test_prod_database_options_are_ones_libpq_takes(load_prod: Callable[..., ModuleType]) -> None:
    # A misspelt keyword would only fail at the first connection in
    # production; connect to the test database with them instead.
    options = load_prod(SAFE_ENV_HOSTS).DATABASES["default"].get("OPTIONS", {})
    params = {**connection.get_connection_params(), **options}

    with psycopg.connect(**params) as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)
        assert conn.info.get_parameters()["keepalives_idle"] == "30"


@pytest.mark.unit
def test_prod_takes_the_public_base_url_as_the_oauth_issuer(
    load_prod: Callable[..., ModuleType],
) -> None:
    # K107 D6: the issuer and the /mcp audience come from one fixed origin.
    prod = load_prod(SAFE_ENV_HOSTS, PUBLIC_BASE_URL="https://kanban.example.com/")

    assert prod.PUBLIC_BASE_URL == "https://kanban.example.com"
    assert prod.OAUTH2_PROVIDER["OIDC_ISS_ENDPOINT"] == "https://kanban.example.com"
    assert prod.OAUTH2_PROVIDER["OAUTH2_PROTECTED_RESOURCE_IDENTIFIER"] == (
        "https://kanban.example.com/mcp"
    )


@pytest.mark.unit
def test_prod_falls_back_to_the_railway_domain(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, RAILWAY_PUBLIC_DOMAIN="kanban.up.railway.app")

    assert prod.PUBLIC_BASE_URL == "https://kanban.up.railway.app"
    assert prod.OAUTH2_PROVIDER["OIDC_ISS_ENDPOINT"] == "https://kanban.up.railway.app"


@pytest.mark.unit
def test_prod_boots_with_oauth_off_without_either(load_prod: Callable[..., ModuleType]) -> None:
    # The CI deploy check runs like this: the app boots, oauth.I001 says why.
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.PUBLIC_BASE_URL == ""
    assert prod.OAUTH2_PROVIDER["OIDC_ISS_ENDPOINT"] == ""


@pytest.mark.unit
def test_prod_refuses_a_plain_http_public_base_url(load_prod: Callable[..., ModuleType]) -> None:
    with pytest.raises(ImproperlyConfigured, match="PUBLIC_BASE_URL must be an https"):
        load_prod(SAFE_ENV_HOSTS, PUBLIC_BASE_URL="http://kanban.example.com")


@pytest.mark.unit
def test_prod_stores_oauth_tokens_hashed_with_pkce_s256_and_rotation(
    load_prod: Callable[..., ModuleType],
) -> None:
    # K107 3/5: pinned here so a settings edit cannot quietly weaken them.
    provider = load_prod(SAFE_ENV_HOSTS).OAUTH2_PROVIDER

    assert {
        key: provider[key]
        for key in (
            "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE",
            "REFRESH_TOKEN_GRACE_PERIOD_SECONDS",
            "PKCE_REQUIRED",
            "COMPLIANT_BCP_RFC9700_PKCE_METHOD",
            "ROTATE_REFRESH_TOKEN",
            "REFRESH_TOKEN_REUSE_PROTECTION",
            "ACCESS_TOKEN_EXPIRE_SECONDS",
            "REFRESH_TOKEN_EXPIRE_SECONDS",
            "ALLOW_URI_WILDCARDS",
            "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS",
        )
    } == {
        "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
        "REFRESH_TOKEN_GRACE_PERIOD_SECONDS": 0,
        "PKCE_REQUIRED": True,
        "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
        "ROTATE_REFRESH_TOKEN": True,
        "REFRESH_TOKEN_REUSE_PROTECTION": True,
        "ACCESS_TOKEN_EXPIRE_SECONDS": 3600,
        "REFRESH_TOKEN_EXPIRE_SECONDS": 30 * 24 * 3600,
        "ALLOW_URI_WILDCARDS": False,
        "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": True,
    }


@pytest.fixture
def init_sentry_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    # The SDK is external: record what prod asks of it instead of starting it.
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(observability, "init_sentry", lambda **kwargs: calls.append(kwargs))
    return calls


@pytest.mark.unit
def test_prod_without_a_dsn_leaves_error_reporting_off(
    load_prod: Callable[..., ModuleType], init_sentry_calls: list[dict[str, Any]]
) -> None:
    # K128: the app boots and `check --deploy` says so (observability.I001).
    prod = load_prod(SAFE_ENV_HOSTS, RAILWAY_GIT_COMMIT_SHA="0123abc")

    assert prod.SENTRY_DSN == ""
    assert init_sentry_calls == []


@pytest.mark.unit
def test_prod_with_a_dsn_reports_errors_tagged_with_the_deploy(
    load_prod: Callable[..., ModuleType], init_sentry_calls: list[dict[str, Any]]
) -> None:
    load_prod(
        SAFE_ENV_HOSTS,
        SENTRY_DSN="https://public@sentry.invalid/1",
        RAILWAY_GIT_COMMIT_SHA="0123abc",
        RAILWAY_ENVIRONMENT_NAME="production",
        RAILWAY_SERVICE_NAME="worker",
    )

    assert init_sentry_calls == [
        {
            "dsn": "https://public@sentry.invalid/1",
            "release": "0123abc",
            "environment": "production",
            "service": "worker",
        }
    ]


@pytest.mark.unit
def test_prod_with_only_a_dsn_still_reports_errors(
    load_prod: Callable[..., ModuleType], init_sentry_calls: list[dict[str, Any]]
) -> None:
    # Outside Railway (or before it injects them): no release, no service tag.
    load_prod(SAFE_ENV_HOSTS, SENTRY_DSN="https://public@sentry.invalid/1")

    assert init_sentry_calls == [
        {
            "dsn": "https://public@sentry.invalid/1",
            "release": None,
            "environment": "production",
            "service": None,
        }
    ]


@pytest.mark.unit
def test_prod_boots_with_a_malformed_dsn_and_reporting_off(
    load_prod: Callable[..., ModuleType], capsys: pytest.CaptureFixture[str]
) -> None:
    # The real init_sentry: a paste error in the optional variable must not
    # stop migrate, the web or the worker from starting.
    prod = load_prod(SAFE_ENV_HOSTS, SENTRY_DSN="https://sentry.invalid/1")

    assert prod.DEBUG is False
    assert "error reporting is off" in capsys.readouterr().err


def test_prod_sends_no_analytics_unless_the_key_is_set(
    load_prod: Callable[..., ModuleType],
) -> None:
    # K206: empty key = no event recorded nor sent (analytics.I001).
    assert load_prod(SAFE_ENV_HOSTS).AMPLITUDE_API_KEY == ""


def test_prod_reads_the_analytics_key_from_the_env(load_prod: Callable[..., ModuleType]) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, AMPLITUDE_API_KEY="amp-from-railway")

    assert prod.AMPLITUDE_API_KEY == "amp-from-railway"


@pytest.mark.unit
def test_prod_sends_no_lifecycle_email_by_default(load_prod: Callable[..., ModuleType]) -> None:
    # K322: off until the owner approves Growth's texts; workspace 1 is internal.
    prod = load_prod(SAFE_ENV_HOSTS)

    assert prod.LIFECYCLE_EMAILS_ENABLED is False
    assert prod.LIFECYCLE_EMAILS_START is None
    assert prod.LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES == (1,)


@pytest.mark.unit
def test_prod_refuses_lifecycle_emails_on_without_a_start(
    load_prod: Callable[..., ModuleType],
) -> None:
    # Without the cutoff every old account would get an email the first hour.
    with pytest.raises(ImproperlyConfigured, match="LIFECYCLE_EMAILS_START"):
        load_prod(SAFE_ENV_HOSTS, LIFECYCLE_EMAILS_ENABLED="true")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "start"),
    [
        ("2026-12-01", datetime(2026, 12, 1, tzinfo=UTC)),
        (
            "2026-12-01T09:30-03:00",
            datetime(2026, 12, 1, 9, 30, tzinfo=timezone(timedelta(hours=-3))),
        ),
    ],
)
def test_prod_reads_the_lifecycle_emails_start(
    load_prod: Callable[..., ModuleType], raw: str, start: datetime
) -> None:
    prod = load_prod(
        SAFE_ENV_HOSTS,
        LIFECYCLE_EMAILS_ENABLED="true",
        LIFECYCLE_EMAILS_START=raw,
        LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES="1,5",
    )

    assert prod.LIFECYCLE_EMAILS_ENABLED is True
    assert start == prod.LIFECYCLE_EMAILS_START
    assert prod.LIFECYCLE_EMAILS_START.utcoffset() == start.utcoffset()
    assert prod.LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES == (1, 5)


@pytest.mark.unit
def test_prod_refuses_a_lifecycle_emails_start_that_is_not_a_date(
    load_prod: Callable[..., ModuleType],
) -> None:
    with pytest.raises(ImproperlyConfigured, match="LIFECYCLE_EMAILS_START"):
        load_prod(SAFE_ENV_HOSTS, LIFECYCLE_EMAILS_START="next monday")


@pytest.mark.unit
def test_invitation_quota_defaults_fit_a_pasted_list(
    load_prod: Callable[..., ModuleType],
) -> None:
    # K437 (the owner, approval 626): a pasted list of up to 50 addresses goes
    # out in one go; the variables still override these.
    caps = (
        "INVITATION_OWNER_MAX_PER_HOUR",
        "INVITATION_OWNER_MAX_PER_DAY",
        "INVITATION_WORKSPACE_MAX_PER_HOUR",
        "INVITATION_WORKSPACE_MAX_PER_DAY",
    )
    prod = load_prod(SAFE_ENV_HOSTS, unset=caps)

    assert [getattr(prod, cap) for cap in caps] == [50, 100, 100, 200]


@contextmanager
def admin_routes(enabled: bool) -> Iterator[None]:
    """The URLconf as a process with DJANGO_ADMIN_ENABLED=enabled builds it.

    config.urls reads the setting once, at import, so it is reloaded under
    the override and again after it, leaving the dev routes in place.
    """
    try:
        with override_settings(DJANGO_ADMIN_ENABLED=enabled):
            importlib.reload(config.urls)
            clear_url_caches()
            yield
    finally:
        importlib.reload(config.urls)
        clear_url_caches()


@pytest.mark.unit
@pytest.mark.parametrize("value", ["true", "True", "1", "on"])
def test_prod_turns_the_admin_on_only_when_asked(
    load_prod: Callable[..., ModuleType], value: str
) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, DJANGO_ADMIN_ENABLED=value)

    assert prod.DJANGO_ADMIN_ENABLED is True


@pytest.mark.unit
@pytest.mark.parametrize("value", [None, "", "false", "0", "yes?", "ture"])
def test_prod_keeps_the_admin_off_without_an_explicit_true(
    load_prod: Callable[..., ModuleType], value: str | None
) -> None:
    # K448: no variable on the server means no admin; a value that is not
    # a recognised true (a typo, "yes?") fails closed instead of refusing
    # to boot, so a slip in the variable never takes the site down.
    extra = {} if value is None else {"DJANGO_ADMIN_ENABLED": value}
    prod = load_prod(SAFE_ENV_HOSTS, **extra)

    assert prod.DJANGO_ADMIN_ENABLED is False


@pytest.mark.integration
@pytest.mark.django_db
def test_prod_without_the_variable_has_no_admin_route(
    load_prod: Callable[..., ModuleType], client: Client
) -> None:
    prod = load_prod(SAFE_ENV_HOSTS)

    with admin_routes(prod.DJANGO_ADMIN_ENABLED):
        assert client.get("/admin/").status_code == 404
        assert client.get("/admin/login/").status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
def test_prod_with_the_variable_serves_the_admin_login(
    load_prod: Callable[..., ModuleType], client: Client
) -> None:
    prod = load_prod(SAFE_ENV_HOSTS, DJANGO_ADMIN_ENABLED="true")

    with admin_routes(prod.DJANGO_ADMIN_ENABLED):
        response = client.get("/admin/login/")

    assert response.status_code == 200
    assert b'name="username"' in response.content
