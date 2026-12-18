function liveQuizArena(config) {
  return {
    sessionId: config.sessionId,
    leaderboardUrl: config.leaderboardUrl,
    ws: null,
    connStatus: "connecting", // connecting | connected | reconnecting | kicked
    reconnectAttempts: 0,
    status: "WAITING", // WAITING | ACTIVE | PAUSED | COMPLETED
    onlineCount: 0,
    question: null,
    reveal: null,
    leaderboard: [],
    selectedOptionIds: [],
    textAnswer: "",
    submitted: false,
    allowAnswerChange: false,
    ackMessage: "",
    errorMessage: "",
    kickedReason: "",

    // Server-authoritative timer state
    serverOffsetMs: 0,
    deadlineAtMs: null,
    startedAtMs: null,
    remainingSec: 0,
    timerPct: 100,
    timerInterval: null,
    heartbeatInterval: null,

    init() {
      this.connect();
      this.timerInterval = setInterval(() => this.tickTimer(), 200);
      this.heartbeatInterval = setInterval(() => this.sendPing(), 15000);

      document.addEventListener("visibilitychange", () => {
        if (document.hidden && this.status === "ACTIVE") {
          this.sendJson({ action: "tab_visibility", hidden: true });
        }
      });
    },

    connect() {
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const url = `${proto}://${window.location.host}/ws/session/${this.sessionId}/live/`;
      this.connStatus = this.reconnectAttempts > 0 ? "reconnecting" : "connecting";

      this.ws = new WebSocket(url);

      this.ws.onopen = () => {
        this.connStatus = "connected";
        this.reconnectAttempts = 0;
        this.sendPing();
      };

      this.ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        this.handleEvent(data);
      };

      this.ws.onclose = (event) => {
        if (this.connStatus === "kicked" || event.code === 4003 || this.status === "COMPLETED") {
          return;
        }
        this.connStatus = "reconnecting";
        const delay = Math.min(10000, 1000 * Math.pow(1.6, this.reconnectAttempts));
        this.reconnectAttempts += 1;
        setTimeout(() => this.connect(), delay);
      };
    },

    sendJson(obj) {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify(obj));
      }
    },

    sendPing() {
      this.sendJson({ action: "ping", client_ts: Date.now() });
    },

    handleEvent(data) {
      const ev = data.event;
      if (ev === "pong") {
        if (data.server_time_ms) {
          this.serverOffsetMs = data.server_time_ms - Date.now();
        }
        return;
      }

      if (data.state) {
        this.applyState(data.state);
      }
      if (typeof data.online_count === "number") {
        this.onlineCount = data.online_count;
      }

      if (ev === "state_sync") {
        this.question = data.question || null;
        this.reveal = data.reveal || null;
        this.leaderboard = data.leaderboard || [];
        if (data.already_submitted) {
          this.submitted = true;
          this.selectedOptionIds = data.already_submitted.selected_option_ids || [];
          this.textAnswer = data.already_submitted.text_answer || "";
          this.ackMessage = "Answer recorded. Waiting for next stage.";
        } else {
          this.resetAnswerInputs();
        }
      } else if (ev === "question_start") {
        this.question = data.question;
        this.reveal = null;
        this.resetAnswerInputs();
      } else if (ev === "participant_count") {
        this.onlineCount = data.online_count;
      } else if (ev === "answer_ack") {
        if (data.ok) {
          this.submitted = true;
          this.ackMessage = data.message || "Answer locked in!";
          this.errorMessage = "";
        } else {
          this.errorMessage = data.message || "Could not record answer.";
          if (data.code === "DUPLICATE" || data.code === "EXPIRED") {
            this.submitted = true;
          }
        }
      } else if (ev === "question_timeout") {
        this.remainingSec = 0;
        this.timerPct = 0;
      } else if (ev === "answer_revealed") {
        this.reveal = data.reveal || null;
        if (data.leaderboard) {
          this.leaderboard = data.leaderboard;
        }
      } else if (ev === "quiz_completed") {
        this.status = "COMPLETED";
        this.leaderboard = data.leaderboard || [];
      } else if (ev === "session_reset") {
        this.status = "WAITING";
        this.question = null;
        this.reveal = null;
        this.leaderboard = [];
        this.resetAnswerInputs();
      } else if (ev === "kicked") {
        this.connStatus = "kicked";
        this.kickedReason = data.reason || "Removed from session.";
      }
    },

    applyState(state) {
      if (state.server_time_ms) {
        this.serverOffsetMs = state.server_time_ms - Date.now();
      }
      this.status = state.status;
      this.allowAnswerChange = !!state.allow_answer_change;
      this.startedAtMs = state.started_at_ms || null;
      this.deadlineAtMs = state.deadline_at_ms || null;
      if (state.status === "PAUSED" && typeof state.paused_remaining_seconds === "number") {
        this.remainingSec = state.paused_remaining_seconds;
      }
      this.tickTimer();
    },

    tickTimer() {
      if (this.status !== "ACTIVE" || !this.deadlineAtMs) {
        return;
      }
      const serverNow = Date.now() + this.serverOffsetMs;
      const diffMs = Math.max(0, this.deadlineAtMs - serverNow);
      this.remainingSec = Math.ceil(diffMs / 1000);
      const totalMs = Math.max(1000, this.deadlineAtMs - (this.startedAtMs || (this.deadlineAtMs - 30000)));
      this.timerPct = Math.max(0, Math.min(100, Math.round((diffMs / totalMs) * 100)));
    },

    resetAnswerInputs() {
      this.selectedOptionIds = [];
      this.textAnswer = "";
      this.submitted = false;
      this.ackMessage = "";
      this.errorMessage = "";
    },

    isOptionSelected(optId) {
      return this.selectedOptionIds.includes(optId);
    },

    toggleOption(optId) {
      if (this.isInputLocked()) return;
      if (this.question && this.question.question_type === "MULTI_MCQ") {
        const idx = this.selectedOptionIds.indexOf(optId);
        if (idx >= 0) {
          this.selectedOptionIds.splice(idx, 1);
        } else {
          this.selectedOptionIds.push(optId);
        }
      } else {
        this.selectedOptionIds = [optId];
      }
    },

    isInputLocked() {
      if (this.status !== "ACTIVE") return true;
      if (this.remainingSec <= 0) return true;
      if (this.reveal) return true;
      if (this.submitted && !this.allowAnswerChange) return true;
      return false;
    },

    usesOptions() {
      if (!this.question) return false;
      return this.question.options && this.question.options.length > 0;
    },

    canSubmit() {
      if (this.isInputLocked() || !this.question) return false;
      if (this.usesOptions()) {
        return this.selectedOptionIds.length > 0;
      }
      return (this.textAnswer || "").trim().length > 0;
    },

    submitAnswer() {
      if (!this.canSubmit()) return;
      this.errorMessage = "";
      this.sendJson({
        action: "submit_answer",
        question_id: this.question.id,
        selected_option_ids: this.selectedOptionIds,
        text_answer: this.textAnswer,
      });
    },

    isCorrectOption(optId) {
      return this.reveal && this.reveal.correct_option_ids && this.reveal.correct_option_ids.includes(optId);
    },
  };
}
