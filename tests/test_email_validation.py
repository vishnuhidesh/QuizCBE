from datetime import timedelta
from unittest.mock import MagicMock, patch
import dns.resolver
import pytest
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from accounts.email_service import consume_verification_token, issue_verification_token
from accounts.models import BlockedEmailDomain, EmailVerificationToken, User
from accounts.validators import validate_strict_email
from config.asgi import application
from live_sessions.services import create_quiz_session, join_session_participant
from questions.models import AnswerOption, Question
from quizzes.models import Quiz


def _reg_payload(email):
    return {
        "first_name": "Test",
        "last_name": "User",
        "email": email,
        "phone_number": "+14155550199",
        "place": "San Francisco",
        "password": "StrongPassword!2026",
        "confirm_password": "StrongPassword!2026",
    }


@pytest.fixture(autouse=True)
def clear_redis_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "valid_email",
    [
        "user@gmail.com",
        "user@googlemail.com",
        "user@yahoo.com",
        "user@yahoo.co.in",
        "user@outlook.com",
        "user@hotmail.com",
        "user@icloud.com",
        "user@proton.me",
        "user@protonmail.com",
        "user@rediffmail.com",
        "user@zoho.com",
        "engineer@acmecorp.com",
        "student@university.edu",
        "faculty@college.ac.in",
        "member@organization.org",
    ],
)
def test_legitimate_providers_and_custom_domains_accepted(client, valid_email):
    resp = client.post(reverse("accounts:register"), _reg_payload(valid_email))
    assert resp.status_code == 302
    assert User.objects.filter(email=valid_email.lower()).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "blocked_email",
    [
        "temp@mailinator.com",
        "temp@10minutemail.com",
        "temp@guerrillamail.com",
        "temp@yopmail.com",
        "temp@temp-mail.org",
        "temp@getnada.com",
        "temp@sharklasers.com",
        "temp@maildrop.cc",
        "temp@trashmail.com",
        "temp@throwawaymail.com",
        # Case manipulation & subdomain bypass attempts
        "temp@MAILINATOR.COM",
        "temp@sub.mailinator.com",
        "temp@deep.sub.yopmail.com",
        "temp@inbox.guerrillamail.com",
    ],
)
def test_disposable_domains_and_subdomains_rejected(client, blocked_email):
    resp = client.post(reverse("accounts:register"), _reg_payload(blocked_email))
    assert resp.status_code == 200
    assert not User.objects.filter(email__iexact=blocked_email.strip()).exists()


@pytest.mark.django_db
def test_dynamic_and_maintained_blocklist_rejects_unknown_disposable_domains(client):
    BlockedEmailDomain.objects.create(domain="new-throwaway-test.xyz", reason="Custom blocked")
    resp = client.post(reverse("accounts:register"), _reg_payload("bob@new-throwaway-test.xyz"))
    assert resp.status_code == 200
    assert not User.objects.filter(email="bob@new-throwaway-test.xyz").exists()

    # Subdomain of dynamically blocked domain is also rejected
    resp_sub = client.post(reverse("accounts:register"), _reg_payload("bob@mail.new-throwaway-test.xyz"))
    assert resp_sub.status_code == 200
    assert not User.objects.filter(email="bob@mail.new-throwaway-test.xyz").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_syntax",
    [
        "",
        "   ",
        "not-an-email",
        "missing@domain",
        "user@.com",
        "user@domain..com",
        "user name@gmail.com",
        "user@localhost",
    ],
)
def test_invalid_email_syntax_rejected(bad_syntax):
    with pytest.raises(ValidationError):
        validate_strict_email(bad_syntax, check_dns=False)


@pytest.mark.django_db
def test_uppercase_domain_and_whitespace_normalized(client):
    resp = client.post(reverse("accounts:register"), _reg_payload("  Alice.Norm@GMAIL.COM  "))
    assert resp.status_code == 302
    assert User.objects.filter(email="alice.norm@gmail.com").exists()


@pytest.mark.django_db
def test_mx_lookup_cached_and_missing_mx_rejected(settings):
    settings.EMAIL_CHECK_MX = True
    cache.clear()

    # 1. Missing MX (NXDOMAIN) rejected
    with patch("dns.resolver.Resolver.resolve", side_effect=dns.resolver.NXDOMAIN()):
        with pytest.raises(ValidationError, match="cannot be verified"):
            validate_strict_email("user@nonexistent-domain-xyz123.com")

    # 2. Null MX (RFC 7505 '.') rejected
    null_mx = MagicMock()
    null_mx.exchange = "."
    with patch("dns.resolver.Resolver.resolve", return_value=[null_mx]):
        with pytest.raises(ValidationError, match="cannot be verified"):
            validate_strict_email("user@nullmx-domain.org")

    # 3. Valid MX accepted and cached so second call doesn't re-query DNS
    good_mx = MagicMock()
    good_mx.exchange = "mx1.customcompany.com."
    with patch("dns.resolver.Resolver.resolve", return_value=[good_mx]) as mock_resolve:
        normalized1 = validate_strict_email("ceo@customcompany.com")
        normalized2 = validate_strict_email("cto@customcompany.com")
        assert normalized1 == "ceo@customcompany.com"
        assert normalized2 == "cto@customcompany.com"
        assert mock_resolve.call_count == 1


@pytest.mark.django_db
def test_api_registration_cannot_bypass_validation(client):
    resp_bad = client.post(
        reverse("accounts:api_register"),
        data=_reg_payload("hacker@mailinator.com"),
        content_type="application/json",
    )
    assert resp_bad.status_code == 400
    assert "email" in resp_bad.json()["errors"]
    assert not User.objects.filter(email="hacker@mailinator.com").exists()

    resp_good = client.post(
        reverse("accounts:api_register"),
        data=_reg_payload("real.dev@proton.me"),
        content_type="application/json",
    )
    assert resp_good.status_code == 201
    assert User.objects.filter(email="real.dev@proton.me").exists()


@pytest.mark.django_db
def test_profile_email_change_uses_strict_validation(client):
    user = User.objects.create_user(
        email="verified@gmail.com",
        password="StrongPassword!2026",
        first_name="Ver",
        last_name="Ified",
        phone_number="+14155550111",
        place="Austin",
    )
    client.force_login(user)

    # Attempt to change to disposable email -> rejected, email unchanged
    resp_bad = client.post(
        reverse("accounts:profile"),
        {
            "first_name": "Ver",
            "last_name": "Ified",
            "email": "nope@yopmail.com",
            "phone_number": "+14155550111",
            "place": "Austin",
        },
    )
    assert resp_bad.status_code == 200
    user.refresh_from_db()
    assert user.email == "verified@gmail.com"

    # Change to valid company email -> accepted and updated immediately
    resp_ok = client.post(
        reverse("accounts:profile"),
        {
            "first_name": "Ver",
            "last_name": "Ified",
            "email": "ver@acmecorp.com",
            "phone_number": "+14155550111",
            "place": "Austin",
        },
    )
    assert resp_ok.status_code == 302
    user.refresh_from_db()
    assert user.email == "ver@acmecorp.com"


@pytest.mark.django_db
def test_registered_user_with_valid_email_can_access_dashboard_without_verification(client):
    resp = client.post(reverse("accounts:register"), _reg_payload("ready@gmail.com"))
    assert resp.status_code == 302
    dash = client.get(reverse("participants:dashboard"))
    assert dash.status_code == 200
