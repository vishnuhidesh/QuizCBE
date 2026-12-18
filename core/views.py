from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render

from accounts.models import User
from core.models import AuditLog, PlatformSettings
from core.permissions import role_required
from core.services import get_client_ip, log_audit
from live_sessions.models import QuizSession, SessionParticipant
from quizzes.models import Quiz


def landing_view(request):
    public_quizzes = (
        Quiz.objects.filter(visibility="PUBLIC", is_active=True)
        .select_related("category")
        .order_by("-created_at")[:6]
    )
    live_sessions = (
        QuizSession.objects.filter(status__in=["WAITING", "ACTIVE", "PAUSED"], quiz__visibility="PUBLIC")
        .select_related("quiz", "quiz__category")
        .order_by("-created_at")[:4]
    )
    stats = {
        "total_quizzes": Quiz.objects.filter(is_active=True).count(),
        "total_participants": User.objects.filter(role="PARTICIPANT", is_active=True).count(),
        "live_now": QuizSession.objects.filter(status__in=["WAITING", "ACTIVE"]).count(),
        "total_submissions": SessionParticipant.objects.count(),
    }
    return render(
        request,
        "core/landing.html",
        {
            "public_quizzes": public_quizzes,
            "live_sessions": live_sessions,
            "stats": stats,
        },
    )


def health_view(request):
    status = {"status": "ok", "db": "ok", "cache": "ok"}
    http_status = 200

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1;")
    except Exception as exc:
        status["db"] = f"error: {exc}"
        status["status"] = "degraded"
        http_status = 503

    try:
        cache.set("healthcheck_ping", "1", timeout=10)
        if cache.get("healthcheck_ping") != "1":
            raise RuntimeError("Cache read mismatch")
    except Exception as exc:
        status["cache"] = f"error: {exc}"
        status["status"] = "degraded"
        http_status = 503

    return JsonResponse(status, status=http_status)


@login_required
@role_required("SUPER_ADMIN")
def platform_settings_view(request):
    settings_obj = PlatformSettings.get_solo()
    if request.method == "POST":
        settings_obj.site_name = request.POST.get("site_name", "Offenso QuizPulse").strip() or "Offenso QuizPulse"
        settings_obj.allow_registration = request.POST.get("allow_registration") == "on"
        settings_obj.require_email_verification = request.POST.get("require_email_verification") == "on"
        settings_obj.default_speed_bonus_enabled = request.POST.get("default_speed_bonus_enabled") == "on"
        settings_obj.maintenance_mode = request.POST.get("maintenance_mode") == "on"
        try:
            settings_obj.max_concurrent_sessions = max(1, int(request.POST.get("max_concurrent_sessions", 25)))
        except ValueError:
            settings_obj.max_concurrent_sessions = 25
        settings_obj.save()
        log_audit(request.user, "PLATFORM_SETTINGS_UPDATED", target=settings_obj, ip_address=get_client_ip(request))
        messages.success(request, "Platform settings updated successfully.")
        return redirect("core:platform_settings")

    logs_qs = AuditLog.objects.select_related("actor").all()
    paginator = Paginator(logs_qs, 25)
    logs_page = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "core/platform_settings.html",
        {
            "settings_obj": settings_obj,
            "logs_page": logs_page,
        },
    )
