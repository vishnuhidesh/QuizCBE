from django.db.models.signals import post_save
from django.dispatch import receiver

from live_sessions.models import SessionParticipant
from quizzes.models import QuizRegistration
from .models import User, UserProfile
from .sheet_sync import schedule_participants_sheet_sync


@receiver(post_save, sender=User)
def create_user_profile_and_sync_sheet(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.get_or_create(user=instance)
    schedule_participants_sheet_sync()


@receiver(post_save, sender=QuizRegistration)
def sync_sheet_on_quiz_registration(sender, instance, created, **kwargs):
    if created:
        schedule_participants_sheet_sync()


@receiver(post_save, sender=SessionParticipant)
def sync_sheet_on_session_join(sender, instance, created, **kwargs):
    if created:
        schedule_participants_sheet_sync()
