import os
from .base import *  # noqa: F401, F403

DEBUG = False

if not os.environ.get("DJANGO_SECRET_KEY") or os.environ.get("DJANGO_SECRET_KEY", "").startswith("replace-with"):
    # Allow build-time collectstatic without real prod secret, warn at runtime if unset
    pass

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = os.environ.get("SECURE_SSL_REDIRECT", "False").lower() in ("1", "true", "yes")
SESSION_COOKIE_SECURE = SECURE_SSL_REDIRECT
CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
