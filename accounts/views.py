import csv
import io
from datetime import datetime

from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from openpyxl import Workbook

from core.models import PlatformSettings
from core.permissions import is_super_admin, role_required
from core.services import get_client_ip, log_audit, rate_limit_check
from live_sessions.models import SessionParticipant

from .email_service import consume_verification_token, send_verification_email
from .forms import (
    AdminCreateUserForm,
    AdminResetPasswordForm,
    ForcePasswordChangeForm,
    LoginForm,
    ProfileUpdateForm,
    RegistrationForm,
)
from .models import User
from .services import register_participant, verify_email_token
from .sheet_sync import build_participants_workbook, schedule_participants_sheet_sync, sync_participants_workbook


def register_view(request):
    if request.user.is_authenticated:
        return redirect("participants:dashboard")

    platform = PlatformSettings.get_solo()
    if not platform.allow_registration:
        messages.warning(request, "Public registration is currently closed by the administrator.")
        return redirect("accounts:login")

    if request.method == "POST":
        ip = get_client_ip(request)
        if not rate_limit_check(f"register:{ip}", limit=15, period_seconds=300):
            messages.error(request, "Too many registration attempts. Please wait a few minutes.")
            return render(request, "accounts/register.html", {"form": RegistrationForm(request.POST)})

        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = register_participant(form.cleaned_data, request=request)
            log_audit(user, "USER_REGISTERED", target=user, ip_address=ip, metadata={"place": user.place})
            if platform.require_email_verification:
                messages.success(
                    request,
                    "Account created! Please verify your email address before accessing the platform.",
                )
                return render(
                    request,
                    "accounts/login.html",
                    {"form": LoginForm(request=request, initial={"email": user.email}), "unverified_email": user.email},
                )
            login(request, user)
            messages.success(request, f"Welcome to Offenso QuizPulse, {user.first_name}!")
            return redirect("participants:dashboard")
    else:
        form = RegistrationForm()

    return render(request, "accounts/register.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        if request.user.role in ("SUPER_ADMIN", "HOST") or request.user.is_superuser:
            return redirect("analytics:admin_dashboard")
        return redirect("participants:dashboard")

    platform = PlatformSettings.get_solo()
    if request.method == "POST":
        ip = get_client_ip(request)
        if not rate_limit_check(f"login:{ip}", limit=25, period_seconds=300):
            messages.error(request, "Too many login attempts. Please try again in a few minutes.")
            return render(request, "accounts/login.html", {"form": LoginForm(request.POST, request=request)})

        form = LoginForm(request.POST, request=request)
        if form.is_valid():
            user = form.get_user()
            if platform.require_email_verification and not user.is_email_verified:
                messages.warning(
                    request,
                    "Please verify your email address before accessing the platform.",
                )
                return render(
                    request,
                    "accounts/login.html",
                    {"form": form, "unverified_email": user.email},
                )
            login(request, user)
            log_audit(user, "USER_LOGIN", target=user, ip_address=ip)
            if user.must_change_password:
                messages.info(
                    request,
                    "Your password was reset temporarily. Please choose a new personal password to continue.",
                )
                return redirect("accounts:force_password_change")
            next_url = request.POST.get("next") or request.GET.get("next")
            if next_url and next_url.startswith("/"):
                return redirect(next_url)
            if user.role in ("SUPER_ADMIN", "HOST") or user.is_superuser:
                return redirect("analytics:admin_dashboard")
            return redirect("participants:dashboard")
    else:
        form = LoginForm(request=request)

    return render(request, "accounts/login.html", {"form": form})


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        log_audit(request.user, "USER_LOGOUT", target=request.user, ip_address=get_client_ip(request))
    logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("accounts:login")


def verify_email_view(request, uidb64, token):
    user = verify_email_token(uidb64, token)
    if user:
        log_audit(user, "EMAIL_VERIFIED", target=user, ip_address=get_client_ip(request))
        messages.success(request, "Your email has been verified. You can now sign in.")
    else:
        messages.error(request, "The verification link is invalid or has expired.")
    return redirect("accounts:login")


def verify_email_token_view(request, token):
    user, err = consume_verification_token(token)
    if user:
        log_audit(user, "EMAIL_VERIFIED", target=user, ip_address=get_client_ip(request), metadata={"email": user.email})
        messages.success(request, f"Email address {user.email} verified successfully. You can now access the platform.")
    else:
        messages.error(request, err or "The verification link is invalid or has expired.")
    return redirect("accounts:login")


@require_POST
def resend_verification_view(request):
    ip = get_client_ip(request)
    email = (request.POST.get("email") or "").strip().lower()
    if not rate_limit_check(f"resend_verify:{ip}", limit=8, period_seconds=300) or (
        email and not rate_limit_check(f"resend_verify_email:{email}", limit=4, period_seconds=300)
    ):
        messages.error(request, "Too many verification email requests. Please wait a few minutes.")
        return redirect("accounts:login")

    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if user:
        if user.pending_email:
            send_verification_email(user, request=request, target_email=user.pending_email)
        elif not user.is_email_verified:
            send_verification_email(user, request=request, target_email=user.email)
    messages.success(request, "If an unverified account exists for that email, a verification link has been sent.")
    return redirect("accounts:login")


@login_required
def profile_view(request):
    if request.method == "POST":
        form = ProfileUpdateForm(request.POST, instance=request.user, request=request)
        if form.is_valid():
            form.save()
            log_audit(request.user, "PROFILE_UPDATED", target=request.user, ip_address=get_client_ip(request))
            if form.email_change_requested:
                messages.info(
                    request,
                    f"Verification link sent to {request.user.pending_email}. Your email will update once verified.",
                )
            else:
                messages.success(request, "Profile updated successfully.")
            return redirect("accounts:profile")
    else:
        form = ProfileUpdateForm(instance=request.user, request=request)

    recent_participations = (
        SessionParticipant.objects.filter(user=request.user)
        .select_related("session", "session__quiz")
        .order_by("-joined_at")[:10]
    )
    return render(
        request,
        "accounts/profile.html",
        {
            "form": form,
            "recent_participations": recent_participations,
        },
    )


def _filtered_users_queryset(request):
    qs = User.objects.select_related("profile").all()
    q = (request.GET.get("q") or "").strip()
    place = (request.GET.get("place") or "").strip()
    role = (request.GET.get("role") or "").strip()
    status = (request.GET.get("status") or "").strip()
    date_from = (request.GET.get("date_from") or "").strip()
    date_to = (request.GET.get("date_to") or "").strip()

    if q:
        qs = qs.filter(
            Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
            | Q(phone_number__icontains=q)
            | Q(place__icontains=q)
        )
    if place:
        qs = qs.filter(place__icontains=place)
    if role in dict(User.Role.choices):
        qs = qs.filter(role=role)
    if status == "active":
        qs = qs.filter(is_active=True)
    elif status == "inactive":
        qs = qs.filter(is_active=False)
    if date_from:
        try:
            dt_from = timezone.make_aware(datetime.strptime(date_from, "%Y-%m-%d"))
            qs = qs.filter(date_joined__gte=dt_from)
        except ValueError:
            pass
    if date_to:
        try:
            dt_to = timezone.make_aware(datetime.strptime(date_to, "%Y-%m-%d")).replace(hour=23, minute=59, second=59)
            qs = qs.filter(date_joined__lte=dt_to)
        except ValueError:
            pass
    return qs


@login_required
@role_required("SUPER_ADMIN", "HOST")
def user_list_view(request):
    qs = _filtered_users_queryset(request)
    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    places = User.objects.values_list("place", flat=True).distinct().order_by("place")[:50]

    return render(
        request,
        "accounts/user_list.html",
        {
            "page_obj": page_obj,
            "places": places,
            "role_choices": User.Role.choices,
            "filters": request.GET,
        },
    )


def password_reset_info_view(request):
    """Inform users that email-based password reset is disabled and handled by admins."""
    if request.method == "POST":
        messages.info(
            request,
            "Email-based password reset is disabled. Please contact an administrator to reset your password.",
        )
        return redirect("accounts:password_reset")
    return render(request, "accounts/password_reset_form.html")


@login_required
def force_password_change_view(request):
    """Require users whose password was reset by an admin to set their own new password."""
    if not request.user.must_change_password:
        if request.user.role in ("SUPER_ADMIN", "HOST") or request.user.is_superuser:
            return redirect("analytics:admin_dashboard")
        return redirect("participants:dashboard")

    if request.method == "POST":
        form = ForcePasswordChangeForm(request.POST, user=request.user)
        if form.is_valid():
            request.user.set_password(form.cleaned_data["new_password"])
            request.user.must_change_password = False
            request.user.save(update_fields=["password", "must_change_password"])
            update_session_auth_hash(request, request.user)
            log_audit(request.user, "USER_PASSWORD_CHANGED", target=request.user, ip_address=get_client_ip(request))
            messages.success(request, "Your password has been updated. Welcome back!")
            if request.user.role in ("SUPER_ADMIN", "HOST") or request.user.is_superuser:
                return redirect("analytics:admin_dashboard")
            return redirect("participants:dashboard")
    else:
        form = ForcePasswordChangeForm(user=request.user)

    return render(request, "accounts/force_password_change.html", {"form": form})


def _can_reset_user_password(actor, target_user) -> bool:
    if is_super_admin(actor):
        return True
    return actor.role == User.Role.HOST and target_user.role == User.Role.PARTICIPANT


def _render_user_detail(request, target_user, reset_password_form=None):
    participations = (
        SessionParticipant.objects.filter(user=target_user)
        .select_related("session", "session__quiz", "session__quiz__category")
        .order_by("-joined_at")[:30]
    )
    can_reset_password = _can_reset_user_password(request.user, target_user)
    if can_reset_password and reset_password_form is None:
        reset_password_form = AdminResetPasswordForm(target_user=target_user)
    return render(
        request,
        "accounts/user_detail.html",
        {
            "target_user": target_user,
            "participations": participations,
            "role_choices": User.Role.choices,
            "can_reset_password": can_reset_password,
            "reset_password_form": reset_password_form,
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
def user_detail_view(request, user_id):
    target_user = get_object_or_404(User.objects.select_related("profile"), pk=user_id)
    return _render_user_detail(request, target_user)


@login_required
@role_required("SUPER_ADMIN")
def user_create_view(request):
    if request.method == "POST":
        form = AdminCreateUserForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data
            user = User.objects.create_user(
                email=cd["email"],
                password=cd["password"],
                first_name=cd["first_name"],
                last_name=cd["last_name"],
                phone_number=cd["phone_number"],
                place=cd["place"],
                role=cd["role"],
                is_email_verified=True,
                is_staff=(cd["role"] == User.Role.SUPER_ADMIN),
                is_superuser=(cd["role"] == User.Role.SUPER_ADMIN),
            )
            log_audit(request.user, "ADMIN_CREATED_USER", target=user, ip_address=get_client_ip(request), metadata={"role": user.role})
            messages.success(request, f"Created {user.get_role_display()} account for {user.email}.")
            return redirect("accounts:user_list")
    else:
        form = AdminCreateUserForm()
    return render(request, "accounts/user_create.html", {"form": form})


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def user_toggle_active_view(request, user_id):
    target_user = get_object_or_404(User, pk=user_id)
    if target_user.pk == request.user.pk:
        messages.error(request, "You cannot deactivate your own account.")
        return redirect("accounts:user_list")
    if target_user.role == User.Role.SUPER_ADMIN and not is_super_admin(request.user):
        messages.error(request, "Only a Super Administrator can modify another Super Administrator.")
        return redirect("accounts:user_list")

    target_user.is_active = not target_user.is_active
    target_user.save(update_fields=["is_active"])
    action = "USER_ACTIVATED" if target_user.is_active else "USER_DEACTIVATED"
    log_audit(request.user, action, target=target_user, ip_address=get_client_ip(request))
    messages.success(request, f"{target_user.full_name} has been {'activated' if target_user.is_active else 'deactivated'}.")
    return redirect(request.POST.get("next") or "accounts:user_list")


@login_required
@role_required("SUPER_ADMIN")
@require_POST
def user_change_role_view(request, user_id):
    target_user = get_object_or_404(User, pk=user_id)
    new_role = request.POST.get("role")
    if new_role not in dict(User.Role.choices):
        messages.error(request, "Invalid role.")
        return redirect("accounts:user_detail", user_id=user_id)
    if target_user.pk == request.user.pk and new_role != User.Role.SUPER_ADMIN:
        messages.error(request, "You cannot downgrade your own Super Administrator role.")
        return redirect("accounts:user_detail", user_id=user_id)

    target_user.role = new_role
    target_user.is_staff = new_role == User.Role.SUPER_ADMIN
    target_user.is_superuser = new_role == User.Role.SUPER_ADMIN
    target_user.save(update_fields=["role", "is_staff", "is_superuser"])
    log_audit(request.user, "USER_ROLE_CHANGED", target=target_user, ip_address=get_client_ip(request), metadata={"role": new_role})
    messages.success(request, f"Updated role for {target_user.full_name} to {target_user.get_role_display()}.")
    return redirect("accounts:user_detail", user_id=user_id)


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def user_reset_password_view(request, user_id):
    target_user = get_object_or_404(User.objects.select_related("profile"), pk=user_id)
    if not _can_reset_user_password(request.user, target_user):
        messages.error(request, "You do not have permission to reset this user's password.")
        return redirect("accounts:user_detail", user_id=user_id)

    form = AdminResetPasswordForm(request.POST, target_user=target_user)
    if not form.is_valid():
        return _render_user_detail(request, target_user, reset_password_form=form)

    target_user.set_password(form.cleaned_data["new_password"])
    if target_user.pk != request.user.pk:
        target_user.must_change_password = True
        target_user.save(update_fields=["password", "must_change_password"])
    else:
        target_user.must_change_password = False
        target_user.save(update_fields=["password", "must_change_password"])
        update_session_auth_hash(request, target_user)
    log_audit(
        request.user,
        "ADMIN_RESET_PASSWORD",
        target=target_user,
        ip_address=get_client_ip(request),
    )
    if target_user.pk != request.user.pk:
        messages.success(
            request,
            f"Temporary password set for {target_user.full_name} ({target_user.email}). "
            "Share it directly — they will be prompted to change it on their next sign-in.",
        )
    else:
        messages.success(request, "Your password has been updated.")
    return redirect("accounts:user_detail", user_id=user_id)


@login_required
@role_required("SUPER_ADMIN")
@require_POST
def user_delete_view(request, user_id):
    target_user = get_object_or_404(User, pk=user_id)
    if target_user.pk == request.user.pk:
        messages.error(request, "You cannot delete your own account.")
        return redirect("accounts:user_detail", user_id=user_id)
    if (
        target_user.role == User.Role.SUPER_ADMIN
        and User.objects.filter(role=User.Role.SUPER_ADMIN).count() <= 1
    ):
        messages.error(request, "Cannot delete the last Super Administrator account.")
        return redirect("accounts:user_detail", user_id=user_id)

    deleted_name = target_user.full_name or target_user.email
    deleted_email = target_user.email
    deleted_role = target_user.role
    log_audit(
        request.user,
        "ADMIN_DELETED_USER",
        target=target_user,
        ip_address=get_client_ip(request),
        metadata={"email": deleted_email, "name": deleted_name, "role": deleted_role},
    )
    target_user.delete()
    schedule_participants_sheet_sync()
    messages.success(request, f"Deleted user account {deleted_name} ({deleted_email}).")
    return redirect("accounts:user_list")


@login_required
@role_required("SUPER_ADMIN", "HOST")
def export_users_view(request, fmt="csv"):
    qs = _filtered_users_queryset(request)
    headers = ["ID", "First Name", "Last Name", "Email", "Phone", "Place", "Role", "Active", "Email Verified", "Joined"]

    if fmt == "xlsx":
        wb = Workbook()
        ws = wb.active
        ws.title = "Users"
        ws.append(headers)
        for u in qs.iterator(chunk_size=500):
            ws.append([
                u.id,
                u.first_name,
                u.last_name,
                u.email,
                u.phone_number,
                u.place,
                u.get_role_display(),
                "Yes" if u.is_active else "No",
                "Yes" if u.is_email_verified else "No",
                u.date_joined.strftime("%Y-%m-%d %H:%M"),
            ])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        resp = HttpResponse(
            buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = 'attachment; filename="quizpulse_users.xlsx"'
        return resp

    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = 'attachment; filename="quizpulse_users.csv"'
    writer = csv.writer(resp)
    writer.writerow(headers)
    for u in qs.iterator(chunk_size=500):
        writer.writerow([
            u.id,
            u.first_name,
            u.last_name,
            u.email,
            u.phone_number,
            u.place,
            u.get_role_display(),
            "Yes" if u.is_active else "No",
            "Yes" if u.is_email_verified else "No",
            u.date_joined.strftime("%Y-%m-%d %H:%M"),
        ])
    return resp


@login_required
@role_required("SUPER_ADMIN", "HOST")
def download_participants_sheet_view(request):
    """Sync and download the live multi-sheet Excel roster of all participants and details."""
    sync_participants_workbook()
    wb = build_participants_workbook()
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = 'attachment; filename="offenso_participants_roster.xlsx"'
    return resp
