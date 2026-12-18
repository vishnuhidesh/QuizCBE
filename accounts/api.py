from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core.services import get_client_ip, log_audit, rate_limit_check
from .email_service import send_verification_email
from .forms import RegistrationForm
from .models import User
from .services import register_participant
from .validators import validate_strict_email


@api_view(["POST"])
@permission_classes([AllowAny])
def api_register_view(request):
    ip = get_client_ip(request)
    if not rate_limit_check(f"register:{ip}", limit=15, period_seconds=300):
        return Response(
            {"detail": "Too many registration attempts. Please wait a few minutes."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    form = RegistrationForm(request.data)
    if not form.is_valid():
        return Response({"errors": form.errors}, status=status.HTTP_400_BAD_REQUEST)

    user = register_participant(form.cleaned_data, request=request)
    log_audit(user, "USER_REGISTERED_API", target=user, ip_address=ip, metadata={"place": user.place})
    return Response(
        {
            "detail": "Account created successfully.",
            "email": user.email,
            "is_email_verified": user.is_email_verified,
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def api_resend_verification_view(request):
    ip = get_client_ip(request)
    email = (request.data.get("email") or "").strip().lower()
    if not rate_limit_check(f"resend_verify:{ip}", limit=8, period_seconds=300) or (
        email and not rate_limit_check(f"resend_verify_email:{email}", limit=4, period_seconds=300)
    ):
        return Response(
            {"detail": "Too many verification email requests. Please try again shortly."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if user:
        if user.pending_email:
            send_verification_email(user, request=request, target_email=user.pending_email)
        elif not user.is_email_verified:
            send_verification_email(user, request=request, target_email=user.email)

    return Response(
        {"detail": "If an unverified account exists for that email, a verification link has been sent."},
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def api_change_email_view(request):
    user = request.user
    if not rate_limit_check(f"email_change:{user.id}", limit=5, period_seconds=300):
        return Response(
            {"detail": "Too many email change requests. Please wait a few minutes."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    raw_email = request.data.get("email", "")
    try:
        normalized = validate_strict_email(raw_email, exclude_user_id=user.id)
    except ValidationError as exc:
        return Response({"errors": {"email": exc.messages}}, status=status.HTTP_400_BAD_REQUEST)

    if normalized == user.email.lower():
        return Response({"detail": "This is already your email address."}, status=status.HTTP_200_OK)

    from core.models import PlatformSettings

    if PlatformSettings.get_solo().require_email_verification:
        user.pending_email = normalized
        user.save(update_fields=["pending_email"])
        send_verification_email(user, request=request, target_email=normalized)
        log_audit(user, "EMAIL_CHANGE_REQUESTED", target=user, ip_address=get_client_ip(request), metadata={"pending_email": normalized})
        return Response(
            {"detail": "Verification email sent to your new address. Your email will update after verification."},
            status=status.HTTP_200_OK,
        )

    user.email = normalized
    user.pending_email = ""
    user.save(update_fields=["email", "pending_email"])
    log_audit(user, "EMAIL_CHANGED", target=user, ip_address=get_client_ip(request), metadata={"email": normalized})
    return Response({"detail": "Email updated successfully.", "email": user.email}, status=status.HTTP_200_OK)
