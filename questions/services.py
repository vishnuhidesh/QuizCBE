import csv
import io
from decimal import Decimal, InvalidOperation
from django.db import transaction
from openpyxl import load_workbook

from quizzes.models import Quiz, QuizCategory
from quizzes.services import sync_quiz_question_count
from .models import AnswerOption, Question


def evaluate_question_answer(
    question: Question,
    selected_option_ids: list[int] | None = None,
    text_answer: str = "",
) -> tuple[bool, bool]:
    """
    Evaluate a participant's submission against a Question.
    Returns (is_correct, is_answered).
    """
    selected_ids = set(int(x) for x in (selected_option_ids or []) if str(x).isdigit())
    cleaned_text = (text_answer or "").strip()

    qtype = question.question_type

    if qtype in (
        Question.QuestionType.SINGLE_MCQ,
        Question.QuestionType.TRUE_FALSE,
    ) or (qtype == Question.QuestionType.IMAGE_BASED and question.options.exists()):
        if not selected_ids:
            return False, False
        correct_ids = set(question.options.filter(is_correct=True).values_list("id", flat=True))
        return selected_ids == correct_ids and len(selected_ids) == 1, True

    if qtype == Question.QuestionType.MULTI_MCQ:
        if not selected_ids:
            return False, False
        correct_ids = set(question.options.filter(is_correct=True).values_list("id", flat=True))
        return bool(correct_ids) and selected_ids == correct_ids, True

    if qtype in (Question.QuestionType.TEXT_BASED, Question.QuestionType.FILL_BLANK, Question.QuestionType.IMAGE_BASED):
        if not cleaned_text:
            return False, False
        accepted = [ans.strip().lower() for ans in (question.correct_answer_text or "").split("|") if ans.strip()]
        return cleaned_text.lower() in accepted, True

    if qtype == Question.QuestionType.NUMERICAL:
        if not cleaned_text:
            return False, False
        try:
            submitted_val = Decimal(cleaned_text.replace(",", ""))
            expected_val = Decimal((question.correct_answer_text or "0").split("|")[0].strip())
            tol = question.numerical_tolerance or Decimal("0")
            return abs(submitted_val - expected_val) <= tol, True
        except (InvalidOperation, ValueError):
            return False, True

    return False, False


def clone_question_to_quiz(source: Question, quiz: Quiz, created_by=None) -> Question:
    with transaction.atomic():
        next_order = (quiz.quiz_questions.count() or 0) + 1
        cloned = Question.objects.create(
            quiz=quiz,
            category=source.category or quiz.category,
            question_type=source.question_type,
            text=source.text,
            image=source.image,
            correct_answer_text=source.correct_answer_text,
            numerical_tolerance=source.numerical_tolerance,
            explanation=source.explanation,
            marks=source.marks,
            negative_marks=source.negative_marks,
            time_limit_seconds=source.time_limit_seconds,
            difficulty=source.difficulty,
            order=next_order,
            is_bank_question=False,
            created_by=created_by or source.created_by,
        )
        for opt in source.options.all():
            AnswerOption.objects.create(
                question=cloned,
                text=opt.text,
                image=opt.image,
                is_correct=opt.is_correct,
                order=opt.order,
            )
        sync_quiz_question_count(quiz)
        return cloned


def import_questions_from_file(uploaded_file, quiz: Quiz | None = None, created_by=None) -> dict:
    """
    Import questions from CSV or Excel (.xlsx).
    Columns:
      question_type, text, option_1, option_2, option_3, option_4,
      correct_options (1-based indices comma-separated, e.g. '1' or '1,3'),
      correct_answer_text, marks, negative_marks, time_limit_seconds,
      difficulty, category, explanation
    """
    filename = (uploaded_file.name or "").lower()
    rows = []

    if filename.endswith(".csv"):
        raw = uploaded_file.read().decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(raw))
        rows = list(reader)
    elif filename.endswith(".xlsx"):
        wb = load_workbook(uploaded_file, read_only=True, data_only=True)
        ws = wb.active
        iter_rows = ws.iter_rows(values_only=True)
        headers = [str(h or "").strip() for h in next(iter_rows, [])]
        for vals in iter_rows:
            if not any(vals):
                continue
            rows.append({headers[i]: vals[i] if i < len(vals) else "" for i in range(len(headers))})
    else:
        raise ValueError("Unsupported file format. Upload .csv or .xlsx.")

    created_count = 0
    errors = []
    valid_types = set(dict(Question.QuestionType.choices).keys())
    valid_diffs = set(dict(Question.Difficulty.choices).keys())

    start_order = (quiz.quiz_questions.count() if quiz else 0) + 1

    with transaction.atomic():
        for idx, row in enumerate(rows, start=2):
            q_text = str(row.get("text") or "").strip()
            if not q_text:
                errors.append(f"Row {idx}: Missing question text.")
                continue

            q_type = str(row.get("question_type") or "SINGLE_MCQ").strip().upper()
            if q_type not in valid_types:
                errors.append(f"Row {idx}: Invalid question_type '{q_type}'.")
                continue

            diff = str(row.get("difficulty") or "MEDIUM").strip().upper()
            if diff not in valid_diffs:
                diff = Question.Difficulty.MEDIUM

            cat_name = str(row.get("category") or "").strip()
            category = None
            if cat_name:
                category, _ = QuizCategory.objects.get_or_create(name=cat_name)
            elif quiz:
                category = quiz.category

            try:
                marks = Decimal(str(row.get("marks") or "10"))
            except InvalidOperation:
                marks = Decimal("10")
            try:
                neg_marks = Decimal(str(row.get("negative_marks") or "0"))
            except InvalidOperation:
                neg_marks = Decimal("0")
            try:
                time_limit = max(5, int(float(row.get("time_limit_seconds") or 30)))
            except (ValueError, TypeError):
                time_limit = 30

            question = Question.objects.create(
                quiz=quiz,
                category=category,
                question_type=q_type,
                text=q_text,
                correct_answer_text=str(row.get("correct_answer_text") or "").strip(),
                explanation=str(row.get("explanation") or "").strip(),
                marks=marks,
                negative_marks=neg_marks,
                time_limit_seconds=time_limit,
                difficulty=diff,
                order=start_order + created_count,
                is_bank_question=(quiz is None),
                created_by=created_by,
            )

            correct_raw = str(row.get("correct_options") or "").strip()
            correct_indices = {
                x.strip() for x in correct_raw.split(",") if x.strip()
            }

            if q_type == Question.QuestionType.TRUE_FALSE:
                tf_opts = [
                    (1, str(row.get("option_1") or "True").strip() or "True"),
                    (2, str(row.get("option_2") or "False").strip() or "False"),
                ]
                for opt_idx, opt_text in tf_opts:
                    is_corr = str(opt_idx) in correct_indices or opt_text.lower() == correct_raw.lower()
                    AnswerOption.objects.create(question=question, text=opt_text, is_correct=is_corr, order=opt_idx)
            elif q_type in (
                Question.QuestionType.SINGLE_MCQ,
                Question.QuestionType.MULTI_MCQ,
                Question.QuestionType.IMAGE_BASED,
            ):
                for opt_idx in range(1, 7):
                    opt_val = str(row.get(f"option_{opt_idx}") or "").strip()
                    if opt_val:
                        AnswerOption.objects.create(
                            question=question,
                            text=opt_val,
                            is_correct=str(opt_idx) in correct_indices,
                            order=opt_idx,
                        )

            created_count += 1

        if quiz:
            sync_quiz_question_count(quiz)

    return {"created": created_count, "errors": errors}
