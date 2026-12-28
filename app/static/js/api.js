import { state } from "./state.js";

export async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail = data && data.detail ? data.detail : `HTTP ${res.status}`;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

const BACKOFF_MS = [1000, 2000, 5000];

export class SSEManager {
  constructor(handlers) {
    this.handlers = handlers;
    this.eventSource = null;
    this.expId = null;
    this.retryCount = 0;
    this.retryTimer = null;
    this.manualClose = false;
  }

  _setStatus(status) {
    state.sseStatus = status;
    if (this.handlers.onStatus) {
      this.handlers.onStatus(status);
    }
  }

  close() {
    this.manualClose = true;
    this.expId = null;
    this.retryCount = 0;
    if (this.retryTimer) {
      window.clearTimeout(this.retryTimer);
      this.retryTimer = null;
    }
    if (this.eventSource) {
      this.eventSource.close();
      this.eventSource = null;
    }
    this._setStatus("idle");
  }

  connect(expId) {
    this.close();
    if (!expId) return;
    this.manualClose = false;
    this.expId = expId;
    this._open(expId, false);
  }

  _open(expId, isReconnect) {
    if (this.manualClose || this.expId !== expId) return;
    this._setStatus(isReconnect ? "reconnecting" : "connecting");

    const es = new EventSource(`/api/experiments/${encodeURIComponent(expId)}/events`);
    this.eventSource = es;

    es.onopen = () => {
      if (this.eventSource !== es || state.currentExpId !== expId) return;
      this.retryCount = 0;
      this._setStatus("connected");
    };

    const guard = (fn) => (ev) => {
      if (this.eventSource !== es || state.currentExpId !== expId) return;
      try {
        fn(JSON.parse(ev.data));
      } catch (err) {
        console.error("SSE parse error", err);
      }
    };

    es.addEventListener("snapshot", guard((data) => this.handlers.onSnapshot?.(data, expId)));
    es.addEventListener("experiment", guard((data) => this.handlers.onExperiment?.(data, expId)));
    es.addEventListener("agent", guard((data) => this.handlers.onAgent?.(data, expId)));
    es.addEventListener("message", guard((data) => this.handlers.onMessage?.(data, expId)));
    es.addEventListener("call", guard((data) => this.handlers.onCall?.(data, expId)));
    es.addEventListener("document", guard((data) => this.handlers.onDocument?.(data, expId)));
    es.addEventListener("memory_snapshot", guard((data) => this.handlers.onMemorySnapshot?.(data, expId)));
    es.addEventListener("report_ready", guard((data) => this.handlers.onReportReady?.(data, expId)));
    es.addEventListener("done", guard((data) => this.handlers.onDone?.(data, expId)));

    es.onerror = () => {
      if (this.eventSource !== es || this.manualClose || this.expId !== expId) return;
      es.close();
      this.eventSource = null;

      const isActive =
        state.currentExp &&
        state.currentExp.id === expId &&
        (state.currentExp.status === "running" || state.currentExp.status === "idle");

      if (!isActive) {
        this._setStatus("disconnected");
        return;
      }

      const delay = BACKOFF_MS[Math.min(this.retryCount, BACKOFF_MS.length - 1)];
      this.retryCount += 1;
      this._setStatus("reconnecting");
      this.retryTimer = window.setTimeout(() => {
        this.retryTimer = null;
        this._open(expId, true);
      }, delay);
    };
  }
}
