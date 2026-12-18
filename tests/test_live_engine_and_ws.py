from datetime import timedelta
from decimal import Decimal
import pytest
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from config.asgi import application
from live_sessions.models import QuizSession, SessionParticipant
from live_sessions.services import (
    create_quiz_session,
    end_session,
    join_session_participant,
    start_or_advance_session,
    submit_participant_answer,
)
from questions.models import AnswerOption, Question
from quizzes.models import Quiz


def _setup_quiz_with_questions():
    host = User.objects.create_user(
        email="wshost@example.com",
        password="StrongPassword!2026",
        first_name="Host",
        last_name="WS",
        phone_number="+14155550020",
        place="Seattle",
        role=User.Role.HOST,
        is_email_verified=True,
    )
    quiz = Quiz.objects.create(
        title="Live Engine Test Quiz",
        created_by=host,
        negative_marking_enabled=True,
        speed_bonus_enabled=True,
        speed_bonus_max=Decimal("5.00"),
    )
    q1 = Question.objects.create(
        quiz=quiz,
        question_type=Question.QuestionType.SINGLE_MCQ,
        text="Which database provides MVCC and ACID?",
        marks=Decimal("10.00"),
        negative_marks=Decimal("2.00"),
        time_limit_seconds=30,
        order=1,
    )
    o1_corr = AnswerOption.objects.create(question=q1, text="PostgreSQL", is_correct=True, order=1)
    o1_wrong = AnswerOption.objects.create(question=q1, text="CSV File", is_correct=False, order=2)

    q2 = Question.objects.create(
        quiz=quiz,
        question_type=Question.QuestionType.NUMERICAL,
        text="Default HTTP port?",
        correct_answer_text="80",
        marks=Decimal("10.00"),
        negative_marks=Decimal("0"),
        time_limit_seconds=20,
        order=2,
    )
    return host, quiz, q1, o1_corr, o1_wrong, q2


@pytest.mark.django_db
def test_live_session_scoring_duplicates_expiration_and_tiebreaking():
    host, quiz, q1, o1_corr, o1_wrong, q2 = _setup_quiz_with_questions()
    p1 = User.objects.create_user(
        email="p1@example.com", password="StrongPassword!2026",
        first_name="Alice", last_name="Fast", phone_number="+14155550021", place="Austin",
    )
    p2 = User.objects.create_user(
        email="p2@example.com", password="StrongPassword!2026",
        first_name="Bob", last_name="Wrong", phone_number="+14155550022", place="Miami",
    )

    session = create_quiz_session(quiz, host)
    join_session_participant(session, p1)
    join_session_participant(session, p2)

    res = start_or_advance_session(session.id)
    assert res["ok"] is True

    # Correct answer from p1
    ack1 = submit_participant_answer(session.id, p1.id, q1.id, selected_option_ids=[o1_corr.id])
    assert ack1["ok"] is True

    # Duplicate submission must be rejected idempotently
    dup = submit_participant_answer(session.id, p1.id, q1.id, selected_option_ids=[o1_corr.id])
    assert dup["ok"] is False
    assert dup["code"] == "DUPLICATE"

    # Wrong answer from p2 applies negative marking
    ack2 = submit_participant_answer(session.id, p2.id, q1.id, selected_option_ids=[o1_wrong.id])
    assert ack2["ok"] is True

    # Simulate server-authoritative expiration
    QuizSession.objects.filter(pk=session.id).update(
        current_question_deadline_at=timezone.now() - timedelta(seconds=5)
    )
    p3 = User.objects.create_user(
        email="p3@example.com", password="StrongPassword!2026",
        first_name="Late", last_name="User", phone_number="+14155550023", place="LA",
    )
    join_session_participant(session, p3)
    late_ack = submit_participant_answer(session.id, p3.id, q1.id, selected_option_ids=[o1_corr.id])
    assert late_ack["ok"] is False
    assert late_ack["code"] == "EXPIRED"

    # End session & verify leaderboard ranking
    end_res = end_session(session.id)
    assert end_res["completed"] is True

    sp1 = SessionParticipant.objects.get(session=session, user=p1)
    sp2 = SessionParticipant.objects.get(session=session, user=p2)
    sp3 = SessionParticipant.objects.get(session=session, user=p3)
    assert sp1.score >= Decimal("10.00")
    assert sp3.score == Decimal("0.00")
    assert sp2.score == Decimal("-2.00")
    assert sp1.leaderboard_entry.rank == 1
    assert sp3.leaderboard_entry.rank == 2
    assert sp2.leaderboard_entry.rank == 3


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_websocket_connection_answer_submission_and_unauthorized_host_blocked():
    host, quiz, q1, o1_corr, o1_wrong, q2 = await database_sync_to_async(_setup_quiz_with_questions)()
    participant = await database_sync_to_async(User.objects.create_user)(
        email="wsuser@example.com",
        password="StrongPassword!2026",
        first_name="WS",
        last_name="Player",
        phone_number="+14155550024",
        place="Austin",
        is_email_verified=True,
    )
    session = await database_sync_to_async(create_quiz_session)(quiz, host)
    await database_sync_to_async(join_session_participant)(session, participant)

    # 1. Unauthorized participant trying HostControlConsumer must be rejected (4003)
    ws_headers = [(b"origin", b"http://localhost"), (b"host", b"localhost")]
    host_comm_unauth = WebsocketCommunicator(application, f"/ws/session/{session.id}/host/", headers=ws_headers)
    host_comm_unauth.scope["user"] = participant
    connected, close_code = await host_comm_unauth.connect()
    assert connected is False
    assert close_code == 4003
    await host_comm_unauth.disconnect()

    # 2. Authorized participant connects to LiveQuizConsumer and receives state_sync without leaking answers
    comm = WebsocketCommunicator(application, f"/ws/session/{session.id}/live/", headers=ws_headers)
    comm.scope["user"] = participant
    connected, _ = await comm.connect()
    assert connected is True

    sync_msg = await comm.receive_json_from()
    assert sync_msg["event"] == "state_sync"
    assert sync_msg["state"]["status"] == "WAITING"

    # 3. Host starts quiz -> participant receives question_start without is_correct field
    await database_sync_to_async(start_or_advance_session)(session.id)
    q_msg = await comm.receive_json_from()
    # Skip throttled participant_count if it arrived first
    if q_msg["event"] == "participant_count":
        q_msg = await comm.receive_json_from()
    assert q_msg["event"] == "question_start"
    assert "is_correct" not in q_msg["question"]["options"][0]

    # 4. Participant submits answer over WebSocket -> receives answer_ack
    await comm.send_json_to({
        "action": "submit_answer",
        "question_id": q_msg["question"]["id"],
        "selected_option_ids": [o1_corr.id],
    })
    ack_msg = await comm.receive_json_from()
    assert ack_msg["event"] == "answer_ack"
    assert ack_msg["ok"] is True

    await comm.disconnect()

    # 5. Reconnect restores state & already_submitted status
    comm2 = WebsocketCommunicator(application, f"/ws/session/{session.id}/live/", headers=ws_headers)
    comm2.scope["user"] = participant
    connected2, _ = await comm2.connect()
    assert connected2 is True
    sync_after = await comm2.receive_json_from()
    assert sync_after["event"] == "state_sync"
    assert sync_after["already_submitted"] is not None
    await comm2.disconnect()


@pytest.mark.django_db
def test_exports_csv_xlsx_pdf(client):
    host, quiz, q1, o1_corr, o1_wrong, q2 = _setup_quiz_with_questions()
    session = create_quiz_session(quiz, host)
    client.force_login(host)

    for fmt, ctype in [
        ("csv", "text/csv"),
        ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("pdf", "application/pdf"),
    ]:
        resp = client.get(reverse("analytics:export_session", kwargs={"session_id": session.id, "fmt": fmt}))
        assert resp.status_code == 200
        assert ctype in resp["Content-Type"]
