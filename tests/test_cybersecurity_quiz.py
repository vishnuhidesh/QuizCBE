from datetime import timedelta
from decimal import Decimal
import json
import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from core.management.commands.seed_cybersecurity_quiz import (
    CYBERSECURITY_QUESTIONS,
    ensure_cybersecurity_quiz,
)
from leaderboard.models import LeaderboardEntry
from live_sessions.models import QuizSession, SessionParticipant
from live_sessions.tasks import auto_timeout_question_task
from live_sessions.services import create_quiz_session, start_or_advance_session
from questions.models import Question
from quizzes.models import QuizCategory


@pytest.mark.django_db
def test_cybersecurity_quiz_structure_and_exact_content():
    User.objects.create_user(
        email="cyberhost@gmail.com",
        password="StrongPassword!2026",
        first_name="Host",
        last_name="Sec",
        phone_number="+14155550300",
        place="Austin",
        role=User.Role.HOST,
        is_email_verified=True,
    )
    quiz = ensure_cybersecurity_quiz()
    assert quiz.title == "Cybersecurity Challenge"
    assert quiz.max_duration_minutes == 10
    assert quiz.randomize_options is True
    assert quiz.negative_marking_enabled is False
    assert quiz.speed_bonus_enabled is False
    assert quiz.total_questions == 30

    questions = list(quiz.quiz_questions.select_related("category").prefetch_related("options").order_by("order"))
    assert len(questions) == 30

    # Exactly 10 questions per category
    cat_counts = {}
    for q in questions:
        cat_counts[q.category.name] = cat_counts.get(q.category.name, 0) + 1
    assert cat_counts == {
        "Hardware Hacking and Wireless Security": 10,
        "General Cybersecurity": 10,
        "Blue Teaming and SOC": 10,
    }

    # Exact match for every question, 4 options, 1 correct option, 1 mark, 20s timer, explanation
    max_score = Decimal("0")
    for idx, q in enumerate(questions):
        expected_cat, expected_text, expected_opts, expected_corr_idx, expected_expl = CYBERSECURITY_QUESTIONS[idx]
        assert q.category.name == expected_cat
        assert q.text == expected_text
        assert q.explanation == expected_expl
        assert q.question_type == Question.QuestionType.SINGLE_MCQ
        assert q.marks == Decimal("1.00")
        assert q.negative_marks == Decimal("0.00")
        assert q.time_limit_seconds == 20
        max_score += q.marks

        opts = list(q.options.order_by("order"))
        assert len(opts) == 4
        assert [o.text for o in opts] == expected_opts
        correct_opts = [o for o in opts if o.is_correct]
        assert len(correct_opts) == 1
        assert correct_opts[0].text == expected_opts[expected_corr_idx]

    assert max_score == Decimal("30.00")


@pytest.mark.django_db
def test_timed_challenge_flow_scoring_expiry_duplicates_and_review(client):
    ensure_cybersecurity_quiz()
    quiz = ensure_cybersecurity_quiz()
    questions = list(quiz.quiz_questions.prefetch_related("options").order_by("order"))

    p1 = User.objects.create_user(
        email="alice.sec@gmail.com",
        password="StrongPassword!2026",
        first_name="Alice",
        last_name="Blue",
        phone_number="+14155550301",
        place="Seattle",
        is_email_verified=True,
    )
    client.force_login(p1)

    # Instructions page loads
    play_page = client.get(reverse("live_sessions:timed_play", kwargs={"quiz_id": quiz.id}))
    assert play_page.status_code == 200
    assert b"Cybersecurity Challenge" in play_page.content
    assert b"Quiz Instructions" in play_page.content

    # Start quiz -> receives Q1 without answer key or explanation
    start_resp = client.post(reverse("live_sessions:timed_start", kwargs={"quiz_id": quiz.id}))
    assert start_resp.status_code == 200
    start_data = start_resp.json()
    assert start_data["question"]["number"] == 1
    assert start_data["question"]["total_questions"] == 30
    assert start_data["question"]["time_limit_seconds"] == 20
    assert "is_correct" not in start_data["question"]["options"][0]
    assert "explanation" not in start_data["question"]

    # Q1: Submit correct answer -> awards 1 mark and advances to Q2
    q1 = questions[0]
    q1_correct = q1.options.get(is_correct=True)
    sub1 = client.post(
        reverse("live_sessions:timed_submit", kwargs={"quiz_id": quiz.id}),
        data=json.dumps({"question_id": q1.id, "selected_option_ids": [q1_correct.id]}),
        content_type="application/json",
    )
    assert sub1.status_code == 200
    d1 = sub1.json()
    assert d1["ok"] is True
    assert d1["question"]["number"] == 2

    # Resubmitting Q1 (attempting to change answer / duplicate) must be rejected
    dup = client.post(
        reverse("live_sessions:timed_submit", kwargs={"quiz_id": quiz.id}),
        data=json.dumps({"question_id": q1.id, "selected_option_ids": [q1_correct.id]}),
        content_type="application/json",
    )
    assert dup.status_code == 400

    # Q2: Force server-side timer expiration -> submission rejected & advances to Q3 with 0 marks
    q2 = questions[1]
    q2_correct = q2.options.get(is_correct=True)
    sp = SessionParticipant.objects.get(session__quiz=quiz, user=p1)
    SessionParticipant.objects.filter(pk=sp.pk).update(
        current_question_deadline_at=timezone.now() - timedelta(seconds=2)
    )
    exp_resp = client.post(
        reverse("live_sessions:timed_submit", kwargs={"quiz_id": quiz.id}),
        data=json.dumps({"question_id": q2.id, "selected_option_ids": [q2_correct.id]}),
        content_type="application/json",
    )
    assert exp_resp.status_code == 400
    exp_data = exp_resp.json()
    assert exp_data["code"] == "EXPIRED"
    assert exp_data["question"]["number"] == 3

    # Q3: Submit wrong answer -> 0 marks, advances to Q4
    q3 = questions[2]
    q3_wrong = q3.options.filter(is_correct=False).first()
    sub3 = client.post(
        reverse("live_sessions:timed_submit", kwargs={"quiz_id": quiz.id}),
        data=json.dumps({"question_id": q3.id, "selected_option_ids": [q3_wrong.id]}),
        content_type="application/json",
    )
    assert sub3.status_code == 200

    # Answer Q4..Q30 all correctly -> total score should be 1 (Q1) + 0 (Q2 expired) + 0 (Q3 wrong) + 27 (Q4-Q30) = 28 / 30
    last_data = None
    for q in questions[3:]:
        corr = q.options.get(is_correct=True)
        resp = client.post(
            reverse("live_sessions:timed_submit", kwargs={"quiz_id": quiz.id}),
            data=json.dumps({"question_id": q.id, "selected_option_ids": [corr.id]}),
            content_type="application/json",
        )
        assert resp.status_code == 200
        last_data = resp.json()

    assert last_data["completed"] is True
    assert last_data["score"] == 28.0
    assert last_data["max_score"] == 30.0
    assert last_data["correct_count"] == 28
    assert last_data["incorrect_count"] == 1
    assert last_data["unanswered_count"] == 1
    assert len(last_data["review"]) == 30
    assert last_data["review"][0]["explanation"] == CYBERSECURITY_QUESTIONS[0][4]


@pytest.mark.django_db
def test_cybersecurity_leaderboard_tiebreaking_and_admin_controls(client):
    host = User.objects.create_user(
        email="adminsec@gmail.com",
        password="StrongPassword!2026",
        first_name="Admin",
        last_name="Sec",
        phone_number="+14155550310",
        place="NYC",
        role=User.Role.HOST,
        is_email_verified=True,
    )
    quiz = ensure_cybersecurity_quiz()
    questions = list(quiz.quiz_questions.prefetch_related("options").order_by("order"))

    # Create two participants with equal scores (30/30) but different completion times
    p_fast = User.objects.create_user(
        email="fast@gmail.com", password="StrongPassword!2026",
        first_name="Fast", last_name="Player", phone_number="+14155550311", place="Austin",
    )
    p_slow = User.objects.create_user(
        email="slow@gmail.com", password="StrongPassword!2026",
        first_name="Slow", last_name="Player", phone_number="+14155550312", place="Boston",
    )

    for usr, delay_ms in [(p_slow, 12000), (p_fast, 4000)]:
        client.force_login(usr)
        client.post(reverse("live_sessions:timed_start", kwargs={"quiz_id": quiz.id}))
        for q in questions:
            corr = q.options.get(is_correct=True)
            client.post(
                reverse("live_sessions:timed_submit", kwargs={"quiz_id": quiz.id}),
                data=json.dumps({"question_id": q.id, "selected_option_ids": [corr.id]}),
                content_type="application/json",
            )
        # Adjust recorded response time deterministically to test tie-breaking
        SessionParticipant.objects.filter(session__quiz=quiz, user=usr).update(total_response_time_ms=delay_ms)

    from leaderboard.services import sync_self_paced_leaderboard
    sess = QuizSession.objects.filter(quiz=quiz, is_self_paced=True).first()
    sync_self_paced_leaderboard(sess)

    fast_entry = LeaderboardEntry.objects.get(session=sess, user=p_fast)
    slow_entry = LeaderboardEntry.objects.get(session=sess, user=p_slow)
    assert fast_entry.score == Decimal("30.00")
    assert slow_entry.score == Decimal("30.00")
    assert fast_entry.rank == 1
    assert slow_entry.rank == 2

    # Admin can view by category, edit question, toggle active, view submissions, and export CSV/Excel
    client.force_login(host)
    cat = QuizCategory.objects.get(name="Blue Teaming and SOC")
    manage_resp = client.get(reverse("quizzes:quiz_detail_manage", kwargs={"quiz_id": quiz.id}) + f"?q_category={cat.id}")
    assert manage_resp.status_code == 200
    assert len(manage_resp.context["questions"]) == 10

    # Toggle quiz disable/enable
    client.post(reverse("quizzes:quiz_toggle_active", kwargs={"quiz_id": quiz.id}))
    quiz.refresh_from_db()
    assert quiz.is_active is False
    client.post(reverse("quizzes:quiz_toggle_active", kwargs={"quiz_id": quiz.id}))
    quiz.refresh_from_db()
    assert quiz.is_active is True

    # Report & CSV/Excel exports work
    rep = client.get(reverse("analytics:session_report", kwargs={"session_id": sess.id}))
    assert rep.status_code == 200
    assert b"Fast Player" in rep.content

    csv_resp = client.get(reverse("analytics:export_session", kwargs={"session_id": sess.id, "fmt": "csv"}))
    assert csv_resp.status_code == 200
    assert b"fast@gmail.com" in csv_resp.content

    xlsx_resp = client.get(reverse("analytics:export_session", kwargs={"session_id": sess.id, "fmt": "xlsx"}))
    assert xlsx_resp.status_code == 200

    # Live session auto_timeout_question_task with reveal_between_questions=False does not reveal mid-quiz
    live_sess = create_quiz_session(quiz, host, auto_advance=True)
    live_sess.reveal_between_questions = False
    live_sess.save(update_fields=["reveal_between_questions"])
    start_or_advance_session(live_sess.id)
    QuizSession.objects.filter(pk=live_sess.id).update(
        current_question_deadline_at=timezone.now() - timedelta(seconds=1)
    )
    auto_timeout_question_task(str(live_sess.id), 0)
    live_sess.refresh_from_db()
    assert live_sess.current_question_index == 1
    assert live_sess.is_answer_revealed is False
