"""Redis lab settings with isolated test databases.

Use only for the opt-in Redis test run:

    python manage.py test tasks accounts \
        --settings=config.settings_redis_test

The test cache and sessions use Redis DB 14 and 15 by default, with distinct
prefixes. Do not run this against a shared Redis instance. Cleanup must target
only these two dedicated databases.
"""

import os

from .settings_redis import *  # noqa: F401,F403


CACHES = {
    "default": {
        **CACHES["default"],
        "LOCATION": os.environ.get(
            "REDIS_TEST_CACHE_URL",
            "redis://127.0.0.1:6379/14",
        ),
        "KEY_PREFIX": "django-learning:test:cache",
    },
    "sessions": {
        **CACHES["sessions"],
        "LOCATION": os.environ.get(
            "REDIS_TEST_SESSION_URL",
            "redis://127.0.0.1:6379/15",
        ),
        "KEY_PREFIX": "django-learning:test:sessions",
    },
}
