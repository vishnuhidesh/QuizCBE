import json
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render

from accounts.models import User
from core.permissions import can_manage_quiz, is_host_or_admin, is_super_admin, role_required
from leaderboard.models import LeaderboardEntry
from live_sessions.models import QuizSession, SessionParticipant
from quizzes.models import Quiz

from .services import (
    build_self_paced_report_data,
    build_session_report_data,
    export_self_paced_csv,
    export_self_paced_xlsx,
    export_session_csv,
    export_session_pdf,
    export_session_xlsx,
    get_admin_charts_data,
    get_admin_overview_stats,
)


@login_required
@role_required("SUPER_ADMIN", "HOST")
def admin_dashboard_view(request):
    stats = get_admin_overview_stats()
    charts = get_admin_charts_data()

    live_sessions = (
        QuizSession.objects.filter(status__in=[QuizSession.Status.WAITING, QuizSession.Status.ACTIVE, QuizSession.Status.PAUSED])
        .select_related("quiz", "host")
        .annotate(joined_count=Count("participants", filter=Q(participants__is_removed=False)))
        .order_by("-created_at")[:8]
    )
    recent_completed = (
        QuizSession.objects.filter(status=QuizSession.Status.COMPLETED)
        .select_related("quiz", "host")
        .annotate(joined_count=Count("participants", filter=Q(participants__is_removed=False)))
        .order_by("-ended_at")[:8]
    )
    self_paced_quizzes = (
        Quiz.objects.filter(quiz_mode=Quiz.QuizMode.SELF_PACED)
        .select_related("category")
        .annotate(attempt_count=Count("attempts", filter=Q(attempts__session__isnull=True)))
        .order_by("-created_at")[:8]
    )

    return render(
        request,
        "analytics/admin_dashboard.html",
        {
            "stats": stats,
            "charts_json": json.dumps(charts),
            "live_sessions": live_sessions,
            "recent_completed": recent_completed,
            "self_paced_quizzes": self_paced_quizzes,
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
def session_report_view(request, session_id):
    session = get_object_or_404(QuizSession.objects.select_related("quiz", "quiz__category", "host"), pk=session_id)
    if not can_manage_quiz(request.user, session.quiz):
        raise PermissionDenied("You do not manage this session.")

    report = build_session_report_data(session)
    q_labels = [f"Q{q['number']}" for q in report["question_stats"]]
    q_accuracies = [q["accuracy"] for q in report["question_stats"]]

    top_participants = (
        SessionParticipant.objects.filter(session=session, is_removed=False)
        .select_related("user")
        .order_by("-score", "total_response_time_ms")[:50]
    )

    return render(
        request,
        "analytics/session_report.html",
        {
            "session": session,
            "report": report,
            "top_participants": top_participants,
            "q_labels_json": json.dumps(q_labels),
            "q_accuracies_json": json.dumps(q_accuracies),
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
def export_session_results_view(request, session_id, fmt):
    session = get_object_or_404(QuizSession.objects.select_related("quiz"), pk=session_id)
    if not can_manage_quiz(request.user, session.quiz):
        raise PermissionDenied("You do not manage this session.")

    if fmt == "xlsx":
        return export_session_xlsx(session)
    if fmt == "pdf":
        return export_session_pdf(session)
    return export_session_csv(session)


@login_required
@role_required("SUPER_ADMIN", "HOST")
def self_paced_report_view(request, quiz_id):
    quiz = get_object_or_404(Quiz.objects.select_related("category"), pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")

    report = build_self_paced_report_data(quiz)
    return render(
        request,
        "analytics/self_paced_report.html",
        {
            "quiz": quiz,
            "report": report,
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
def export_self_paced_results_view(request, quiz_id, fmt):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")

    if fmt == "xlsx":
        return export_self_paced_xlsx(quiz)
    return export_self_paced_csv(quiz)


@login_required
def participant_report_view(request, user_id=None):
    if user_id and int(user_id) != request.user.id:
        if not is_host_or_admin(request.user):
            raise PermissionDenied("You can only view your own performance report.")
        target_user = get_object_or_404(User.objects.select_related("profile"), pk=user_id)
    else:
        target_user = request.user

    participations = (
        SessionParticipant.objects.filter(user=target_user, is_removed=False)
        .select_related("session", "session__quiz", "session__quiz__category")
        .order_by("-joined_at")
    )
    total_correct = sum(p.correct_count for p in participations)
    total_incorrect = sum(p.incorrect_count for p in participations)
    total_answered = total_correct + total_incorrect
    accuracy = round((total_correct / total_answered) * 100, 1) if total_answered else 0

    ranks = list(
        LeaderboardEntry.objects.filter(user=target_user)
        .select_related("session__quiz")
        .order_by("updated_at")
    )
    trend_labels = [r.session.quiz.title[:20] for r in ranks[-12:]]
    trend_scores = [float(r.score) for r in ranks[-12:]]
    trend_ranks = [r.rank for r in ranks[-12:]]

    return render(
        request,
        "analytics/participant_report.html",
        {
            "target_user": target_user,
            "participations": participations,
            "total_correct": total_correct,
            "total_incorrect": total_incorrect,
            "accuracy": accuracy,
            "ranks": ranks,
            "trend_labels_json": json.dumps(trend_labels),
            "trend_scores_json": json.dumps(trend_scores),
            "trend_ranks_json": json.dumps(trend_ranks),
        },
    )
