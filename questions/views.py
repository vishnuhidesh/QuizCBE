import csv
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.permissions import can_manage_quiz, role_required
from core.services import get_client_ip, log_audit
from quizzes.models import Quiz, QuizCategory
from quizzes.services import sync_quiz_question_count

from .forms import BulkImportForm, QuestionForm
from .models import AnswerOption, Question
from .services import clone_question_to_quiz, import_questions_from_file


def _save_options_from_post(question: Question, post_data):
    question.options.all().delete()
    if question.question_type == Question.QuestionType.TRUE_FALSE:
        correct_tf = post_data.get("tf_correct", "true")
        AnswerOption.objects.create(question=question, text="True", is_correct=(correct_tf == "true"), order=1)
        AnswerOption.objects.create(question=question, text="False", is_correct=(correct_tf == "false"), order=2)
        return

    if question.question_type in (
        Question.QuestionType.SINGLE_MCQ,
        Question.QuestionType.MULTI_MCQ,
        Question.QuestionType.IMAGE_BASED,
    ):
        texts = post_data.getlist("option_text")
        correct_indices = set(post_data.getlist("option_correct"))
        order = 1
        for idx, txt in enumerate(texts):
            cleaned = (txt or "").strip()
            if cleaned:
                AnswerOption.objects.create(
                    question=question,
                    text=cleaned,
                    is_correct=str(idx) in correct_indices,
                    order=order,
                )
                order += 1


@login_required
@role_required("SUPER_ADMIN", "HOST")
def question_bank_view(request):
    qs = Question.objects.filter(is_bank_question=True).select_related("category", "created_by").prefetch_related("options")
    q = (request.GET.get("q") or "").strip()
    q_type = (request.GET.get("type") or "").strip()
    cat_id = (request.GET.get("category") or "").strip()
    if q:
        qs = qs.filter(text__icontains=q)
    if q_type:
        qs = qs.filter(question_type=q_type)
    if cat_id:
        qs = qs.filter(category_id=cat_id)

    paginator = Paginator(qs.order_by("-created_at"), 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "questions/question_bank.html",
        {
            "page_obj": page_obj,
            "categories": QuizCategory.objects.all(),
            "type_choices": Question.QuestionType.choices,
            "import_form": BulkImportForm(),
            "filters": request.GET,
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
def question_create_view(request, quiz_id=None):
    quiz = get_object_or_404(Quiz, pk=quiz_id) if quiz_id else None
    if quiz and not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")

    if request.method == "POST":
        form = QuestionForm(request.POST, request.FILES)
        if form.is_valid():
            with transaction.atomic():
                q_obj = form.save(commit=False)
                q_obj.quiz = quiz
                q_obj.created_by = request.user
                if quiz and not q_obj.category:
                    q_obj.category = quiz.category
                if quiz and not request.POST.get("order"):
                    q_obj.order = quiz.quiz_questions.count() + 1
                q_obj.save()
                _save_options_from_post(q_obj, request.POST)
                if quiz:
                    sync_quiz_question_count(quiz)
            log_audit(request.user, "QUESTION_CREATED", target=q_obj, ip_address=get_client_ip(request))
            messages.success(request, "Question added successfully.")
            if quiz:
                return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)
            return redirect("questions:bank")
    else:
        initial = {"order": (quiz.quiz_questions.count() + 1) if quiz else 1}
        if quiz and quiz.category:
            initial["category"] = quiz.category
        form = QuestionForm(initial=initial)

    return render(
        request,
        "questions/question_form.html",
        {
            "form": form,
            "quiz": quiz,
            "is_edit": False,
            "existing_options": [],
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
def question_edit_view(request, question_id):
    question = get_object_or_404(Question.objects.prefetch_related("options"), pk=question_id)
    if question.quiz and not can_manage_quiz(request.user, question.quiz):
        raise PermissionDenied("You do not manage this quiz.")

    if request.method == "POST":
        form = QuestionForm(request.POST, request.FILES, instance=question)
        if form.is_valid():
            with transaction.atomic():
                q_obj = form.save()
                _save_options_from_post(q_obj, request.POST)
                if q_obj.quiz:
                    sync_quiz_question_count(q_obj.quiz)
            log_audit(request.user, "QUESTION_UPDATED", target=q_obj, ip_address=get_client_ip(request))
            messages.success(request, "Question updated.")
            if q_obj.quiz:
                return redirect("quizzes:quiz_detail_manage", quiz_id=q_obj.quiz_id)
            return redirect("questions:bank")
    else:
        form = QuestionForm(instance=question)

    return render(
        request,
        "questions/question_form.html",
        {
            "form": form,
            "question": question,
            "quiz": question.quiz,
            "is_edit": True,
            "existing_options": list(question.options.all()),
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def question_delete_view(request, question_id):
    question = get_object_or_404(Question, pk=question_id)
    quiz = question.quiz
    if quiz and not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")
    question.delete()
    if quiz:
        sync_quiz_question_count(quiz)
        messages.success(request, "Question removed from quiz.")
        return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)
    messages.success(request, "Question removed from bank.")
    return redirect("questions:bank")


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def add_from_bank_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")
    question_ids = request.POST.getlist("question_ids")
    added = 0
    for qid in question_ids:
        src = Question.objects.filter(pk=qid).first()
        if src:
            clone_question_to_quiz(src, quiz, created_by=request.user)
            added += 1
    messages.success(request, f"Added {added} question(s) from the Question Bank.")
    return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)


@login_required
@role_required("SUPER_ADMIN", "HOST")
def bulk_import_view(request, quiz_id=None):
    quiz = get_object_or_404(Quiz, pk=quiz_id) if quiz_id else None
    if quiz and not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")

    if request.method == "POST":
        form = BulkImportForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                result = import_questions_from_file(form.cleaned_data["file"], quiz=quiz, created_by=request.user)
                log_audit(
                    request.user,
                    "QUESTIONS_BULK_IMPORTED",
                    target=quiz,
                    ip_address=get_client_ip(request),
                    metadata={"created": result["created"], "errors": len(result["errors"])},
                )
                messages.success(request, f"Imported {result['created']} questions.")
                if result["errors"]:
                    messages.warning(request, f"Skipped {len(result['errors'])} rows: " + "; ".join(result["errors"][:3]))
            except Exception as exc:
                messages.error(request, f"Import failed: {exc}")

    if quiz:
        return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)
    return redirect("questions:bank")


@login_required
@role_required("SUPER_ADMIN", "HOST")
def download_import_template_view(request):
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = 'attachment; filename="quizpulse_question_template.csv"'
    writer = csv.writer(resp)
    writer.writerow([
        "question_type", "text", "option_1", "option_2", "option_3", "option_4",
        "correct_options", "correct_answer_text", "marks", "negative_marks",
        "time_limit_seconds", "difficulty", "category", "explanation",
    ])
    writer.writerow([
        "SINGLE_MCQ", "Which protocol provides full-duplex real-time communication?",
        "HTTP/1.0", "WebSocket", "SMTP", "FTP", "2", "", "10", "2", "30", "EASY",
        "Web Engineering", "WebSockets upgrade an HTTP connection for persistent bi-directional messaging.",
    ])
    writer.writerow([
        "MULTI_MCQ", "Select all ACID properties in relational databases:",
        "Atomicity", "Availability", "Isolation", "Durability", "1,3,4", "", "15", "0", "45", "MEDIUM",
        "Databases", "ACID stands for Atomicity, Consistency, Isolation, Durability.",
    ])
    writer.writerow([
        "TRUE_FALSE", "Redis operates primarily in-memory.", "True", "False", "", "",
        "1", "", "10", "0", "20", "EASY", "Caching", "Redis stores datasets in RAM for sub-millisecond access.",
    ])
    writer.writerow([
        "FILL_BLANK", "Django Channels uses ___ layers to route messages across worker processes.",
        "", "", "", "", "", "channel|channels", "10", "0", "30", "MEDIUM", "Backend",
        "Channel layers (e.g. RedisChannelLayer) coordinate cross-process broadcasts.",
    ])
    writer.writerow([
        "NUMERICAL", "What is the default PostgreSQL TCP port number?",
        "", "", "", "", "", "5432", "10", "0", "25", "EASY", "Databases",
        "PostgreSQL listens on port 5432 by default.",
    ])
    return resp
