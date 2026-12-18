from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import BlockedEmailDomain, EmailVerificationToken, User, UserProfile


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ["-date_joined"]
    list_display = ["email", "first_name", "last_name", "place", "role", "is_active", "is_email_verified"]
    list_filter = ["role", "is_active", "is_email_verified", "place"]
    search_fields = ["email", "first_name", "last_name", "phone_number", "place"]
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name", "phone_number", "place")}),
        ("Role & Permissions", {"fields": ("role", "is_email_verified", "must_change_password", "is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Important dates", {"fields": ("last_login",)}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "first_name", "last_name", "phone_number", "place", "role", "password1", "password2"),
            },
        ),
    )


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "total_quizzes_participated", "highest_score", "average_score", "best_rank"]
    search_fields = ["user__email", "user__first_name", "user__last_name"]


@admin.register(BlockedEmailDomain)
class BlockedEmailDomainAdmin(admin.ModelAdmin):
    list_display = ["domain", "reason", "is_active", "created_at"]
    list_filter = ["is_active"]
    search_fields = ["domain", "reason"]


@admin.register(EmailVerificationToken)
class EmailVerificationTokenAdmin(admin.ModelAdmin):
    list_display = ["user", "target_email", "expires_at", "used_at", "created_at"]
    search_fields = ["user__email", "target_email"]
