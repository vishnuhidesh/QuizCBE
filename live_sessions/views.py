from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.permissions import can_manage_quiz, role_required
from core.services import get_client_ip, log_audit, rate_limit_check
from quizzes.models import Quiz

from .models import QuizSession, SessionParticipant
from .services import (
    broadcast_to_group,
    create_quiz_session,
    end_session,
    extend_question_timer,
    host_group,
    join_session_participant,
    kick_participant,
    pause_session,
    reset_session,
    resume_session,
    reveal_current_answer,
    start_or_advance_session,
    submit_participant_answer,
)
from .timed_challenge import (
    advance_timed_on_timeout,
    build_timed_state_payload,
    get_or_create_timed_session,
    start_or_resume_timed_attempt,
    submit_timed_answer,
)


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def create_session_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not can_manage_quiz(request.user, quiz):
        raise PermissionDenied("You do not manage this quiz.")

    auto_advance = request.POST.get("auto_advance") == "on"
    allow_answer_change = request.POST.get("allow_answer_change") == "on"
    title = request.POST.get("title", "")

    try:
        session = create_quiz_session(
            quiz=quiz,
            host=request.user,
            title=title,
            auto_advance=auto_advance,
            allow_answer_change=allow_answer_change,
        )
        log_audit(request.user, "SESSION_CREATED", target=session, ip_address=get_client_ip(request))
        messages.success(request, f"Live session launched! Session Code: {session.session_code}")
        return redirect("live_sessions:host_control", session_id=session.id)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("quizzes:quiz_detail_manage", quiz_id=quiz.pk)


@login_required
def join_session_view(request, session_id):
    session = get_object_or_404(QuizSession.objects.select_related("quiz", "quiz__category"), pk=session_id)
    if session.status == QuizSession.Status.COMPLETED:
        return redirect("leaderboard:session_leaderboard", session_id=session.id)

    sp, err = join_session_participant(session, request.user)
    if err:
        messages.error(request, err)
        return redirect("participants:dashboard")

    return redirect("live_sessions:play_session", session_id=session.id)


@login_required
def play_session_view(request, session_id):
    session = get_object_or_404(QuizSession.objects.select_related("quiz", "quiz__category"), pk=session_id)
    sp = SessionParticipant.objects.filter(session=session, user=request.user).first()
    if not sp:
        return redirect("live_sessions:join_session", session_id=session.id)
    if sp.is_removed:
        messages.error(request, "You were removed from this session by the host.")
        return redirect("participants:dashboard")
    if session.status == QuizSession.Status.COMPLETED:
        return redirect("leaderboard:session_leaderboard", session_id=session.id)

    return render(
        request,
        "live_sessions/participant_arena.html",
        {
            "session": session,
            "participant": sp,
        },
    )


@login_required
@require_POST
def submit_answer_http_view(request, session_id):
    """HTTP fallback endpoint (also used for load testing HTTP answer submission)."""
    if not rate_limit_check(f"ans:{session_id}:{request.user.id}", limit=30, period_seconds=60):
        return JsonResponse({"ok": False, "message": "Rate limit exceeded."}, status=429)

    import json

    try:
        body = json.loads(request.body.decode("utf-8")) if request.body else request.POST
    except Exception:
        body = request.POST

    q_id = body.get("question_id")
    selected_ids = body.get("selected_option_ids", [])
    if isinstance(selected_ids, str):
        selected_ids = [x for x in selected_ids.split(",") if x]
    text_ans = body.get("text_answer", "")

    result = submit_participant_answer(
        session_id=session_id,
        user_id=request.user.id,
        question_id=q_id,
        selected_option_ids=selected_ids,
        text_answer=text_ans,
    )
    return JsonResponse(result, status=200 if result.get("ok") else 400)


@login_required
@role_required("SUPER_ADMIN", "HOST")
def host_control_view(request, session_id):
    session = get_object_or_404(QuizSession.objects.select_related("quiz", "quiz__category"), pk=session_id)
    if not can_manage_quiz(request.user, session.quiz):
        raise PermissionDenied("You do not host this session.")

    participants = session.participants.select_related("user").order_by("-score", "total_response_time_ms")[:200]
    questions = []
    q_map = {q.id: q for q in session.quiz.quiz_questions.all()}
    for qid in session.question_order_ids or []:
        if qid in q_map:
            questions.append(q_map[qid])

    return render(
        request,
        "live_sessions/host_control.html",
        {
            "session": session,
            "participants": participants,
            "questions": questions,
        },
    )


@login_required
@role_required("SUPER_ADMIN", "HOST")
@require_POST
def host_action_view(request, session_id, action):
    session = get_object_or_404(QuizSession.objects.select_related("quiz"), pk=session_id)
    if not can_manage_quiz(request.user, session.quiz):
        raise PermissionDenied("You do not host this session.")

    res = {"ok": False}
    if action in ("start", "next", "skip"):
        res = start_or_advance_session(session.id)
    elif action == "pause":
        res = pause_session(session.id)
    elif action == "resume":
        res = resume_session(session.id)
    elif action == "extend":
        extra = int(request.POST.get("seconds", 15))
        res = extend_question_timer(session.id, extra_seconds=extra)
    elif action == "reveal":
        res = reveal_current_answer(session.id)
    elif action == "toggle_auto":
        session.auto_advance = not session.auto_advance
        session.save(update_fields=["auto_advance"])
        broadcast_to_group(
            host_group(session.id),
            "host_event",
            {"event": "host_auto_advance_toggled", "auto_advance": session.auto_advance},
        )
        res = {"ok": True, "auto_advance": session.auto_advance}
    elif action == "end":
        res = end_session(session.id)
    elif action == "reset":
        res = reset_session(session.id)
    elif action == "kick":
        pid = request.POST.get("participant_id")
        if pid:
            res = kick_participant(session.id, int(pid))

    log_audit(request.user, f"HOST_ACTION_{action.upper()}", target=session, ip_address=get_client_ip(request))

    if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.accepts("application/json") and not request.headers.get("HX-Request"):
        return JsonResponse(res)

    return redirect("live_sessions:host_control", session_id=session.id)


@login_required
def timed_quiz_play_view(request, quiz_id):
    import json
    quiz = get_object_or_404(Quiz.objects.select_related("category"), pk=quiz_id, is_active=True)
    if quiz.status in (Quiz.Status.DRAFT, Quiz.Status.ARCHIVED):
        messages.error(request, "This quiz is not currently active.")
        return redirect("quizzes:catalog")

    session = get_or_create_timed_session(quiz)
    sp = SessionParticipant.objects.filter(session=session, user=request.user).first()
    initial_state = None
    if sp and (sp.current_question_index >= 0 or sp.completed_at is not None):
        session, sp = start_or_resume_timed_attempt(quiz, request.user)
        initial_state = build_timed_state_payload(session, sp)

    return render(
        request,
        "live_sessions/timed_challenge.html",
        {
            "quiz": quiz,
            "session": session,
            "initial_state_json": json.dumps(initial_state),
            "question_count": len(session.question_order_ids or []),
            "time_per_question": quiz.quiz_questions.first().time_limit_seconds if quiz.quiz_questions.exists() else 20,
        },
    )


@login_required
@require_POST
def timed_quiz_start_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id, is_active=True)
    if quiz.status in (Quiz.Status.DRAFT, Quiz.Status.ARCHIVED):
        return JsonResponse({"ok": False, "message": "This quiz is currently disabled."}, status=403)
    try:
        session, sp = start_or_resume_timed_attempt(quiz, request.user)
        return JsonResponse({"ok": True, **build_timed_state_payload(session, sp)})
    except ValueError as exc:
        return JsonResponse({"ok": False, "message": str(exc)}, status=400)


@login_required
@require_POST
def timed_quiz_submit_view(request, quiz_id):
    import json
    quiz = get_object_or_404(Quiz, pk=quiz_id, is_active=True)
    try:
        body = json.loads(request.body.decode("utf-8")) if request.body else request.POST
    except Exception:
        body = request.POST

    q_id = body.get("question_id")
    selected_ids = body.get("selected_option_ids", [])
    if isinstance(selected_ids, str):
        selected_ids = [x for x in selected_ids.split(",") if x]
    text_ans = body.get("text_answer", "")

    res = submit_timed_answer(quiz, request.user, q_id, selected_option_ids=selected_ids, text_answer=text_ans)
    return JsonResponse(res, status=200 if res.get("ok") else 400)


@login_required
@require_POST
def timed_quiz_advance_view(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id, is_active=True)
    res = advance_timed_on_timeout(quiz, request.user)
    return JsonResponse(res)
