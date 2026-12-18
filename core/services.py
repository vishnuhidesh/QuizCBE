import logging
from django.conf import settings
from django.core.cache import cache
from .models import AuditLog

logger = logging.getLogger(__name__)


def get_client_ip(request):
    if not request:
        return None
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def log_audit(actor, action, target=None, ip_address=None, metadata=None):
    target_type = target.__class__.__name__ if target is not None else ""
    target_id = str(getattr(target, "pk", "")) if target is not None else ""
    try:
        return AuditLog.objects.create(
            actor=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
            action=action,
            target_type=target_type,
            target_id=target_id,
            ip_address=ip_address,
            metadata=metadata or {},
        )
    except Exception as exc:
        logger.warning("Failed to write audit log (%s): %s", action, exc)
        return None


def rate_limit_check(key: str, limit: int, period_seconds: int) -> bool:
    """Return True if request is allowed, False if rate limit exceeded."""
    if not getattr(settings, "RATE_LIMIT_ENABLED", True):
        return True
    cache_key = f"rl:{key}"
    try:
        added = cache.add(cache_key, 1, timeout=period_seconds)
        if added:
            return True
        count = cache.incr(cache_key)
        return count <= limit
    except Exception:
        # Fail open only on cache unavailability so legitimate traffic is not blocked
        return True
