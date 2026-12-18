from decimal import Decimal
from django.db import transaction
from django.db.models import Avg, Max, Min, Q
from django.utils import timezone

from accounts.models import UserProfile
from live_sessions.models import QuizAttempt, QuizSession, SessionParticipant
from .models import LeaderboardEntry


def get_live_leaderboard_rows(session: QuizSession, limit: int = 50) -> list[dict]:
    participants = (
        SessionParticipant.objects.filter(session=session, is_removed=False)
        .select_related("user")
        .order_by("-score", "total_response_time_ms", "joined_at")[:limit]
    )
    rows = []
    for idx, sp in enumerate(participants, start=1):
        rows.append(
            {
                "rank": idx,
                "user_id": sp.user_id,
                "name": sp.user.full_name,
                "initials": sp.user.initials,
                "place": sp.user.place,
                "score": float(sp.score),
                "correct_count": sp.correct_count,
                "incorrect_count": sp.incorrect_count,
                "response_time_sec": round(sp.total_response_time_ms / 1000.0, 2),
                "is_connected": sp.is_connected,
            }
        )
    return rows


@transaction.atomic
def finalize_session_leaderboard(session: QuizSession) -> list[LeaderboardEntry]:
    total_q = session.total_questions_count
    participants = list(
        SessionParticipant.objects.filter(session=session, is_removed=False)
        .select_related("user")
        .order_by("-score", "total_response_time_ms", "joined_at")
    )

    max_possible = sum((q.marks for q in session.quiz.quiz_questions.all()), Decimal("0"))
    unanswered_penalty = session.quiz.unanswered_penalty or Decimal("0")

    entries = []
    now = timezone.now()

    for idx, sp in enumerate(participants, start=1):
        answered_total = sp.correct_count + sp.incorrect_count
        unanswered = max(0, total_q - answered_total)

        # Apply unanswered penalty once on finalization if configured and not yet applied
        if sp.unanswered_count == 0 and unanswered > 0 and unanswered_penalty > 0:
            sp.score = sp.score - (unanswered_penalty * unanswered)
        sp.unanswered_count = unanswered
        if not sp.completed_at:
            sp.completed_at = now
        sp.save(update_fields=["unanswered_count", "score", "completed_at"])

    # Re-sort after any unanswered penalty adjustments
    participants.sort(key=lambda p: (-p.score, p.total_response_time_ms, p.joined_at))

    LeaderboardEntry.objects.filter(session=session).delete()
    to_create = []
    for rank, sp in enumerate(participants, start=1):
        to_create.append(
            LeaderboardEntry(
                session=session,
                participant=sp,
                user=sp.user,
                rank=rank,
                score=sp.score,
                correct_answers=sp.correct_count,
                incorrect_answers=sp.incorrect_count,
                unanswered_count=sp.unanswered_count,
                total_response_time_ms=sp.total_response_time_ms,
            )
        )
        QuizAttempt.objects.filter(session=session, user=sp.user).update(
            score=sp.score,
            max_possible_score=max_possible,
            rank=rank,
            passed=(sp.score >= session.quiz.passing_score),
            status=QuizAttempt.Status.COMPLETED,
            completed_at=now,
        )

    entries = LeaderboardEntry.objects.bulk_create(to_create, batch_size=500)

    # Update UserProfile aggregate stats efficiently
    for rank, sp in enumerate(participants, start=1):
        _refresh_user_profile_stats(sp.user)

    return entries


def _refresh_user_profile_stats(user):
    completed_filter = Q(session__status=QuizSession.Status.COMPLETED) | Q(completed_at__isnull=False)
    profile, _ = UserProfile.objects.get_or_create(user=user)
    qs = SessionParticipant.objects.filter(user=user, is_removed=False).filter(completed_filter)
    agg = qs.aggregate(avg_score=Avg("score"), max_score=Max("score"))
    best_rank_agg = LeaderboardEntry.objects.filter(user=user).aggregate(best=Min("rank"))
    profile.total_quizzes_participated = qs.count()
    profile.highest_score = agg["max_score"] or Decimal("0")
    profile.average_score = round(agg["avg_score"] or Decimal("0"), 2)
    profile.best_rank = best_rank_agg["best"]
    profile.save()


@transaction.atomic
def sync_self_paced_leaderboard(session: QuizSession) -> int | None:
    """Recompute deterministic LeaderboardEntry rankings for all completed participants in a timed session."""
    participants = list(
        SessionParticipant.objects.filter(session=session, is_removed=False, completed_at__isnull=False)
        .select_related("user")
        .order_by("-score", "total_response_time_ms", "completed_at", "joined_at")
    )
    max_possible = sum((q.marks for q in session.quiz.quiz_questions.all()), Decimal("0"))
    LeaderboardEntry.objects.filter(session=session).delete()
    to_create = []
    for rank, sp in enumerate(participants, start=1):
        to_create.append(
            LeaderboardEntry(
                session=session,
                participant=sp,
                user=sp.user,
                rank=rank,
                score=sp.score,
                correct_answers=sp.correct_count,
                incorrect_answers=sp.incorrect_count,
                unanswered_count=sp.unanswered_count,
                total_response_time_ms=sp.total_response_time_ms,
            )
        )
        QuizAttempt.objects.filter(session=session, user=sp.user).update(
            score=sp.score,
            max_possible_score=max_possible,
            rank=rank,
            passed=(sp.score >= session.quiz.passing_score),
            status=QuizAttempt.Status.COMPLETED,
            completed_at=sp.completed_at,
        )
    if to_create:
        LeaderboardEntry.objects.bulk_create(to_create, batch_size=500)
    for sp in participants:
        _refresh_user_profile_stats(sp.user)
    return len(to_create)
