from functools import lru_cache
from django.conf import settings
from django.core.cache import cache

try:
    from disposable_email_domains import blocklist as PACKAGE_BLOCKLIST
except ImportError:
    PACKAGE_BLOCKLIST = frozenset()

DEFAULT_MAINSTREAM_PROVIDERS = frozenset(
    {
        # Major providers
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.in",
        "yahoo.co.in",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "icloud.com",
        "me.com",
        "mac.com",
        # Indian email providers
        "rediffmail.com",
        "rediff.com",
        "indiatimes.com",
        "sify.com",
        # Professional & privacy providers
        "proton.me",
        "protonmail.com",
        "zoho.com",
        "zohomail.com",
        "fastmail.com",
        "hey.com",
        "tutanota.com",
        "tuta.com",
        "gmx.com",
        "mail.com",
    }
)

# Extra curated disposable/throwaway domains always blocked in addition to the maintained package list
EXTRA_DISPOSABLE_DOMAINS = frozenset(
    {
        "mailinator.com",
        "10minutemail.com",
        "10minutemail.net",
        "guerrillamail.com",
        "guerrillamail.net",
        "guerrillamail.org",
        "guerrillamailblock.com",
        "temp-mail.org",
        "temp-mail.io",
        "tempmail.com",
        "tempmail.net",
        "throwawaymail.com",
        "getnada.com",
        "yopmail.com",
        "yopmail.fr",
        "yopmail.net",
        "sharklasers.com",
        "dispostable.com",
        "trashmail.com",
        "trashmail.net",
        "fakeinbox.com",
        "moakt.com",
        "emailondeck.com",
        "minuteinbox.com",
        "maildrop.cc",
        "discard.email",
        "tempail.com",
        "generator.email",
        "getairmail.com",
        "grr.la",
        "pokemail.net",
        "spam4.me",
        "mohmal.com",
        "mintemail.com",
        "mytemp.email",
        "burnermail.io",
        "tempmailo.com",
        "internxt.com",
    }
)

BLOCKLIST_CACHE_KEY = "accounts:extra_blocked_domains"


def get_allowed_mainstream_providers() -> frozenset[str]:
    configured = getattr(settings, "ALLOWED_MAINSTREAM_EMAIL_PROVIDERS", None)
    if configured:
        return frozenset(d.strip().lower() for d in configured if d and d.strip())
    return DEFAULT_MAINSTREAM_PROVIDERS


@lru_cache(maxsize=1)
def get_static_disposable_domains() -> frozenset[str]:
    combined = set(PACKAGE_BLOCKLIST) | set(EXTRA_DISPOSABLE_DOMAINS)
    extra_from_settings = getattr(settings, "EXTRA_DISPOSABLE_EMAIL_DOMAINS", ())
    combined.update(d.strip().lower() for d in extra_from_settings if d and d.strip())
    # Never accidentally block an explicitly configured mainstream provider
    combined -= get_allowed_mainstream_providers()
    return frozenset(combined)


def get_dynamic_blocked_domains() -> set[str]:
    cached = cache.get(BLOCKLIST_CACHE_KEY)
    if cached is not None:
        return set(cached)
    try:
        from accounts.models import BlockedEmailDomain

        domains = set(
            BlockedEmailDomain.objects.filter(is_active=True).values_list("domain", flat=True)
        )
        cache.set(BLOCKLIST_CACHE_KEY, list(domains), timeout=300)
        return domains
    except Exception:
        return set()


def invalidate_dynamic_blocklist_cache():
    cache.delete(BLOCKLIST_CACHE_KEY)


def iter_domain_suffixes(domain: str):
    """Yield exact domain and all parent suffixes (e.g. a.b.mailinator.com -> a.b.mailinator.com, b.mailinator.com, mailinator.com)."""
    parts = [p for p in domain.strip().lower().rstrip(".").split(".") if p]
    for i in range(len(parts) - 1):
        yield ".".join(parts[i:])


def is_disposable_domain(domain: str) -> bool:
    """Return True if domain or any parent domain belongs to the disposable/blocked email database."""
    normalized = (domain or "").strip().lower().rstrip(".")
    if not normalized:
        return True

    # Explicit mainstream providers (exact match) are always permitted
    if normalized in get_allowed_mainstream_providers():
        return False

    static_blocklist = get_static_disposable_domains()
    dynamic_blocklist = get_dynamic_blocked_domains()

    for candidate in iter_domain_suffixes(normalized):
        if candidate in static_blocklist or candidate in dynamic_blocklist:
            return True
    return False
