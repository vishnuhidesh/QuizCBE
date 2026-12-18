function hostControlConsole(config) {
  return {
    sessionId: config.sessionId,
    csrfToken: config.csrfToken,
    ws: null,
    connStatus: "connecting",
    status: config.initialStatus,
    currentIndex: config.initialIndex,
    totalQuestions: config.totalQuestions,
    autoAdvance: config.initialAutoAdvance,
    isAnswerRevealed: false,
    onlineCount: 0,
    totalJoined: config.initialJoined,
    answeredCount: 0,
    question: null,
    reveal: null,
    distribution: {},
    leaderboard: [],
    serverOffsetMs: 0,
    deadlineAtMs: null,
    remainingSec: 0,
    timerInterval: null,

    init() {
      this.connect();
      this.timerInterval = setInterval(() => this.tickTimer(), 250);
    },

    connect() {
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const url = `${proto}://${window.location.host}/ws/session/${this.sessionId}/host/`;
      this.ws = new WebSocket(url);

      this.ws.onopen = () => {
        this.connStatus = "connected";
      };
      this.ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        this.handleEvent(data);
      };
      this.ws.onclose = () => {
        this.connStatus = "reconnecting";
        setTimeout(() => this.connect(), 2000);
      };
    },

    handleEvent(data) {
      const ev = data.event;
      if (data.state) {
        if (data.state.server_time_ms) {
          this.serverOffsetMs = data.state.server_time_ms - Date.now();
        }
        this.status = data.state.status;
        this.currentIndex = data.state.current_index;
        this.totalQuestions = data.state.total_questions;
        this.deadlineAtMs = data.state.deadline_at_ms || null;
        this.isAnswerRevealed = !!data.state.is_answer_revealed;
        if (typeof data.state.auto_advance === "boolean") {
          this.autoAdvance = data.state.auto_advance;
        }
        if (this.status === "PAUSED" && typeof data.state.paused_remaining_seconds === "number") {
          this.remainingSec = data.state.paused_remaining_seconds;
        }
      }
      if (typeof data.online_count === "number") this.onlineCount = data.online_count;
      if (typeof data.total_joined === "number") this.totalJoined = data.total_joined;
      if (typeof data.answered_count === "number") this.answeredCount = data.answered_count;
      if (data.question !== undefined) this.question = data.question;
      if (data.reveal !== undefined) this.reveal = data.reveal;
      if (data.distribution !== undefined) this.distribution = data.distribution;
      if (data.leaderboard !== undefined) this.leaderboard = data.leaderboard;

      if (ev === "host_participant_joined") {
        this.totalJoined = Math.max(this.totalJoined, data.online_count || 0);
      } else if (ev === "host_auto_advance_toggled") {
        this.autoAdvance = !!data.auto_advance;
      }
      this.tickTimer();
    },

    tickTimer() {
      if (this.status !== "ACTIVE" || !this.deadlineAtMs) return;
      const serverNow = Date.now() + this.serverOffsetMs;
      this.remainingSec = Math.max(0, Math.ceil((this.deadlineAtMs - serverNow) / 1000));
    },

    async sendAction(action, extraBody = {}) {
      const formData = new FormData();
      Object.entries(extraBody).forEach(([k, v]) => formData.append(k, v));
      const resp = await fetch(`/live/session/${this.sessionId}/host/${action}/`, {
        method: "POST",
        headers: {
          "X-CSRFToken": this.csrfToken,
          "X-Requested-With": "XMLHttpRequest",
          "Accept": "application/json",
        },
        body: formData,
      });
      if (resp.ok) {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
          this.ws.send(JSON.stringify({ command: "refresh" }));
        }
      }
    },

    optionPct(optId) {
      const count = parseInt(this.distribution[String(optId)] || 0, 10);
      if (!this.answeredCount) return 0;
      return Math.min(100, Math.round((count / this.answeredCount) * 100));
    },

    optionCount(optId) {
      return parseInt(this.distribution[String(optId)] || 0, 10);
    },
  };
}
