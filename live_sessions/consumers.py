import json
import logging
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.db.models import F
from django.utils import timezone

from core.permissions import can_manage_quiz
from leaderboard.services import get_live_leaderboard_rows
from .models import QuizSession, SessionConnectionEvent, SessionParticipant
from .redis_state import (
    get_answer_metrics,
    get_online_count,
    mark_user_offline,
    mark_user_online,
    should_broadcast_throttled,
)
from .services import (
    build_reveal_payload,
    build_sanitized_question_payload,
    end_session,
    extend_question_timer,
    get_participant_sync_payload,
    host_group,
    kick_participant,
    pause_session,
    personalize_question_payload,
    reset_session,
    resume_session,
    reveal_current_answer,
    session_group,
    start_or_advance_session,
    submit_participant_answer,
    user_group,
)

logger = logging.getLogger(__name__)


class LiveQuizConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.user = self.scope.get("user")
        self.session_id = str(self.scope["url_route"]["kwargs"]["session_id"])

        if not self.user or not self.user.is_authenticated:
            await self.close(code=4001)
            return

        auth_info = await self._authorize_and_mark_connected()
        if not auth_info["allowed"]:
            await self.close(code=4003)
            return

        self.participant_id = auth_info["participant_id"]
        self.randomize_options = auth_info["randomize_options"]
        self.session_grp = session_group(self.session_id)
        self.user_grp = user_group(self.session_id, self.user.id)

        # If prevent_multiple_active_sessions is enabled and an old channel was active, kick old channel cleanly
        if auth_info.get("previous_channel"):
            try:
                await self.channel_layer.send(
                    auth_info["previous_channel"],
                    {
                        "type": "force_disconnect",
                        "reason": "Connected from a newer session tab.",
                    },
                )
            except Exception:
                pass

        await self.channel_layer.group_add(self.session_grp, self.channel_name)
        await self.channel_layer.group_add(self.user_grp, self.channel_name)
        await self.accept()

        online_count = await database_sync_to_async(mark_user_online)(self.session_id, self.user.id)

        # Send immediate full state sync to this participant
        sync_payload = await self._get_sync_payload()
        sync_payload["online_count"] = online_count
        await self.send(text_data=json.dumps(sync_payload))

        # Notify room / host of live count (throttled to prevent broadcast storms at 500 concurrent joins)
        if await database_sync_to_async(should_broadcast_throttled)(self.session_id, "online_count", 1):
            await self.channel_layer.group_send(
                self.session_grp,
                {
                    "type": "quiz_event",
                    "payload": {"event": "participant_count", "online_count": online_count},
                },
            )
            await self.channel_layer.group_send(
                host_group(self.session_id),
                {
                    "type": "host_event",
                    "payload": {
                        "event": "host_participant_joined",
                        "online_count": online_count,
                        "user_name": self.user.full_name,
                    },
                },
            )

    async def disconnect(self, close_code):
        if not hasattr(self, "participant_id"):
            return
        await self._mark_disconnected()
        online_count = await database_sync_to_async(mark_user_offline)(self.session_id, self.user.id)
        await self.channel_layer.group_discard(self.session_grp, self.channel_name)
        await self.channel_layer.group_discard(self.user_grp, self.channel_name)

        if await database_sync_to_async(should_broadcast_throttled)(self.session_id, "online_count", 1):
            await self.channel_layer.group_send(
                self.session_grp,
                {
                    "type": "quiz_event",
                    "payload": {"event": "participant_count", "online_count": online_count},
                },
            )

    async def receive(self, text_data=None, bytes_data=None):
        if not text_data:
            return
        try:
            data = json.loads(text_data)
        except json.JSONDecodeError:
            return

        action = data.get("action")
        if action == "ping":
            await self.send(
                text_data=json.dumps(
                    {
                        "event": "pong",
                        "client_ts": data.get("client_ts"),
                        "server_time_ms": int(timezone.now().timestamp() * 1000),
                    }
                )
            )
        elif action == "submit_answer":
            result = await database_sync_to_async(submit_participant_answer)(
                session_id=self.session_id,
                user_id=self.user.id,
                question_id=data.get("question_id"),
                selected_option_ids=data.get("selected_option_ids", []),
                text_answer=data.get("text_answer", ""),
            )
            await self.send(text_data=json.dumps({"event": "answer_ack", **result}))
        elif action == "tab_visibility":
            if data.get("hidden"):
                await self._record_tab_hidden()

    async def quiz_event(self, event):
        payload = dict(event["payload"])
        if payload.get("event") == "question_start" and payload.get("question"):
            randomize = payload.pop("randomize_options", self.randomize_options)
            payload["question"] = personalize_question_payload(
                payload["question"], randomize, self.session_id, self.user.id
            )
        if "state" in payload and isinstance(payload["state"], dict):
            payload["state"] = dict(payload["state"])
            payload["state"]["server_time_ms"] = int(timezone.now().timestamp() * 1000)
        await self.send(text_data=json.dumps(payload))

    async def force_disconnect(self, event):
        await self.send(
            text_data=json.dumps(
                {
                    "event": "kicked",
                    "reason": event.get("reason", "Disconnected by host."),
                }
            )
        )
        await self.close(code=4003)

    @database_sync_to_async
    def _authorize_and_mark_connected(self):
        from core.models import PlatformSettings

        if not self.user.is_superuser and not self.user.is_email_verified:
            if PlatformSettings.get_solo().require_email_verification:
                return {"allowed": False}
        session = QuizSession.objects.select_related("quiz").filter(pk=self.session_id).first()
        if not session or session.status == QuizSession.Status.CANCELLED:
            return {"allowed": False}
        sp = SessionParticipant.objects.filter(session=session, user=self.user).first()
        if not sp or sp.is_removed:
            return {"allowed": False}

        prev_channel = None
        if session.quiz.prevent_multiple_active_sessions and sp.is_connected and sp.active_channel_name:
            if sp.active_channel_name != self.channel_name:
                prev_channel = sp.active_channel_name

        ev_type = (
            SessionConnectionEvent.EventType.RECONNECTED
            if sp.connection_events_count > 0
            else SessionConnectionEvent.EventType.CONNECTED
        )
        sp.is_connected = True
        sp.active_channel_name = self.channel_name
        sp.connection_events_count = F("connection_events_count") + 1
        sp.save(update_fields=["is_connected", "active_channel_name", "connection_events_count"])
        SessionConnectionEvent.objects.create(session_participant=sp, event_type=ev_type)

        return {
            "allowed": True,
            "participant_id": sp.id,
            "randomize_options": session.quiz.randomize_options,
            "previous_channel": prev_channel,
        }

    @database_sync_to_async
    def _mark_disconnected(self):
        sp = SessionParticipant.objects.filter(pk=self.participant_id).first()
        if sp:
            if sp.active_channel_name == self.channel_name:
                sp.is_connected = False
                sp.active_channel_name = ""
                sp.save(update_fields=["is_connected", "active_channel_name"])
            SessionConnectionEvent.objects.create(
                session_participant=sp,
                event_type=SessionConnectionEvent.EventType.DISCONNECTED,
            )

    @database_sync_to_async
    def _record_tab_hidden(self):
        sp = SessionParticipant.objects.filter(pk=self.participant_id).first()
        if sp:
            sp.tab_switch_count = F("tab_switch_count") + 1
            sp.save(update_fields=["tab_switch_count"])
            SessionConnectionEvent.objects.create(
                session_participant=sp,
                event_type=SessionConnectionEvent.EventType.TAB_HIDDEN,
            )

    @database_sync_to_async
    def _get_sync_payload(self):
        session = QuizSession.objects.select_related("quiz").get(pk=self.session_id)
        return get_participant_sync_payload(session, self.user.id)


class HostControlConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.user = self.scope.get("user")
        self.session_id = str(self.scope["url_route"]["kwargs"]["session_id"])

        if not self.user or not self.user.is_authenticated:
            await self.close(code=4001)
            return

        allowed = await self._authorize_host()
        if not allowed:
            await self.close(code=4003)
            return

        self.host_grp = host_group(self.session_id)
        self.session_grp = session_group(self.session_id)
        await self.channel_layer.group_add(self.host_grp, self.channel_name)
        await self.channel_layer.group_add(self.session_grp, self.channel_name)
        await self.accept()

        snapshot = await self._get_host_snapshot()
        await self.send(text_data=json.dumps(snapshot))

    async def disconnect(self, close_code):
        if hasattr(self, "host_grp"):
            await self.channel_layer.group_discard(self.host_grp, self.channel_name)
            await self.channel_layer.group_discard(self.session_grp, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        if not text_data:
            return
        try:
            data = json.loads(text_data)
        except json.JSONDecodeError:
            return

        cmd = data.get("command")
        if cmd in ("start", "next", "skip"):
            await database_sync_to_async(start_or_advance_session)(self.session_id)
        elif cmd == "pause":
            await database_sync_to_async(pause_session)(self.session_id)
        elif cmd == "resume":
            await database_sync_to_async(resume_session)(self.session_id)
        elif cmd == "extend":
            extra = int(data.get("seconds", 15))
            await database_sync_to_async(extend_question_timer)(self.session_id, extra)
        elif cmd == "reveal":
            await database_sync_to_async(reveal_current_answer)(self.session_id)
        elif cmd == "end":
            await database_sync_to_async(end_session)(self.session_id)
        elif cmd == "reset":
            await database_sync_to_async(reset_session)(self.session_id)
        elif cmd == "kick" and data.get("participant_id"):
            await database_sync_to_async(kick_participant)(self.session_id, int(data["participant_id"]))
        elif cmd == "refresh":
            snapshot = await self._get_host_snapshot()
            await self.send(text_data=json.dumps(snapshot))

    async def host_event(self, event):
        payload = dict(event["payload"])
        if "state" in payload and isinstance(payload["state"], dict):
            payload["state"] = dict(payload["state"])
            payload["state"]["server_time_ms"] = int(timezone.now().timestamp() * 1000)
        await self.send(text_data=json.dumps(payload))

    async def quiz_event(self, event):
        # Forward general session events (e.g. participant_count) to host UI
        payload = dict(event["payload"])
        if payload.get("event") in ("participant_count", "question_timeout"):
            await self.send(text_data=json.dumps(payload))

    @database_sync_to_async
    def _authorize_host(self) -> bool:
        session = QuizSession.objects.select_related("quiz").filter(pk=self.session_id).first()
        if not session:
            return False
        return can_manage_quiz(self.user, session.quiz)

    @database_sync_to_async
    def _get_host_snapshot(self) -> dict:
        session = QuizSession.objects.select_related("quiz").get(pk=self.session_id)
        q = session.get_current_question()
        q_payload = (
            build_sanitized_question_payload(q, session.current_question_index, session.total_questions_count)
            if q
            else None
        )
        reveal = build_reveal_payload(q) if q else None
        answered_count, dist = get_answer_metrics(session.id, q.id) if q else (0, {})
        total_joined = SessionParticipant.objects.filter(session=session, is_removed=False).count()
        online_count = get_online_count(session.id)
        leaderboard = get_live_leaderboard_rows(session, limit=25)

        return {
            "event": "host_snapshot",
            "state": {
                "status": session.status,
                "current_index": session.current_question_index,
                "total_questions": session.total_questions_count,
                "started_at_ms": int(session.current_question_started_at.timestamp() * 1000)
                if session.current_question_started_at
                else None,
                "deadline_at_ms": int(session.current_question_deadline_at.timestamp() * 1000)
                if session.current_question_deadline_at
                else None,
                "paused_remaining_seconds": session.paused_remaining_seconds,
                "is_answer_revealed": session.is_answer_revealed,
                "auto_advance": session.auto_advance,
                "server_time_ms": int(timezone.now().timestamp() * 1000),
            },
            "question": q_payload,
            "reveal": reveal,
            "answered_count": answered_count,
            "distribution": dist,
            "total_joined": total_joined,
            "online_count": online_count,
            "leaderboard": leaderboard,
        }
