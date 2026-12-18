import os
import sys
from .base import *  # noqa: F401, F403

DEBUG = True

if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
    # Individual DNS/MX tests explicitly toggle settings.EMAIL_CHECK_MX = True
    EMAIL_CHECK_MX = False

if os.environ.get("USE_SQLITE", "0") == "1":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        }
    }
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels.layers.InMemoryChannelLayer",
        }
    }
    SESSION_ENGINE = "django.contrib.sessions.backends.db"
    STORAGES["staticfiles"]["BACKEND"] = "django.contrib.staticfiles.storage.StaticFilesStorage"
