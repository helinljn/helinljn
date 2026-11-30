"""Optional MySQL lab settings.

Use explicitly with ``manage.py --settings=config.settings_mysql``.
The default ``config.settings`` remains SQLite so the core test suite does
not depend on WSL or a running MySQL server.

Credentials are read from the environment; never commit them.
"""

import os

from .settings import *  # noqa: F401,F403


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ.get("MYSQL_DATABASE", "django_learning_lab"),
        "USER": os.environ.get("MYSQL_USER", "django_lab"),
        "PASSWORD": os.environ.get("MYSQL_PASSWORD", ""),
        "HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"),
        "PORT": os.environ.get("MYSQL_PORT", "3306"),
        "OPTIONS": {
            "charset": "utf8mb4",
        },
        "TEST": {
            "NAME": os.environ.get(
                "MYSQL_TEST_DATABASE",
                "test_django_learning_lab",
            ),
        },
    }
}
