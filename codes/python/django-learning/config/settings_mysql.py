"""Optional MySQL lab settings.

Use explicitly with ``manage.py --settings=config.settings_mysql``.
The default ``config.settings`` remains SQLite so the core test suite does
not depend on WSL or a running MySQL server.

Django's MySQL backend imports ``MySQLdb``. This project can use either
mysqlclient (the official driver) or PyMySQL; the fallback below installs
PyMySQL as the ``MySQLdb`` adapter when mysqlclient is not available.

Credentials are read from the environment; never commit them.
"""

import os

try:
    import MySQLdb  # noqa: F401
except ImportError:
    import pymysql

    pymysql.install_as_MySQLdb()

from .settings import *  # noqa: F401,F403,E402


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
