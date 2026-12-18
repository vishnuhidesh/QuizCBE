"""
Locust Load Testing Script for QuizPulse (200 / 300 / 500+ Concurrent Participants)

Simulates realistic competitive quiz behavior:
  1. Logs in a unique participant account from the 500-user benchmark pool.
  2. Joins the target live QuizSession via HTTP.
  3. Connects a persistent WebSocket to /ws/session/<session_id>/live/.
  4. Receives state_sync / question_start and submits an answer over WebSocket.
  5. Polls dashboard/leaderboard pages at realistic intervals.
"""
import itertools
import json
import os
import random
import threading
import time

from locust import HttpUser, between, events, task
import websocket


TARGET_SESSION_ID = os.environ.get("LOAD_TEST_SESSION_ID", "")
TARGET_JOIN_CODE = os.environ.get("LOAD_TEST_JOIN_CODE", "LOAD500")
_user_counter = itertools.count(1)


class QuizParticipantUser(HttpUser):
    wait_time = between(1.5, 4.0)
    ws = None
    ws_thread = None
    stop_ws = False
    answered_questions = None
    session_id = ""

    def on_start(self):
        self.answered_questions = set()
        idx = ((next(_user_counter) - 1) % 500) + 1
        self.email = f"load_{idx:04d}@quizpulse.local"
        self.password = "LoadTest!2026Pass"

        # 1. Fetch login page for CSRF token
        r = self.client.get("/accounts/login/", name="/accounts/login [GET]")
        csrf_token = r.cookies.get("csrftoken", "")

        # 2. Authenticate
        self.client.post(
            "/accounts/login/",
            data={"email": self.email, "password": self.password},
            headers={"X-CSRFToken": csrf_token, "Referer": f"{self.host}/accounts/login/"},
            name="/accounts/login [POST]",
            allow_redirects=True,
        )

        # 3. Join live session
        csrf_token = self.client.cookies.get("csrftoken", csrf_token)
        if TARGET_SESSION_ID:
            self.client.get(
                f"/live/session/{TARGET_SESSION_ID}/join/",
                name="/live/session/join",
                allow_redirects=True,
            )
            self.session_id = TARGET_SESSION_ID
        else:
            join_resp = self.client.post(
                "/quizzes/join-code/",
                data={"join_code": TARGET_JOIN_CODE},
                headers={"X-CSRFToken": csrf_token, "Referer": f"{self.host}/dashboard/"},
                name="/quizzes/join-code",
                allow_redirects=True,
            )
            parts = join_resp.url.strip("/").split("/")
            self.session_id = parts[-2] if len(parts) >= 2 and parts[-1] == "play" else ""

        if self.session_id:
            self._start_websocket()

    def _start_websocket(self):
        ws_host = self.host.replace("https://", "wss://").replace("http://", "ws://")
        ws_url = f"{ws_host}/ws/session/{self.session_id}/live/"
        cookie_str = "; ".join([f"{k}={v}" for k, v in self.client.cookies.items()])

        def run_ws():
            start_t = time.perf_counter()
            try:
                self.ws = websocket.create_connection(
                    ws_url,
                    origin=self.host,
                    header=[f"Cookie: {cookie_str}"],
                    timeout=15,
                )
                events.request.fire(
                    request_type="WS",
                    name="ws_connect",
                    response_time=(time.perf_counter() - start_t) * 1000,
                    response_length=0,
                    exception=None,
                )
            except Exception as exc:
                events.request.fire(
                    request_type="WS",
                    name="ws_connect",
                    response_time=(time.perf_counter() - start_t) * 1000,
                    response_length=0,
                    exception=exc,
                )
                return

            while not self.stop_ws:
                try:
                    self.ws.settimeout(5.0)
                    msg = self.ws.recv()
                    if not msg:
                        continue
                    data = json.loads(msg)
                    ev = data.get("event")
                    if ev in ("state_sync", "question_start") and data.get("question"):
                        q = data["question"]
                        qid = q["id"]
                        if qid not in self.answered_questions and data.get("state", {}).get("status") == "ACTIVE":
                            self.answered_questions.add(qid)
                            time.sleep(random.uniform(0.1, 0.8))
                            opts = q.get("options") or []
                            payload = {
                                "action": "submit_answer",
                                "question_id": qid,
                                "selected_option_ids": [opts[0]["id"]] if opts else [],
                                "text_answer": "42" if not opts else "",
                            }
                            t0 = time.perf_counter()
                            self.ws.send(json.dumps(payload))
                            self._pending_ack_t0 = t0
                    elif ev == "answer_ack":
                        t0 = getattr(self, "_pending_ack_t0", None)
                        rt_ms = (time.perf_counter() - t0) * 1000 if t0 else 5.0
                        exc = None if data.get("ok") or data.get("code") == "DUPLICATE" else RuntimeError(data.get("message", "ack_error"))
                        events.request.fire(
                            request_type="WS",
                            name="ws_submit_answer_ack",
                            response_time=rt_ms,
                            response_length=len(msg),
                            exception=exc,
                        )
                except websocket.WebSocketTimeoutException:
                    try:
                        self.ws.send(json.dumps({"action": "ping", "client_ts": int(time.time() * 1000)}))
                    except Exception:
                        break
                except Exception:
                    break

        self.stop_ws = False
        self.ws_thread = threading.Thread(target=run_ws, daemon=True)
        self.ws_thread.start()

    @task(2)
    def view_dashboard(self):
        self.client.get("/dashboard/", name="/dashboard/")

    @task(1)
    def view_leaderboard(self):
        if self.session_id:
            self.client.get(f"/leaderboard/session/{self.session_id}/", name="/leaderboard/session/")

    def on_stop(self):
        self.stop_ws = True
        if self.ws:
            try:
                self.ws.close()
            except Exception:
                pass
