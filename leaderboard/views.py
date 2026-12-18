from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Sum
from django.shortcuts import get_object_or_404, render

from accounts.models import User
from core.permissions import can_manage_quiz
from live_sessions.models import QuizSession, SessionParticipant
from .models import LeaderboardEntry
from .services import get_live_leaderboard_rows


@login_required
def session_leaderboard_view(request, session_id):
    session = get_object_or_404(QuizSession.objects.select_related("quiz", "quiz__category"), pk=session_id)
    is_host = can_manage_quiz(request.user, session.quiz)

    if not session.is_leaderboard_published and not is_host:
        return render(
            request,
            "leaderboard/leaderboard_pending.html",
            {"session": session},
        )

    entries_qs = (
        LeaderboardEntry.objects.filter(session=session)
        .select_related("user")
        .order_by("rank")
    )

    if entries_qs.exists():
        all_rows = [
            {
                "rank": e.rank,
                "user_id": e.user_id,
                "name": e.user.full_name,
                "initials": e.user.initials,
                "place": e.user.place,
                "score": float(e.score),
                "correct_count": e.correct_answers,
                "incorrect_count": e.incorrect_answers,
                "unanswered_count": e.unanswered_count,
                "response_time_sec": e.response_time_seconds,
            }
            for e in entries_qs
        ]
    else:
        all_rows = get_live_leaderboard_rows(session, limit=500)

    podium = all_rows[:3]
    my_row = next((r for r in all_rows if r["user_id"] == request.user.id), None)

    paginator = Paginator(all_rows, 50)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "leaderboard/session_leaderboard.html",
        {
            "session": session,
            "podium": podium,
            "page_obj": page_obj,
            "my_row": my_row,
            "total_ranked": len(all_rows),
            "is_host": is_host,
        },
    )


@login_required
def global_leaderboard_view(request):
    top_users = (
        User.objects.filter(role=User.Role.PARTICIPANT, is_active=True, profile__total_quizzes_participated__gt=0)
        .select_related("profile")
        .order_by("-profile__highest_score", "-profile__average_score", "profile__best_rank")[:100]
    )
    paginator = Paginator(top_users, 25)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "leaderboard/global_leaderboard.html",
        {"page_obj": page_obj},
    )
