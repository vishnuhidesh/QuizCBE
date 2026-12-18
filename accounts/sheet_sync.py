import logging
import os
import threading
from pathlib import Path

from django.conf import settings
from django.db import transaction
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

logger = logging.getLogger(__name__)

_write_lock = threading.Lock()

HEADER_FILL = PatternFill(start_color="111820", end_color="111820", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="B6FF00")


def _style_sheet(ws, headers: list[str]):
    ws.append(headers)
    ws.freeze_panes = "A2"
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center")


def _autofit_columns(ws):
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            val_len = len(str(cell.value or ""))
            if val_len > max_len:
                max_len = val_len
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 45)


def build_participants_workbook() -> Workbook:
    from accounts.models import User
    from live_sessions.models import SessionParticipant
    from quizzes.models import QuizRegistration

    wb = Workbook()

    # Preload quiz registrations and session joins in 2 queries to avoid N+1
    reg_map: dict[int, list[str]] = {}
    for uid, code in QuizRegistration.objects.filter(status="REGISTERED").values_list("user_id", "quiz__join_code"):
        reg_map.setdefault(uid, []).append(code)

    sess_map: dict[int, list[str]] = {}
    for uid, scode in SessionParticipant.objects.filter(is_removed=False).values_list("user_id", "session__session_code"):
        sess_map.setdefault(uid, []).append(scode)

    # Sheet 1: All Participants (with complete details)
    ws_part = wb.active
    ws_part.title = "Participants"
    part_headers = [
        "ID",
        "First Name",
        "Last Name",
        "Full Name",
        "Email Address",
        "Phone Number",
        "Place (City / Town)",
        "Active",
        "Email Verified",
        "Bio",
        "Email Notifications",
        "Quizzes Participated",
        "Total Score",
        "Highest Score",
        "Average Score",
        "Best Rank",
        "Registered Quiz Codes",
        "Joined Live Sessions",
        "Last Login (UTC)",
        "Date Joined (UTC)",
    ]
    _style_sheet(ws_part, part_headers)

    participants_qs = (
        User.objects.filter(role=User.Role.PARTICIPANT)
        .select_related("profile")
        .order_by("-date_joined")
    )
    for u in participants_qs.iterator(chunk_size=500):
        prof = getattr(u, "profile", None)
        ws_part.append([
            u.id,
            u.first_name,
            u.last_name,
            u.full_name,
            u.email,
            u.phone_number,
            u.place,
            "Yes" if u.is_active else "No",
            "Yes" if u.is_email_verified else "No",
            prof.bio if prof else "",
            "Yes" if (prof and prof.email_notifications) else "No",
            prof.total_quizzes_participated if prof else 0,
            float(prof.total_score) if prof else 0.0,
            float(prof.highest_score) if prof else 0.0,
            float(prof.average_score) if prof else 0.0,
            prof.best_rank if (prof and prof.best_rank) else "-",
            ", ".join(reg_map.get(u.id, [])),
            ", ".join(sess_map.get(u.id, [])),
            u.last_login.strftime("%Y-%m-%d %H:%M:%S") if u.last_login else "-",
            u.date_joined.strftime("%Y-%m-%d %H:%M:%S") if u.date_joined else "-",
        ])
    _autofit_columns(ws_part)

    # Sheet 2: Live Session Participations
    ws_sess = wb.create_sheet("Live Session Joins")
    sess_headers = [
        "Participant Name",
        "Email",
        "Phone",
        "Place",
        "Quiz Title",
        "Session Code",
        "Score",
        "Correct",
        "Incorrect",
        "Unanswered",
        "Response Time (s)",
        "Tab Switches",
        "Connected",
        "Removed",
        "Joined At (UTC)",
    ]
    _style_sheet(ws_sess, sess_headers)
    sp_qs = (
        SessionParticipant.objects.select_related("user", "session", "session__quiz")
        .order_by("-joined_at")
    )
    for sp in sp_qs.iterator(chunk_size=500):
        ws_sess.append([
            sp.user.full_name,
            sp.user.email,
            sp.user.phone_number,
            sp.user.place,
            sp.session.quiz.title,
            sp.session.session_code,
            float(sp.score),
            sp.correct_count,
            sp.incorrect_count,
            sp.unanswered_count,
            round(sp.total_response_time_ms / 1000.0, 2),
            sp.tab_switch_count,
            "Yes" if sp.is_connected else "No",
            "Yes" if sp.is_removed else "No",
            sp.joined_at.strftime("%Y-%m-%d %H:%M:%S") if sp.joined_at else "-",
        ])
    _autofit_columns(ws_sess)

    # Sheet 3: All Accounts (Participants, Hosts, Super Admins)
    ws_all = wb.create_sheet("All Accounts")
    all_headers = [
        "ID",
        "First Name",
        "Last Name",
        "Email",
        "Phone Number",
        "Place",
        "Role",
        "Active",
        "Email Verified",
        "Date Joined (UTC)",
    ]
    _style_sheet(ws_all, all_headers)
    for u in User.objects.all().order_by("-date_joined").iterator(chunk_size=500):
        ws_all.append([
            u.id,
            u.first_name,
            u.last_name,
            u.email,
            u.phone_number,
            u.place,
            u.get_role_display(),
            "Yes" if u.is_active else "No",
            "Yes" if u.is_email_verified else "No",
            u.date_joined.strftime("%Y-%m-%d %H:%M:%S") if u.date_joined else "-",
        ])
    _autofit_columns(ws_all)

    return wb


def _target_paths() -> list[Path]:
    paths = [Path(settings.MEDIA_ROOT) / "sheets" / "participants_roster.xlsx"]
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        paths.append(Path(settings.BASE_DIR) / "exports" / "participants_roster.xlsx")
    return paths


def sync_participants_workbook() -> list[Path]:
    """Atomically write the live participants Excel sheet to media & exports folders."""
    with _write_lock:
        wb = build_participants_workbook()
        written = []
        for dest in _target_paths():
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = dest.with_suffix(f".tmp.{os.getpid()}.xlsx")
                wb.save(tmp_path)
                os.replace(tmp_path, dest)
                written.append(dest)
            except Exception as exc:
                logger.warning("Could not write participants sheet to %s: %s", dest, exc)
        return written


def schedule_participants_sheet_sync():
    """Schedule workbook regeneration after DB commit (async via Celery in prod, sync in tests)."""
    def _trigger():
        if os.environ.get("PYTEST_CURRENT_TEST") or getattr(settings, "DEBUG", False):
            sync_participants_workbook()
            return
        try:
            from accounts.tasks import sync_participants_workbook_task

            sync_participants_workbook_task.delay()
        except Exception:
            sync_participants_workbook()

    transaction.on_commit(_trigger)
