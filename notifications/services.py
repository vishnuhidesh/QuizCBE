import logging
from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse
from .models import Notification

logger = logging.getLogger(__name__)


def create_notification(user, title: str, message: str, category=Notification.Category.SYSTEM, link_url="", send_email=False):
    notif = Notification.objects.create(
        user=user,
        title=title,
        message=message,
        category=category,
        link_url=link_url,
    )
    if send_email and getattr(getattr(user, "profile", None), "email_notifications", True):
        try:
            send_mail(
                subject=f"[Offenso QuizPulse] {title}",
                message=f"Hi {user.first_name},\n\n{message}\n\n{settings.SITE_URL}{link_url}",
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[user.email],
                fail_silently=True,
            )
            notif.email_sent = True
            notif.save(update_fields=["email_sent"])
        except Exception as exc:
            logger.warning("Email notification failed for %s: %s", user.email, exc)
    return notif


def notify_quiz_registration(user, quiz):
    url = reverse("quizzes:public_detail", kwargs={"quiz_id": quiz.pk})
    return create_notification(
        user=user,
        title=f"Registered: {quiz.title}",
        message=f"You are registered for '{quiz.title}' (Join Code: {quiz.join_code}).",
        category=Notification.Category.REGISTRATION,
        link_url=url,
        send_email=True,
    )


def notify_session_starting(session):
    from quizzes.models import QuizRegistration

    url = reverse("live_sessions:join_session", kwargs={"session_id": session.id})
    regs = QuizRegistration.objects.filter(quiz=session.quiz, status="REGISTERED").select_related("user", "user__profile")
    for reg in regs:
        create_notification(
            user=reg.user,
            title=f"Live Now: {session.quiz.title}",
            message=f"The live quiz '{session.quiz.title}' is starting! Join with code {session.session_code}.",
            category=Notification.Category.QUIZ_STARTING,
            link_url=url,
            send_email=True,
        )


def notify_session_completed(session):
    from live_sessions.models import SessionParticipant

    url = reverse("leaderboard:session_leaderboard", kwargs={"session_id": session.id})
    parts = SessionParticipant.objects.filter(session=session, is_removed=False).select_related("user")
    notifs = [
        Notification(
            user=p.user,
            title=f"Results Ready: {session.quiz.title}",
            message=f"Final score: {p.score} pts ({p.correct_count} correct). View the full leaderboard!",
            category=Notification.Category.QUIZ_COMPLETED,
            link_url=url,
        )
        for p in parts
    ]
    if notifs:
        Notification.objects.bulk_create(notifs, batch_size=500)
