from datetime import timedelta
from decimal import Decimal
import random

from django.db import IntegrityError, transaction
from django.utils import timezone

from leaderboard.models import LeaderboardEntry
from leaderboard.services import get_live_leaderboard_rows, sync_self_paced_leaderboard
from questions.models import Question
from questions.services import evaluate_question_answer
from quizzes.models import Quiz

from .models import ParticipantAnswer, QuizAttempt, QuizSession, SessionParticipant
from .services import build_sanitized_question_payload, personalize_question_payload


def get_or_create_timed_session(quiz: Quiz) -> QuizSession:
    """Get or create the shared self-paced timed session for a quiz so all finishers share one leaderboard."""
    q_ids = list(quiz.quiz_questions.order_by("order", "id").values_list("id", flat=True))
    session = (
        QuizSession.objects.filter(quiz=quiz, is_self_paced=True, status=QuizSession.Status.ACTIVE)
        .order_by("-created_at")
        .first()
    )
    if session:
        if session.question_order_ids != q_ids and q_ids:
            session.question_order_ids = q_ids
            session.save(update_fields=["question_order_ids"])
        return session

    return QuizSession.objects.create(
        quiz=quiz,
        host=quiz.created_by,
        title=f"{quiz.title} (Timed Arena)",
        status=QuizSession.Status.ACTIVE,
        question_order_ids=q_ids,
        is_self_paced=True,
        auto_advance=True,
        reveal_between_questions=False,
        allow_answer_change=False,
        is_leaderboard_published=quiz.instant_result_publication,
        started_at=timezone.now(),
    )


def _finalize_timed_participant(sp: SessionParticipant, session: QuizSession):
    if sp.completed_at is None:
        sp.completed_at = timezone.now()
    total_q = len(session.question_order_ids or [])
    sp.unanswered_count = max(0, total_q - (sp.correct_count + sp.incorrect_count))
    sp.save(update_fields=["completed_at", "unanswered_count", "current_question_index", "current_question_started_at", "current_question_deadline_at"])
    sync_self_paced_leaderboard(session)


def _fast_forward_expired_questions(sp: SessionParticipant, session: QuizSession):
    """
    Enforce server-authoritative timers even across disconnects/refreshes.
    Marks any elapsed unanswered questions as unanswered (0 marks) and advances cleanly.
    """
    if sp.completed_at is not None or sp.current_question_index < 0:
        return

    q_ids = session.question_order_ids or []
    now = timezone.now()
    questions_map = {q.id: q for q in Question.objects.filter(pk__in=q_ids)}

    while sp.current_question_index < len(q_ids) and sp.current_question_deadline_at:
        grace = sp.current_question_deadline_at + timedelta(milliseconds=500)
        if now <= grace:
            break

        qid = q_ids[sp.current_question_index]
        q_obj = questions_map.get(qid)
        if q_obj and not ParticipantAnswer.objects.filter(session_participant=sp, question_id=qid).exists():
            try:
                ParticipantAnswer.objects.create(
                    session_participant=sp,
                    question=q_obj,
                    selected_option_ids=[],
                    text_answer="",
                    is_correct=False,
                    is_answered=False,
                    marks_awarded=Decimal("0"),
                    speed_bonus_awarded=Decimal("0"),
                    response_time_ms=q_obj.time_limit_seconds * 1000,
                )
            except IntegrityError:
                pass
            sp.unanswered_count += 1
            sp.total_response_time_ms += q_obj.time_limit_seconds * 1000

        sp.current_question_index += 1
        if sp.current_question_index >= len(q_ids):
            sp.current_question_started_at = None
            sp.current_question_deadline_at = None
            sp.save(update_fields=["unanswered_count", "total_response_time_ms", "current_question_index", "current_question_started_at", "current_question_deadline_at"])
            _finalize_timed_participant(sp, session)
            return

        next_q = questions_map.get(q_ids[sp.current_question_index])
        next_dur = next_q.time_limit_seconds if next_q else 20
        sp.current_question_started_at = sp.current_question_deadline_at
        sp.current_question_deadline_at = sp.current_question_started_at + timedelta(seconds=next_dur)

    sp.save(update_fields=["unanswered_count", "total_response_time_ms", "current_question_index", "current_question_started_at", "current_question_deadline_at"])


def start_or_resume_timed_attempt(quiz: Quiz, user) -> tuple[QuizSession, SessionParticipant]:
    session = get_or_create_timed_session(quiz)
    q_ids = session.question_order_ids or []
    if not q_ids:
        raise ValueError("This quiz currently has no questions.")

    with transaction.atomic():
        sp, created = SessionParticipant.objects.select_for_update().get_or_create(
            session=session,
            user=user,
            defaults={"current_question_index": -1},
        )
        if created:
            QuizAttempt.objects.create(
                quiz=quiz,
                session=session,
                user=user,
                attempt_number=QuizAttempt.objects.filter(quiz=quiz, user=user).count() + 1,
            )

        if sp.completed_at is None and sp.current_question_index < 0:
            first_q = Question.objects.get(pk=q_ids[0])
            now = timezone.now()
            sp.current_question_index = 0
            sp.current_question_started_at = now
            sp.current_question_deadline_at = now + timedelta(seconds=first_q.time_limit_seconds)
            sp.save(update_fields=["current_question_index", "current_question_started_at", "current_question_deadline_at"])
        else:
            _fast_forward_expired_questions(sp, session)

    return session, sp


def build_timed_state_payload(session: QuizSession, sp: SessionParticipant) -> dict:
    now_ms = int(timezone.now().timestamp() * 1000)
    q_ids = session.question_order_ids or []

    if sp.completed_at is not None or sp.current_question_index >= len(q_ids):
        return _build_completion_payload(session, sp, now_ms)

    q = Question.objects.prefetch_related("options").get(pk=q_ids[sp.current_question_index])
    q_payload = build_sanitized_question_payload(q, sp.current_question_index, len(q_ids))
    q_payload = personalize_question_payload(q_payload, session.quiz.randomize_options, session.id, sp.user_id)

    return {
        "completed": False,
        "server_time_ms": now_ms,
        "started_at_ms": int(sp.current_question_started_at.timestamp() * 1000) if sp.current_question_started_at else now_ms,
        "deadline_at_ms": int(sp.current_question_deadline_at.timestamp() * 1000) if sp.current_question_deadline_at else now_ms,
        "question": q_payload,
    }


def _build_completion_payload(session: QuizSession, sp: SessionParticipant, now_ms: int) -> dict:
    q_ids = session.question_order_ids or []
    questions = {
        q.id: q for q in Question.objects.filter(pk__in=q_ids).prefetch_related("options")
    }
    answers = {
        pa.question_id: pa
        for pa in ParticipantAnswer.objects.filter(session_participant=sp)
    }

    review_items = []
    for idx, qid in enumerate(q_ids, start=1):
        q = questions.get(qid)
        if not q:
            continue
        pa = answers.get(qid)
        selected_ids = set(pa.selected_option_ids or []) if pa else set()
        opts = []
        for opt in q.options.all().order_by("order", "id"):
            opts.append({
                "id": opt.id,
                "text": opt.text,
                "is_correct": opt.is_correct,
                "is_selected": opt.id in selected_ids,
            })
        review_items.append({
            "number": idx,
            "category": q.category.name if q.category else "General",
            "text": q.text,
            "explanation": q.explanation,
            "is_answered": bool(pa and pa.is_answered),
            "is_correct": bool(pa and pa.is_correct),
            "marks_awarded": float(pa.marks_awarded) if pa else 0.0,
            "options": opts,
            "text_answer": pa.text_answer if pa else "",
            "correct_answer_text": q.correct_answer_text,
        })

    max_score = sum((float(questions[qid].marks) for qid in q_ids if qid in questions), 0.0)
    entry = LeaderboardEntry.objects.filter(session=session, user=sp.user).first()

    return {
        "completed": True,
        "server_time_ms": now_ms,
        "score": float(sp.score),
        "max_score": max_score,
        "correct_count": sp.correct_count,
        "incorrect_count": sp.incorrect_count,
        "unanswered_count": sp.unanswered_count,
        "completion_time_sec": round(sp.total_response_time_ms / 1000.0, 2),
        "rank": entry.rank if entry else None,
        "leaderboard": get_live_leaderboard_rows(session, limit=10),
        "review": review_items,
    }


def submit_timed_answer(quiz: Quiz, user, question_id, selected_option_ids=None, text_answer: str = "") -> dict:
    session = get_or_create_timed_session(quiz)
    q_ids = session.question_order_ids or []
    now = timezone.now()

    with transaction.atomic():
        sp = SessionParticipant.objects.select_for_update().get(session=session, user=user)
        prev_index = sp.current_question_index
        _fast_forward_expired_questions(sp, session)

        if sp.completed_at is not None or sp.current_question_index >= len(q_ids):
            return {"ok": False, "code": "COMPLETED", "message": "Quiz already completed.", **_build_completion_payload(session, sp, int(now.timestamp() * 1000))}

        if 0 <= prev_index < len(q_ids) and question_id and int(question_id) == int(q_ids[prev_index]) and sp.current_question_index != prev_index:
            return {
                "ok": False,
                "code": "EXPIRED",
                "message": "Time expired for this question.",
                **build_timed_state_payload(session, sp),
            }

        active_qid = q_ids[sp.current_question_index]
        if not question_id or int(question_id) != int(active_qid):
            return {
                "ok": False,
                "code": "WRONG_QUESTION",
                "message": "This question is no longer active.",
                **build_timed_state_payload(session, sp),
            }

        if sp.current_question_deadline_at and now > sp.current_question_deadline_at + timedelta(milliseconds=500):
            _fast_forward_expired_questions(sp, session)
            return {
                "ok": False,
                "code": "EXPIRED",
                "message": "Time expired for this question.",
                **build_timed_state_payload(session, sp),
            }

        if ParticipantAnswer.objects.filter(session_participant=sp, question_id=active_qid).exists():
            return {
                "ok": False,
                "code": "DUPLICATE",
                "message": "You have already submitted an answer for this question.",
                **build_timed_state_payload(session, sp),
            }

        question = Question.objects.prefetch_related("options").get(pk=active_qid)
        is_correct, is_answered = evaluate_question_answer(
            question,
            selected_option_ids=selected_option_ids,
            text_answer=text_answer,
        )
        if not is_answered:
            return {"ok": False, "code": "EMPTY", "message": "Please select an answer before submitting."}

        started_at = sp.current_question_started_at or now
        response_time_ms = max(0, int((now - started_at).total_seconds() * 1000))
        total_ms = max(1, question.time_limit_seconds * 1000)

        marks_awarded = Decimal("0")
        speed_bonus = Decimal("0")
        if is_correct:
            marks_awarded = question.marks
            if quiz.speed_bonus_enabled and quiz.speed_bonus_max > 0:
                remaining_ratio = max(Decimal("0"), Decimal(total_ms - response_time_ms) / Decimal(total_ms))
                speed_bonus = (quiz.speed_bonus_max * remaining_ratio).quantize(Decimal("0.01"))
        elif quiz.negative_marking_enabled and question.negative_marks > 0:
            marks_awarded = -question.negative_marks

        try:
            ParticipantAnswer.objects.create(
                session_participant=sp,
                question=question,
                selected_option_ids=[int(x) for x in (selected_option_ids or []) if str(x).isdigit()],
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

        # Advance immediately (prevent changing answer after submission)
        sp.current_question_index += 1
        if sp.current_question_index >= len(q_ids):
            sp.current_question_started_at = None
            sp.current_question_deadline_at = None
            sp.save(update_fields=["score", "correct_count", "incorrect_count", "total_response_time_ms", "current_question_index", "current_question_started_at", "current_question_deadline_at"])
            _finalize_timed_participant(sp, session)
        else:
            next_q = Question.objects.get(pk=q_ids[sp.current_question_index])
            next_now = timezone.now()
            sp.current_question_started_at = next_now
            sp.current_question_deadline_at = next_now + timedelta(seconds=next_q.time_limit_seconds)
            sp.save(update_fields=["score", "correct_count", "incorrect_count", "total_response_time_ms", "current_question_index", "current_question_started_at", "current_question_deadline_at"])

    return {"ok": True, **build_timed_state_payload(session, sp)}


def advance_timed_on_timeout(quiz: Quiz, user) -> dict:
    session = get_or_create_timed_session(quiz)
    with transaction.atomic():
        sp = SessionParticipant.objects.select_for_update().get(session=session, user=user)
        _fast_forward_expired_questions(sp, session)
    return {"ok": True, **build_timed_state_payload(session, sp)}
