from django.contrib import messages
from django.contrib.auth import logout
from django.http import JsonResponse
from django.shortcuts import redirect

from core.models import PlatformSettings

PROTECTED_PREFIXES = (
    "/dashboard/",
    "/quizzes/",
    "/questions/",
    "/live/",
    "/leaderboard/",
    "/analytics/",
    "/notifications/",
    "/platform/",
)


class ActiveUserMiddleware:
    """
    1. Immediately invalidate sessions for deactivated accounts.
    2. Block unverified accounts from accessing protected platform features.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            if not request.user.is_active:
                logout(request)
                messages.error(request, "Your account has been deactivated.")
                return redirect("accounts:login")

            if (
                not request.user.is_superuser
                and not request.user.is_email_verified
                and any(request.path.startswith(p) for p in PROTECTED_PREFIXES)
            ):
                if PlatformSettings.get_solo().require_email_verification:
                    if request.headers.get("Accept", "").startswith("application/json") or request.path.startswith("/live/session/") and request.method == "POST":
                        return JsonResponse(
                            {"ok": False, "detail": "Please verify your email address before accessing the platform."},
                            status=403,
                        )
                    messages.warning(request, "Please verify your email address before accessing the platform.")
                    return redirect("accounts:login")

        return self.get_response(request)
