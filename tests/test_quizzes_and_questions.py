from decimal import Decimal
import io
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from accounts.models import User
from questions.models import AnswerOption, Question
from questions.services import evaluate_question_answer, import_questions_from_file
from quizzes.models import Quiz, QuizCategory


@pytest.mark.django_db
def test_quiz_creation_join_code_and_registration(client):
    host = User.objects.create_user(
        email="hostq@example.com",
        password="StrongPassword!2026",
        first_name="Host",
        last_name="One",
        phone_number="+14155550010",
        place="Chicago",
        role=User.Role.HOST,
        is_email_verified=True,
    )
    cat = QuizCategory.objects.create(name="Engineering")
    client.force_login(host)

    resp = client.post(
        reverse("quizzes:quiz_create"),
        {
            "title": "Systems Design Sprint",
            "description": "Test systems knowledge",
            "category": cat.id,
            "difficulty": "MEDIUM",
            "max_duration_minutes": 20,
            "visibility": "PUBLIC",
            "join_code": "SYS100",
            "status": "PUBLISHED",
            "unanswered_penalty": "0",
            "speed_bonus_max": "5",
            "passing_score": "20",
        },
    )
    assert resp.status_code == 302
    quiz = Quiz.objects.get(join_code="SYS100")
    assert quiz.title == "Systems Design Sprint"

    participant = User.objects.create_user(
        email="partq@example.com",
        password="StrongPassword!2026",
        first_name="Part",
        last_name="One",
        phone_number="+14155550011",
        place="Miami",
        is_email_verified=True,
    )
    client.force_login(participant)
    join_resp = client.post(reverse("quizzes:join_by_code"), {"join_code": "SYS100"})
    assert join_resp.status_code == 302
    assert quiz.registrations.filter(user=participant, status="REGISTERED").exists()


@pytest.mark.django_db
def test_all_question_types_evaluation_and_csv_import():
    host = User.objects.create_user(
        email="imp@example.com",
        password="StrongPassword!2026",
        first_name="Imp",
        last_name="Host",
        phone_number="+14155550012",
        place="LA",
        role=User.Role.HOST,
    )
    quiz = Quiz.objects.create(title="Import Quiz", created_by=host)

    csv_content = (
        "question_type,text,option_1,option_2,option_3,option_4,correct_options,correct_answer_text,marks,negative_marks,time_limit_seconds,difficulty,category,explanation\n"
        "SINGLE_MCQ,Capital of France?,Berlin,Paris,Rome,Madrid,2,,10,2,30,EASY,Geo,Paris\n"
        "MULTI_MCQ,Prime numbers?,2,4,5,6,\"1,3\",,15,0,30,MEDIUM,Math,2 and 5\n"
        "TRUE_FALSE,Water boils at 100C at 1atm.,True,False,,,1,,10,0,20,EASY,Sci,Standard pressure\n"
        "FILL_BLANK,HTTP status ___ means OK.,,,,,,200,10,0,20,EASY,Web,200 OK\n"
        "NUMERICAL,What is 6 * 7?,,,,,,42,10,0,20,EASY,Math,42\n"
        "TEXT_BASED,Primary key constraint ensures uniqueness.,,,,,,UNIQUE|PRIMARY KEY,10,0,20,EASY,DB,PK\n"
    ).encode("utf-8")

    f = SimpleUploadedFile("questions.csv", csv_content, content_type="text/csv")
    res = import_questions_from_file(f, quiz=quiz, created_by=host)
    assert res["created"] == 6
    assert quiz.quiz_questions.count() == 6

    q_single = quiz.quiz_questions.get(question_type=Question.QuestionType.SINGLE_MCQ)
    correct_opt = q_single.options.get(is_correct=True)
    assert evaluate_question_answer(q_single, selected_option_ids=[correct_opt.id]) == (True, True)

    q_multi = quiz.quiz_questions.get(question_type=Question.QuestionType.MULTI_MCQ)
    correct_ids = list(q_multi.options.filter(is_correct=True).values_list("id", flat=True))
    assert evaluate_question_answer(q_multi, selected_option_ids=correct_ids) == (True, True)
    assert evaluate_question_answer(q_multi, selected_option_ids=[correct_ids[0]]) == (False, True)

    q_num = quiz.quiz_questions.get(question_type=Question.QuestionType.NUMERICAL)
    assert evaluate_question_answer(q_num, text_answer="42") == (True, True)
    assert evaluate_question_answer(q_num, text_answer="41") == (False, True)

    q_fill = quiz.quiz_questions.get(question_type=Question.QuestionType.FILL_BLANK)
    assert evaluate_question_answer(q_fill, text_answer=" 200 ") == (True, True)
