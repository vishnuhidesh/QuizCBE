import json
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, Max, Q
from django.shortcuts import render
from django.utils import timezone

from leaderboard.models import LeaderboardEntry
from live_sessions.models import QuizAttempt, QuizSession, SessionParticipant
from quizzes.models import Quiz, QuizRegistration


@login_required
def participant_dashboard_view(request):
    user = request.user
    now = timezone.now()

    # Live sessions open to join right now
    live_sessions = (
        QuizSession.objects.filter(status__in=[QuizSession.Status.WAITING, QuizSession.Status.ACTIVE, QuizSession.Status.PAUSED])
        .filter(Q(quiz__visibility=Quiz.Visibility.PUBLIC) | Q(quiz__registrations__user=user))
        .select_related("quiz", "quiz__category")
        .annotate(joined_count=Count("participants", filter=Q(participants__is_removed=False), distinct=True))
        .distinct()
        .order_by("-created_at")[:6]
    )

    # Upcoming scheduled quizzes
    upcoming_quizzes = (
        Quiz.objects.filter(
            is_active=True,
            visibility=Quiz.Visibility.PUBLIC,
            status__in=[Quiz.Status.PUBLISHED, Quiz.Status.SCHEDULED],
            scheduled_start_time__gte=now,
        )
        .select_related("category")
        .annotate(reg_count=Count("registrations", filter=Q(registrations__status="REGISTERED"), distinct=True))
        .order_by("scheduled_start_time")[:6]
    )

    # Available public quizzes
    available_quizzes = (
        Quiz.objects.filter(is_active=True, visibility=Quiz.Visibility.PUBLIC)
        .exclude(status__in=[Quiz.Status.DRAFT, Quiz.Status.ARCHIVED])
        .select_related("category")
        .annotate(reg_count=Count("registrations", filter=Q(registrations__status="REGISTERED"), distinct=True))
        .order_by("-created_at")[:6]
    )

    # Recent history
    history = (
        SessionParticipant.objects.filter(user=user, is_removed=False)
        .select_related("session", "session__quiz", "session__quiz__category")
        .order_by("-joined_at")[:10]
    )

    completed_attempts = list(
        QuizAttempt.objects.filter(user=user, status=QuizAttempt.Status.COMPLETED)
        .select_related("quiz", "session")
        .order_by("-completed_at")[:10]
    )[::-1]

    sp_live_scores = list(
        SessionParticipant.objects.filter(
            user=user, is_removed=False, session__status=QuizSession.Status.COMPLETED
        ).values_list("score", flat=True)
    )
    self_paced_attempts = list(
        QuizAttempt.objects.filter(user=user, session__isnull=True)
        .select_related("quiz", "quiz__category")
        .order_by("-started_at")[:10]
    )
    sp_completed = [a for a in self_paced_attempts if a.status == QuizAttempt.Status.COMPLETED]
    visible_sp_scores = [
        float(a.score)
        for a in sp_completed
        if not (a.quiz.release_results_manually and not a.quiz.results_released) and a.quiz.show_score_after_submit
    ]
    all_scores = [float(s) for s in sp_live_scores] + visible_sp_scores

    best_rank = LeaderboardEntry.objects.filter(user=user).order_by("rank").values_list("rank", flat=True).first()
    latest_rank = LeaderboardEntry.objects.filter(user=user).order_by("-updated_at").values_list("rank", flat=True).first()

    # Chart.js trend data
    trend_labels = [a.quiz.title[:22] for a in completed_attempts]
    trend_scores = [float(a.score) for a in completed_attempts]

    registered_quiz_ids = set(
        QuizRegistration.objects.filter(user=user, status="REGISTERED").values_list("quiz_id", flat=True)
    )

    stats = {
        "total_participated": len(sp_live_scores) + len(sp_completed),
        "average_score": round(sum(all_scores) / len(all_scores), 1) if all_scores else 0.0,
        "highest_score": round(max(all_scores), 1) if all_scores else 0.0,
        "best_rank": best_rank,
        "latest_rank": latest_rank,
    }

    return render(
        request,
        "participants/dashboard.html",
        {
            "live_sessions": live_sessions,
            "upcoming_quizzes": upcoming_quizzes,
            "available_quizzes": available_quizzes,
            "history": history,
            "self_paced_attempts": self_paced_attempts,
            "stats": stats,
            "registered_quiz_ids": registered_quiz_ids,
            "trend_labels_json": json.dumps(trend_labels),
            "trend_scores_json": json.dumps(trend_scores),
        },
    )


@login_required
def participant_history_view(request):
    history = (
        SessionParticipant.objects.filter(user=request.user, is_removed=False)
        .select_related("session", "session__quiz", "session__quiz__category", "leaderboard_entry")
        .order_by("-joined_at")
    )
    self_paced_attempts = (
        QuizAttempt.objects.filter(user=request.user, session__isnull=True)
        .select_related("quiz", "quiz__category")
        .order_by("-started_at")
    )
    return render(
        request,
        "participants/history.html",
        {"history": history, "self_paced_attempts": self_paced_attempts},
    )
