import pytest
from django.urls import reverse
from accounts.models import User


@pytest.mark.django_db
def test_participant_registration_all_required_fields(client):
    resp = client.post(
        reverse("accounts:register"),
        {
            "first_name": "Jordan",
            "last_name": "Blake",
            "email": "jordan@gmail.com",
            "phone_number": "+14155551234",
            "place": "Seattle",
            "password": "StrongPassword!2026",
            "confirm_password": "StrongPassword!2026",
        },
    )
    assert resp.status_code == 302
    user = User.objects.get(email="jordan@gmail.com")
    assert user.first_name == "Jordan"
    assert user.last_name == "Blake"
    assert user.phone_number == "+14155551234"
    assert user.place == "Seattle"
    assert user.role == User.Role.PARTICIPANT
    assert user.check_password("StrongPassword!2026")


@pytest.mark.django_db
def test_duplicate_email_and_invalid_phone_rejected(client):
    User.objects.create_user(
        email="dup@example.com",
        password="StrongPassword!2026",
        first_name="A",
        last_name="B",
        phone_number="+14155550001",
        place="NYC",
    )
    resp = client.post(
        reverse("accounts:register"),
        {
            "first_name": "A",
            "last_name": "B",
            "email": "dup@example.com",
            "phone_number": "not-a-phone",
            "place": "NYC",
            "password": "StrongPassword!2026",
            "confirm_password": "StrongPassword!2026",
        },
    )
    assert resp.status_code == 200
    assert User.objects.filter(email="dup@example.com").count() == 1


@pytest.mark.django_db
def test_login_and_deactivated_user_blocked(client):
    user = User.objects.create_user(
        email="active@example.com",
        password="StrongPassword!2026",
        first_name="Sam",
        last_name="Lee",
        phone_number="+14155550002",
        place="Boston",
        is_email_verified=True,
    )
    resp = client.post(reverse("accounts:login"), {"email": "active@example.com", "password": "StrongPassword!2026"})
    assert resp.status_code == 302
    assert resp.url == reverse("participants:dashboard")

    client.post(reverse("accounts:logout"))
    user.is_active = False
    user.save()

    resp2 = client.post(reverse("accounts:login"), {"email": "active@example.com", "password": "StrongPassword!2026"})
    assert resp2.status_code == 200
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_role_based_access_control(client):
    participant = User.objects.create_user(
        email="p@example.com",
        password="StrongPassword!2026",
        first_name="Pat",
        last_name="User",
        phone_number="+14155550003",
        place="Austin",
        role=User.Role.PARTICIPANT,
        is_email_verified=True,
    )
    client.force_login(participant)

    # Participants must get 403 on admin/host routes
    assert client.get(reverse("analytics:admin_dashboard")).status_code == 403
    assert client.get(reverse("quizzes:quiz_create")).status_code == 403
    assert client.get(reverse("core:platform_settings")).status_code == 403
    assert client.get(reverse("accounts:user_list")).status_code == 403

    host = User.objects.create_user(
        email="h@example.com",
        password="StrongPassword!2026",
        first_name="Host",
        last_name="Admin",
        phone_number="+14155550004",
        place="Denver",
        role=User.Role.HOST,
        is_email_verified=True,
    )
    client.force_login(host)
    assert client.get(reverse("analytics:admin_dashboard")).status_code == 200
    assert client.get(reverse("quizzes:quiz_create")).status_code == 200
    # Host still cannot access Super Admin platform settings
    assert client.get(reverse("core:platform_settings")).status_code == 403


@pytest.mark.django_db(transaction=True)
def test_dynamic_participants_sheet_updates_on_registration_and_download(client, tmp_path, settings):
    from pathlib import Path
    from openpyxl import load_workbook

    settings.MEDIA_ROOT = tmp_path / "media"
    resp = client.post(
        reverse("accounts:register"),
        {
            "first_name": "Elena",
            "last_name": "TestSheet",
            "email": "sheetuser@gmail.com",
            "phone_number": "+14155559999",
            "place": "Portland",
            "password": "StrongPassword!2026",
            "confirm_password": "StrongPassword!2026",
        },
    )
    assert resp.status_code == 302

    sheet_path = Path(settings.MEDIA_ROOT) / "sheets" / "participants_roster.xlsx"
    assert sheet_path.exists()

    wb = load_workbook(sheet_path)
    assert "Participants" in wb.sheetnames
    ws = wb["Participants"]
    emails = [row[4] for row in ws.iter_rows(min_row=2, values_only=True)]
    assert "sheetuser@gmail.com" in emails

    # Host can download the live sheet via HTTP
    host = User.objects.create_user(
        email="sheethost@example.com",
        password="StrongPassword!2026",
        first_name="Sheet",
        last_name="Host",
        phone_number="+14155559998",
        place="Portland",
        role=User.Role.HOST,
        is_email_verified=True,
    )
    client.force_login(host)
    dl = client.get(reverse("accounts:download_participants_sheet"))
    assert dl.status_code == 200
    assert "spreadsheetml.sheet" in dl["Content-Type"]


@pytest.mark.django_db
def test_email_password_reset_is_disabled(client, mailoutbox):
    User.objects.create_user(
        email="student@gmail.com",
        password="OldPassword!2026",
        first_name="Stu",
        last_name="Dent",
        phone_number="+14155551111",
        place="Chennai",
        is_email_verified=True,
    )
    get_resp = client.get(reverse("accounts:password_reset"))
    assert get_resp.status_code == 200
    assert b"Email-based password reset is disabled" in get_resp.content
    assert b'type="email"' not in get_resp.content

    post_resp = client.post(reverse("accounts:password_reset"), {"email": "student@gmail.com"})
    assert post_resp.status_code == 302
    assert post_resp.url == reverse("accounts:password_reset")
    assert len(mailoutbox) == 0

    assert client.get("/accounts/password-reset/done/").status_code == 404
    assert client.get("/accounts/password-reset/complete/").status_code == 404


@pytest.mark.django_db
def test_admin_and_host_manual_password_reset(client, mailoutbox):
    from core.models import AuditLog

    admin = User.objects.create_user(
        email="adminreset@example.com",
        password="AdminPassword!2026",
        first_name="Admin",
        last_name="Boss",
        phone_number="+14155552221",
        place="Bengaluru",
        role=User.Role.SUPER_ADMIN,
        is_staff=True,
        is_superuser=True,
        is_email_verified=True,
    )
    host = User.objects.create_user(
        email="hostreset@example.com",
        password="HostPassword!2026",
        first_name="Host",
        last_name="One",
        phone_number="+14155552222",
        place="Bengaluru",
        role=User.Role.HOST,
        is_email_verified=True,
    )
    student = User.objects.create_user(
        email="studentreset@example.com",
        password="InitialPassword!2026",
        first_name="Student",
        last_name="One",
        phone_number="+14155552223",
        place="Coimbatore",
        role=User.Role.PARTICIPANT,
        is_email_verified=True,
    )

    reset_url = reverse("accounts:user_reset_password", args=[student.id])

    # Participant cannot reset passwords
    client.force_login(student)
    assert client.post(reset_url, {"new_password": "HackedPassword!26", "confirm_password": "HackedPassword!26"}).status_code == 403

    # Host can reset a participant's password, but not an admin's password
    client.force_login(host)
    assert client.get(reverse("accounts:user_detail", args=[student.id])).content.find(b"Reset Password") != -1
    assert client.post(reset_url, {"new_password": "MismatchPassword!1", "confirm_password": "DifferentPassword!2"}).status_code == 200
    student.refresh_from_db()
    assert student.check_password("InitialPassword!2026")

    resp_host = client.post(reset_url, {"new_password": "TempHostReset!2026", "confirm_password": "TempHostReset!2026"})
    assert resp_host.status_code == 302
    student.refresh_from_db()
    assert student.check_password("TempHostReset!2026")
    assert len(mailoutbox) == 0

    admin_reset_url = reverse("accounts:user_reset_password", args=[admin.id])
    client.post(admin_reset_url, {"new_password": "BadResetPassword!99", "confirm_password": "BadResetPassword!99"})
    admin.refresh_from_db()
    assert admin.check_password("AdminPassword!2026")
    detail_admin_as_host = client.get(reverse("accounts:user_detail", args=[admin.id]))
    assert admin_reset_url.encode() not in detail_admin_as_host.content

    # Super Admin can reset participant's password and audit log records no plaintext secret
    client.force_login(admin)
    resp_admin = client.post(reset_url, {"new_password": "FinalAdminReset!26", "confirm_password": "FinalAdminReset!26"})
    assert resp_admin.status_code == 302
    student.refresh_from_db()
    assert student.check_password("FinalAdminReset!26")
    assert not student.check_password("TempHostReset!2026")
    assert student.must_change_password is True
    assert len(mailoutbox) == 0

    # Admin sees pending password change badge on user detail
    assert b"Password change pending on next login" in client.get(reverse("accounts:user_detail", args=[student.id])).content

    log = AuditLog.objects.filter(action="ADMIN_RESET_PASSWORD", actor=admin).first()
    assert log is not None
    assert "FinalAdminReset!26" not in str(log.metadata)

    # Student logging in with temporary password is prompted to change it before accessing the app
    client.post(reverse("accounts:logout"))
    login_resp = client.post(
        reverse("accounts:login"),
        {"email": student.email, "password": "FinalAdminReset!26"},
    )
    assert login_resp.status_code == 302
    assert login_resp.url == reverse("accounts:force_password_change")

    # Middleware blocks accessing dashboard until password is changed
    dash_blocked = client.get(reverse("participants:dashboard"))
    assert dash_blocked.status_code == 302
    assert dash_blocked.url == reverse("accounts:force_password_change")

    # Reusing the temporary password is rejected
    reuse_resp = client.post(
        reverse("accounts:force_password_change"),
        {"new_password": "FinalAdminReset!26", "confirm_password": "FinalAdminReset!26"},
    )
    assert reuse_resp.status_code == 200
    assert b"different from your temporary password" in reuse_resp.content
    student.refresh_from_db()
    assert student.must_change_password is True

    # Choosing a new password clears the flag, keeps user signed in, and grants dashboard access
    change_resp = client.post(
        reverse("accounts:force_password_change"),
        {"new_password": "MyOwnStrongPass!99", "confirm_password": "MyOwnStrongPass!99"},
    )
    assert change_resp.status_code == 302
    assert change_resp.url == reverse("participants:dashboard")
    student.refresh_from_db()
    assert student.must_change_password is False
    assert student.check_password("MyOwnStrongPass!99")
    assert AuditLog.objects.filter(action="USER_PASSWORD_CHANGED", actor=student).exists()

    assert client.get(reverse("participants:dashboard")).status_code == 200

    # Subsequent login goes straight to dashboard
    client.post(reverse("accounts:logout"))
    login_after = client.post(
        reverse("accounts:login"),
        {"email": student.email, "password": "MyOwnStrongPass!99"},
    )
    assert login_after.status_code == 302
    assert login_after.url == reverse("participants:dashboard")


@pytest.mark.django_db
def test_super_admin_can_delete_user_with_guards(client):
    from core.models import AuditLog
    from quizzes.models import Quiz

    admin = User.objects.create_user(
        email="deladmin@example.com",
        password="AdminPassword!2026",
        first_name="Del",
        last_name="Admin",
        phone_number="+14155553331",
        place="Bengaluru",
        role=User.Role.SUPER_ADMIN,
        is_staff=True,
        is_superuser=True,
        is_email_verified=True,
    )
    host = User.objects.create_user(
        email="delhost@example.com",
        password="HostPassword!2026",
        first_name="Del",
        last_name="Host",
        phone_number="+14155553332",
        place="Bengaluru",
        role=User.Role.HOST,
        is_email_verified=True,
    )
    student = User.objects.create_user(
        email="delstudent@example.com",
        password="StudentPassword!2026",
        first_name="Del",
        last_name="Student",
        phone_number="+14155553333",
        place="Chennai",
        role=User.Role.PARTICIPANT,
        is_email_verified=True,
    )
    quiz = Quiz.objects.create(title="Host Created Quiz", created_by=host)

    # Participant and Host cannot delete users
    client.force_login(student)
    assert client.post(reverse("accounts:user_delete", args=[host.id])).status_code == 403

    client.force_login(host)
    assert client.post(reverse("accounts:user_delete", args=[student.id])).status_code == 403
    assert b"Delete User" not in client.get(reverse("accounts:user_detail", args=[student.id])).content

    # Super Admin cannot delete self
    client.force_login(admin)
    self_resp = client.post(reverse("accounts:user_delete", args=[admin.id]))
    assert self_resp.status_code == 302
    assert User.objects.filter(pk=admin.pk).exists()

    # Super Admin sees delete controls on directory & detail page
    assert b"Confirm Delete" in client.get(reverse("accounts:user_list")).content
    assert b"Delete User" in client.get(reverse("accounts:user_detail", args=[student.id])).content

    # Deleting a host preserves quizzes they created and writes an audit log
    del_resp = client.post(reverse("accounts:user_delete", args=[host.id]))
    assert del_resp.status_code == 302
    assert del_resp.url == reverse("accounts:user_list")
    assert not User.objects.filter(pk=host.pk).exists()
    quiz.refresh_from_db()
    assert quiz.created_by is None
    assert AuditLog.objects.filter(action="ADMIN_DELETED_USER", actor=admin, metadata__email="delhost@example.com").exists()

    # Deleting a participant succeeds
    del_stu = client.post(reverse("accounts:user_delete", args=[student.id]))
    assert del_stu.status_code == 302
    assert not User.objects.filter(pk=student.pk).exists()
