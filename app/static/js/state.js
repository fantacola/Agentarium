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
  idle: "Bereit",
  running: "Läuft",
  paused: "Pausiert",
  completed: "Abgeschlossen",
  stopped: "Gestoppt",
  error: "Fehler",
  thinking: "Denkt nach…",
  waiting: "Wartet",
};

export const STOP_REASON_LABELS = {
  user_stopped: "Manuell gestoppt",
  max_calls_reached: "Aufrufgrenze erreicht",
  duration_limit_reached: "Laufzeitlimit erreicht",
  cost_limit_reached: "Kostenschwelle erreicht",
  missing_cost_report: "Kostenrückmeldung fehlte",
  provider_error: "Provider-Fehler (kein Retry)",
  agents_converged: "Zyklus abgeschlossen",
  stalled_no_progress: "Keine neuen Dokument-Fortschritte",
  server_restarted: "Durch Neustart unterbrochen",
};

export const EXECUTION_MODE_LABELS = {
  sequential: "Klassisch",
  rotating: "Rotierend",
  random: "Zufällig",
  simultaneous: "Simultan",
  manual: "Manuell",
};

const PREFS_KEY = "agentlab_ui_prefs_v2";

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
    window.localStorage.setItem(
      PREFS_KEY,
      JSON.stringify({
        lang: state.lang,
        theme: state.theme,
        density: state.density,
        leftSidebarOpen: state.leftSidebarOpen,
        inspectorOpen: state.inspectorOpen,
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
  liveSubView: "feed", // feed | network | split-network
  networkLens: "all", // all | direct | work
  networkMaxRound: null,
  memoryHistoryOpen: false,
  selectedMemorySnapshotId: null,
  lang: prefs.lang === "de" ? "de" : "en",
  theme: prefs.theme === "light" ? "light" : "dark",
  density: prefs.density === "compact" ? "compact" : "comfortable",
  focusMode: false,
  leftSidebarOpen: prefs.leftSidebarOpen !== false,
  inspectorOpen: prefs.inspectorOpen !== false,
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
  if (sender === "Mensch") return "#3DD6A0";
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
