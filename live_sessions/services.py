import logging
import random
from datetime import timedelta
from decimal import Decimal

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import IntegrityError, transaction
from django.utils import timezone

from leaderboard.services import finalize_session_leaderboard, get_live_leaderboard_rows
from notifications.services import notify_session_completed, notify_session_starting
from questions.models import Question
from questions.services import evaluate_question_answer

from .models import (
    ParticipantAnswer,
    QuizAttempt,
    QuizSession,
    SessionConnectionEvent,
    SessionParticipant,
)
from .redis_state import (
    get_answer_metrics,
    get_cached_question_payload,
    get_online_count,
    get_session_state,
    record_answer_metrics,
    reset_question_metrics,
    set_cached_question_payload,
    set_session_state,
    should_broadcast_throttled,
    update_live_leaderboard_score,
)

logger = logging.getLogger(__name__)


def _now_ms() -> int:
    return int(timezone.now().timestamp() * 1000)


def _dt_to_ms(dt) -> int | None:
    return int(dt.timestamp() * 1000) if dt else None


def broadcast_to_group(group_name: str, event_type: str, payload: dict):
    channel_layer = get_channel_layer()
    if not channel_layer:
        return
    try:
        async_to_sync(channel_layer.group_send)(
            group_name,
            {
                "type": event_type,
                "payload": payload,
            },
        )
    except Exception as exc:
        logger.warning("Channel broadcast failed (%s -> %s): %s", group_name, event_type, exc)


def session_group(session_id) -> str:
    return f"session_{session_id}"


def host_group(session_id) -> str:
    return f"session_{session_id}_host"


def user_group(session_id, user_id: int) -> str:
    return f"session_{session_id}_user_{user_id}"


def build_sanitized_question_payload(question: Question, q_index: int, total_questions: int) -> dict:
    """Build question payload WITHOUT correct answer indicators or explanations."""
    options = [
        {
            "id": opt.id,
            "text": opt.text,
            "image_url": opt.image.url if opt.image else None,
            "order": opt.order,
        }
        for opt in question.options.all().order_by("order", "id")
    ]
    return {
        "id": question.id,
        "index": q_index,
        "number": q_index + 1,
        "total_questions": total_questions,
        "question_type": question.question_type,
        "question_type_display": question.get_question_type_display(),
        "text": question.text,
        "image_url": question.image.url if question.image else None,
        "marks": float(question.marks),
        "negative_marks": float(question.negative_marks),
        "time_limit_seconds": question.time_limit_seconds,
        "difficulty": question.difficulty,
        "options": options,
    }


def personalize_question_payload(payload: dict, randomize_options: bool, session_id, user_id: int) -> dict:
    """Optionally shuffle option order deterministically per participant without DB hits."""
    if not randomize_options or not payload or not payload.get("options"):
        return payload
    cloned = dict(payload)
    opts = list(payload["options"])
    rng = random.Random(f"{session_id}:{payload['id']}:{user_id}")
    rng.shuffle(opts)
    cloned["options"] = opts
    return cloned


def build_reveal_payload(question: Question) -> dict:
    correct_option_ids = list(question.options.filter(is_correct=True).values_list("id", flat=True))
    return {
        "question_id": question.id,
        "correct_option_ids": correct_option_ids,
        "correct_answer_text": question.correct_answer_text,
        "explanation": question.explanation,
    }


def _sync_redis_session_state(session: QuizSession) -> dict:
    state = {
        "session_id": str(session.id),
        "status": session.status,
        "current_index": session.current_question_index,
        "total_questions": session.total_questions_count,
        "started_at_ms": _dt_to_ms(session.current_question_started_at),
        "deadline_at_ms": _dt_to_ms(session.current_question_deadline_at),
        "paused_remaining_seconds": session.paused_remaining_seconds,
        "is_answer_revealed": session.is_answer_revealed,
        "auto_advance": session.auto_advance,
        "allow_answer_change": session.allow_answer_change,
        "server_time_ms": _now_ms(),
    }
    set_session_state(session.id, state)
    return state


def create_quiz_session(quiz, host, title="", auto_advance=False, allow_answer_change=False, max_participants=None) -> QuizSession:
    q_ids = list(quiz.quiz_questions.order_by("order", "id").values_list("id", flat=True))
    if not q_ids:
        raise ValueError("Cannot launch a live session for a quiz with zero questions.")
    if quiz.randomize_questions:
        random.shuffle(q_ids)

    session = QuizSession.objects.create(
        quiz=quiz,
        host=host,
        title=title.strip() or quiz.title,
        question_order_ids=q_ids,
        auto_advance=auto_advance,
        allow_answer_change=allow_answer_change,
        max_participants=max_participants or quiz.max_participants,
        is_leaderboard_published=quiz.instant_result_publication,
    )
    _sync_redis_session_state(session)
    return session


def join_session_participant(session: QuizSession, user) -> tuple[SessionParticipant | None, str | None]:
    if session.status == QuizSession.Status.CANCELLED:
        return None, "This quiz session has been cancelled."

    with transaction.atomic():
        sp = SessionParticipant.objects.filter(session=session, user=user).first()
        if sp:
            if sp.is_removed:
                return None, "You were removed from this session by the host."
            return sp, None

        if session.status == QuizSession.Status.COMPLETED:
            return None, "This quiz session has already completed."

        if not session.quiz.allow_multiple_attempts:
            prior_completed = QuizAttempt.objects.filter(
                quiz=session.quiz,
                user=user,
                status=QuizAttempt.Status.COMPLETED,
            ).exclude(session=session).exists()
            if prior_completed:
                return None, "Multiple attempts are not permitted for this quiz."

        cap = session.max_participants or session.quiz.max_participants
        if cap:
            current_total = SessionParticipant.objects.filter(session=session, is_removed=False).count()
            if current_total >= cap:
                return None, "This live quiz session has reached maximum participant capacity."

        sp = SessionParticipant.objects.create(session=session, user=user)
        attempt_num = QuizAttempt.objects.filter(quiz=session.quiz, user=user).count() + 1
        QuizAttempt.objects.create(
            quiz=session.quiz,
            session=session,
            user=user,
            attempt_number=attempt_num,
        )
        return sp, None


def _schedule_auto_timeout(session_id, q_index: int, deadline_at):
    try:
        from .tasks import auto_timeout_question_task

        auto_timeout_question_task.apply_async(
            args=[str(session_id), q_index],
            eta=deadline_at,
        )
    except Exception as exc:
        logger.warning("Could not schedule Celery auto-timeout (running sync fallback?): %s", exc)


@transaction.atomic
def start_or_advance_session(session_id, expected_index: int | None = None) -> dict:
    session = QuizSession.objects.select_for_update().select_related("quiz").get(pk=session_id)
    if session.status in (QuizSession.Status.COMPLETED, QuizSession.Status.CANCELLED):
        return {"ok": False, "error": "Session already ended."}

    q_ids = session.question_order_ids or []
    if not q_ids:
        return {"ok": False, "error": "Session has no questions."}

    was_waiting = session.status == QuizSession.Status.WAITING
    if expected_index is not None and session.current_question_index != expected_index:
        return {"ok": False, "error": "Question already advanced."}

    next_index = 0 if was_waiting else session.current_question_index + 1
    if next_index >= len(q_ids):
        return end_session_locked(session)

    question = Question.objects.prefetch_related("options").get(pk=q_ids[next_index])
    now = timezone.now()
    deadline = now + timedelta(seconds=question.time_limit_seconds)

    session.status = QuizSession.Status.ACTIVE
    if not session.started_at:
        session.started_at = now
    session.current_question_index = next_index
    session.current_question_started_at = now
    session.current_question_deadline_at = deadline
    session.paused_remaining_seconds = None
    session.is_answer_revealed = False
    session.save()

    if was_waiting:
        session.quiz.status = session.quiz.Status.LIVE
        session.quiz.save(update_fields=["status"])
        notify_session_starting(session)

    payload = build_sanitized_question_payload(question, next_index, len(q_ids))
    set_cached_question_payload(session.id, next_index, payload)
    state = _sync_redis_session_state(session)

    if session.auto_advance:
        _schedule_auto_timeout(session.id, next_index, deadline)

    broadcast_to_group(
        session_group(session.id),
        "quiz_event",
        {
            "event": "question_start",
            "question": payload,
            "state": state,
            "randomize_options": session.quiz.randomize_options,
        },
    )
    broadcast_to_group(
        host_group(session.id),
        "host_event",
        {
            "event": "host_question_changed",
            "question": payload,
            "reveal": build_reveal_payload(question),
            "state": state,
            "answered_count": 0,
            "distribution": {},
        },
    )
    return {"ok": True, "index": next_index}


@transaction.atomic
def pause_session(session_id) -> dict:
    session = QuizSession.objects.select_for_update().get(pk=session_id)
    if session.status != QuizSession.Status.ACTIVE:
        return {"ok": False, "error": "Session is not active."}

    now = timezone.now()
    remaining = 0
    if session.current_question_deadline_at:
        remaining = max(0, int((session.current_question_deadline_at - now).total_seconds()))

    session.status = QuizSession.Status.PAUSED
    session.paused_remaining_seconds = remaining
    session.save(update_fields=["status", "paused_remaining_seconds", "updated_at"])
    state = _sync_redis_session_state(session)

    broadcast_to_group(
        session_group(session.id),
        "quiz_event",
        {"event": "quiz_paused", "state": state},
    )
    broadcast_to_group(
        host_group(session.id),
        "host_event",
        {"event": "host_state_updated", "state": state},
    )
    return {"ok": True, "remaining": remaining}


@transaction.atomic
def resume_session(session_id) -> dict:
    session = QuizSession.objects.select_for_update().get(pk=session_id)
    if session.status != QuizSession.Status.PAUSED:
        return {"ok": False, "error": "Session is not paused."}

    now = timezone.now()
    remaining = max(5, session.paused_remaining_seconds or 15)
    deadline = now + timedelta(seconds=remaining)

    session.status = QuizSession.Status.ACTIVE
    session.current_question_deadline_at = deadline
    session.paused_remaining_seconds = None
    session.save(update_fields=["status", "current_question_deadline_at", "paused_remaining_seconds", "updated_at"])
    state = _sync_redis_session_state(session)

    if session.auto_advance:
        _schedule_auto_timeout(session.id, session.current_question_index, deadline)

    broadcast_to_group(
        session_group(session.id),
        "quiz_event",
        {"event": "quiz_resumed", "state": state},
    )
    broadcast_to_group(
        host_group(session.id),
        "host_event",
        {"event": "host_state_updated", "state": state},
    )
    return {"ok": True}


@transaction.atomic
def extend_question_timer(session_id, extra_seconds: int = 15) -> dict:
    session = QuizSession.objects.select_for_update().get(pk=session_id)
    if session.status == QuizSession.Status.ACTIVE and session.current_question_deadline_at:
        now = timezone.now()
        base = max(now, session.current_question_deadline_at)
        session.current_question_deadline_at = base + timedelta(seconds=extra_seconds)
        session.save(update_fields=["current_question_deadline_at", "updated_at"])
    elif session.status == QuizSession.Status.PAUSED:
        session.paused_remaining_seconds = (session.paused_remaining_seconds or 0) + extra_seconds
        session.save(update_fields=["paused_remaining_seconds", "updated_at"])
    else:
        return {"ok": False, "error": "Cannot extend timer in current state."}

    state = _sync_redis_session_state(session)
    if session.auto_advance and session.status == QuizSession.Status.ACTIVE:
        _schedule_auto_timeout(session.id, session.current_question_index, session.current_question_deadline_at)

    broadcast_to_group(
        session_group(session.id),
        "quiz_event",
        {"event": "timer_extended", "extra_seconds": extra_seconds, "state": state},
    )
    broadcast_to_group(
        host_group(session.id),
        "host_event",
        {"event": "host_state_updated", "state": state},
    )
    return {"ok": True}


@transaction.atomic
def reveal_current_answer(session_id) -> dict:
    session = QuizSession.objects.select_for_update().get(pk=session_id)
    question = session.get_current_question()
    if not question:
        return {"ok": False, "error": "No active question."}

    session.is_answer_revealed = True
    session.save(update_fields=["is_answer_revealed", "updated_at"])
    state = _sync_redis_session_state(session)
    reveal = build_reveal_payload(question)
    leaderboard = get_live_leaderboard_rows(session, limit=15)

    broadcast_to_group(
        session_group(session.id),
        "quiz_event",
        {
            "event": "answer_revealed",
            "reveal": reveal,
            "state": state,
            "leaderboard": leaderboard if session.is_leaderboard_published else [],
        },
    )
    broadcast_to_group(
        host_group(session.id),
        "host_event",
        {
            "event": "host_state_updated",
            "state": state,
            "leaderboard": leaderboard,
        },
    )
    return {"ok": True}


def end_session_locked(session: QuizSession) -> dict:
    now = timezone.now()
    session.status = QuizSession.Status.COMPLETED
    session.ended_at = now
    session.save(update_fields=["status", "ended_at", "updated_at"])

    entries = finalize_session_leaderboard(session)
    state = _sync_redis_session_state(session)
    leaderboard = get_live_leaderboard_rows(session, limit=25)
    notify_session_completed(session)

    broadcast_to_group(
        session_group(session.id),
        "quiz_event",
        {
            "event": "quiz_completed",
            "state": state,
            "leaderboard": leaderboard if session.is_leaderboard_published else [],
        },
    )
    broadcast_to_group(
        host_group(session.id),
        "host_event",
        {
            "event": "host_quiz_completed",
            "state": state,
            "leaderboard": leaderboard,
        },
    )
    return {"ok": True, "completed": True, "ranked_count": len(entries)}


@transaction.atomic
def end_session(session_id) -> dict:
    session = QuizSession.objects.select_for_update().select_related("quiz").get(pk=session_id)
    if session.status == QuizSession.Status.COMPLETED:
        return {"ok": True, "completed": True}
    return end_session_locked(session)


@transaction.atomic
def reset_session(session_id) -> dict:
    session = QuizSession.objects.select_for_update().select_related("quiz").get(pk=session_id)
    ParticipantAnswer.objects.filter(session_participant__session=session).delete()
    SessionParticipant.objects.filter(session=session).update(
        score=Decimal("0"),
        correct_count=0,
        incorrect_count=0,
        unanswered_count=0,
        total_response_time_ms=0,
        completed_at=None,
        is_removed=False,
    )
    QuizAttempt.objects.filter(session=session).update(
        score=Decimal("0"),
        rank=None,
        passed=False,
        status=QuizAttempt.Status.IN_PROGRESS,
        completed_at=None,
    )
    session.leaderboard_entries.all().delete()

    q_ids = list(session.quiz.quiz_questions.order_by("order", "id").values_list("id", flat=True))
    if session.quiz.randomize_questions:
        random.shuffle(q_ids)

    session.question_order_ids = q_ids
    session.status = QuizSession.Status.WAITING
    session.current_question_index = -1
    session.current_question_started_at = None
    session.current_question_deadline_at = None
    session.paused_remaining_seconds = None
    session.is_answer_revealed = False
    session.started_at = None
    session.ended_at = None
    session.save()

    reset_question_metrics(session.id, q_ids)
    state = _sync_redis_session_state(session)

    broadcast_to_group(
        session_group(session.id),
        "quiz_event",
        {"event": "session_reset", "state": state},
    )
    broadcast_to_group(
        host_group(session.id),
        "host_event",
        {"event": "host_state_updated", "state": state, "leaderboard": []},
    )
    return {"ok": True}


@transaction.atomic
def kick_participant(session_id, participant_id: int) -> dict:
    sp = SessionParticipant.objects.select_for_update().select_related("user").get(
        pk=participant_id, session_id=session_id
    )
    sp.is_removed = True
    sp.is_connected = False
    sp.save(update_fields=["is_removed", "is_connected"])
    SessionConnectionEvent.objects.create(
        session_participant=sp,
        event_type=SessionConnectionEvent.EventType.KICKED,
    )
    QuizAttempt.objects.filter(session_id=session_id, user=sp.user).update(status=QuizAttempt.Status.REMOVED)
    broadcast_to_group(
        user_group(session_id, sp.user_id),
        "force_disconnect",
        {"reason": "You were removed from this session by the host."},
    )
    return {"ok": True, "user_name": sp.user.full_name}


def submit_participant_answer(
    session_id,
    user_id: int,
    question_id: int,
    selected_option_ids: list | None = None,
    text_answer: str = "",
) -> dict:
    """
    Concurrency-safe, server-authoritative, idempotent answer submission.
    """
    now = timezone.now()
    with transaction.atomic():
        session = QuizSession.objects.select_related("quiz").get(pk=session_id)
        if session.status != QuizSession.Status.ACTIVE:
            return {"ok": False, "code": "NOT_ACTIVE", "message": "Quiz is not currently accepting answers."}

        q_ids = session.question_order_ids or []
        if not (0 <= session.current_question_index < len(q_ids)):
            return {"ok": False, "code": "NO_QUESTION", "message": "No active question."}

        active_qid = q_ids[session.current_question_index]
        if int(question_id) != int(active_qid):
            return {"ok": False, "code": "WRONG_QUESTION", "message": "This question is no longer active."}

        # Server-authoritative deadline check (500ms network jitter grace)
        if session.current_question_deadline_at:
            grace_deadline = session.current_question_deadline_at + timedelta(milliseconds=500)
            if now > grace_deadline:
                return {"ok": False, "code": "EXPIRED", "message": "Time expired for this question."}

        sp = SessionParticipant.objects.select_for_update().get(session=session, user_id=user_id)
        if sp.is_removed:
            return {"ok": False, "code": "REMOVED", "message": "You have been removed from this session."}

        question = Question.objects.prefetch_related("options").get(pk=active_qid)

        existing = ParticipantAnswer.objects.filter(session_participant=sp, question=question).first()
        if existing and not session.allow_answer_change:
            SessionConnectionEvent.objects.create(
                session_participant=sp,
                event_type=SessionConnectionEvent.EventType.DUPLICATE_ATTEMPT,
                metadata={"question_id": question.id},
            )
            return {
                "ok": False,
                "code": "DUPLICATE",
                "message": "Your answer for this question has already been recorded.",
            }

        is_correct, is_answered = evaluate_question_answer(
            question,
            selected_option_ids=selected_option_ids,
            text_answer=text_answer,
        )
        if not is_answered:
            return {"ok": False, "code": "EMPTY", "message": "Please select or enter an answer before submitting."}

        started_at = session.current_question_started_at or now
        response_time_ms = max(0, int((now - started_at).total_seconds() * 1000))
        total_ms = max(1, question.time_limit_seconds * 1000)

        marks_awarded = Decimal("0")
        speed_bonus = Decimal("0")

        if is_correct:
            marks_awarded = question.marks
            if session.quiz.speed_bonus_enabled and session.quiz.speed_bonus_max > 0:
                remaining_ratio = max(Decimal("0"), Decimal(total_ms - response_time_ms) / Decimal(total_ms))
                speed_bonus = (session.quiz.speed_bonus_max * remaining_ratio).quantize(Decimal("0.01"))
        elif session.quiz.negative_marking_enabled and question.negative_marks > 0:
            marks_awarded = -question.negative_marks

        if existing and session.allow_answer_change:
            # Reverse previous deltas cleanly
            prev_total = existing.marks_awarded + existing.speed_bonus_awarded
            sp.score -= prev_total
            if existing.is_correct:
                sp.correct_count = max(0, sp.correct_count - 1)
            else:
                sp.incorrect_count = max(0, sp.incorrect_count - 1)
            sp.total_response_time_ms = max(0, sp.total_response_time_ms - existing.response_time_ms)

            existing.selected_option_ids = selected_option_ids or []
            existing.text_answer = (text_answer or "").strip()
            existing.is_correct = is_correct
            existing.marks_awarded = marks_awarded
            existing.speed_bonus_awarded = speed_bonus
            existing.response_time_ms = response_time_ms
            existing.save()
        else:
            try:
                ParticipantAnswer.objects.create(
                    session_participant=sp,
                    question=question,
                    selected_option_ids=selected_option_ids or [],
                    text_answer=(text_answer or "").strip(),
                    is_correct=is_correct,
                    is_answered=True,
                    marks_awarded=marks_awarded,
                    speed_bonus_awarded=speed_bonus,
                    response_time_ms=response_time_ms,
                )
            except IntegrityError:
                return {"ok": False, "code": "DUPLICATE", "message": "Answer already recorded."}

        sp.score += marks_awarded + speed_bonus
        if is_correct:
            sp.correct_count += 1
        else:
            sp.incorrect_count += 1
        sp.total_response_time_ms += response_time_ms
        sp.save(update_fields=["score", "correct_count", "incorrect_count", "total_response_time_ms"])

    # Update Redis live counters & ZSET outside DB lock
    clean_opt_ids = [int(x) for x in (selected_option_ids or []) if str(x).isdigit()]
    answered_count, dist = record_answer_metrics(
        session.id,
        question.id,
        user_id,
        clean_opt_ids,
        is_text=not question.uses_options,
    )
    update_live_leaderboard_score(session.id, user_id, float(sp.score), sp.total_response_time_ms)

    # Notify host (throttled at 1/sec during bursts so 500 concurrent submissions never choke channels)
    if should_broadcast_throttled(session.id, f"host_ans_{question.id}", interval_seconds=1):
        broadcast_to_group(
            host_group(session.id),
            "host_event",
            {
                "event": "host_answer_progress",
                "question_id": question.id,
                "answered_count": answered_count,
                "distribution": dist,
                "leaderboard": get_live_leaderboard_rows(session, limit=15),
            },
        )

    return {
        "ok": True,
        "code": "RECORDED",
        "message": "Answer locked in!",
        "question_id": question.id,
        "response_time_ms": response_time_ms,
        "selected_option_ids": clean_opt_ids,
        "text_answer": (text_answer or "").strip(),
    }


def get_participant_sync_payload(session: QuizSession, user_id: int) -> dict:
    """Build exact state snapshot for initial load or WebSocket reconnection."""
    state = get_session_state(session.id) or _sync_redis_session_state(session)
    state["server_time_ms"] = _now_ms()

    q_payload = None
    reveal_payload = None
    already_submitted = None

    if session.current_question_index >= 0 and session.status in (
        QuizSession.Status.ACTIVE,
        QuizSession.Status.PAUSED,
    ):
        q_payload = get_cached_question_payload(session.id, session.current_question_index)
        if q_payload is None:
            q = session.get_current_question()
            if q:
                q_payload = build_sanitized_question_payload(
                    q, session.current_question_index, session.total_questions_count
                )
                set_cached_question_payload(session.id, session.current_question_index, q_payload)

        if q_payload:
            q_payload = personalize_question_payload(
                q_payload, session.quiz.randomize_options, session.id, user_id
            )
            ans = ParticipantAnswer.objects.filter(
                session_participant__session=session,
                session_participant__user_id=user_id,
                question_id=q_payload["id"],
            ).first()
            if ans:
                already_submitted = {
                    "selected_option_ids": ans.selected_option_ids,
                    "text_answer": ans.text_answer,
                    "response_time_ms": ans.response_time_ms,
                }
            if session.is_answer_revealed:
                q_obj = session.get_current_question()
                if q_obj:
                    reveal_payload = build_reveal_payload(q_obj)

    leaderboard = []
    if session.status == QuizSession.Status.COMPLETED or session.is_answer_revealed:
        if session.is_leaderboard_published:
            leaderboard = get_live_leaderboard_rows(session, limit=25)

    return {
        "event": "state_sync",
        "state": state,
        "question": q_payload,
        "reveal": reveal_payload,
        "already_submitted": already_submitted,
        "online_count": get_online_count(session.id),
        "leaderboard": leaderboard,
    }
