import json
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.permissions import can_manage_quiz, is_super_admin, role_required
from core.services import get_client_ip, log_audit
from live_sessions.models import QuizAttempt, QuizSession
from notifications.services import notify_quiz_registration
from questions.models import Question

from .forms import AssignHostForm, QuizCategoryForm, QuizForm
from .models import Quiz, QuizCategory, QuizHost, QuizRegistration
from .self_paced_service import (
    build_self_paced_exam_payload,
    build_self_paced_result_context,
    check_self_paced_availability,
    finalize_self_paced_attempt,
    save_self_paced_answer,
    start_or_resume_self_paced_attempt,
)
from .services import ensure_creator_host, register_user_for_quiz


@login_required
@role_required("SUPER_ADMIN", "HOST")
def quiz_manage_list_view(request):
    qs = Quiz.objects.select_related("category", "created_by").annotate(
        reg_count=Count("registrations", filter=Q(registrations__status="REGISTERED"), distinct=True),
        session_count=Count("sessions", distinct=True),
    )
    if not is_super_admin(request.user):
        qs = qs.filter(Q(created_by=request.user) | Q(hosts__user=request.user)).distinct()

    q = (request.GET.get("q") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(join_code__icontains=q))
    if status_filter:
        qs = qs.filter(status=status_filter)

    paginator = Paginator(qs, 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "quizzes/quiz_manage_list.html",
        {
            "page_obj": page_obj,
            "status_choices": Quiz.Status.choices,
            "filters": request.GET,
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
def quiz_create_view(request):
    if request.method == "POST":
        form = QuizForm(request.POST, request.FILES)
        if form.is_valid():
            quiz = form.save(commit=False)
            quiz.created_by = request.user
            quiz.save()
            ensure_creator_host(quiz, request.user)
            log_audit(request.user, "QUIZ_CREATED", target=quiz, ip_address=get_client_ip(request))
            messages.success(request, f"Quiz '{quiz.title}' created (Join Code: {quiz.join_code}). Add questions below.")
            return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)
    else:
        form = QuizForm()

    return render(request, "quizzes/quiz_form.html", {"form": form, "is_edit": False})


@login_required
@role_required("SUPER_ADMIN", "HOST")
def quiz_edit_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")

    if request.method == "POST":
        form = QuizForm(request.POST, request.FILES, instance=quiz)
        if form.is_valid():
            quiz = form.save()
            log_audit(request.user, "QUIZ_UPDATED", target=quiz, ip_address=get_client_ip(request))
            messages.success(request, "Quiz configuration saved.")
            return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)
    else:
        form = QuizForm(instance=quiz)

    return render(request, "quizzes/quiz_form.html", {"form": form, "quiz": quiz, "is_edit": True})


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def quiz_delete_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")
    title = quiz.title
    log_audit(request.user, "QUIZ_DELETED", target=quiz, ip_address=get_client_ip(request), metadata={"title": title})
    quiz.delete()
    messages.success(request, f"Quiz '{title}' deleted.")
    return redirect("quizzes:manage_list")


@login_required
@role_required("SUPER_ADMIN", "HOST")
def quiz_detail_manage_view(request, quiz_id):
    quiz = get_object_or_404(Quiz.objects.select_related("category", "created_by"), pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")

    questions = quiz.quiz_questions.select_related("category").prefetch_related("options").order_by("order", "id")
    q_category_id = (request.GET.get("q_category") or "").strip()
    if q_category_id:
        questions = questions.filter(category_id=q_category_id)
    question_categories = QuizCategory.objects.filter(questions__quiz=quiz).distinct().order_by("name")

    sessions = quiz.sessions.select_related("host").order_by("-created_at")[:10]
    hosts = quiz.hosts.select_related("user").all()
    registrations = quiz.registrations.select_related("user").filter(status="REGISTERED")[:30]
    bank_questions = (
        Question.objects.filter(quiz__isnull=True, is_bank_question=True)
        .select_related("category")
        .order_by("-created_at")[:25]
    )

    return render(
        request,
        "quizzes/quiz_detail_manage.html",
        {
            "quiz": quiz,
            "questions": questions,
            "question_categories": question_categories,
            "selected_q_category": q_category_id,
            "sessions": sessions,
            "hosts": hosts,
            "registrations": registrations,
            "bank_questions": bank_questions,
            "assign_host_form": AssignHostForm(),
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def quiz_toggle_active_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")
    quiz.is_active = not quiz.is_active
    quiz.save(update_fields=["is_active"])
    log_audit(request.user, "QUIZ_TOGGLED_ACTIVE", target=quiz, ip_address=get_client_ip(request), metadata={"is_active": quiz.is_active})
    messages.success(request, f"Quiz '{quiz.title}' is now {'enabled' if quiz.is_active else 'disabled'}.")
    return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def assign_host_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")
    form = AssignHostForm(request.POST)
    if form.is_valid():
        host_user = form.cleaned_data["user"]
        is_primary = form.cleaned_data["is_primary"]
        QuizHost.objects.update_or_create(quiz=quiz, user=host_user, defaults={"is_primary": is_primary})
        log_audit(request.user, "QUIZ_HOST_ASSIGNED", target=quiz, metadata={"host_email": host_user.email})
        messages.success(request, f"{host_user.full_name} assigned as quiz host.")
    else:
        messages.error(request, "Invalid host selection.")
    return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def remove_host_view(request, quiz_id, host_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")
    host_rel = get_object_or_404(QuizHost, pk=host_id, quiz=quiz)
    if host_rel.user_id == quiz.created_by_id:
        messages.error(request, "Cannot remove the quiz creator.")
    else:
        host_rel.delete()
        messages.success(request, "Host removed.")
    return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)


@login_required
@role_required("SUPER_ADMIN", "HOST")
def category_list_view(request):
    if request.method == "POST":
        form = QuizCategoryForm(request.POST)
        if form.is_valid():
            cat = form.save()
            log_audit(request.user, "CATEGORY_CREATED", target=cat, ip_address=get_client_ip(request))
            messages.success(request, f"Category '{cat.name}' created.")
            return redirect("quizzes:categories")
    else:
        form = QuizCategoryForm()

    categories = QuizCategory.objects.annotate(quiz_count=Count("quizzes")).order_by("name")
    return render(request, "quizzes/categories.html", {"categories": categories, "form": form})


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def category_delete_view(request, cat_id):
    cat = get_object_or_404(QuizCategory, pk=cat_id)
    cat.delete()
    messages.success(request, "Category deleted.")
    return redirect("quizzes:categories")


@login_required
def quiz_catalog_view(request):
    qs = Quiz.objects.filter(visibility=Quiz.Visibility.PUBLIC, is_active=True).exclude(
        status__in=[Quiz.Status.DRAFT, Quiz.Status.ARCHIVED]
    ).select_related("category").annotate(
        reg_count=Count("registrations", filter=Q(registrations__status="REGISTERED"), distinct=True)
    )
    q = (request.GET.get("q") or "").strip()
    cat_slug = (request.GET.get("category") or "").strip()
    diff = (request.GET.get("difficulty") or "").strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(description__icontains=q))
    if cat_slug:
        qs = qs.filter(category__slug=cat_slug)
    if diff:
        qs = qs.filter(difficulty=diff)

    paginator = Paginator(qs, 12)
    page_obj = paginator.get_page(request.GET.get("page"))
    categories = QuizCategory.objects.all()
    user_reg_ids = set(
        QuizRegistration.objects.filter(user=request.user, status="REGISTERED").values_list("quiz_id", flat=True)
    )
    active_sessions_map = {}
    for sess in QuizSession.objects.filter(status__in=["WAITING", "ACTIVE", "PAUSED"]).order_by("-created_at"):
        active_sessions_map.setdefault(sess.quiz_id, sess)

    return render(
        request,
        "quizzes/quiz_catalog.html",
        {
            "page_obj": page_obj,
            "categories": categories,
            "user_reg_ids": user_reg_ids,
            "active_sessions_map": active_sessions_map,
            "difficulty_choices": Quiz.Difficulty.choices,
            "filters": request.GET,
        },
    )


@login_required
def quiz_public_detail_view(request, quiz_id):
    quiz = get_object_or_404(Quiz.objects.select_related("category"), pk=quiz_id, is_active=True)
    registration = QuizRegistration.objects.filter(quiz=quiz, user=request.user, status="REGISTERED").first()
    active_session = quiz.sessions.filter(status__in=["WAITING", "ACTIVE", "PAUSED"]).order_by("-created_at").first()
    reg_count = quiz.registrations.filter(status="REGISTERED").count()

    sp_ctx = {}
    if quiz.quiz_mode == Quiz.QuizMode.SELF_PACED:
        avail_ok, avail_err = check_self_paced_availability(quiz, request.user)
        in_progress = QuizAttempt.objects.filter(
            quiz=quiz, session__isnull=True, user=request.user, status=QuizAttempt.Status.IN_PROGRESS
        ).order_by("-started_at").first()
        if in_progress and quiz.is_timed and in_progress.deadline_at and timezone.now() > in_progress.deadline_at:
            finalize_self_paced_attempt(in_progress, auto_submitted=True)
            in_progress = None
        completed_attempts = QuizAttempt.objects.filter(
            quiz=quiz, session__isnull=True, user=request.user, status=QuizAttempt.Status.COMPLETED
        ).order_by("-completed_at")
        sp_ctx = {
            "sp_avail_ok": avail_ok,
            "sp_avail_err": avail_err,
            "sp_in_progress": in_progress,
            "sp_latest_completed": completed_attempts.first(),
        }

    return render(
        request,
        "quizzes/quiz_public_detail.html",
        {
            "quiz": quiz,
            "registration": registration,
            "active_session": active_session,
            "reg_count": reg_count,
            **sp_ctx,
        },
    )


@login_required
@require_POST
def quiz_register_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    reg, err = register_user_for_quiz(quiz, request.user)
    if err:
        messages.error(request, err)
    else:
        notify_quiz_registration(request.user, quiz)
        log_audit(request.user, "QUIZ_REGISTERED", target=quiz, ip_address=get_client_ip(request))
        messages.success(request, f"Successfully registered for '{quiz.title}'.")
    return redirect("quizzes:public_detail", quiz_id=quiz.pk)


@login_required
@require_POST
def join_by_code_view(request):
    code = (request.POST.get("join_code") or "").strip().upper()
    if not code:
        messages.error(request, "Please enter a valid quiz or session join code.")
        return redirect("participants:dashboard")

    # 1. Check live session code first
    session = QuizSession.objects.filter(session_code=code).select_related("quiz").first()
    if session:
        return redirect("live_sessions:join_session", session_id=session.id)

    # 2. Check quiz join code -> self-paced intro, active/waiting live session, or roster registration
    quiz = Quiz.objects.filter(join_code=code, is_active=True).first()
    if not quiz:
        messages.error(request, f"No active quiz or live session found with code '{code}'.")
        return redirect("participants:dashboard")

    if quiz.quiz_mode == Quiz.QuizMode.SELF_PACED:
        if not QuizRegistration.objects.filter(quiz=quiz, user=request.user, status="REGISTERED").exists():
            register_user_for_quiz(quiz, request.user)
        return redirect("quizzes:self_paced_intro", quiz_id=quiz.pk)

    session = quiz.sessions.filter(status__in=["WAITING", "ACTIVE", "PAUSED"]).order_by("-created_at").first()
    if session:
        return redirect("live_sessions:join_session", session_id=session.id)

    reg, err = register_user_for_quiz(quiz, request.user)
    if err:
        messages.warning(request, err)
    else:
        messages.info(request, f"Joined '{quiz.title}' roster. No live session has started yet.")
    return redirect("quizzes:public_detail", quiz_id=quiz.pk)


# ---------------------------------------------------------------------------
# Self-Paced Quiz Views
# ---------------------------------------------------------------------------


@login_required
def self_paced_intro_view(request, quiz_id):
    quiz = get_object_or_404(Quiz.objects.select_related("category"), pk=quiz_id, is_active=True)
    if quiz.quiz_mode != Quiz.QuizMode.SELF_PACED:
        return redirect("quizzes:public_detail", quiz_id=quiz.pk)

    avail_ok, avail_err = check_self_paced_availability(quiz, request.user)
    in_progress_attempt = QuizAttempt.objects.filter(
        quiz=quiz, session__isnull=True, user=request.user, status=QuizAttempt.Status.IN_PROGRESS
    ).order_by("-started_at").first()
    if (
        in_progress_attempt
        and quiz.is_timed
        and in_progress_attempt.deadline_at
        and timezone.now() > in_progress_attempt.deadline_at
    ):
        finalize_self_paced_attempt(in_progress_attempt, auto_submitted=True)
        in_progress_attempt = None

    completed_attempts = list(
        QuizAttempt.objects.filter(
            quiz=quiz, session__isnull=True, user=request.user, status=QuizAttempt.Status.COMPLETED
        ).order_by("-completed_at")
    )
    q_stats = quiz.quiz_questions.aggregate(total_q=Count("id"), total_marks=Sum("marks"))
    total_questions = q_stats["total_q"] or 0
    max_marks = q_stats["total_marks"] or 0

    can_start = avail_ok and (
        in_progress_attempt is not None or quiz.allow_multiple_attempts or len(completed_attempts) == 0
    )

    return render(
        request,
        "quizzes/self_paced_intro.html",
        {
            "quiz": quiz,
            "avail_ok": avail_ok,
            "avail_err": avail_err,
            "in_progress_attempt": in_progress_attempt,
            "completed_attempts": completed_attempts,
            "total_questions": total_questions,
            "max_marks": max_marks,
            "can_start": can_start,
        },
    )


@login_required
@require_POST
def self_paced_start_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id, is_active=True)
    if quiz.quiz_mode != Quiz.QuizMode.SELF_PACED:
        messages.error(request, "This quiz is host-managed rather than self-paced.")
        return redirect("quizzes:public_detail", quiz_id=quiz.pk)

    attempt, err = start_or_resume_self_paced_attempt(quiz, request.user)
    if err == "ALREADY_COMPLETED" and attempt:
        messages.info(request, "You have already completed this self-paced quiz.")
        return redirect("quizzes:self_paced_result", attempt_id=attempt.id)
    if err == "EXPIRED_COMPLETED" and attempt:
        messages.info(request, "Your previous attempt expired and your saved answers were submitted.")
        return redirect("quizzes:self_paced_result", attempt_id=attempt.id)
    if err or attempt is None:
        messages.error(request, err or "Unable to start quiz attempt.")
        return redirect("quizzes:self_paced_intro", quiz_id=quiz.pk)

    log_audit(
        request.user,
        "SELF_PACED_ATTEMPT_STARTED",
        target=quiz,
        ip_address=get_client_ip(request),
        metadata={"attempt_id": attempt.id},
    )
    return redirect("quizzes:self_paced_exam", attempt_id=attempt.id)


@login_required
def self_paced_exam_view(request, attempt_id):
    attempt = get_object_or_404(
        QuizAttempt.objects.select_related("quiz", "quiz__category"),
        pk=attempt_id,
        user=request.user,
        session__isnull=True,
    )
    if attempt.quiz.quiz_mode != Quiz.QuizMode.SELF_PACED:
        return redirect("quizzes:public_detail", quiz_id=attempt.quiz_id)

    if attempt.status == QuizAttempt.Status.COMPLETED:
        return redirect("quizzes:self_paced_result", attempt_id=attempt.id)

    if attempt.quiz.is_timed and attempt.deadline_at and timezone.now() > attempt.deadline_at:
        finalize_self_paced_attempt(attempt, auto_submitted=True)
        messages.info(request, "Time expired. Your saved answers were automatically submitted.")
        return redirect("quizzes:self_paced_result", attempt_id=attempt.id)

    payload = build_self_paced_exam_payload(attempt)
    return render(
        request,
        "quizzes/self_paced_exam.html",
        {
            "attempt": attempt,
            "quiz": attempt.quiz,
            "payload": payload,
        },
    )


@login_required
@require_POST
def self_paced_save_view(request, attempt_id):
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "message": "Invalid JSON body."}, status=400)

    try:
        result = save_self_paced_answer(
            attempt_id=attempt_id,
            user=request.user,
            question_id=data.get("question_id"),
            selected_option_ids=data.get("selected_option_ids"),
            text_answer=data.get("text_answer", ""),
            is_marked_for_review=data.get("is_marked_for_review"),
        )
    except QuizAttempt.DoesNotExist:
        return JsonResponse({"ok": False, "message": "Attempt not found."}, status=404)

    if result.get("completed"):
        result["redirect_url"] = reverse("quizzes:self_paced_result", args=[attempt_id])
    return JsonResponse(result, status=200 if result.get("ok") else 400)


@login_required
@require_POST
def self_paced_submit_view(request, attempt_id):
    is_json = "application/json" in (request.content_type or "") or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    attempt = get_object_or_404(
        QuizAttempt.objects.select_related("quiz"),
        pk=attempt_id,
        user=request.user,
        session__isnull=True,
    )
    if attempt.quiz.quiz_mode != Quiz.QuizMode.SELF_PACED:
        if is_json:
            return JsonResponse({"ok": False, "message": "Invalid quiz mode."}, status=400)
        return redirect("quizzes:public_detail", quiz_id=attempt.quiz_id)

    data = {}
    if is_json and request.body:
        try:
            data = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            data = {}

    now = timezone.now()
    expired = bool(attempt.quiz.is_timed and attempt.deadline_at and now >= attempt.deadline_at)
    auto_submitted = bool(data.get("auto_submitted")) or expired

    if (
        attempt.status != QuizAttempt.Status.COMPLETED
        and attempt.quiz.is_timed
        and not attempt.quiz.allow_early_submit
        and attempt.deadline_at
        and now < attempt.deadline_at - timedelta(seconds=1)
    ):
        msg = "Early submission is disabled for this timed quiz. Wait until the timer finishes."
        if is_json:
            return JsonResponse({"ok": False, "code": "EARLY_SUBMIT_DISABLED", "message": msg}, status=400)
        messages.error(request, msg)
        return redirect("quizzes:self_paced_exam", attempt_id=attempt.id)

    attempt = finalize_self_paced_attempt(attempt, auto_submitted=auto_submitted)
    log_audit(
        request.user,
        "SELF_PACED_ATTEMPT_SUBMITTED",
        target=attempt.quiz,
        ip_address=get_client_ip(request),
        metadata={"attempt_id": attempt.id, "auto_submitted": attempt.is_auto_submitted, "score": str(attempt.score)},
    )
    result_url = reverse("quizzes:self_paced_result", args=[attempt.id])
    if is_json:
        return JsonResponse({"ok": True, "redirect_url": result_url})
    return redirect(result_url)


@login_required
def self_paced_result_view(request, attempt_id):
    attempt = get_object_or_404(
        QuizAttempt.objects.select_related("quiz", "quiz__category", "user"),
        pk=attempt_id,
        session__isnull=True,
    )
    is_admin = can_manage_quiz(request.user, attempt.quiz)
    if attempt.user_id != request.user.id and not is_admin:
        raise PermissionDenied("You do not have permission to view this attempt.")

    if attempt.status != QuizAttempt.Status.COMPLETED:
        if attempt.quiz.is_timed and attempt.deadline_at and timezone.now() > attempt.deadline_at:
            attempt = finalize_self_paced_attempt(attempt, auto_submitted=True)
        elif attempt.user_id == request.user.id:
            return redirect("quizzes:self_paced_exam", attempt_id=attempt.id)

    ctx = build_self_paced_result_context(attempt, is_admin=is_admin)
    is_owner = attempt.user_id == request.user.id
    in_progress_attempt = None
    can_start_next = False
    if is_owner and attempt.quiz.allow_multiple_attempts:
        in_progress_attempt = QuizAttempt.objects.filter(
            quiz=attempt.quiz,
            session__isnull=True,
            user=request.user,
            status=QuizAttempt.Status.IN_PROGRESS,
        ).order_by("-started_at").first()
        if (
            in_progress_attempt
            and attempt.quiz.is_timed
            and in_progress_attempt.deadline_at
            and timezone.now() > in_progress_attempt.deadline_at
        ):
            finalize_self_paced_attempt(in_progress_attempt, auto_submitted=True)
            in_progress_attempt = None
        if in_progress_attempt is not None:
            can_start_next = True
        else:
            avail_ok, _ = check_self_paced_availability(attempt.quiz, request.user)
            can_start_next = avail_ok

    ctx.update(
        {
            "is_owner": is_owner,
            "in_progress_attempt": in_progress_attempt,
            "can_start_next": can_start_next,
        }
    )
    return render(request, "quizzes/self_paced_result.html", ctx)


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def self_paced_release_results_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")
    quiz.results_released = not quiz.results_released
    quiz.save(update_fields=["results_released"])
    log_audit(
        request.user,
        "SELF_PACED_RESULTS_TOGGLED",
        target=quiz,
        ip_address=get_client_ip(request),
        metadata={"results_released": quiz.results_released},
    )
    messages.success(
        request,
        "Results are now visible to participants." if quiz.results_released else "Results are now held from participants.",
    )
    next_url = request.POST.get("next")
    if next_url:
        return redirect(next_url)
    return redirect("analytics:self_paced_report", quiz_id=quiz.pk)
