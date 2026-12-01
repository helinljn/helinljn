"""Optional Redis cache and session lab settings.

Use explicitly:

    python manage.py runserver --settings=config.settings_redis

The default ``config.settings`` remains SQLite with database-backed sessions.
This module must not be used as the project's default settings because the
core test suite must not require a running Redis instance.

Cache and sessions share Redis DB 0 and are isolated by key prefix instead of
by database number. Numbered databases are not portable: Redis Cluster supports
only DB 0, and many managed Redis services ship ``databases 1``, so ``SELECT 1``
fails with "DB index is out of range". Prefix isolation also makes cleanup
explicit: delete by ``SCAN MATCH <prefix>*`` instead of ``FLUSHDB``.
"""

import os

from .settings import *  # noqa: F401,F403


_redis_ignore_exceptions = (
    os.environ.get("REDIS_IGNORE_EXCEPTIONS", "0") == "1"
)

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.environ.get(
            "REDIS_CACHE_URL",
            "redis://127.0.0.1:6379/0",
        ),
        "KEY_PREFIX": "django-learning:cache",
        "TIMEOUT": 300,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "SOCKET_CONNECT_TIMEOUT": 1,
            "SOCKET_TIMEOUT": 1,
            "IGNORE_EXCEPTIONS": _redis_ignore_exceptions,
        },
    },
    "sessions": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.environ.get(
            "REDIS_SESSION_URL",
            "redis://127.0.0.1:6379/0",
        ),
        "KEY_PREFIX": "django-learning:sessions",
        "TIMEOUT": 60 * 60 * 24 * 14,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "SOCKET_CONNECT_TIMEOUT": 1,
            "SOCKET_TIMEOUT": 1,
            "IGNORE_EXCEPTIONS": _redis_ignore_exceptions,
        },
    },
}

# Django's built-in cache session backend works with the Redis cache alias.
# The installed django-redis 7.0.0 does not provide a django_redis.session
# module, so do not point SESSION_ENGINE at one.
SESSION_ENGINE = "django.contrib.sessions.backends.cache"
SESSION_CACHE_ALIAS = "sessions"
