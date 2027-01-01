export const AGENT_COLORS = [
  "#8B83FF",
  "#3DD6A0",
  "#F4B860",
  "#5CC8FF",
  "#F97082",
  "#2DD4BF",
  "#A78BFA",
  "#FB923C",
];

export const STATUS_LABELS = {
  idle: "Ready",
  running: "Running",
  paused: "Paused",
  completed: "Completed",
  stopped: "Stopped",
  error: "Error",
  thinking: "Thinking…",
  waiting: "Waiting",
  eliminated: "Eliminated",
};

export const STOP_REASON_LABELS = {
  user_stopped: "Stopped manually",
  max_calls_reached: "Call limit reached",
  duration_limit_reached: "Runtime limit reached",
  cost_limit_reached: "Cost limit reached",
  missing_cost_report: "Missing cost report",
  provider_error: "Provider error (no retry)",
  agents_converged: "Cycle completed",
  stalled_no_progress: "No new document progress",
  server_restarted: "Interrupted by restart",
  all_agents_eliminated: "All agents eliminated (0 tokens)",
  last_agent_standing: "Last agent standing",
};

export const EXECUTION_MODE_LABELS = {
  sequential: "Classic",
  rotating: "Rotating",
  random: "Random",
  simultaneous: "Simultaneous",
  manual: "Manual",
};

const PREFS_KEY = "agentarium_ui_prefs_v2";

export const MOBILE_BREAKPOINT_PX = 820;

export function isMobileViewport() {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT_PX}px)`).matches
    : false;
}

export function loadPrefs() {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

export function savePrefs() {
  try {
    const existing = loadPrefs();
    const mobile = isMobileViewport();
    window.localStorage.setItem(
      PREFS_KEY,
      JSON.stringify({
        lang: state.lang,
        theme: state.theme,
        density: state.density,
        leftSidebarOpen: mobile ? existing.leftSidebarOpen !== false : state.leftSidebarOpen,
        inspectorOpen: mobile ? existing.inspectorOpen === true : state.inspectorOpen,
        visualTab: state.visualTab,
        liveSubView: state.liveSubView,
      })
    );
  } catch {
    // ignore storage errors
  }
}

const prefs = loadPrefs();

export const state = {
  config: null,
  modelsCatalog: new Map(),
  perAgentModels: [],
  agentBriefings: [],
  agentTokenBudgets: [],
  estimateTimer: null,
  experiments: [],
  currentExpId: null,
  currentExp: null,
  agents: new Map(),
  messages: [],
  calls: [],
  documentSections: [],
  memorySnapshots: [],
  docViewMode: "rendered",
  docSubTab: "report", // report | doc

  // Navigation & layout
  activeView: "live", // overview | create | live | document
  liveSubView: ["feed", "network", "split-network"].includes(prefs.liveSubView) ? prefs.liveSubView : "split-network",
  visualTab: ["timeline", "network", "metrics"].includes(prefs.visualTab) ? prefs.visualTab : "timeline", // timeline | network | metrics
  networkLens: "all", // all | direct | work
  networkMaxRound: null,
  networkMinEdges: 1,
  collapsedTimelineRounds: new Set(),
  selectedMessageId: null,
  memoryHistoryOpen: false,
  selectedMemorySnapshotId: null,
  lang: prefs.lang === "de" ? "de" : "en",
  theme: prefs.theme === "light" ? "light" : "dark",
  density: prefs.density === "compact" ? "compact" : "comfortable",
  focusMode: false,
  leftSidebarOpen: isMobileViewport() ? false : prefs.leftSidebarOpen !== false,
  inspectorOpen: isMobileViewport() ? false : prefs.inspectorOpen === true,
  docSplitOpen: false,
  inspectorTarget: null, // { type: 'agent' | 'message' | 'tool' | 'experiment', id }

  // Feed filters & incremental rendering
  feedFilter: "all", // all | board | direct | tool | human
  feedAgentFilter: "",
  feedSearch: "",
  autoScroll: true,
  unreadWhileScrolled: 0,
  renderedMsgIds: new Set(),
  lastRenderedRound: null,

  // Overview filters
  overviewFilter: "all", // all | favorites | archived
  overviewSearch: "",

  // Live connection & race guards
  sseStatus: "idle", // idle | connecting | connected | reconnecting | disconnected
  selectRequestSeq: 0,
  timerHandle: null,

  // Per-experiment composer drafts & recipients
  draftsByExp: new Map(),
  recipientByExp: new Map(),
};

export const $ = (id) => document.getElementById(id);

export function formatDuration(seconds) {
  const s = Math.max(0, Math.floor(seconds || 0));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

export function formatTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function formatTimeShort(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
}

export function formatDateTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("de-DE", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatCost(cost) {
  const num = Number(cost || 0);
  return `$${num.toFixed(4)}`;
}

export function getAgentColor(sender) {
  const agent = state.agents.get(sender);
  if (agent && agent.color) return agent.color;
  if (sender === "Mensch" || sender === "Human") return "#3DD6A0";
  if (sender === "Tool") return "#5CC8FF";
  if (sender === "System") return "#929BAA";
  return "#8B83FF";
}

export function shortModelName(modelId) {
  const s = String(modelId || "").trim();
  if (!s) return "—";
  const parts = s.split("/");
  return parts[parts.length - 1];
}
