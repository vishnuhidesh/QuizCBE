from datetime import timedelta
from decimal import Decimal
import random

from django.db import transaction
from django.db.models import Avg, Max
from django.utils import timezone

from accounts.models import UserProfile
from live_sessions.models import QuizAttempt, SelfPacedAnswer
from questions.models import Question
from questions.services import evaluate_question_answer
from quizzes.models import Quiz


def check_self_paced_availability(quiz: Quiz, user) -> tuple[bool, str | None]:
    now = timezone.now()
    if quiz.quiz_mode != Quiz.QuizMode.SELF_PACED:
        return False, "This quiz is configured for Host-Managed mode."
    if not quiz.is_active or quiz.status in (Quiz.Status.DRAFT, Quiz.Status.ARCHIVED):
        return False, "This quiz is not currently active."
    if quiz.available_from and now < quiz.available_from:
        return False, f"This quiz opens on {quiz.available_from.strftime('%b %d, %Y %H:%M UTC')}."
    if quiz.available_until and now > quiz.available_until:
        return False, "The availability window for this quiz has closed."
    if quiz.quiz_questions.count() == 0:
        return False, "This quiz currently has no questions."
    if quiz.max_participants:
        has_prior = QuizAttempt.objects.filter(quiz=quiz, session__isnull=True, user=user).exists()
        if not has_prior:
            unique_users = (
                QuizAttempt.objects.filter(quiz=quiz, session__isnull=True)
                .values("user_id")
                .distinct()
                .count()
            )
            if unique_users >= quiz.max_participants:
                return False, "This quiz has reached its maximum participant limit."
    return True, None


@transaction.atomic
def start_or_resume_self_paced_attempt(quiz: Quiz, user) -> tuple[QuizAttempt | None, str | None]:
    now = timezone.now()

    in_progress = (
        QuizAttempt.objects.select_for_update()
        .filter(quiz=quiz, session__isnull=True, user=user, status=QuizAttempt.Status.IN_PROGRESS)
        .order_by("-started_at")
        .first()
    )
    if in_progress:
        if quiz.is_timed and in_progress.deadline_at and now > in_progress.deadline_at:
            finalize_self_paced_attempt(in_progress, auto_submitted=True)
            if not quiz.allow_multiple_attempts:
                return in_progress, "EXPIRED_COMPLETED"
        else:
            return in_progress, None

    ok, err = check_self_paced_availability(quiz, user)
    if not ok:
        completed = (
            QuizAttempt.objects.filter(quiz=quiz, session__isnull=True, user=user, status=QuizAttempt.Status.COMPLETED)
            .order_by("-completed_at")
            .first()
        )
        return completed, err

    if not quiz.allow_multiple_attempts:
        completed = (
            QuizAttempt.objects.filter(quiz=quiz, session__isnull=True, user=user, status=QuizAttempt.Status.COMPLETED)
            .order_by("-completed_at")
            .first()
        )
        if completed:
            return completed, "ALREADY_COMPLETED"

    q_ids = list(quiz.quiz_questions.order_by("order", "id").values_list("id", flat=True))
    if quiz.randomize_questions:
        random.shuffle(q_ids)

    attempt_num = QuizAttempt.objects.filter(quiz=quiz, session__isnull=True, user=user).count() + 1
    deadline = now + timedelta(minutes=max(1, quiz.max_duration_minutes)) if quiz.is_timed else None

    attempt = QuizAttempt.objects.create(
        quiz=quiz,
        session=None,
        user=user,
        attempt_number=attempt_num,
        question_order_ids=q_ids,
        deadline_at=deadline,
        status=QuizAttempt.Status.IN_PROGRESS,
    )
    return attempt, None


def build_self_paced_exam_payload(attempt: QuizAttempt) -> dict:
    """Build sanitized exam payload (NEVER includes correct answers or explanations)."""
    quiz = attempt.quiz
    q_ids = attempt.question_order_ids or []
    questions_map = {
        q.id: q for q in Question.objects.filter(pk__in=q_ids).prefetch_related("options")
    }
    saved_map = {
        ans.question_id: ans
        for ans in SelfPacedAnswer.objects.filter(attempt=attempt)
    }

    items = []
    for idx, qid in enumerate(q_ids, start=1):
        q = questions_map.get(qid)
        if not q:
            continue
        opts = [
            {
                "id": opt.id,
                "text": opt.text,
                "image_url": opt.image.url if opt.image else None,
            }
            for opt in q.options.all().order_by("order", "id")
        ]
        if quiz.randomize_options and opts:
            rng = random.Random(f"sp:{attempt.id}:{q.id}")
            rng.shuffle(opts)

        saved = saved_map.get(q.id)
        items.append(
            {
                "id": q.id,
                "number": idx,
                "question_type": q.question_type,
                "question_type_display": q.get_question_type_display(),
                "text": q.text,
                "image_url": q.image.url if q.image else None,
                "marks": float(q.marks),
                "negative_marks": float(q.negative_marks) if quiz.negative_marking_enabled else 0.0,
                "options": opts,
                "selected_option_ids": list(saved.selected_option_ids) if saved else [],
                "text_answer": saved.text_answer if saved else "",
                "is_marked_for_review": bool(saved.is_marked_for_review) if saved else False,
                "is_answered": bool(saved.is_answered) if saved else False,
            }
        )

    now_ms = int(timezone.now().timestamp() * 1000)
    return {
        "attempt_id": attempt.id,
        "quiz_title": quiz.title,
        "is_timed": quiz.is_timed,
        "allow_early_submit": quiz.allow_early_submit,
        "server_time_ms": now_ms,
        "deadline_at_ms": int(attempt.deadline_at.timestamp() * 1000) if attempt.deadline_at else None,
        "questions": items,
    }


def save_self_paced_answer(
    attempt_id: int,
    user,
    question_id,
    selected_option_ids=None,
    text_answer: str = "",
    is_marked_for_review: bool | None = None,
) -> dict:
    now = timezone.now()
    with transaction.atomic():
        attempt = QuizAttempt.objects.select_for_update().select_related("quiz").get(pk=attempt_id, user=user)
        if attempt.quiz.quiz_mode != Quiz.QuizMode.SELF_PACED:
            return {"ok": False, "code": "INVALID_MODE", "message": "Not a self-paced attempt."}
        if attempt.status == QuizAttempt.Status.COMPLETED:
            return {"ok": False, "code": "ALREADY_SUBMITTED", "completed": True, "message": "Attempt already submitted."}

        if attempt.quiz.is_timed and attempt.deadline_at and now > attempt.deadline_at + timedelta(seconds=1):
            finalize_self_paced_attempt(attempt, auto_submitted=True)
            return {"ok": False, "code": "TIME_EXPIRED", "completed": True, "message": "Time expired; answers auto-submitted."}

        q_ids = attempt.question_order_ids or []
        try:
            qid = int(question_id)
        except (TypeError, ValueError):
            return {"ok": False, "code": "INVALID_QUESTION", "message": "Invalid question ID."}

        if qid not in q_ids:
            return {"ok": False, "code": "INVALID_QUESTION", "message": "Question is not part of this attempt."}

        question = Question.objects.prefetch_related("options").get(pk=qid)
        clean_ids = [int(x) for x in (selected_option_ids or []) if str(x).isdigit()]
        cleaned_text = (text_answer or "").strip()

        _, is_answered = evaluate_question_answer(question, selected_option_ids=clean_ids, text_answer=cleaned_text)

        ans, _ = SelfPacedAnswer.objects.get_or_create(attempt=attempt, question=question)
        ans.selected_option_ids = clean_ids
        ans.text_answer = cleaned_text
        ans.is_answered = is_answered
        if is_marked_for_review is not None:
            ans.is_marked_for_review = bool(is_marked_for_review)
        ans.save()

        return {
            "ok": True,
            "question_id": qid,
            "is_answered": ans.is_answered,
            "is_marked_for_review": ans.is_marked_for_review,
        }


@transaction.atomic
def finalize_self_paced_attempt(attempt: QuizAttempt, auto_submitted: bool = False) -> QuizAttempt:
    attempt = QuizAttempt.objects.select_for_update().select_related("quiz", "user").get(pk=attempt.pk)
    if attempt.status == QuizAttempt.Status.COMPLETED:
        return attempt

    quiz = attempt.quiz
    q_ids = attempt.question_order_ids or []
    questions_map = {
        q.id: q for q in Question.objects.filter(pk__in=q_ids).prefetch_related("options")
    }
    answers_map = {
        ans.question_id: ans
        for ans in SelfPacedAnswer.objects.filter(attempt=attempt)
    }

    total_score = Decimal("0")
    max_possible = Decimal("0")
    correct_cnt = 0
    incorrect_cnt = 0
    unanswered_cnt = 0

    for qid in q_ids:
        q = questions_map.get(qid)
        if not q:
            continue
        max_possible += q.marks
        ans = answers_map.get(qid)

        if ans and ans.is_answered:
            is_correct, is_answered = evaluate_question_answer(
                q,
                selected_option_ids=ans.selected_option_ids,
                text_answer=ans.text_answer,
            )
            if not is_answered:
                unanswered_cnt += 1
                ans.is_correct = False
                ans.marks_awarded = -quiz.unanswered_penalty if quiz.unanswered_penalty > 0 else Decimal("0")
            elif is_correct:
                correct_cnt += 1
                ans.is_correct = True
                ans.marks_awarded = q.marks
            else:
                incorrect_cnt += 1
                ans.is_correct = False
                ans.marks_awarded = -q.negative_marks if quiz.negative_marking_enabled and q.negative_marks > 0 else Decimal("0")
            total_score += ans.marks_awarded
            ans.save(update_fields=["is_correct", "marks_awarded"])
        else:
            unanswered_cnt += 1
            if quiz.unanswered_penalty > 0:
                total_score -= quiz.unanswered_penalty

    now = timezone.now()
    elapsed_sec = max(1, int((now - attempt.started_at).total_seconds()))
    if quiz.is_timed and quiz.max_duration_minutes:
        elapsed_sec = min(elapsed_sec, quiz.max_duration_minutes * 60)

    attempt.score = total_score
    attempt.max_possible_score = max_possible
    attempt.correct_count = correct_cnt
    attempt.incorrect_count = incorrect_cnt
    attempt.unanswered_count = unanswered_cnt
    attempt.time_taken_seconds = elapsed_sec
    attempt.is_auto_submitted = auto_submitted
    attempt.passed = total_score >= quiz.passing_score
    attempt.status = QuizAttempt.Status.COMPLETED
    attempt.completed_at = now
    attempt.save()

    # Update UserProfile summary stats
    profile, _ = UserProfile.objects.get_or_create(user=attempt.user)
    completed_attempts = QuizAttempt.objects.filter(user=attempt.user, status=QuizAttempt.Status.COMPLETED)
    agg = completed_attempts.aggregate(avg_s=Avg("score"), max_s=Max("score"))
    profile.total_quizzes_participated = completed_attempts.count()
    profile.highest_score = max(profile.highest_score or Decimal("0"), agg["max_s"] or Decimal("0"))
    profile.average_score = round(agg["avg_s"] or Decimal("0"), 2)
    profile.save()

    return attempt


def build_self_paced_result_context(attempt: QuizAttempt, is_admin: bool = False) -> dict:
    quiz = attempt.quiz
    results_hidden = quiz.release_results_manually and not quiz.results_released and not is_admin
    show_score = (not results_hidden) and (quiz.show_score_after_submit or is_admin)
    show_answers = (not results_hidden) and (quiz.show_answers_after_submit or is_admin)

    pct = (
        round((float(attempt.score) / float(attempt.max_possible_score)) * 100, 1)
        if attempt.max_possible_score > 0
        else 0.0
    )

    review_items = []
    if show_answers:
        q_ids = attempt.question_order_ids or []
        questions_map = {
            q.id: q for q in Question.objects.filter(pk__in=q_ids).prefetch_related("options", "category")
        }
        answers_map = {
            ans.question_id: ans
            for ans in SelfPacedAnswer.objects.filter(attempt=attempt)
        }
        for idx, qid in enumerate(q_ids, start=1):
            q = questions_map.get(qid)
            if not q:
                continue
            ans = answers_map.get(qid)
            sel_ids = set(ans.selected_option_ids or []) if ans else set()
            opts = [
                {
                    "id": o.id,
                    "text": o.text,
                    "is_correct": o.is_correct,
                    "is_selected": o.id in sel_ids,
                }
                for o in q.options.all().order_by("order", "id")
            ]
            review_items.append(
                {
                    "number": idx,
                    "category": q.category.name if q.category else "General",
                    "question_type": q.get_question_type_display(),
                    "text": q.text,
                    "explanation": q.explanation,
                    "is_answered": bool(ans and ans.is_answered),
                    "is_correct": bool(ans and ans.is_correct),
                    "marks_awarded": float(ans.marks_awarded) if ans else 0.0,
                    "options": opts,
                    "text_answer": ans.text_answer if ans else "",
                    "correct_answer_text": q.correct_answer_text,
                }
            )

    return {
        "attempt": attempt,
        "quiz": quiz,
        "results_hidden": results_hidden,
        "show_score": show_score,
        "show_answers": show_answers,
        "percentage": pct,
        "review_items": review_items,
    }
