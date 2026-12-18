from datetime import timedelta
from decimal import Decimal
import json
import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from live_sessions.models import QuizAttempt, SelfPacedAnswer
from questions.models import AnswerOption, Question
from quizzes.models import Quiz, QuizCategory


def _make_user(email, role=User.Role.PARTICIPANT):
    return User.objects.create_user(
        email=email,
        password="StrongPassword!2026",
        first_name="Test",
        last_name="User",
        phone_number="+14155550199",
        place="Bengaluru",
        role=role,
        is_email_verified=True,
    )


def _create_self_paced_quiz(host, **overrides):
    cat, _ = QuizCategory.objects.get_or_create(name="Self Paced Cat", defaults={"slug": "self-paced-cat"})
    defaults = {
        "title": "Security Self-Paced Assessment",
        "description": "Independent security exam.",
        "category": cat,
        "quiz_mode": Quiz.QuizMode.SELF_PACED,
        "is_timed": True,
        "max_duration_minutes": 15,
        "allow_early_submit": True,
        "status": Quiz.Status.PUBLISHED,
        "visibility": Quiz.Visibility.PUBLIC,
        "is_active": True,
        "randomize_questions": False,
        "randomize_options": False,
        "negative_marking_enabled": False,
        "allow_multiple_attempts": False,
        "show_score_after_submit": True,
        "show_answers_after_submit": True,
        "release_results_manually": False,
        "results_released": False,
        "passing_score": Decimal("2.00"),
        "created_by": host,
    }
    defaults.update(overrides)
    quiz = Quiz.objects.create(**defaults)

    q1 = Question.objects.create(
        quiz=quiz,
        question_type=Question.QuestionType.SINGLE_MCQ,
        text="Which protocol encrypts HTTPS traffic?",
        explanation="TLS secures HTTP inside HTTPS.",
        marks=Decimal("1.00"),
        negative_marks=Decimal("0.50"),
        order=1,
    )
    q1_opt_a = AnswerOption.objects.create(question=q1, text="TLS", is_correct=True, order=1)
    q1_opt_b = AnswerOption.objects.create(question=q1, text="Telnet", is_correct=False, order=2)

    q2 = Question.objects.create(
        quiz=quiz,
        question_type=Question.QuestionType.MULTI_MCQ,
        text="Select valid symmetric ciphers.",
        explanation="AES and ChaCha20 are symmetric ciphers.",
        marks=Decimal("2.00"),
        negative_marks=Decimal("0.50"),
        order=2,
    )
    q2_opt_a = AnswerOption.objects.create(question=q2, text="AES", is_correct=True, order=1)
    q2_opt_b = AnswerOption.objects.create(question=q2, text="ChaCha20", is_correct=True, order=2)
    q2_opt_c = AnswerOption.objects.create(question=q2, text="RSA", is_correct=False, order=3)

    q3 = Question.objects.create(
        quiz=quiz,
        question_type=Question.QuestionType.NUMERICAL,
        text="Default HTTPS TCP port?",
        correct_answer_text="443",
        explanation="HTTPS listens on port 443 by default.",
        marks=Decimal("1.00"),
        negative_marks=Decimal("0.00"),
        order=3,
    )

    quiz.total_questions = 3
    quiz.save(update_fields=["total_questions"])
    return quiz, (q1, q1_opt_a, q1_opt_b), (q2, q2_opt_a, q2_opt_b, q2_opt_c), q3


@pytest.mark.django_db
def test_admin_can_create_both_host_managed_and_self_paced_quizzes(client):
    admin = _make_user("spadmin@gmail.com", role=User.Role.SUPER_ADMIN)
    cat = QuizCategory.objects.create(name="General IT", slug="general-it")
    client.force_login(admin)

    # 1. Host-Managed quiz
    resp1 = client.post(
        reverse("quizzes:quiz_create"),
        {
            "title": "Live Arena Quiz",
            "description": "Live session mode",
            "category": cat.id,
            "difficulty": Quiz.Difficulty.MEDIUM,
            "quiz_mode": Quiz.QuizMode.HOST_MANAGED,
            "is_timed": "on",
            "max_duration_minutes": 10,
            "allow_early_submit": "on",
            "visibility": Quiz.Visibility.PUBLIC,
            "status": Quiz.Status.PUBLISHED,
            "unanswered_penalty": "0",
            "speed_bonus_max": "0",
            "passing_score": "0",
        },
    )
    assert resp1.status_code == 302
    q_live = Quiz.objects.get(title="Live Arena Quiz")
    assert q_live.quiz_mode == Quiz.QuizMode.HOST_MANAGED

    # 2. Self-Paced quiz with manual result release
    resp2 = client.post(
        reverse("quizzes:quiz_create"),
        {
            "title": "Self-Paced Exam",
            "description": "Attempt anytime",
            "category": cat.id,
            "difficulty": Quiz.Difficulty.HARD,
            "quiz_mode": Quiz.QuizMode.SELF_PACED,
            "max_duration_minutes": 30,
            "visibility": Quiz.Visibility.PUBLIC,
            "status": Quiz.Status.PUBLISHED,
            "unanswered_penalty": "0",
            "speed_bonus_max": "0",
            "passing_score": "5",
            "show_score_after_submit": "on",
            "show_answers_after_submit": "on",
            "release_results_manually": "on",
            "allow_early_submit": "on",
        },
    )
    assert resp2.status_code == 302
    q_sp = Quiz.objects.get(title="Self-Paced Exam")
    assert q_sp.quiz_mode == Quiz.QuizMode.SELF_PACED
    assert q_sp.is_timed is False
    assert q_sp.release_results_manually is True
    assert q_sp.results_released is False


@pytest.mark.django_db
def test_self_paced_navigation_autosave_modify_refresh_and_scoring(client):
    host = _make_user("sphost1@gmail.com", role=User.Role.HOST)
    learner = _make_user("splearner1@gmail.com")
    quiz, (q1, q1_a, q1_b), (q2, q2_a, q2_b, q2_c), q3 = _create_self_paced_quiz(
        host, randomize_questions=True, negative_marking_enabled=True
    )

    client.force_login(learner)

    # Intro displays stats
    intro_resp = client.get(reverse("quizzes:self_paced_intro", args=[quiz.id]))
    assert intro_resp.status_code == 200
    assert b"Start Quiz" in intro_resp.content

    # Start attempt
    start_resp = client.post(reverse("quizzes:self_paced_start", args=[quiz.id]))
    assert start_resp.status_code == 302
    attempt = QuizAttempt.objects.get(quiz=quiz, user=learner)
    assert attempt.status == QuizAttempt.Status.IN_PROGRESS
    assert attempt.deadline_at is not None
    original_deadline = attempt.deadline_at
    original_order = list(attempt.question_order_ids)
    assert set(original_order) == {q1.id, q2.id, q3.id}

    # Exam page renders sanitized payload without exposing correct answer explanations
    exam_resp = client.get(reverse("quizzes:self_paced_exam", args=[attempt.id]))
    assert exam_resp.status_code == 200
    assert b"TLS secures HTTP inside HTTPS" not in exam_resp.content

    save_url = reverse("quizzes:self_paced_save", args=[attempt.id])

    # Auto-save wrong answer on Q1 initially, then change it to correct + mark Q2 for review
    r1 = client.post(
        save_url,
        data=json.dumps({"question_id": q1.id, "selected_option_ids": [q1_b.id], "is_marked_for_review": False}),
        content_type="application/json",
    )
    assert r1.status_code == 200 and r1.json()["is_answered"] is True

    r2 = client.post(
        save_url,
        data=json.dumps({"question_id": q1.id, "selected_option_ids": [q1_a.id], "is_marked_for_review": True}),
        content_type="application/json",
    )
    assert r2.status_code == 200 and r2.json()["is_marked_for_review"] is True

    # Save wrong multi-select on Q2 (tests negative marking) and leave Q3 unanswered
    r3 = client.post(
        save_url,
        data=json.dumps({"question_id": q2.id, "selected_option_ids": [q2_a.id, q2_c.id], "is_marked_for_review": False}),
        content_type="application/json",
    )
    assert r3.status_code == 200

    # Refreshing / resuming keeps exact question order, deadline, and saved answers
    resume_resp = client.post(reverse("quizzes:self_paced_start", args=[quiz.id]))
    assert resume_resp.status_code == 302
    attempt.refresh_from_db()
    assert attempt.deadline_at == original_deadline
    assert attempt.question_order_ids == original_order
    saved_q1 = SelfPacedAnswer.objects.get(attempt=attempt, question=q1)
    assert saved_q1.selected_option_ids == [q1_a.id]
    assert saved_q1.is_marked_for_review is True

    # Save correct numerical answer for Q3
    r4 = client.post(
        save_url,
        data=json.dumps({"question_id": q3.id, "text_answer": "443"}),
        content_type="application/json",
    )
    assert r4.status_code == 200

    # Submit attempt (Q1 +1, Q2 -0.5, Q3 +1 => total 1.50 out of 4.00)
    sub_resp = client.post(
        reverse("quizzes:self_paced_submit", args=[attempt.id]),
        data=json.dumps({"auto_submitted": False}),
        content_type="application/json",
    )
    assert sub_resp.status_code == 200 and sub_resp.json()["ok"] is True

    attempt.refresh_from_db()
    assert attempt.status == QuizAttempt.Status.COMPLETED
    assert attempt.score == Decimal("1.50")
    assert attempt.max_possible_score == Decimal("4.00")
    assert attempt.correct_count == 2
    assert attempt.incorrect_count == 1
    assert attempt.unanswered_count == 0
    assert attempt.is_auto_submitted is False

    # Result page displays score and explanations
    res_resp = client.get(reverse("quizzes:self_paced_result", args=[attempt.id]))
    assert res_resp.status_code == 200
    assert b"TLS secures HTTP inside HTTPS" in res_resp.content

    # Single-attempt prevents second start and redirects to completed result
    assert b"Start Next Attempt" not in res_resp.content
    again_resp = client.post(reverse("quizzes:self_paced_start", args=[quiz.id]))
    assert again_resp.status_code == 302
    assert str(attempt.id) in again_resp.url


@pytest.mark.django_db
def test_timed_expiry_auto_submits_and_early_submit_toggle(client):
    host = _make_user("sphost2@gmail.com", role=User.Role.HOST)
    learner = _make_user("splearner2@gmail.com")
    quiz, (q1, q1_a, _), _, _ = _create_self_paced_quiz(host, is_timed=True, allow_early_submit=False)

    client.force_login(learner)
    client.post(reverse("quizzes:self_paced_start", args=[quiz.id]))
    attempt = QuizAttempt.objects.get(quiz=quiz, user=learner)

    # Save answer on Q1
    client.post(
        reverse("quizzes:self_paced_save", args=[attempt.id]),
        data=json.dumps({"question_id": q1.id, "selected_option_ids": [q1_a.id]}),
        content_type="application/json",
    )

    # Early submit blocked before deadline when allow_early_submit=False
    early_resp = client.post(
        reverse("quizzes:self_paced_submit", args=[attempt.id]),
        data=json.dumps({"auto_submitted": False}),
        content_type="application/json",
    )
    assert early_resp.status_code == 400
    assert early_resp.json()["code"] == "EARLY_SUBMIT_DISABLED"

    # Simulate deadline expiry on server
    attempt.deadline_at = timezone.now() - timedelta(seconds=10)
    attempt.save(update_fields=["deadline_at"])

    # Attempting to save after expiry triggers server-side auto-submission of previously saved answers
    late_save = client.post(
        reverse("quizzes:self_paced_save", args=[attempt.id]),
        data=json.dumps({"question_id": q1.id, "selected_option_ids": []}),
        content_type="application/json",
    )
    assert late_save.status_code == 400
    assert late_save.json()["code"] == "TIME_EXPIRED"
    assert late_save.json()["completed"] is True

    attempt.refresh_from_db()
    assert attempt.status == QuizAttempt.Status.COMPLETED
    assert attempt.is_auto_submitted is True
    assert attempt.score == Decimal("1.00")


@pytest.mark.django_db
def test_untimed_mode_multiple_attempts_and_availability_window(client):
    host = _make_user("sphost3@gmail.com", role=User.Role.HOST)
    learner = _make_user("splearner3@gmail.com")

    # Future availability blocks start
    future_quiz, *_ = _create_self_paced_quiz(
        host,
        title="Future Exam",
        is_timed=False,
        available_from=timezone.now() + timedelta(days=1),
    )
    client.force_login(learner)
    blocked = client.post(reverse("quizzes:self_paced_start", args=[future_quiz.id]))
    assert blocked.status_code == 302
    assert QuizAttempt.objects.filter(quiz=future_quiz, user=learner).count() == 0

    # Active untimed quiz with multiple attempts allowed
    untimed_quiz, (q1, q1_a, _), *_ = _create_self_paced_quiz(
        host, title="Untimed Practice", is_timed=False, allow_multiple_attempts=True
    )
    client.post(reverse("quizzes:self_paced_start", args=[untimed_quiz.id]))
    att1 = QuizAttempt.objects.get(quiz=untimed_quiz, user=learner, attempt_number=1)
    assert att1.deadline_at is None
    client.post(reverse("quizzes:self_paced_submit", args=[att1.id]))

    # Result and intro pages show "Start Next Attempt" for the owner
    res1 = client.get(reverse("quizzes:self_paced_result", args=[att1.id]))
    assert res1.status_code == 200
    assert b"Start Next Attempt" in res1.content

    intro_after = client.get(reverse("quizzes:self_paced_intro", args=[untimed_quiz.id]))
    assert intro_after.status_code == 200
    assert b"Start Next Attempt" in intro_after.content

    # Admin viewing learner's result does not see "Start Next Attempt"
    client.force_login(host)
    admin_res1 = client.get(reverse("quizzes:self_paced_result", args=[att1.id]))
    assert admin_res1.status_code == 200
    assert b"Start Next Attempt" not in admin_res1.content

    client.force_login(learner)
    client.post(reverse("quizzes:self_paced_start", args=[untimed_quiz.id]))
    att2 = QuizAttempt.objects.get(quiz=untimed_quiz, user=learner, attempt_number=2)
    assert att2.status == QuizAttempt.Status.IN_PROGRESS

    # Viewing previous result while attempt #2 is in progress offers Resume instead
    res1_while_active = client.get(reverse("quizzes:self_paced_result", args=[att1.id]))
    assert res1_while_active.status_code == 200
    assert b"Resume Attempt #2" in res1_while_active.content
    assert b"Start Next Attempt" not in res1_while_active.content


@pytest.mark.django_db
def test_result_visibility_manual_release_and_admin_report_exports(client):
    host = _make_user("sphost4@gmail.com", role=User.Role.HOST)
    learner = _make_user("splearner4@gmail.com")
    other_user = _make_user("spother@gmail.com")
    quiz, (q1, q1_a, _), *_ = _create_self_paced_quiz(
        host,
        release_results_manually=True,
        results_released=False,
        show_score_after_submit=True,
        show_answers_after_submit=True,
    )

    client.force_login(learner)
    client.post(reverse("quizzes:self_paced_start", args=[quiz.id]))
    attempt = QuizAttempt.objects.get(quiz=quiz, user=learner)
    client.post(
        reverse("quizzes:self_paced_save", args=[attempt.id]),
        data=json.dumps({"question_id": q1.id, "selected_option_ids": [q1_a.id]}),
        content_type="application/json",
    )
    client.post(reverse("quizzes:self_paced_submit", args=[attempt.id]))

    # Hidden before release
    res_hidden = client.get(reverse("quizzes:self_paced_result", args=[attempt.id]))
    assert res_hidden.status_code == 200
    assert b"Submission Recorded" in res_hidden.content
    assert b"TLS secures HTTP inside HTTPS" not in res_hidden.content

    # Unrelated user cannot view another participant's attempt
    client.force_login(other_user)
    assert client.get(reverse("quizzes:self_paced_result", args=[attempt.id])).status_code == 403

    # Participant dashboard & history include the attempt
    client.force_login(learner)
    assert client.get(reverse("participants:dashboard")).status_code == 200
    hist = client.get(reverse("participants:history"))
    assert hist.status_code == 200
    assert quiz.title.encode() in hist.content

    # Host releases results, inspects report, and exports CSV & Excel
    client.force_login(host)
    rel_resp = client.post(reverse("quizzes:self_paced_release_results", args=[quiz.id]))
    assert rel_resp.status_code == 302
    quiz.refresh_from_db()
    assert quiz.results_released is True

    report_resp = client.get(reverse("analytics:self_paced_report", args=[quiz.id]))
    assert report_resp.status_code == 200
    assert learner.email.encode() in report_resp.content

    csv_resp = client.get(reverse("analytics:export_self_paced", args=[quiz.id, "csv"]))
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp["Content-Type"]
    assert learner.email.encode() in csv_resp.content

    xlsx_resp = client.get(reverse("analytics:export_self_paced", args=[quiz.id, "xlsx"]))
    assert xlsx_resp.status_code == 200
    assert "spreadsheetml.sheet" in xlsx_resp["Content-Type"]

    # Now participant sees full score and answer explanations
    client.force_login(learner)
    res_released = client.get(reverse("quizzes:self_paced_result", args=[attempt.id]))
    assert res_released.status_code == 200
    assert b"TLS secures HTTP inside HTTPS" in res_released.content


@pytest.mark.django_db
def test_self_paced_cybersecurity_30_questions_seed(client):
    from core.management.commands.seed_cybersecurity_quiz import (
        CYBERSECURITY_QUESTIONS,
        ensure_self_paced_cybersecurity_quiz,
    )

    _make_user("spcyberhost@gmail.com", role=User.Role.HOST)
    learner = _make_user("spcyberpart@gmail.com")
    quiz = ensure_self_paced_cybersecurity_quiz()

    assert quiz.quiz_mode == Quiz.QuizMode.SELF_PACED
    assert quiz.join_code == "CYBER30SP"
    assert quiz.is_timed is True
    assert quiz.max_duration_minutes == 10
    assert quiz.total_questions == 30

    questions = list(quiz.quiz_questions.prefetch_related("options").order_by("order"))
    assert len(questions) == 30
    for idx, q in enumerate(questions):
        cat_name, q_text, opts, corr_idx, explanation = CYBERSECURITY_QUESTIONS[idx]
        assert q.text == q_text
        assert q.explanation == explanation
        q_opts = list(q.options.order_by("order"))
        assert [o.text for o in q_opts] == opts
        assert [o.is_correct for o in q_opts].count(True) == 1
        assert q_opts[corr_idx].is_correct is True

    # Idempotency check
    quiz_again = ensure_self_paced_cybersecurity_quiz()
    assert quiz_again.id == quiz.id
    assert quiz_again.quiz_questions.count() == 30

    # Learner can start it directly
    client.force_login(learner)
    resp = client.post(reverse("quizzes:self_paced_start", args=[quiz.id]))
    assert resp.status_code == 302
    assert QuizAttempt.objects.filter(quiz=quiz, user=learner, status=QuizAttempt.Status.IN_PROGRESS).exists()
