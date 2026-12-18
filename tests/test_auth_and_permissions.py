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
