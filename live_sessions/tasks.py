import logging
from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(ignore_result=True)
def auto_timeout_question_task(session_id: str, expected_q_index: int):
    """
    Executed by Celery at question deadline when auto_advance is enabled.
    Safely verifies the session is still active on the same question index.
    """
    from .models import QuizSession
    from .services import (
        broadcast_to_group,
        reveal_current_answer,
        session_group,
        start_or_advance_session,
    )

    session = QuizSession.objects.filter(pk=session_id).first()
    if not session:
        return
    if session.status != QuizSession.Status.ACTIVE:
        return
    if not session.auto_advance:
        return
    if session.current_question_index != expected_q_index:
        return
    if session.current_question_deadline_at and timezone.now() < session.current_question_deadline_at:
        # Timer was extended by the host; reschedule for new deadline
        auto_timeout_question_task.apply_async(
            args=[session_id, expected_q_index],
            eta=session.current_question_deadline_at,
        )
        return

    broadcast_to_group(
        session_group(session.id),
        "quiz_event",
        {"event": "question_timeout", "index": expected_q_index},
    )
    if session.reveal_between_questions:
        reveal_current_answer(session.id)
        auto_advance_next_task.apply_async(
            args=[session_id, expected_q_index],
            countdown=max(2, session.reveal_duration_seconds),
        )
    else:
        start_or_advance_session(session_id, expected_index=expected_q_index)


@shared_task(ignore_result=True)
def auto_advance_next_task(session_id: str, from_q_index: int):
    from .models import QuizSession
    from .services import start_or_advance_session

    session = QuizSession.objects.filter(pk=session_id).first()
    if not session or session.status != QuizSession.Status.ACTIVE or not session.auto_advance:
        return
    if session.current_question_index != from_q_index:
        return
    start_or_advance_session(session_id, expected_index=from_q_index)


@shared_task(ignore_result=True)
def send_upcoming_quiz_reminders_task():
    """Periodic Celery Beat task: notify registered users 15 minutes before scheduled start."""
    from datetime import timedelta
    from quizzes.models import Quiz, QuizRegistration
    from notifications.models import Notification
    from notifications.services import create_notification
    from django.urls import reverse

    now = timezone.now()
    window_end = now + timedelta(minutes=15)
    upcoming = Quiz.objects.filter(
        is_active=True,
        status__in=[Quiz.Status.PUBLISHED, Quiz.Status.SCHEDULED],
        scheduled_start_time__gte=now,
        scheduled_start_time__lte=window_end,
    )
    for quiz in upcoming:
        regs = QuizRegistration.objects.filter(quiz=quiz, status="REGISTERED").select_related("user")
        url = reverse("quizzes:public_detail", kwargs={"quiz_id": quiz.pk})
        for reg in regs:
            already = Notification.objects.filter(
                user=reg.user,
                category=Notification.Category.UPCOMING_QUIZ,
                link_url=url,
            ).exists()
            if not already:
                create_notification(
                    user=reg.user,
                    title=f"Starting Soon: {quiz.title}",
                    message=f"'{quiz.title}' is scheduled to start soon. Keep your join code ready: {quiz.join_code}.",
                    category=Notification.Category.UPCOMING_QUIZ,
                    link_url=url,
                    send_email=True,
                )
