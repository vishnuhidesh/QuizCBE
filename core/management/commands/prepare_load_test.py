from datetime import timedelta
from decimal import Decimal
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User, UserProfile
from live_sessions.models import QuizSession
from live_sessions.services import create_quiz_session, start_or_advance_session
from questions.models import AnswerOption, Question
from quizzes.models import Quiz, QuizCategory


class Command(BaseCommand):
    help = "Create 500 load-test participant accounts and an ACTIVE live quiz session."

    def add_arguments(self, parser):
        parser.add_argument("--users", type=int, default=500)

    def handle(self, *args, **options):
        count = options["users"]
        pw_hash = make_password("LoadTest!2026Pass")
        existing_emails = set(
            User.objects.filter(email__startswith="load_").values_list("email", flat=True)
        )
        to_create = []
        for i in range(1, count + 1):
            email = f"load_{i:04d}@quizpulse.local"
            if email not in existing_emails:
                to_create.append(
                    User(
                        email=email,
                        password=pw_hash,
                        first_name="Load",
                        last_name=f"User{i:04d}",
                        phone_number=f"+1555{i:07d}",
                        place=["Austin", "Bengaluru", "London", "Tokyo", "Berlin"][i % 5],
                        role=User.Role.PARTICIPANT,
                        is_active=True,
                        is_email_verified=True,
                    )
                )
        if to_create:
            created_users = User.objects.bulk_create(to_create, batch_size=500)
            UserProfile.objects.bulk_create(
                [UserProfile(user=u) for u in created_users],
                ignore_conflicts=True,
                batch_size=500,
            )

        cat, _ = QuizCategory.objects.get_or_create(name="Load Benchmark")
        quiz, q_created = Quiz.objects.get_or_create(
            join_code="LOAD500",
            defaults={
                "title": "500-User Concurrency Benchmark Quiz",
                "description": "High-concurrency WebSocket and DB transaction benchmark.",
                "category": cat,
                "difficulty": Quiz.Difficulty.MEDIUM,
                "max_duration_minutes": 30,
                "visibility": Quiz.Visibility.PUBLIC,
                "status": Quiz.Status.LIVE,
            },
        )
        if q_created:
            for idx in range(1, 4):
                q = Question.objects.create(
                    quiz=quiz,
                    category=cat,
                    question_type=Question.QuestionType.SINGLE_MCQ,
                    text=f"Benchmark Question {idx}: Which component handles WebSocket state?",
                    marks=Decimal("10.00"),
                    time_limit_seconds=300,
                    order=idx,
                )
                AnswerOption.objects.create(question=q, text="Redis + Channels", is_correct=True, order=1)
                AnswerOption.objects.create(question=q, text="Polling", is_correct=False, order=2)
                AnswerOption.objects.create(question=q, text="FTP", is_correct=False, order=3)
                AnswerOption.objects.create(question=q, text="SMTP", is_correct=False, order=4)
            quiz.total_questions = 3
            quiz.save(update_fields=["total_questions"])

        # End any old LOAD500 sessions and create a fresh active one
        QuizSession.objects.filter(quiz=quiz, status__in=["WAITING", "ACTIVE", "PAUSED"]).update(
            status=QuizSession.Status.COMPLETED
        )
        host = User.objects.filter(role__in=["SUPER_ADMIN", "HOST"]).first()
        session = create_quiz_session(quiz, host, title="Benchmark Session")
        start_or_advance_session(session.id)
        # Ensure generous 10-minute deadline for multi-stage load tests
        QuizSession.objects.filter(pk=session.id).update(
            current_question_deadline_at=timezone.now() + timedelta(minutes=10)
        )
        self.stdout.write(str(session.id))
