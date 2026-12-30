import { apiFetch } from "../api.js";
import { t } from "../i18n.js";
import { icon } from "../icons.js";
import { escapeHtml } from "../markdown.js";
import { $, formatCost, state } from "../state.js";

export function showToast(message, type = "info", durationMs = 4200) {
  const container = $("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast toast-${type}`;
  const iconName =
    type === "success" ? "check" : type === "danger" ? "alertTriangle" : type === "warning" ? "alertTriangle" : "info";
  el.innerHTML = `<span class="toast-icon">${icon(iconName, 15)}</span><span class="toast-text">${escapeHtml(message)}</span><button class="toast-close" type="button" aria-label="${escapeHtml(t("mod.close"))}">${icon("x", 13)}</button>`;
  const close = () => {
    el.classList.add("toast-out");
    window.setTimeout(() => el.remove(), 180);
  };
  el.querySelector(".toast-close").addEventListener("click", close);
  container.appendChild(el);
  if (durationMs > 0) {
    window.setTimeout(close, durationMs);
  }
}

function openModal(htmlContent) {
  const root = $("modal-root");
  if (!root) return null;
  root.innerHTML = `<div class="modal-backdrop"><div class="modal-card" role="dialog" aria-modal="true">${htmlContent}</div></div>`;
  root.classList.remove("hidden");
  return root;
}

function closeModal() {
  const root = $("modal-root");
  if (!root) return;
  root.classList.add("hidden");
  root.innerHTML = "";
}

/**
 * Transparent live cost confirmation modal before continuing a paid experiment.
 * For demo runs, resolves immediately with { confirmed: true }.
 */
export async function confirmLiveContinue(exp, extraCalls, actionLabel = null) {
  const resolvedLabel = actionLabel || t("mod.continueAction");
  if (!exp || exp.mode !== "live") {
    return { confirmed: true, acknowledge: false };
  }

  const hardCalls = (state.config && state.config.hard_limits && state.config.hard_limits.max_calls) || 40;
  const agentCount = Math.max(1, Number(exp.agent_count || state.agents.size || 4));
  const spent = Number(exp.total_cost_usd || 0);
  const limit = Number(exp.max_cost_usd || 0);
  const remainingBudget = Math.max(0, limit - spent);
  const remainingHard = Math.max(0, hardCalls - Number(exp.calls_made || 0));
  const truncated = extraCalls < agentCount && (resolvedLabel.includes("Round") || resolvedLabel.includes("Runde"));

  const agentModels = Array.from(state.agents.values())
    .sort((a, b) => a.name.localeCompare(b.name))
    .map((a) => a.model || exp.model);
  if (!agentModels.length) {
    for (let i = 0; i < agentCount; i++) agentModels.push(exp.model);
  }

  let estHtml = `<div class="modal-meta-row"><span>${escapeHtml(t("mod.estAdd", { n: extraCalls }))}</span><span>${escapeHtml(t("mod.estLoading"))}</span></div>`;
  try {
    const est = await apiFetch("/api/estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        agent_models: agentModels,
        max_calls: Math.max(1, extraCalls),
        max_output_tokens: Number(exp.max_output_tokens || 2800),
        max_cost_usd: Math.max(0.01, remainingBudget || limit || 2.0),
      }),
    });
    const warnText = est.warning ? `<div class="alert alert-warning mt-2">${escapeHtml(est.warning)}</div>` : "";
    estHtml =
      `<div class="modal-meta-row"><span>${escapeHtml(t("mod.estAdd", { n: extraCalls }))}</span><span class="mono">${escapeHtml(t("mod.estRange", { typ: formatCost(est.typical_usd), max: formatCost(est.max_usd) }))}</span></div>` +
      warnText;
  } catch (err) {
    estHtml = `<div class="alert alert-warning mt-2">${escapeHtml(t("cr.estError", { msg: err.message }))}</div>`;
  }

  return new Promise((resolve) => {
    const truncWarn = truncated
      ? `<div class="alert alert-warning mt-2">${t("mod.hardLimitWarn", { hard: hardCalls, extra: extraCalls, agents: agentCount, rem: remainingHard })}</div>`
      : "";

    const root = openModal(`
      <div class="modal-head">
        <h3>${icon("alertTriangle", 17)} ${escapeHtml(t("mod.liveTitle"))}</h3>
        <button class="icon-btn" data-modal-cancel type="button" aria-label="${escapeHtml(t("mod.cancel"))}">${icon("x", 16)}</button>
      </div>
      <div class="modal-body">
        <p class="modal-lead">${t("mod.liveLead")}</p>
        <div class="modal-stats">
          <div class="modal-meta-row"><span>${escapeHtml(t("mod.action"))}</span><span>${escapeHtml(resolvedLabel)} (+${extraCalls})</span></div>
          <div class="modal-meta-row"><span>${escapeHtml(t("mod.spent"))}</span><span class="mono">${formatCost(spent)} / $${limit.toFixed(2)}</span></div>
          <div class="modal-meta-row"><span>${escapeHtml(t("mod.remaining"))}</span><span class="mono accent-ok">${formatCost(remainingBudget)}</span></div>
          ${estHtml}
        </div>
        ${truncWarn}
        <label class="checkbox-row mt-3">
          <input type="checkbox" id="modal-ack-live" />
          <span>${escapeHtml(t("mod.liveAck"))}</span>
        </label>
      </div>
      <div class="modal-foot">
        <button class="btn btn-secondary" data-modal-cancel type="button">${escapeHtml(t("mod.cancel"))}</button>
        <button class="btn btn-primary" id="modal-confirm-live" type="button" disabled>${icon("play", 14)} ${escapeHtml(t("mod.confirmStart"))}</button>
      </div>
    `);

    if (!root) {
      resolve({ confirmed: false, acknowledge: false });
      return;
    }

    const ack = root.querySelector("#modal-ack-live");
    const confirmBtn = root.querySelector("#modal-confirm-live");
    ack.addEventListener("change", () => {
      confirmBtn.disabled = !ack.checked;
    });

    const cancel = () => {
      closeModal();
      resolve({ confirmed: false, acknowledge: false });
    };
    root.querySelectorAll("[data-modal-cancel]").forEach((btn) => btn.addEventListener("click", cancel));
    root.querySelector(".modal-backdrop").addEventListener("click", (ev) => {
      if (ev.target === ev.currentTarget) cancel();
    });
    confirmBtn.addEventListener("click", () => {
      if (!ack.checked) return;
      closeModal();
      resolve({ confirmed: true, acknowledge: true });
    });
  });
}

export function promptRename(currentTitle) {
  return new Promise((resolve) => {
    const root = openModal(`
      <div class="modal-head">
        <h3>${icon("edit", 16)} ${escapeHtml(t("mod.renameTitle"))}</h3>
        <button class="icon-btn" data-modal-cancel type="button" aria-label="${escapeHtml(t("mod.cancel"))}">${icon("x", 16)}</button>
      </div>
      <form id="modal-rename-form">
        <div class="modal-body">
          <label for="modal-rename-input" class="field-label">${escapeHtml(t("mod.newTitle"))}</label>
          <input id="modal-rename-input" class="input" type="text" maxlength="200" value="${escapeHtml(currentTitle)}" required />
        </div>
        <div class="modal-foot">
          <button class="btn btn-secondary" data-modal-cancel type="button">${escapeHtml(t("mod.cancel"))}</button>
          <button class="btn btn-primary" type="submit">${escapeHtml(t("mod.save"))}</button>
        </div>
      </form>
    `);
    if (!root) {
      resolve(null);
      return;
    }
    const input = root.querySelector("#modal-rename-input");
    window.setTimeout(() => {
      input.focus();
      input.select();
    }, 20);
    const cancel = () => {
      closeModal();
      resolve(null);
    };
    root.querySelectorAll("[data-modal-cancel]").forEach((btn) => btn.addEventListener("click", cancel));
    root.querySelector("#modal-rename-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const val = input.value.trim();
      closeModal();
      resolve(val || null);
    });
  });
}

export async function openContextModal(expId, snapshotId) {
  if (!expId || !snapshotId) return;
  const loadingRoot = openModal(`
    <div class="modal-head">
      <h3>${icon("eye", 16)} ${escapeHtml(t("mod.ctxLoading"))}</h3>
      <button class="icon-btn" data-modal-cancel type="button" aria-label="${escapeHtml(t("mod.close"))}">${icon("x", 16)}</button>
    </div>
    <div class="modal-body"><p class="muted-text">${escapeHtml(t("mod.ctxLoadingBody"))}</p></div>
  `);
  if (loadingRoot) {
    loadingRoot.querySelectorAll("[data-modal-cancel]").forEach((btn) => btn.addEventListener("click", closeModal));
  }

  let data;
  try {
    data = await apiFetch(`/api/experiments/${encodeURIComponent(expId)}/memory/${encodeURIComponent(snapshotId)}`);
  } catch (err) {
    closeModal();
    showToast(t("mod.ctxLoadErr", { msg: err.message }), "danger");
    return;
  }

  const snap = data && data.snapshot;
  if (!snap) {
    closeModal();
    return;
  }
  const ctx = snap.context_summary || {};
  const peers = Array.isArray(ctx.peer_statuses) ? ctx.peer_statuses : [];
  const visMsgs = Array.isArray(ctx.visible_messages) ? ctx.visible_messages : [];
  const docs = Array.isArray(ctx.document_sections) ? ctx.document_sections : [];
  const totalVis = Number(ctx.total_visible_messages ?? snap.visible_message_count ?? visMsgs.length);
  const charCount = Number(ctx.prompt_char_count || 0);

  const peersHtml = peers.length
    ? peers
        .map(
          (p) =>
            `<div class="ctx-peer-row"><span class="mono"><strong>${escapeHtml(p.name)}</strong></span><span>${escapeHtml(p.status_note || p.status || "—")}</span><span class="mono muted-text">${escapeHtml(t("mod.ctxTurns", { n: Number(p.turns_completed || 0) }))}</span></div>`
        )
        .join("")
    : `<p class="muted-text">${escapeHtml(t("mod.ctxNoPeers"))}</p>`;

  const msgsHtml = visMsgs.length
    ? visMsgs
        .map((m) => {
          const isPriv = m.kind === "direct" || (m.kind === "human" && m.recipient);
          const tag =
            m.kind === "direct"
              ? t("ins.kindDirect", { r: m.recipient })
              : m.kind === "human"
              ? m.recipient
                ? t("ins.kindHumanPriv", { r: m.recipient })
                : t("ins.kindHumanAll")
              : m.kind === "system"
              ? "System"
              : `${t("ins.board")} · ${m.sender}`;
          return `
            <div class="ctx-msg-item ${isPriv ? "ctx-msg-priv" : ""}">
              <div class="ctx-msg-head"><span class="mono">R${m.round_num}</span> · <strong>${escapeHtml(tag)}</strong></div>
              <div class="ctx-msg-body">${escapeHtml(m.content || "")}</div>
            </div>
          `;
        })
        .join("")
    : `<p class="muted-text">${escapeHtml(t("mod.ctxNoMsgs"))}</p>`;

  const docsHtml = docs.length
    ? `<table class="stats-table"><thead><tr><th>${escapeHtml(t("mod.ctxColSec"))}</th><th>${escapeHtml(t("mod.ctxColVer"))}</th><th>${escapeHtml(t("mod.ctxColAuthor"))}</th><th class="num">${escapeHtml(t("mod.ctxColWords"))}</th></tr></thead><tbody>` +
      docs
        .map(
          (d) =>
            `<tr><td>${escapeHtml(d.title)}</td><td class="mono">v${Number(d.version || 1)}</td><td>${escapeHtml(d.author || "—")}</td><td class="mono num">${Number(d.words || 0)}</td></tr>`
        )
        .join("") +
      `</tbody></table>`
    : `<p class="muted-text">${escapeHtml(t("mod.ctxDocsEmpty"))}</p>`;

  const root = openModal(`
    <div class="modal-head">
      <h3>${icon("eye", 16)} ${escapeHtml(t("mod.ctxTitle", { agent: snap.agent_name, r: Number(snap.round_num), t: Number(snap.turn_num) }))}</h3>
      <button class="icon-btn" data-modal-cancel type="button" aria-label="${escapeHtml(t("mod.close"))}">${icon("x", 16)}</button>
    </div>
    <div class="modal-body modal-body-scroll">
      <div class="alert alert-info mb-3">${t("mod.ctxDisclaimer")}</div>
      <div class="ctx-meta-pills">
        <span class="tag tag-subtle mono">${escapeHtml(ctx.model || "—")}</span>
        <span class="tag tag-subtle">${totalVis} msgs</span>
        <span class="tag tag-subtle">${docs.length} sec</span>
        ${charCount ? `<span class="tag tag-subtle mono">${charCount.toLocaleString()} chars</span>` : ""}
      </div>

      <div class="ctx-section">
        <h4>${escapeHtml(t("mod.ctxNotesBefore"))}</h4>
        <pre class="inspector-notes">${escapeHtml(ctx.own_notes_before || "—")}</pre>
      </div>

      <div class="ctx-section">
        <h4>${escapeHtml(t("mod.ctxPeers"))}</h4>
        <div class="ctx-peer-list">${peersHtml}</div>
      </div>

      <div class="ctx-section">
        <h4>${escapeHtml(t("mod.ctxMsgs", { shown: visMsgs.length, more: totalVis > visMsgs.length ? ` / ${totalVis}` : "" }))}</h4>
        <div class="ctx-msg-list">${msgsHtml}</div>
      </div>

      <div class="ctx-section">
        <h4>${escapeHtml(t("mod.ctxDocs"))}</h4>
        <div class="table-scroll">${docsHtml}</div>
      </div>

      ${ctx.user_prompt_preview
        ? `<details class="ctx-raw-details"><summary>${escapeHtml(t("mod.ctxRaw"))}</summary><pre class="inspector-notes mt-2">${escapeHtml(ctx.user_prompt_preview)}</pre></details>`
        : ""}
    </div>
    <div class="modal-foot">
      <button class="btn btn-secondary" data-modal-cancel type="button">${escapeHtml(t("mod.close"))}</button>
    </div>
  `);

  if (root) {
    const card = root.querySelector(".modal-card");
    if (card) card.classList.add("modal-card-wide");
    root.querySelectorAll("[data-modal-cancel]").forEach((btn) => btn.addEventListener("click", closeModal));
    root.querySelector(".modal-backdrop").addEventListener("click", (ev) => {
      if (ev.target === ev.currentTarget) closeModal();
    });
  }
}

export function openForkModal(exp, roundNum) {
  if (!exp) return Promise.resolve(null);
  const r = Number(roundNum || 0);
  const defaultTitle = `${exp.title} (Fork R${r})`;
  return new Promise((resolve) => {
    const root = openModal(`
      <div class="modal-head">
        <h3>${icon("skipForward", 16)} ${escapeHtml(t("fork.title", { r }))}</h3>
        <button class="icon-btn" data-modal-cancel type="button" aria-label="${escapeHtml(t("mod.cancel"))}">${icon("x", 16)}</button>
      </div>
      <div class="modal-body">
        <p class="modal-lead">${escapeHtml(t("fork.lead", { r }))}</p>
        <div class="field mt-2">
          <label class="field-label" for="fork-title-input">${escapeHtml(t("fork.newTitle"))}</label>
          <input id="fork-title-input" class="input" type="text" maxlength="200" value="${escapeHtml(defaultTitle)}" />
        </div>
        <div class="field mt-2">
          <label class="field-label" for="fork-prompt-input">${escapeHtml(t("fork.newPrompt"))}</label>
          <textarea id="fork-prompt-input" class="input" rows="4" maxlength="6000">${escapeHtml(exp.prompt || "")}</textarea>
        </div>
        <div class="field mt-2">
          <label class="field-label" for="fork-model-input">${escapeHtml(t("fork.newModel"))}</label>
          <input id="fork-model-input" class="input mono" type="text" list="preset-models" maxlength="150" placeholder="${escapeHtml(exp.model || "")}" />
        </div>
      </div>
      <div class="modal-foot">
        <button class="btn btn-secondary" data-modal-cancel type="button">${escapeHtml(t("mod.cancel"))}</button>
        <button class="btn btn-primary" id="modal-confirm-fork" type="button">${icon("skipForward", 14)} ${escapeHtml(t("fork.submit"))}</button>
      </div>
    `);
    if (!root) {
      resolve(null);
      return;
    }
    const cancel = () => {
      closeModal();
      resolve(null);
    };
    root.querySelectorAll("[data-modal-cancel]").forEach((btn) => btn.addEventListener("click", cancel));
    root.querySelector(".modal-backdrop").addEventListener("click", (ev) => {
      if (ev.target === ev.currentTarget) cancel();
    });
    root.querySelector("#modal-confirm-fork").addEventListener("click", () => {
      const title = (root.querySelector("#fork-title-input").value || "").trim() || null;
      const promptVal = (root.querySelector("#fork-prompt-input").value || "").trim();
      const modelVal = (root.querySelector("#fork-model-input").value || "").trim() || null;
      closeModal();
      resolve({
        round: r,
        title,
        prompt: promptVal && promptVal !== (exp.prompt || "").trim() ? promptVal : null,
        model: modelVal,
      });
    });
  });
}
