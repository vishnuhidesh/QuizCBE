import logging
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from email_validator import EmailNotValidError, validate_email
import dns.exception
import dns.resolver

from .disposable_domains import get_allowed_mainstream_providers, is_disposable_domain

logger = logging.getLogger(__name__)

INVALID_EMAIL_MSG = "Please enter a valid email address."
DISPOSABLE_EMAIL_MSG = (
    "Temporary or disposable email addresses are not allowed. "
    "Please use your personal or official email address."
)
UNDELIVERABLE_DOMAIN_MSG = (
    "This email domain cannot be verified. Please use a valid email address."
)
DUPLICATE_EMAIL_MSG = "This email address is already registered. Please log in instead."


def verify_domain_mx_records(domain: str) -> bool:
    """
    Verify that a domain has valid DNS/MX records (or A/AAAA fallback per RFC 5321),
    rejecting RFC 7505 null MX ('.') and non-existent domains.
    Results are cached to avoid repeated DNS lookups.
    """
    normalized = (domain or "").strip().lower().rstrip(".")
    if not normalized or "." not in normalized:
        return False

    cache_key = f"email_mx:{normalized}"
    cached = cache.get(cache_key)
    if cached is not None:
        return bool(cached)

    ttl = getattr(settings, "EMAIL_MX_CACHE_TTL", 86400)
    resolver = dns.resolver.Resolver()
    resolver.timeout = 3.0
    resolver.lifetime = 4.0

    valid = False
    try:
        mx_answers = resolver.resolve(normalized, "MX")
        exchanges = [str(r.exchange).strip().rstrip(".") for r in mx_answers]
        # RFC 7505: a single '.' MX record explicitly indicates the domain accepts no mail
        valid = any(bool(ex) for ex in exchanges)
    except (dns.resolver.NoAnswer, dns.resolver.NoNameservers):
        # Fallback to A/AAAA record only if domain exists and has an address record
        try:
            a_answers = resolver.resolve(normalized, "A")
            valid = len(a_answers) > 0
        except Exception:
            try:
                aaaa_answers = resolver.resolve(normalized, "AAAA")
                valid = len(aaaa_answers) > 0
            except Exception:
                valid = False
    except dns.resolver.NXDOMAIN:
        valid = False
    except dns.exception.Timeout:
        # On transient DNS timeout, fail open only if configured or for mainstream providers
        if normalized in get_allowed_mainstream_providers() or not getattr(
            settings, "EMAIL_DNS_STRICT_ON_TIMEOUT", False
        ):
            logger.warning("DNS timeout checking MX for %s; allowing without negative caching.", normalized)
            return True
        valid = False
    except Exception as exc:
        logger.warning("Unexpected DNS error checking MX for %s: %s", normalized, exc)
        valid = False

    cache.set(cache_key, valid, timeout=ttl if valid else 900)
    return valid


def validate_strict_email(
    raw_email: str,
    *,
    check_dns: bool | None = None,
    check_unique: bool = True,
    exclude_user_id: int | None = None,
) -> str:
    """
    Centralized email validation pipeline:
      1. Non-empty check & whitespace stripping
      2. Syntax validation and lowercase domain normalization via email-validator
      3. Malformed domain checks
      4. Disposable / temporary email provider blocking (including subdomains)
      5. Cached DNS/MX deliverability check
      6. Uniqueness check
    Returns the normalized email address.
    """
    if not raw_email or not str(raw_email).strip():
        raise ValidationError(INVALID_EMAIL_MSG)

    cleaned = str(raw_email).strip()

    try:
        info = validate_email(cleaned, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValidationError(INVALID_EMAIL_MSG) from exc

    local_part = info.local_part
    domain = (info.domain or "").strip().lower().rstrip(".")
    if not domain or "." not in domain or domain.startswith(".") or domain.endswith(".") or ".." in domain:
        raise ValidationError(INVALID_EMAIL_MSG)

    normalized_email = f"{local_part}@{domain}".lower()

    if is_disposable_domain(domain):
        raise ValidationError(DISPOSABLE_EMAIL_MSG)

    should_check_dns = getattr(settings, "EMAIL_CHECK_MX", True) if check_dns is None else check_dns
    if should_check_dns:
        if not verify_domain_mx_records(domain):
            raise ValidationError(UNDELIVERABLE_DOMAIN_MSG)

    if check_unique:
        from accounts.models import User
        from django.db.models import Q

        qs = User.objects.filter(Q(email__iexact=normalized_email) | Q(pending_email__iexact=normalized_email))
        if exclude_user_id is not None:
            qs = qs.exclude(pk=exclude_user_id)
        if qs.exists():
            raise ValidationError(DUPLICATE_EMAIL_MSG)

    return normalized_email
