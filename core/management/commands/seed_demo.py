import os
from datetime import timedelta
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from core.models import PlatformSettings
from leaderboard.services import finalize_session_leaderboard
from live_sessions.models import ParticipantAnswer, QuizAttempt, QuizSession, SessionParticipant
from live_sessions.services import create_quiz_session
from questions.models import AnswerOption, Question
from quizzes.models import Quiz, QuizCategory, QuizHost, QuizRegistration


class Command(BaseCommand):
    help = "Idempotently seed demo accounts, quizzes, questions, and sample sessions."

    def handle(self, *args, **options):
        ps = PlatformSettings.get_solo()
        if ps.site_name == "QuizPulse":
            ps.site_name = "Offenso QuizPulse"
            ps.save(update_fields=["site_name"])

        admin_email = os.environ.get("DEMO_ADMIN_EMAIL", "admin@quizpulse.local")
        admin_pw = os.environ.get("DEMO_ADMIN_PASSWORD", "ChangeMeAdmin!2026")
        host_email = os.environ.get("DEMO_HOST_EMAIL", "host@quizpulse.local")
        host_pw = os.environ.get("DEMO_HOST_PASSWORD", "ChangeMeHost!2026")
        part_email = os.environ.get("DEMO_PARTICIPANT_EMAIL", "alex@quizpulse.local")
        part_pw = os.environ.get("DEMO_PARTICIPANT_PASSWORD", "ChangeMeUser!2026")

        admin_user, created = User.objects.get_or_create(
            email=admin_email,
            defaults={
                "first_name": "Elena",
                "last_name": "Vance",
                "phone_number": "+14155550101",
                "place": "San Francisco",
                "role": User.Role.SUPER_ADMIN,
                "is_staff": True,
                "is_superuser": True,
                "is_email_verified": True,
            },
        )
        if created:
            admin_user.set_password(admin_pw)
            admin_user.save()

        host_user, created = User.objects.get_or_create(
            email=host_email,
            defaults={
                "first_name": "Marcus",
                "last_name": "Chen",
                "phone_number": "+14155550102",
                "place": "New York",
                "role": User.Role.HOST,
                "is_email_verified": True,
            },
        )
        if created:
            host_user.set_password(host_pw)
            host_user.save()

        demo_participants_data = [
            (part_email, "Alex", "Rivera", "+14155550103", "Austin", part_pw),
            ("priya@quizpulse.local", "Priya", "Nair", "+919876543210", "Bengaluru", part_pw),
            ("liam@quizpulse.local", "Liam", "O'Connor", "+447700900123", "London", part_pw),
            ("sora@quizpulse.local", "Sora", "Takahashi", "+819012345678", "Tokyo", part_pw),
            ("maya@quizpulse.local", "Maya", "Lin", "+6591234567", "Singapore", part_pw),
        ]
        participants = []
        for email, fn, ln, phone, place, pw in demo_participants_data:
            u, u_created = User.objects.get_or_create(
                email=email,
                defaults={
                    "first_name": fn,
                    "last_name": ln,
                    "phone_number": phone,
                    "place": place,
                    "role": User.Role.PARTICIPANT,
                    "is_email_verified": True,
                },
            )
            if u_created:
                u.set_password(pw)
                u.save()
            participants.append(u)

        from core.management.commands.seed_cybersecurity_quiz import (
            ensure_cybersecurity_quiz,
            ensure_self_paced_cybersecurity_quiz,
        )
        ensure_cybersecurity_quiz()
        ensure_self_paced_cybersecurity_quiz()

        from accounts.sheet_sync import sync_participants_workbook
        sync_participants_workbook()
        self.stdout.write(self.style.SUCCESS("Demo data seeded successfully."))
