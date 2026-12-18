from django.db import transaction
from django.utils import timezone
from .models import Quiz, QuizHost, QuizRegistration


def register_user_for_quiz(quiz: Quiz, user) -> tuple[QuizRegistration | None, str | None]:
    now = timezone.now()
    if not quiz.is_active or quiz.status in (Quiz.Status.DRAFT, Quiz.Status.ARCHIVED):
        return None, "This quiz is not currently open for registration."
    if quiz.registration_start_time and now < quiz.registration_start_time:
        return None, "Registration for this quiz has not started yet."
    if quiz.registration_end_time and now > quiz.registration_end_time:
        return None, "Registration for this quiz has closed."

    with transaction.atomic():
        existing = QuizRegistration.objects.filter(quiz=quiz, user=user).first()
        if existing and existing.status == QuizRegistration.Status.REGISTERED:
            return existing, None

        if quiz.max_participants:
            current_count = QuizRegistration.objects.filter(
                quiz=quiz, status=QuizRegistration.Status.REGISTERED
            ).count()
            if current_count >= quiz.max_participants:
                return None, "This quiz has reached maximum participant capacity."

        if existing:
            existing.status = QuizRegistration.Status.REGISTERED
            existing.save(update_fields=["status"])
            return existing, None

        reg = QuizRegistration.objects.create(quiz=quiz, user=user, status=QuizRegistration.Status.REGISTERED)
        return reg, None


def sync_quiz_question_count(quiz: Quiz):
    count = quiz.quiz_questions.count()
    if quiz.total_questions != count:
        quiz.total_questions = count
        quiz.save(update_fields=["total_questions"])


def ensure_creator_host(quiz: Quiz, user):
    if user and user.is_authenticated:
        QuizHost.objects.get_or_create(quiz=quiz, user=user, defaults={"is_primary": True})
