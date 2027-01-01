import { SSEManager, apiFetch } from "./api.js";
import { bindInspectorEvents, renderInspector } from "./components/inspector.js";
import { renderMetrics } from "./components/metrics.js";
import { openForkModal, showToast } from "./components/modals.js";
import {
  animateMessagePulse,
  bindNetworkEvents,
  clearNetworkAnimations,
  renderNetwork,
} from "./components/network.js";
import { bindTimelineEvents, highlightTimelineMessage, renderTimeline } from "./components/timeline.js";
import { applyStaticTranslations, t } from "./i18n.js";
import { icon } from "./icons.js";
import { $, MOBILE_BREAKPOINT_PX, isMobileViewport, loadPrefs, savePrefs, state } from "./state.js";
import { bindCreateEvents, loadExperimentIntoForm, populateConfigUI, refreshLocalizedCreateControls } from "./views/create.js";
import { bindDocumentEvents, renderDocumentView, setDocSubTab } from "./views/document.js";
import {
  appendMessageToFeed,
  bindLiveEvents,
  doPause,
  doResume,
  doStep,
  jumpToMessage,
  refreshAgentSelectionHighlight,
  renderAgents,
  renderMessagesFull,
  renderRecipientAndAgentFilter,
  renderSplitDocument,
  renderSSEStatus,
  renderTelemetry,
  restoreComposerForCurrentExp,
  selectMessageInFeed,
  updateRuntimeClock,
  updateSingleAgentCard,
} from "./views/live.js";
import { bindOverviewEvents, renderOverview } from "./views/overview.js";

function setLeftSidebarOpen(force) {
  const next = typeof force === "boolean" ? force : !state.leftSidebarOpen;
  state.leftSidebarOpen = next;
  if (next && isMobileViewport()) {
    state.inspectorOpen = false;
  }
  savePrefs();
  applyLayoutState();
}

function setInspectorOpen(force) {
  const next = typeof force === "boolean" ? force : !state.inspectorOpen;
  state.inspectorOpen = next;
  if (next && isMobileViewport()) {
    state.leftSidebarOpen = false;
  }
  savePrefs();
  applyLayoutState();
}

function applyLayoutState() {
  document.documentElement.setAttribute("data-theme", state.theme);
  document.documentElement.setAttribute("data-density", state.density);
  document.body.classList.toggle("focus-mode", state.focusMode);

  const shell = $("live-shell");
  if (shell) {
    shell.classList.toggle("left-closed", !state.leftSidebarOpen);
    shell.classList.toggle("right-closed", !state.inspectorOpen);
    shell.classList.toggle("split-open", state.docSplitOpen);
  }
  const leftBtn = $("btn-toggle-left");
  const rightBtn = $("btn-toggle-right");
  const splitBtn = $("btn-toggle-doc-split");
  const focusBtn = $("btn-toggle-focus");
  const themeBtn = $("btn-theme-toggle");

  if (leftBtn) {
    leftBtn.classList.toggle("active", state.leftSidebarOpen);
    leftBtn.setAttribute("aria-expanded", String(state.leftSidebarOpen));
  }
  if (rightBtn) {
    rightBtn.classList.toggle("active", state.inspectorOpen);
    rightBtn.setAttribute("aria-expanded", String(state.inspectorOpen));
  }
  if (splitBtn) splitBtn.classList.toggle("active", state.docSplitOpen);
  if (focusBtn) {
    focusBtn.innerHTML = icon(state.focusMode ? "minimize" : "maximize", 15);
    focusBtn.classList.toggle("active", state.focusMode);
  }
  if (themeBtn) {
    themeBtn.innerHTML = icon(state.theme === "light" ? "moon" : "sun", 15);
    themeBtn.title = t(state.theme === "light" ? "nav.themeDark" : "nav.themeLight");
  }

  const center = $("live-center");
  if (center) {
    center.classList.remove("mode-feed", "mode-network", "mode-split-network");
    center.classList.add(`mode-${state.liveSubView || "split-network"}`);
  }
  document.querySelectorAll("[data-live-subview]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.liveSubview === state.liveSubView);
  });
  document.querySelectorAll("[data-visual-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.visualTab === state.visualTab);
  });
  const isTimeline = state.visualTab === "timeline";
  const isNetwork = state.visualTab === "network";
  const isMetrics = state.visualTab === "metrics";
  const tlWrap = $("timeline-canvas-wrap");
  const netWrap = $("network-canvas-wrap");
  const metWrap = $("metrics-canvas-wrap");
  const tlLeg = $("timeline-legend");
  const netLeg = $("network-legend");
  const lensGrp = $("network-lens-group");
  const replayBtn = $("btn-network-replay");
  const minEdgesWrap = $("network-min-edges-wrap");
  if (tlWrap) tlWrap.classList.toggle("hidden", !isTimeline);
  if (netWrap) netWrap.classList.toggle("hidden", !isNetwork);
  if (metWrap) metWrap.classList.toggle("hidden", !isMetrics);
  if (tlLeg) tlLeg.classList.toggle("hidden", !isTimeline);
  if (netLeg) netLeg.classList.toggle("hidden", !isNetwork);
  if (lensGrp) lensGrp.classList.toggle("hidden", !isNetwork);
  if (replayBtn) replayBtn.classList.toggle("hidden", !isNetwork);
  if (minEdgesWrap) minEdgesWrap.classList.toggle("hidden", !isNetwork);
}

function renderActiveVisual() {
  if (state.visualTab === "network") {
    renderNetwork();
  } else if (state.visualTab === "metrics") {
    renderMetrics();
  } else {
    renderTimeline();
  }
}

function setVisualTab(tab) {
  state.visualTab = ["timeline", "network", "metrics"].includes(tab) ? tab : "timeline";
  savePrefs();
  applyLayoutState();
  if (state.liveSubView !== "feed") {
    renderActiveVisual();
  }
}

function setLiveSubView(subView) {
  const valid = ["feed", "network", "split-network"];
  state.liveSubView = valid.includes(subView) ? subView : "split-network";
  savePrefs();
  applyLayoutState();
  if (state.liveSubView !== "feed") {
    renderActiveVisual();
  }
}

function setView(viewName) {
  const valid = ["overview", "create", "live", "document"];
  const target = valid.includes(viewName) ? viewName : "live";
  state.activeView = target;

  document.querySelectorAll("[data-view-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.viewTab === target);
  });
  document.querySelectorAll(".view-panel").forEach((panel) => {
    panel.classList.toggle("hidden", panel.id !== `view-${target}`);
  });
  if (target === "overview") renderOverview();
  if (target === "document") renderDocumentView();
  if (target === "live") {
    renderSplitDocument();
    renderInspector();
    if (state.liveSubView !== "feed") renderActiveVisual();
  }
}

function applySnapshot(snapshot) {
  const prevExpId = state.currentExpId;
  state.currentExpId = snapshot.experiment.id;
  state.currentExp = snapshot.experiment;
  state.agents = new Map((snapshot.agents || []).map((a) => [a.name, a]));
  state.messages = snapshot.messages || [];
  state.calls = snapshot.model_calls || [];
  state.documentSections = snapshot.document_sections || [];
  state.memorySnapshots = snapshot.memory_snapshots || [];

  if (prevExpId !== state.currentExpId) {
    clearNetworkAnimations();
    state.inspectorTarget = { type: "experiment", id: state.currentExpId };
    state.selectedMemorySnapshotId = null;
    state.memoryHistoryOpen = false;
    state.networkMaxRound = null;
    state.networkMinEdges = 1;
    state.collapsedTimelineRounds = new Set();
    state.selectedMessageId = null;
    state.feedAgentFilter = "";
    state.feedFilter = "all";
    document.querySelectorAll("[data-feed-filter]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.feedFilter === "all");
    });
    state.feedSearch = "";
    const fs = $("feed-search");
    if (fs) fs.value = "";
    const rc = $("report-content");
    if (rc) rc.innerHTML = "";
  }

  renderTelemetry();
  renderRecipientAndAgentFilter();
  restoreComposerForCurrentExp();
  renderAgents();
  renderMessagesFull();
  renderSplitDocument();
  renderDocumentView();
  renderInspector();
  renderOverview();
  if (state.liveSubView !== "feed") renderActiveVisual();
}

const sse = new SSEManager({
  onStatus: (status) => renderSSEStatus(status),
  onSnapshot: (data) => applySnapshot(data),
  onExperiment: (exp) => {
    state.currentExp = exp;
    const idx = state.experiments.findIndex((e) => e.id === exp.id);
    if (idx >= 0) state.experiments[idx] = exp;
    else state.experiments.unshift(exp);
    renderTelemetry();
    refreshAgentSelectionHighlight();
    if (state.inspectorTarget && state.inspectorTarget.type === "experiment") renderInspector();
    if (state.activeView === "overview") renderOverview();
    if (state.liveSubView !== "feed") renderActiveVisual();
  },
  onAgent: (agent) => {
    state.agents.set(agent.name, agent);
    updateSingleAgentCard(agent);
    if (state.inspectorTarget && state.inspectorTarget.type === "agent" && state.inspectorTarget.id === agent.name) {
      renderInspector();
    }
    if (state.liveSubView !== "feed") renderActiveVisual();
  },
  onMessage: (msg) => {
    if (!state.messages.some((m) => m.id === msg.id)) {
      state.messages.push(msg);
      appendMessageToFeed(msg);
      renderAgents();
      if (state.inspectorTarget && state.inspectorTarget.type === "agent" && state.inspectorTarget.id === msg.sender) {
        renderInspector();
      }
      if (state.liveSubView !== "feed") {
        renderActiveVisual();
        if (state.visualTab === "network") animateMessagePulse(msg);
      }
    }
  },
  onCall: (call) => {
    if (!state.calls.some((c) => c.id === call.id)) {
      state.calls.push(call);
    }
  },
  onDocument: (payload) => {
    state.documentSections = payload.sections || [];
    renderSplitDocument();
    renderDocumentView();
    if (state.liveSubView !== "feed") renderActiveVisual();
  },
  onMemorySnapshot: (snap) => {
    if (!state.memorySnapshots.some((s) => s.id === snap.id)) {
      state.memorySnapshots.push(snap);
    }
    if (state.inspectorTarget && state.inspectorTarget.type === "agent" && state.inspectorTarget.id === snap.agent_name) {
      renderInspector();
    }
    if (state.liveSubView !== "feed" && state.visualTab === "timeline") {
      renderTimeline();
    }
  },
  onReportReady: (payload) => {
    if (payload && payload.ai_analysis && state.currentExp) {
      state.currentExp.ai_report = payload.ai_analysis;
    }
    if (state.activeView === "document" && state.docSubTab === "report") {
      renderDocumentView();
    }
    showToast(t("rep.readyToast"), "success", 2800);
  },
  onDone: () => {
    refreshHistory().catch(() => {});
    refreshKeyBalance(true).catch(() => {});
  },
});

async function refreshKeyBalance(force = false) {
  const el = $("key-balance-badge");
  if (!el) return;
  try {
    const url = force ? "/api/key-balance?refresh=true" : "/api/key-balance";
    const data = await apiFetch(url);
    if (!data || !data.configured) {
      el.classList.add("hidden");
      return;
    }
    el.classList.remove("hidden", "balance-ok", "balance-warn", "balance-danger");
    const runs = Number(data.local_live_runs || 0);
    const localSpend = Number(data.local_live_spend_usd || 0);
    if (data.available && data.remaining_usd != null && data.limit_usd != null) {
      const rem = Number(data.remaining_usd);
      const lim = Number(data.limit_usd);
      const usage = Number(data.usage_usd ?? Math.max(0, lim - rem));
      const ratio = lim > 0 ? rem / lim : 0;
      el.classList.add(ratio <= 0.1 || rem <= 0.1 ? "balance-danger" : ratio <= 0.25 ? "balance-warn" : "balance-ok");
      el.textContent = `$${rem.toFixed(2)} / $${lim.toFixed(2)}`;
      el.title = t("lv.keyTooltip", { u: usage.toFixed(4), l: localSpend.toFixed(4), n: runs });
    } else if (data.available && data.usage_usd != null) {
      el.classList.add("balance-warn");
      el.textContent = t("lv.keyUsed", { u: Number(data.usage_usd).toFixed(2) });
    } else {
      el.classList.add("balance-warn");
      el.textContent = t("lv.keyLocal", { l: localSpend.toFixed(2) });
    }
  } catch {
    el.classList.add("hidden");
  }
}

async function refreshHistory(deletedId = null) {
  const data = await apiFetch("/api/experiments");
  state.experiments = data.experiments || [];
  if (deletedId && state.currentExpId === deletedId) {
    sse.close();
    state.currentExpId = null;
    state.currentExp = null;
    state.agents.clear();
    state.messages = [];
    state.calls = [];
    state.documentSections = [];
    state.inspectorTarget = null;
    renderTelemetry();
    renderAgents();
    renderMessagesFull();
    renderSplitDocument();
    renderDocumentView();
    renderInspector();
  }
  renderOverview();
  return data;
}

/**
 * Race-safe experiment selection: late responses from previous selections are discarded.
 */
async function selectExperiment(expId, { switchToLive = true } = {}) {
  const reqSeq = ++state.selectRequestSeq;
  try {
    const full = await apiFetch(`/api/experiments/${encodeURIComponent(expId)}`);
    if (reqSeq !== state.selectRequestSeq) return;
    applySnapshot(full);
    if (full.experiment.status === "running" || full.experiment.status === "idle") {
      sse.connect(expId);
    } else {
      sse.close();
      renderSSEStatus("idle");
    }
    if (switchToLive) setView("live");
  } catch (err) {
    if (reqSeq !== state.selectRequestSeq) return;
    showToast(t("lv.loadFailed", { msg: err.message }), "danger");
  }
}

function hydrateStaticIcons() {
  document.querySelectorAll("[data-icon]").forEach((el) => {
    const name = el.dataset.icon;
    const size = Number(el.dataset.iconSize || 15);
    el.innerHTML = icon(name, size);
  });
}

function bindGlobalEvents() {
  document.querySelectorAll("[data-view-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setView(btn.dataset.viewTab));
  });

  $("key-balance-badge").addEventListener("click", () => refreshKeyBalance(true));

  $("btn-theme-toggle").addEventListener("click", () => {
    state.theme = state.theme === "light" ? "dark" : "light";
    savePrefs();
    applyLayoutState();
  });

  const langBtn = $("btn-lang-toggle");
  if (langBtn) {
    langBtn.addEventListener("click", () => {
      state.lang = state.lang === "de" ? "en" : "de";
      savePrefs();
      applyStaticTranslations();
      applyLayoutState();
      refreshLocalizedCreateControls();
      renderOverview();
      renderTelemetry();
      renderRecipientAndAgentFilter();
      renderAgents();
      renderMessagesFull();
      renderInspector();
      renderDocumentView();
      if (state.liveSubView !== "feed") renderActiveVisual();
    });
  }

  $("btn-density-toggle").addEventListener("click", () => {
    state.density = state.density === "compact" ? "comfortable" : "compact";
    savePrefs();
    applyLayoutState();
    showToast(t("lv.densityToast", { mode: state.density === "compact" ? "Compact" : "Comfortable" }), "info", 1800);
  });

  if (typeof window.matchMedia === "function") {
    const mobileQuery = window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT_PX}px)`);
    mobileQuery.addEventListener("change", (ev) => {
      if (ev.matches) {
        state.leftSidebarOpen = false;
        state.inspectorOpen = false;
      } else {
        state.leftSidebarOpen = loadPrefs().leftSidebarOpen !== false;
      }
      applyLayoutState();
    });
  }

  // Keyboard shortcuts (ignored while typing inside form controls)
  document.addEventListener("keydown", (ev) => {
    const tag = ev.target && ev.target.tagName ? ev.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select" || ev.metaKey || ev.ctrlKey || ev.altKey) {
      return;
    }
    if (ev.key === "1") setView("overview");
    else if (ev.key === "2") setView("create");
    else if (ev.key === "3") setView("live");
    else if (ev.key === "4") setView("document");
    else if (ev.key === "[") {
      setLeftSidebarOpen();
    } else if (ev.key === "]") {
      setInspectorOpen();
    } else if (ev.key === "Escape" && isMobileViewport() && $("modal-root")?.classList.contains("hidden")) {
      if (state.leftSidebarOpen) setLeftSidebarOpen(false);
      if (state.inspectorOpen) setInspectorOpen(false);
    } else if (ev.key.toLowerCase() === "f") {
      state.focusMode = !state.focusMode;
      applyLayoutState();
    } else if (ev.key.toLowerCase() === "n" && state.activeView === "live") {
      setLiveSubView(state.liveSubView === "network" ? "feed" : "network");
    } else if (ev.key === " " && state.activeView === "live" && state.currentExp && state.currentExp.status === "running") {
      ev.preventDefault();
      if (state.currentExp.is_paused) doResume();
      else doPause();
    }
  });
}

async function init() {
  hydrateStaticIcons();
  applyStaticTranslations();
  applyLayoutState();
  renderSSEStatus("idle");

  bindGlobalEvents();
  bindOverviewEvents({
    onOpenExperiment: (id) => selectExperiment(id, { switchToLive: true }),
    onDuplicateExperiment: (exp) => {
      loadExperimentIntoForm(exp);
      setView("create");
    },
    onRefreshHistory: (deletedId) => refreshHistory(deletedId),
    onNewExperiment: () => setView("create"),
  });
  bindCreateEvents({
    onExperimentStarted: async (full) => {
      state.selectRequestSeq += 1;
      sse.close();
      applySnapshot(full);
      sse.connect(full.experiment.id);
      setView("live");
      await refreshHistory();
    },
  });
  bindLiveEvents({
    onAfterStop: async () => {
      await refreshHistory();
      refreshKeyBalance(true).catch(() => {});
    },
    onContinued: async (full) => {
      applySnapshot(full);
      sse.connect(full.experiment.id);
      await refreshHistory();
    },
    onOpenReport: () => {
      setDocSubTab("report");
      setView("document");
    },
    onToggleLeft: (force) => setLeftSidebarOpen(force),
    onToggleRight: (force) => setInspectorOpen(force),
    onToggleDocSplit: (force) => {
      state.docSplitOpen = typeof force === "boolean" ? force : !state.docSplitOpen;
      applyLayoutState();
      if (state.docSplitOpen) renderSplitDocument();
    },
    onToggleFocus: () => {
      state.focusMode = !state.focusMode;
      applyLayoutState();
    },
    onAgentSelectionChanged: () => {
      if (state.liveSubView !== "feed") renderActiveVisual();
    },
    onOpenParentRun: (parentId) => {
      selectExperiment(parentId, { switchToLive: true });
    },
  });
  bindInspectorEvents({
    onQuoteMessage: (msg) => {
      const input = $("human-input");
      if (!input) return;
      const snippet = String(msg.content || "").replace(/\s+/g, " ").slice(0, 140);
      const line = `> ${msg.sender} (R${msg.round_num}): „${snippet}${snippet.length >= 140 ? "…" : ""}“\n`;
      input.value = line + input.value;
      if (state.currentExpId) state.draftsByExp.set(state.currentExpId, input.value);
      input.focus();
    },
    onReplyToAgent: (agentName) => {
      const recSel = $("human-recipient");
      const input = $("human-input");
      if (recSel && Array.from(recSel.options).some((o) => o.value === agentName)) {
        recSel.value = agentName;
        if (state.currentExpId) state.recipientByExp.set(state.currentExpId, agentName);
      }
      if (input) input.focus();
    },
    onJumpToMessage: (msgId) => {
      if (state.liveSubView === "network") setLiveSubView("split-network");
      selectMessageInFeed(msgId);
      highlightTimelineMessage(msgId);
    },
    onStepAgent: (agentName) => doStep("turn", agentName),
  });
  bindNetworkEvents({
    onSelectNode: (agentName) => {
      const already =
        state.inspectorTarget && state.inspectorTarget.type === "agent" && state.inspectorTarget.id === agentName;
      if (already) {
        state.inspectorTarget = { type: "experiment", id: state.currentExpId };
      } else {
        state.inspectorTarget = { type: "agent", id: agentName };
        state.selectedMemorySnapshotId = null;
        if (!state.inspectorOpen) setInspectorOpen(true);
      }
      refreshAgentSelectionHighlight();
      renderInspector();
      renderNetwork();
    },
    onSelectEdge: (edge) => {
      state.inspectorTarget = { type: "edge", id: edge.key, data: edge };
      if (!state.inspectorOpen) setInspectorOpen(true);
      renderInspector();
      renderNetwork();
    },
    onRoundChange: () => {
      renderAgents();
      renderActiveVisual();
      renderInspector();
    },
  });
  bindTimelineEvents({
    onSelectMessage: (msg) => {
      state.selectedMessageId = msg.id;
      state.inspectorTarget = {
        type: msg.kind === "system" && msg.sender === "Tool" ? "tool" : "message",
        id: msg.id,
      };
      if (!state.inspectorOpen) setInspectorOpen(true);
      selectMessageInFeed(msg.id);
      highlightTimelineMessage(msg.id);
      renderInspector();
    },
    onSelectAgent: (agentName) => {
      const already =
        state.inspectorTarget && state.inspectorTarget.type === "agent" && state.inspectorTarget.id === agentName;
      if (already) {
        state.inspectorTarget = { type: "experiment", id: state.currentExpId };
      } else {
        state.inspectorTarget = { type: "agent", id: agentName };
        state.selectedMemorySnapshotId = null;
        if (!state.inspectorOpen) setInspectorOpen(true);
      }
      refreshAgentSelectionHighlight();
      renderInspector();
      renderTimeline();
    },
    onClearFocus: () => {
      state.inspectorTarget = { type: "experiment", id: state.currentExpId };
      refreshAgentSelectionHighlight();
      renderInspector();
      renderActiveVisual();
    },
    onForkRound: async (roundNum) => {
      if (!state.currentExpId || !state.currentExp) return;
      if (state.currentExp.status === "running") {
        showToast(t("rep.analysisRunningError"), "warning");
        return;
      }
      const req = await openForkModal(state.currentExp, roundNum);
      if (!req) return;
      try {
        const res = await apiFetch(`/api/runs/${encodeURIComponent(state.currentExpId)}/fork`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(req),
        });
        await refreshHistory();
        showToast(t("fork.done", { r: roundNum }), "success", 3200);
        if (res && res.run_id) {
          await selectExperiment(res.run_id, { switchToLive: true });
        }
      } catch (err) {
        showToast(t("lv.loadFailed", { msg: err.message }), "danger", 5000);
      }
    },
    onSelectMemory: (agentName, snapId) => {
      state.inspectorTarget = { type: "agent", id: agentName };
      state.selectedMemorySnapshotId = snapId;
      state.memoryHistoryOpen = true;
      if (!state.inspectorOpen) setInspectorOpen(true);
      refreshAgentSelectionHighlight();
      renderInspector();
    },
  });
  document.querySelectorAll("[data-visual-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setVisualTab(btn.dataset.visualTab));
  });
  document.querySelectorAll("[data-live-subview]").forEach((btn) => {
    btn.addEventListener("click", () => setLiveSubView(btn.dataset.liveSubview));
  });
  bindDocumentEvents({
    onJumpToMessage: (msgId) => {
      setView("live");
      if (state.liveSubView === "network") setLiveSubView("split-network");
      window.setTimeout(() => {
        selectMessageInFeed(msgId);
        highlightTimelineMessage(msgId);
      }, 60);
    },
  });

  try {
    const cfg = await apiFetch("/api/config");
    state.config = cfg;
    populateConfigUI(cfg);
    refreshKeyBalance(false).catch(() => {});
    const history = await refreshHistory();
    if (history.active_experiment_id) {
      await selectExperiment(history.active_experiment_id, { switchToLive: true });
    } else if (history.experiments && history.experiments.length > 0) {
      await selectExperiment(history.experiments[0].id, { switchToLive: false });
      setView("overview");
    } else {
      setView("create");
    }
  } catch (err) {
    showToast(t("lv.initFailed", { msg: err.message }), "danger", 8000);
  }

  state.timerHandle = window.setInterval(updateRuntimeClock, 1000);
}

init();
