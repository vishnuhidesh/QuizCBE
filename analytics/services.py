import csv
import io
from datetime import timedelta

from django.db.models import Avg, Count, Max, Min, Q
from django.db.models.functions import TruncDate
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from accounts.models import User
from leaderboard.models import LeaderboardEntry
from live_sessions.models import ParticipantAnswer, QuizAttempt, QuizSession, SelfPacedAnswer, SessionParticipant
from quizzes.models import Quiz


def get_admin_overview_stats() -> dict:
    now = timezone.now()
    avg_agg = SessionParticipant.objects.filter(
        is_removed=False, session__status=QuizSession.Status.COMPLETED
    ).aggregate(avg=Avg("score"))

    return {
        "total_users": User.objects.count(),
        "active_users": User.objects.filter(is_active=True).count(),
        "total_quizzes": Quiz.objects.count(),
        "upcoming_quizzes": Quiz.objects.filter(
            is_active=True, scheduled_start_time__gte=now, status__in=["PUBLISHED", "SCHEDULED"]
        ).count(),
        "completed_sessions": QuizSession.objects.filter(status=QuizSession.Status.COMPLETED).count(),
        "live_sessions": QuizSession.objects.filter(
            status__in=[QuizSession.Status.WAITING, QuizSession.Status.ACTIVE, QuizSession.Status.PAUSED]
        ).count(),
        "total_participations": SessionParticipant.objects.filter(is_removed=False).count(),
        "average_score": round(float(avg_agg["avg"] or 0), 2),
    }


def get_admin_charts_data() -> dict:
    today = timezone.now().date()
    start_date = today - timedelta(days=13)
    date_labels = [(start_date + timedelta(days=i)).strftime("%b %d") for i in range(14)]
    date_keys = [(start_date + timedelta(days=i)) for i in range(14)]

    # 1. Registrations over time
    reg_qs = (
        User.objects.filter(date_joined__date__gte=start_date)
        .annotate(day=TruncDate("date_joined"))
        .values("day")
        .annotate(cnt=Count("id"))
    )
    reg_map = {r["day"]: r["cnt"] for r in reg_qs}
    reg_series = [reg_map.get(d, 0) for d in date_keys]

    # 2. Participation trends over time
    part_qs = (
        SessionParticipant.objects.filter(joined_at__date__gte=start_date)
        .annotate(day=TruncDate("joined_at"))
        .values("day")
        .annotate(cnt=Count("id"))
    )
    part_map = {r["day"]: r["cnt"] for r in part_qs}
    part_series = [part_map.get(d, 0) for d in date_keys]

    # 3. Most popular quizzes & performance
    pop_quizzes = (
        Quiz.objects.annotate(
            part_count=Count("sessions__participants", filter=Q(sessions__participants__is_removed=False)),
            avg_score=Avg("sessions__participants__score"),
        )
        .order_by("-part_count")[:6]
    )
    popular_labels = [q.title[:22] for q in pop_quizzes]
    popular_counts = [q.part_count for q in pop_quizzes]
    popular_avg_scores = [round(float(q.avg_score or 0), 1) for q in pop_quizzes]

    # 4. Score distribution buckets
    scores = list(
        SessionParticipant.objects.filter(
            is_removed=False, session__status=QuizSession.Status.COMPLETED
        ).values_list("score", flat=True)[:1000]
    )
    buckets = {"0-20": 0, "21-40": 0, "41-60": 0, "61-80": 0, "81+": 0}
    for s in scores:
        val = float(s)
        if val <= 20:
            buckets["0-20"] += 1
        elif val <= 40:
            buckets["21-40"] += 1
        elif val <= 60:
            buckets["41-60"] += 1
        elif val <= 80:
            buckets["61-80"] += 1
        else:
            buckets["81+"] += 1

    # 5. Top places / activity
    top_places = list(
        User.objects.values("place")
        .annotate(cnt=Count("id"))
        .order_by("-cnt")[:6]
    )

    return {
        "date_labels": date_labels,
        "registrations": reg_series,
        "participations": part_series,
        "popular_labels": popular_labels,
        "popular_counts": popular_counts,
        "popular_avg_scores": popular_avg_scores,
        "score_bucket_labels": list(buckets.keys()),
        "score_bucket_counts": list(buckets.values()),
        "place_labels": [p["place"] or "Unknown" for p in top_places],
        "place_counts": [p["cnt"] for p in top_places],
    }


def build_session_report_data(session: QuizSession) -> dict:
    participants = SessionParticipant.objects.filter(session=session, is_removed=False).select_related("user")
    total_participants = participants.count()
    completed_attempts = participants.filter(completed_at__isnull=False).count()
    agg = participants.aggregate(
        avg_score=Avg("score"),
        high_score=Max("score"),
        low_score=Min("score"),
        avg_time_ms=Avg("total_response_time_ms"),
    )
    completion_rate = round((completed_attempts / total_participants) * 100, 1) if total_participants else 0

    question_stats = []
    q_ids = session.question_order_ids or []
    questions = {q.id: q for q in session.quiz.quiz_questions.prefetch_related("options").all()}
    for idx, qid in enumerate(q_ids, start=1):
        q = questions.get(qid)
        if not q:
            continue
        ans_qs = ParticipantAnswer.objects.filter(session_participant__session=session, question=q)
        total_ans = ans_qs.count()
        correct_ans = ans_qs.filter(is_correct=True).count()
        avg_resp = ans_qs.aggregate(avg_t=Avg("response_time_ms"))["avg_t"] or 0
        accuracy = round((correct_ans / total_ans) * 100, 1) if total_ans else 0

        # Answer distribution per option
        opt_dist = {}
        for opt in q.options.all():
            opt_dist[opt.id] = {"text": opt.text, "is_correct": opt.is_correct, "count": 0}
        for pa in ans_qs.only("selected_option_ids"):
            for oid in pa.selected_option_ids or []:
                if oid in opt_dist:
                    opt_dist[oid]["count"] += 1

        question_stats.append(
            {
                "number": idx,
                "question": q,
                "total_answers": total_ans,
                "correct_answers": correct_ans,
                "accuracy": accuracy,
                "avg_response_sec": round(avg_resp / 1000.0, 2),
                "option_distribution": list(opt_dist.values()),
            }
        )

    return {
        "total_participants": total_participants,
        "completed_attempts": completed_attempts,
        "completion_rate": completion_rate,
        "average_score": round(float(agg["avg_score"] or 0), 2),
        "highest_score": round(float(agg["high_score"] or 0), 2),
        "lowest_score": round(float(agg["low_score"] or 0), 2),
        "avg_response_sec": round((agg["avg_time_ms"] or 0) / 1000.0, 2),
        "question_stats": question_stats,
    }


def export_session_csv(session: QuizSession) -> HttpResponse:
    entries = (
        SessionParticipant.objects.filter(session=session, is_removed=False)
        .select_related("user")
        .order_by("-score", "total_response_time_ms", "joined_at")
    )
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="results_{session.session_code}.csv"'
    writer = csv.writer(resp)
    writer.writerow(["Rank", "Name", "Email", "Phone", "Place", "Score", "Correct", "Incorrect", "Unanswered", "Total Time (s)"])
    for idx, sp in enumerate(entries, start=1):
        writer.writerow([
            idx,
            sp.user.full_name,
            sp.user.email,
            sp.user.phone_number,
            sp.user.place,
            float(sp.score),
            sp.correct_count,
            sp.incorrect_count,
            sp.unanswered_count,
            round(sp.total_response_time_ms / 1000.0, 2),
        ])
    return resp


def export_session_xlsx(session: QuizSession) -> HttpResponse:
    entries = (
        SessionParticipant.objects.filter(session=session, is_removed=False)
        .select_related("user")
        .order_by("-score", "total_response_time_ms", "joined_at")
    )
    wb = Workbook()
    ws = wb.active
    ws.title = f"Session {session.session_code}"
    ws.append(["Rank", "Name", "Email", "Phone", "Place", "Score", "Correct", "Incorrect", "Unanswered", "Total Time (s)"])
    for idx, sp in enumerate(entries, start=1):
        ws.append([
            idx,
            sp.user.full_name,
            sp.user.email,
            sp.user.phone_number,
            sp.user.place,
            float(sp.score),
            sp.correct_count,
            sp.incorrect_count,
            sp.unanswered_count,
            round(sp.total_response_time_ms / 1000.0, 2),
        ])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="results_{session.session_code}.xlsx"'
    return resp


def export_session_pdf(session: QuizSession) -> HttpResponse:
    report = build_session_report_data(session)
    entries = (
        SessionParticipant.objects.filter(session=session, is_removed=False)
        .select_related("user")
        .order_by("-score", "total_response_time_ms", "joined_at")[:200]
    )

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, title=f"Quiz Report - {session.quiz.title}")
    styles = getSampleStyleSheet()
    elements = []

    elements.append(Paragraph(f"<b>Offenso QuizPulse Official Result Report</b>", styles["Title"]))
    elements.append(Paragraph(f"Quiz: {session.quiz.title} (Session Code: {session.session_code})", styles["Heading3"]))
    elements.append(
        Paragraph(
            f"Participants: {report['total_participants']} | Avg Score: {report['average_score']} | "
            f"High Score: {report['highest_score']} | Completion Rate: {report['completion_rate']}%",
            styles["Normal"],
        )
    )
    elements.append(Spacer(1, 14))

    table_data = [["Rank", "Participant", "Place", "Score", "Correct", "Time (s)"]]
    for idx, sp in enumerate(entries, start=1):
        table_data.append([
            str(idx),
            sp.user.full_name,
            sp.user.place,
            f"{sp.score}",
            str(sp.correct_count),
            f"{round(sp.total_response_time_ms / 1000.0, 2)}s",
        ])

    tbl = Table(table_data, repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111820")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#B6FF00")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CCCCCC")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F7FA")]),
            ]
        )
    )
    elements.append(tbl)
    doc.build(elements)

    buf.seek(0)
    resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="report_{session.session_code}.pdf"'
    return resp


def build_self_paced_report_data(quiz: Quiz) -> dict:
    attempts = list(
        QuizAttempt.objects.filter(quiz=quiz, session__isnull=True)
        .select_related("user")
        .order_by("-score", "time_taken_seconds", "-started_at")
    )
    completed = [a for a in attempts if a.status == QuizAttempt.Status.COMPLETED]
    in_progress = [a for a in attempts if a.status == QuizAttempt.Status.IN_PROGRESS]

    total_attempts = len(attempts)
    completed_count = len(completed)
    completion_rate = round((completed_count / total_attempts) * 100, 1) if total_attempts else 0.0

    scores = [float(a.score) for a in completed]
    times = [a.time_taken_seconds for a in completed]
    avg_score = round(sum(scores) / len(scores), 2) if scores else 0.0
    high_score = round(max(scores), 2) if scores else 0.0
    low_score = round(min(scores), 2) if scores else 0.0
    avg_time_sec = round(sum(times) / len(times), 1) if times else 0.0
    pass_count = sum(1 for a in completed if a.passed)

    completed_ids = [a.id for a in completed]
    answers_by_q = {}
    if completed_ids:
        for ans in SelfPacedAnswer.objects.filter(attempt_id__in=completed_ids, is_answered=True):
            answers_by_q.setdefault(ans.question_id, []).append(ans)

    question_stats = []
    for idx, q in enumerate(quiz.quiz_questions.prefetch_related("options", "category").order_by("order", "id"), start=1):
        ans_list = answers_by_q.get(q.id, [])
        total_ans = len(ans_list)
        correct_ans = sum(1 for a in ans_list if a.is_correct)
        accuracy = round((correct_ans / completed_count) * 100, 1) if completed_count else 0.0
        question_stats.append(
            {
                "number": idx,
                "question": q,
                "category": q.category.name if q.category else "General",
                "total_answers": total_ans,
                "correct_answers": correct_ans,
                "accuracy": accuracy,
            }
        )

    return {
        "attempts": attempts,
        "total_attempts": total_attempts,
        "completed_count": completed_count,
        "in_progress_count": len(in_progress),
        "completion_rate": completion_rate,
        "average_score": avg_score,
        "highest_score": high_score,
        "lowest_score": low_score,
        "avg_time_sec": avg_time_sec,
        "pass_count": pass_count,
        "question_stats": question_stats,
    }


def export_self_paced_csv(quiz: Quiz) -> HttpResponse:
    attempts = (
        QuizAttempt.objects.filter(quiz=quiz, session__isnull=True)
        .select_related("user")
        .order_by("-score", "time_taken_seconds", "-started_at")
    )
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="self_paced_{quiz.join_code}.csv"'
    writer = csv.writer(resp)
    writer.writerow([
        "Attempt #",
        "Participant Name",
        "Email",
        "Phone",
        "Place",
        "Status",
        "Score",
        "Max Score",
        "Correct",
        "Incorrect",
        "Unanswered",
        "Time Taken (s)",
        "Auto-Submitted",
        "Started At (UTC)",
        "Submitted At (UTC)",
    ])
    for att in attempts:
        writer.writerow([
            att.attempt_number,
            att.user.full_name,
            att.user.email,
            att.user.phone_number,
            att.user.place,
            att.get_status_display(),
            float(att.score),
            float(att.max_possible_score),
            att.correct_count,
            att.incorrect_count,
            att.unanswered_count,
            att.time_taken_seconds,
            "Yes" if att.is_auto_submitted else "No",
            att.started_at.strftime("%Y-%m-%d %H:%M:%S") if att.started_at else "",
            att.completed_at.strftime("%Y-%m-%d %H:%M:%S") if att.completed_at else "",
        ])
    return resp


def export_self_paced_xlsx(quiz: Quiz) -> HttpResponse:
    attempts = (
        QuizAttempt.objects.filter(quiz=quiz, session__isnull=True)
        .select_related("user")
        .order_by("-score", "time_taken_seconds", "-started_at")
    )
    wb = Workbook()
    ws = wb.active
    ws.title = f"SelfPaced {quiz.join_code}"[:31]
    ws.append([
        "Attempt #",
        "Participant Name",
        "Email",
        "Phone",
        "Place",
        "Status",
        "Score",
        "Max Score",
        "Correct",
        "Incorrect",
        "Unanswered",
        "Time Taken (s)",
        "Auto-Submitted",
        "Started At (UTC)",
        "Submitted At (UTC)",
    ])
    for att in attempts:
        ws.append([
            att.attempt_number,
            att.user.full_name,
            att.user.email,
            att.user.phone_number,
            att.user.place,
            att.get_status_display(),
            float(att.score),
            float(att.max_possible_score),
            att.correct_count,
            att.incorrect_count,
            att.unanswered_count,
            att.time_taken_seconds,
            "Yes" if att.is_auto_submitted else "No",
            att.started_at.strftime("%Y-%m-%d %H:%M:%S") if att.started_at else "",
            att.completed_at.strftime("%Y-%m-%d %H:%M:%S") if att.completed_at else "",
        ])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="self_paced_{quiz.join_code}.xlsx"'
    return resp
