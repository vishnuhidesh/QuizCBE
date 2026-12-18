from django import forms
from django.core.exceptions import ValidationError
from accounts.models import User
from .models import Quiz, QuizCategory


class QuizCategoryForm(forms.ModelForm):
    class Meta:
        model = QuizCategory
        fields = ["name", "description", "icon"]


class QuizForm(forms.ModelForm):
    quiz_mode = forms.ChoiceField(
        choices=Quiz.QuizMode.choices,
        required=False,
        initial=Quiz.QuizMode.HOST_MANAGED,
    )
    scheduled_start_time = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
    registration_start_time = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
    registration_end_time = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
    available_from = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )
    available_until = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
    )

    class Meta:
        model = Quiz
        fields = [
            "title",
            "description",
            "thumbnail",
            "category",
            "difficulty",
            "quiz_mode",
            "is_timed",
            "max_duration_minutes",
            "allow_early_submit",
            "scheduled_start_time",
            "registration_start_time",
            "registration_end_time",
            "available_from",
            "available_until",
            "max_participants",
            "visibility",
            "join_code",
            "status",
            "randomize_questions",
            "randomize_options",
            "negative_marking_enabled",
            "unanswered_penalty",
            "speed_bonus_enabled",
            "speed_bonus_max",
            "passing_score",
            "allow_multiple_attempts",
            "instant_result_publication",
            "show_score_after_submit",
            "show_answers_after_submit",
            "release_results_manually",
            "prevent_multiple_active_sessions",
        ]

    def clean_quiz_mode(self):
        return self.cleaned_data.get("quiz_mode") or Quiz.QuizMode.HOST_MANAGED

    def clean_join_code(self):
        code = (self.cleaned_data.get("join_code") or "").strip().upper()
        if code:
            qs = Quiz.objects.filter(join_code=code)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise ValidationError("That join code is already in use.")
        return code

    def clean(self):
        cleaned = super().clean()
        reg_start = cleaned.get("registration_start_time")
        reg_end = cleaned.get("registration_end_time")
        if reg_start and reg_end and reg_end <= reg_start:
            self.add_error("registration_end_time", "Registration end time must be after start time.")
        avail_from = cleaned.get("available_from")
        avail_until = cleaned.get("available_until")
        if avail_from and avail_until and avail_until <= avail_from:
            self.add_error("available_until", "Availability end time must be after start time.")
        if (
            cleaned.get("quiz_mode") == Quiz.QuizMode.SELF_PACED
            and cleaned.get("is_timed")
            and (cleaned.get("max_duration_minutes") or 0) < 1
        ):
            self.add_error("max_duration_minutes", "Timed self-paced quizzes require a duration of at least 1 minute.")
        return cleaned

    def save(self, commit=True):
        was_manual = False
        if self.instance and self.instance.pk:
            orig = Quiz.objects.filter(pk=self.instance.pk).values("release_results_manually").first()
            if orig:
                was_manual = orig["release_results_manually"]
        instance = super().save(commit=False)
        if instance.release_results_manually and not was_manual:
            instance.results_released = False
        if commit:
            instance.save()
        return instance


class AssignHostForm(forms.Form):
    user = forms.ModelChoiceField(
        queryset=User.objects.filter(role__in=[User.Role.HOST, User.Role.SUPER_ADMIN], is_active=True),
        label="Select Host / Admin",
    )
    is_primary = forms.BooleanField(required=False)
