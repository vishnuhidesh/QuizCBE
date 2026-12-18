from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .email_service import send_verification_email
from .models import User, UserProfile, validate_phone_number
from .validators import validate_strict_email


class RegistrationForm(forms.Form):
    first_name = forms.CharField(max_length=80, widget=forms.TextInput(attrs={"placeholder": "John"}))
    last_name = forms.CharField(max_length=80, widget=forms.TextInput(attrs={"placeholder": "Doe"}))
    email = forms.CharField(max_length=254, widget=forms.EmailInput(attrs={"placeholder": "john@gmail.com"}))
    phone_number = forms.CharField(
        max_length=20,
        validators=[validate_phone_number],
        widget=forms.TextInput(attrs={"placeholder": "+1 555 234 5678"}),
    )
    place = forms.CharField(max_length=120, widget=forms.TextInput(attrs={"placeholder": "San Francisco"}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"placeholder": "Minimum 8 characters"}))
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={"placeholder": "Repeat password"}))

    def clean_email(self):
        return validate_strict_email(self.cleaned_data.get("email", ""))

    def clean_first_name(self):
        val = self.cleaned_data["first_name"].strip()
        if not val:
            raise ValidationError("First name is required.")
        return val

    def clean_last_name(self):
        val = self.cleaned_data["last_name"].strip()
        if not val:
            raise ValidationError("Last name is required.")
        return val

    def clean_place(self):
        val = self.cleaned_data["place"].strip()
        if not val:
            raise ValidationError("Place (City / Town) is required.")
        return val

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password")
        confirm = cleaned.get("confirm_password")
        if password and confirm and password != confirm:
            self.add_error("confirm_password", "Passwords do not match.")
        if password:
            temp_user = User(
                email=cleaned.get("email", ""),
                first_name=cleaned.get("first_name", ""),
                last_name=cleaned.get("last_name", ""),
            )
            try:
                validate_password(password, user=temp_user)
            except ValidationError as exc:
                self.add_error("password", exc)
        return cleaned


class LoginForm(forms.Form):
    email = forms.CharField(max_length=254, widget=forms.EmailInput(attrs={"placeholder": "you@example.com"}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"placeholder": "Enter your password"}))

    def __init__(self, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request
        self.user_cache = None

    def clean(self):
        cleaned = super().clean()
        email = (cleaned.get("email") or "").strip().lower()
        password = cleaned.get("password")
        if email and password:
            user = User.objects.filter(email__iexact=email).first()
            if user and not user.is_active:
                raise ValidationError("This account has been deactivated. Contact an administrator.")
            self.user_cache = authenticate(self.request, username=email, password=password)
            if self.user_cache is None:
                raise ValidationError("Invalid email address or password.")
        return cleaned

    def get_user(self):
        return self.user_cache


class ProfileUpdateForm(forms.ModelForm):
    email = forms.CharField(max_length=254, required=True)
    bio = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    email_notifications = forms.BooleanField(required=False)

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "phone_number", "place"]

    def __init__(self, *args, request=None, **kwargs):
        self.request = request
        instance = kwargs.get("instance")
        self._original_email = (instance.email or "").strip().lower() if instance else ""
        super().__init__(*args, **kwargs)
        self.email_change_requested = False
        if self.instance and hasattr(self.instance, "profile"):
            self.fields["bio"].initial = self.instance.profile.bio
            self.fields["email_notifications"].initial = self.instance.profile.email_notifications

    def clean_email(self):
        raw_email = self.cleaned_data.get("email", "")
        candidate = raw_email.strip().lower()
        if candidate == self._original_email:
            return self._original_email
        return validate_strict_email(raw_email, exclude_user_id=self.instance.pk)

    def save(self, commit=True):
        from core.models import PlatformSettings

        new_email = self.cleaned_data["email"].strip().lower()
        old_email = self._original_email
        require_verify = PlatformSettings.get_solo().require_email_verification

        if new_email != old_email:
            if require_verify:
                self.instance.email = old_email
                self.instance.pending_email = new_email
                self.email_change_requested = True
            else:
                self.instance.email = new_email
                self.instance.pending_email = ""

        user = super().save(commit=commit)
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.bio = self.cleaned_data.get("bio", "")
        profile.email_notifications = self.cleaned_data.get("email_notifications", True)
        if commit:
            profile.save()
            if self.email_change_requested:
                send_verification_email(user, request=self.request, target_email=new_email)
        return user


class AdminCreateUserForm(forms.Form):
    first_name = forms.CharField(max_length=80)
    last_name = forms.CharField(max_length=80)
    email = forms.CharField(max_length=254)
    phone_number = forms.CharField(max_length=20, validators=[validate_phone_number])
    place = forms.CharField(max_length=120)
    role = forms.ChoiceField(choices=User.Role.choices)
    password = forms.CharField(widget=forms.PasswordInput)

    def clean_email(self):
        return validate_strict_email(self.cleaned_data.get("email", ""))

    def clean_password(self):
        pw = self.cleaned_data["password"]
        validate_password(pw)
        return pw


class AdminResetPasswordForm(forms.Form):
    new_password = forms.CharField(
        min_length=8,
        widget=forms.PasswordInput(attrs={"placeholder": "Enter new password"}),
    )
    confirm_password = forms.CharField(
        min_length=8,
        widget=forms.PasswordInput(attrs={"placeholder": "Confirm new password"}),
    )

    def __init__(self, *args, target_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.target_user = target_user

    def clean(self):
        cleaned = super().clean()
        new_pw = cleaned.get("new_password")
        confirm_pw = cleaned.get("confirm_password")
        if new_pw and confirm_pw and new_pw != confirm_pw:
            self.add_error("confirm_password", "Passwords do not match.")
        if new_pw:
            try:
                validate_password(new_pw, user=self.target_user)
            except ValidationError as exc:
                self.add_error("new_password", exc)
        return cleaned


class ForcePasswordChangeForm(forms.Form):
    new_password = forms.CharField(
        min_length=8,
        widget=forms.PasswordInput(attrs={"placeholder": "Choose a new password"}),
    )
    confirm_password = forms.CharField(
        min_length=8,
        widget=forms.PasswordInput(attrs={"placeholder": "Confirm your new password"}),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        cleaned = super().clean()
        new_pw = cleaned.get("new_password")
        confirm_pw = cleaned.get("confirm_password")
        if new_pw and confirm_pw and new_pw != confirm_pw:
            self.add_error("confirm_password", "Passwords do not match.")
        if new_pw:
            if self.user is not None and self.user.check_password(new_pw):
                self.add_error("new_password", "Please choose a new password different from your temporary password.")
            else:
                try:
                    validate_password(new_pw, user=self.user)
                except ValidationError as exc:
                    self.add_error("new_password", exc)
        return cleaned
