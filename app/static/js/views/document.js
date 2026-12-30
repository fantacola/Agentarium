import { apiFetch } from "../api.js";
import { showToast } from "../components/modals.js";
import { isEnglish, t } from "../i18n.js";
import { icon, renderAgentAvatar } from "../icons.js";
import { copyToClipboard, escapeHtml, renderSafeMarkdown } from "../markdown.js";
import { $, formatCost, getAgentColor, shortModelName, state } from "../state.js";

let jumpToMessageHandler = null;
let analysisLoadingExpId = null;

function triggerDownload(url) {
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

export function setDocSubTab(tabName) {
  state.docSubTab = tabName === "doc" ? "doc" : "report";
  document.querySelectorAll("[data-doc-subtab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.docSubtab === state.docSubTab);
  });
  const reportPanel = $("report-panel");
  const docPanel = $("doc-panel");
  if (reportPanel) reportPanel.classList.toggle("hidden", state.docSubTab !== "report");
  if (docPanel) docPanel.classList.toggle("hidden", state.docSubTab !== "doc");
  if (state.docSubTab === "report") {
    loadAndRenderReport();
  }
}

export async function loadAndRenderReport() {
  const container = $("report-content");
  if (!container) return;
  if (!state.currentExpId) {
    container.innerHTML = `<div class="empty-card">${icon("fileText", 28)}<p>${escapeHtml(t("rep.empty"))}</p></div>`;
    return;
  }

  const reqExpId = state.currentExpId;
  let report;
  try {
    const langParam = state.lang === "de" ? "de" : "en";
    report = await apiFetch(`/api/experiments/${encodeURIComponent(reqExpId)}/report?lang=${langParam}`);
  } catch (err) {
    if (reqExpId !== state.currentExpId) return;
    container.innerHTML = `<div class="alert alert-danger">${escapeHtml(t("rep.loadErr", { msg: err.message }))}</div>`;
    return;
  }
  if (reqExpId !== state.currentExpId) return;

  const k = report.kpis || {};
  const goal = report.goal || {};
  const briefings = goal.briefings || [];
  const diagnostics = report.diagnostics || [];
  const ai = report.ai_analysis || null;
  const bullets = report.summary_bullets || [];
  const timeline = report.timeline || [];
  const agents = report.agent_metrics || [];
  const dmPairs = report.top_dm_pairs || [];
  const rounds = report.rounds_breakdown || [];
  const docSum = report.document_summary || {};
  const tokEcon = report.token_economy || {};
  const hasTokenEcon = Boolean(tokEcon.enabled);
  const isRunning = Boolean(state.currentExp && state.currentExp.status === "running");
  const isAnalyzing = analysisLoadingExpId === reqExpId;

  const renderEvidenceChips = (ids) => {
    if (!Array.isArray(ids) || !ids.length) return "";
    return ` <span class="evidence-chips">${ids
      .map(
        (id) =>
          `<button class="evidence-chip mono" type="button" data-report-jump="${escapeHtml(id)}">#${escapeHtml(id)}</button>`
      )
      .join("")}</span>`;
  };

  // Goal & secret briefings card
  const briefingsHtml = briefings.length
    ? `
      <details class="briefings-inline mt-2">
        <summary>${escapeHtml(t("rep.briefingsSummary", { n: briefings.length }))}</summary>
        <div class="briefings-inline-list">
          ${briefings
            .map(
              (b) => `
                <div class="briefing-inline-item">
                  <div class="briefing-inline-head">
                    <strong>${escapeHtml(b.agent)}</strong>
                    ${b.message_id != null ? renderEvidenceChips([b.message_id]) : ""}
                  </div>
                  <div class="briefing-inline-body">${escapeHtml(b.content || "")}</div>
                </div>
              `
            )
            .join("")}
        </div>
      </details>
    `
    : "";

  const goalCardHtml = `
    <div class="surface-block goal-card">
      <div class="block-head">
        <h2>${icon("target", 15)} ${escapeHtml(t("rep.goalTitle"))}</h2>
        <span class="badge mono">${escapeHtml(k.execution_mode_label || "Classic")}</span>
      </div>
      <p class="goal-prompt">${escapeHtml(goal.prompt || (state.currentExp ? state.currentExp.prompt : ""))}</p>
      ${briefingsHtml}
    </div>
  `;

  // Deep Analysis hero card
  let analysisBodyHtml = "";
  const analyzeBtnLabel = isAnalyzing
    ? t("rep.analyzing")
    : ai
      ? t("rep.reanalyze")
      : t("rep.runAnalysis");

  if (ai && ai.goal_verdict) {
    const statusKey = ["achieved", "partial", "not_achieved", "open_ended"].includes(ai.goal_status)
      ? ai.goal_status
      : "partial";
    const rc = ai.root_cause || {};
    const rcKey = ["model", "prompt", "mode", "mixed", "none"].includes(rc.primary) ? rc.primary : "mixed";
    const isLlm = ai.source === "llm";
    const srcText = isLlm
      ? `${t("rep.sourceLlm")} · ${shortModelName(ai.evaluator_model || "")} · ${formatCost(ai.cost_usd || 0)}`
      : `${t("rep.sourceHeuristic")} · $0.00`;

    const highlightsList = (ai.highlights || []).map((h) => String(h || "").trim()).filter(Boolean);
    const highlightsHtml = highlightsList.length
      ? `
        <div class="analysis-highlights mt-3">
          <h3>${escapeHtml(t("rep.atAGlance"))}</h3>
          <ul class="analysis-list">${highlightsList.map((h) => `<li>${escapeHtml(h)}</li>`).join("")}</ul>
        </div>
      `
      : "";
    const storyList = (ai.story || []).filter((ch) => ch && (ch.title || ch.summary));
    const storyHtml = storyList.length
      ? `
        <div class="analysis-sub story-section mt-3">
          <h3>${escapeHtml(t("rep.storyTitle"))}</h3>
          <ol class="story-timeline">
            ${storyList
              .map(
                (ch, idx) => `
                  <li class="story-chapter">
                    <span class="story-num mono">${idx + 1}</span>
                    <div class="story-body">
                      <div class="story-head">
                        ${ch.rounds ? `<span class="story-rounds mono">${escapeHtml(ch.rounds)}</span>` : ""}
                        <strong class="story-title">${escapeHtml(ch.title || "")}</strong>
                      </div>
                      <p class="story-summary">${escapeHtml(ch.summary || "")}${renderEvidenceChips(ch.evidence_ids)}</p>
                    </div>
                  </li>
                `
              )
              .join("")}
          </ol>
        </div>
      `
      : "";
    const workedHtml = (ai.what_worked || [])
      .map((item) => `<li>${escapeHtml(item.point || "")}${renderEvidenceChips(item.evidence_ids)}</li>`)
      .join("");
    const wrongHtml = (ai.what_went_wrong || [])
      .map((item) => `<li>${escapeHtml(item.point || "")}${renderEvidenceChips(item.evidence_ids)}</li>`)
      .join("");
    const modelCmpHtml = (ai.model_comparison || []).length
      ? `
        <div class="analysis-sub mt-3">
          <h3>${escapeHtml(t("rep.modelCompare"))}</h3>
          <div class="model-compare-grid">
            ${ai.model_comparison
              .map(
                (mc) => `
                  <div class="mc-card">
                    <div class="mc-head">
                      ${renderAgentAvatar(mc.agent || "", getAgentColor(mc.agent || ""), 20)}
                      <div>
                        <strong>${escapeHtml(mc.agent || "")}</strong>
                        <div class="muted-text mono" style="font-size:10.5px">${escapeHtml(mc.model || "")}</div>
                      </div>
                    </div>
                    <p class="mc-obs">${escapeHtml(mc.observation || "")}</p>
                  </div>
                `
              )
              .join("")}
          </div>
        </div>
      `
      : "";
    const suggHtml = (ai.suggestions || []).length
      ? `
        <div class="analysis-sub mt-3">
          <h3>${escapeHtml(t("rep.suggestions"))}</h3>
          <ul class="analysis-list suggestions-list">${ai.suggestions.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>
        </div>
      `
      : "";
    const fallbackHtml = ai.fallback_reason
      ? `<div class="analysis-fallback">${icon("info", 13)} <span>${escapeHtml(t("rep.fallbackNote", { reason: ai.fallback_reason }))}</span></div>`
      : "";

    analysisBodyHtml = `
      <div class="analysis-verdict-row">
        <span class="verdict-pill verdict-${escapeHtml(statusKey)}">${escapeHtml(t(`rep.verdict.${statusKey}`))}</span>
        <span class="analysis-source mono">${escapeHtml(srcText)}</span>
      </div>
      <p class="analysis-verdict-text">${escapeHtml(ai.goal_verdict)}</p>
      ${fallbackHtml}
      ${highlightsHtml}
      ${storyHtml}
      <div class="analysis-split mt-3">
        <div class="analysis-col analysis-col-ok">
          <h3>${escapeHtml(t("rep.whatWorked"))}</h3>
          <ul class="analysis-list">${workedHtml || `<li class="muted-text">—</li>`}</ul>
        </div>
        <div class="analysis-col analysis-col-bad">
          <h3>${escapeHtml(t("rep.whatWrong"))}</h3>
          <ul class="analysis-list">${wrongHtml || `<li class="muted-text">—</li>`}</ul>
        </div>
      </div>
      ${
        rc.explanation
          ? `
            <div class="root-cause-box mt-3">
              <div class="rc-head">
                <strong>${escapeHtml(t("rep.rootCause"))}</strong>
                <span class="rc-badge">${escapeHtml(t(`rep.rc.${rcKey}`))}</span>
              </div>
              <p>${escapeHtml(rc.explanation)}</p>
            </div>
          `
          : ""
      }
      ${modelCmpHtml}
      ${suggHtml}
      <div class="analysis-disclaimer mt-3">${icon("info", 13)} <span>${escapeHtml(t("rep.analysisDisclaimer"))}</span></div>
    `;
  } else {
    analysisBodyHtml = `<p class="muted-text" style="margin:0">${escapeHtml(t("rep.analysisEmpty"))}</p>`;
  }

  const isLiveExp = Boolean(state.currentExp && state.currentExp.mode === "live");
  const livePrivacyHtml = isLiveExp
    ? `<div class="analysis-privacy">${icon("lock", 13)} <span>${escapeHtml(t("rep.livePrivacyNotice"))}</span></div>`
    : "";
  const analysisCardHtml = `
    <div class="surface-block analysis-card mt-3">
      <div class="block-head">
        <h2>${icon("sparkles", 15)} ${escapeHtml(t("rep.analysisTitle"))} <span class="cat-badge cat-ai">${escapeHtml(t("rep.catAi"))}</span></h2>
        <button class="btn btn-secondary btn-sm" type="button" data-run-ai-analysis ${isRunning || isAnalyzing ? "disabled" : ""}>
          ${icon("refresh", 13)} ${escapeHtml(analyzeBtnLabel)}
        </button>
      </div>
      ${livePrivacyHtml}
      ${analysisBodyHtml}
    </div>
  `;

  // Measured diagnostics strip
  const economyCardHtml = hasTokenEcon
    ? `
      <div class="surface-block mt-3">
        <h2>${icon("zap", 15)} ${escapeHtml(t("rep.tokenEconomyTitle"))} <span class="cat-badge cat-measured">${escapeHtml(t("rep.catMeasured"))}</span></h2>
        <div class="kpi-grid report-kpis">
          <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.survivors"))}</span><span class="kpi-value mono accent-ok">${Number(tokEcon.survivors_count || 0)}</span></div>
          <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.eliminated"))}</span><span class="kpi-value mono ${Number(tokEcon.eliminated_count || 0) > 0 ? "accent-danger" : ""}">${Number(tokEcon.eliminated_count || 0)}</span></div>
          <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.transferVolume"))}</span><span class="kpi-value mono">${Number(tokEcon.total_transferred || 0)} (${Number(tokEcon.transfer_count || 0)}×)</span></div>
          <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.gini"))}</span><span class="kpi-value mono">${Number(tokEcon.gini_coefficient || 0).toFixed(3)}</span></div>
        </div>
        <div class="dm-pairs-wrap mt-2">
          ${
            (tokEcon.transfers || []).length
              ? (tokEcon.transfers || [])
                  .map(
                    (tr) =>
                      `<button class="dm-pair-chip evidence-chip mono" type="button" data-report-jump="${escapeHtml(tr.message_id)}">R${Number(tr.round_num || 0)}: ${escapeHtml(tr.sender)} → ${escapeHtml(tr.recipient)} (${Number(tr.amount || 0)} tok)</button>`
                  )
                  .join("")
              : `<p class="muted-text">${escapeHtml(t("rep.noTransfers"))}</p>`
          }
        </div>
      </div>
    `
    : "";

  const diagHtml = diagnostics.length
    ? `
      <div class="surface-block mt-3">
        <h2>${icon("activity", 15)} ${escapeHtml(t("rep.diagnostics"))} <span class="cat-badge cat-derived">${escapeHtml(t("rep.catDerived"))}</span></h2>
        <div class="diag-list">
          ${diagnostics
            .map(
              (d) => `
                <div class="diag-item diag-${escapeHtml(d.severity || "info")}">
                  <div class="diag-body">
                    <strong>${escapeHtml(d.title || "")}</strong>
                    <span>${escapeHtml(d.detail || "")}</span>
                  </div>
                  ${renderEvidenceChips(d.message_ids)}
                </div>
              `
            )
            .join("")}
        </div>
      </div>
    `
    : "";

  const maxRoundMsgs = Math.max(1, ...rounds.map((r) => (r.board || 0) + (r.direct || 0)));

  const bulletsHtml = bullets.map((b) => `<li>${escapeHtml(b)}</li>`).join("");

  const timelineHtml = timeline.length
    ? timeline
        .map((ev) => {
          const clickable = ev.message_id != null;
          return `
            <div class="tl-item ${clickable ? "tl-clickable" : ""}" ${clickable ? `data-report-jump="${escapeHtml(ev.message_id)}"` : ""}>
              <span class="tl-round mono">R${Number(ev.round_num || 0)}</span>
              <div class="tl-body">
                <div class="tl-label">${escapeHtml(ev.label)}</div>
                <div class="tl-detail">${escapeHtml(ev.detail || "")}</div>
              </div>
              ${clickable ? `<span class="tl-link">${escapeHtml(t("rep.show"))}</span>` : ""}
            </div>
          `;
        })
        .join("")
    : `<p class="muted-text">${escapeHtml(t("rep.noEvents"))}</p>`;

  const dmPairsHtml = dmPairs.length
    ? dmPairs
        .map(
          (p) =>
            `<span class="dm-pair-chip"><span class="mono">${escapeHtml(p.source)} → ${escapeHtml(p.target)}</span> <strong>${p.count}×</strong></span>`
        )
        .join("")
    : `<p class="muted-text">${escapeHtml(t("rep.noDms"))}</p>`;

  const roundsChartHtml = rounds.length
    ? rounds
        .map((r) => {
          const tot = (r.board || 0) + (r.direct || 0);
          const bPct = Math.round(((r.board || 0) / maxRoundMsgs) * 100);
          const dPct = Math.round(((r.direct || 0) / maxRoundMsgs) * 100);
          return `
            <div class="rb-row">
              <span class="rb-label mono">R${r.round_num}</span>
              <div class="rb-track" title="${escapeHtml(t("rep.barTooltip", { b: r.board, d: r.direct, doc: r.doc_updates }))}">
                <div class="rb-seg rb-board" style="width:${bPct}%"></div>
                <div class="rb-seg rb-dm" style="width:${dPct}%"></div>
              </div>
              <span class="rb-meta mono">${tot} · ${formatCost(r.cost_usd)}</span>
            </div>
          `;
        })
        .join("")
    : `<p class="muted-text">${escapeHtml(t("rep.noRounds"))}</p>`;

  const agentRows = agents
    .map(
      (a) => `
        <tr>
          <td>
            <div class="stat-agent-cell">
              ${renderAgentAvatar(a.name, a.color, 22)}
              <div>
                <div>${escapeHtml(a.name)}</div>
                <div class="muted-text mono" style="font-size:10.5px">${escapeHtml(shortModelName(a.model))}</div>
              </div>
            </div>
          </td>
          <td class="mono num">${a.turns}</td>
          <td class="mono num">${a.message_share_pct}%</td>
          <td class="mono num">${a.board_messages}</td>
          <td class="mono num">${a.dm_sent} / ${a.dm_received}</td>
          <td class="mono num">${a.doc_updates}</td>
          <td class="mono num">${a.pass_turns || 0}</td>
          <td class="mono num"><span class="badge-add">+${a.memory_added}</span> / <span class="badge-rem">−${a.memory_removed}</span></td>
          <td class="mono num">${Math.round((a.repetition_rate || 0) * 100)}%</td>
          <td class="mono num">${a.avg_latency_ms} ms</td>
          ${hasTokenEcon ? `<td class="mono num">${a.token_balance != null ? `${a.token_balance}/${a.initial_token_budget ?? a.token_balance}` : "—"}</td>` : ""}
          <td class="mono num">${formatCost(a.cost_usd)}</td>
        </tr>
      `
    )
    .join("");

  const finalHtml = docSum.final_section_title
    ? `
      <div class="surface-block mt-4">
        <div class="block-head">
          <h2>${escapeHtml(t("rep.finalExcerpt", { title: docSum.final_section_title }))}</h2>
          <button class="btn btn-secondary btn-sm" type="button" data-open-full-doc>${escapeHtml(t("rep.openFullDoc"))}</button>
        </div>
        <div class="doc-excerpt">${escapeHtml(docSum.final_section_excerpt || "")}${(docSum.final_section_excerpt || "").length >= 700 ? "…" : ""}</div>
      </div>
    `
    : "";

  container.innerHTML = `
    ${goalCardHtml}
    ${analysisCardHtml}
    ${economyCardHtml}
    ${diagHtml}

    <div class="kpi-grid report-kpis mt-3">
      <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.rounds"))}</span><span class="kpi-value mono">${k.rounds}</span></div>
      <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.calls"))}</span><span class="kpi-value mono">${k.calls_made}/${k.max_calls}</span></div>
      <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.dmShare"))}</span><span class="kpi-value mono">${Math.round((k.dm_ratio || 0) * 100)}%</span></div>
      <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.docWords"))}</span><span class="kpi-value mono">${k.doc_words} W.</span></div>
      <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.cost"))}</span><span class="kpi-value mono">${formatCost(k.total_cost_usd)}</span></div>
      <div class="kpi-card"><span class="kpi-label">${escapeHtml(t("rep.costPerRound"))}</span><span class="kpi-value mono">${formatCost(k.cost_per_round)}</span></div>
    </div>

    ${
      Number(k.analysis_cost_usd || 0) > 0
        ? `<div class="report-cost-strip mono">${escapeHtml(t("rep.costBreakdown", { exp: formatCost(k.experiment_cost_usd || 0), ai: formatCost(k.analysis_cost_usd || 0), tot: formatCost(k.total_cost_usd || 0), rem: formatCost(k.remaining_budget_usd || 0) }))}</div>`
        : ""
    }

    <div class="report-note">${icon("info", 14)} <span class="cat-badge cat-measured">${escapeHtml(t("rep.catMeasured"))}</span> <span>${escapeHtml(report.note || "")}</span> · <strong>${escapeHtml(k.execution_mode_label || "Classic")}</strong></div>

    <div class="report-grid mt-3">
      <div class="surface-block">
        <h2>${escapeHtml(t("rep.summary"))}</h2>
        <ul class="report-bullets">${bulletsHtml}</ul>
      </div>
      <div class="surface-block">
        <h2>${escapeHtml(t("rep.roundsAndDms"))}</h2>
        <div class="rb-list">${roundsChartHtml}</div>
        <div class="rb-legend">
          <span><i class="rb-swatch rb-board"></i>${escapeHtml(t("lv.filterBoard"))}</span>
          <span><i class="rb-swatch rb-dm"></i>${escapeHtml(t("lv.filterDirect"))}</span>
        </div>
        <div class="dm-pairs-wrap mt-3">${dmPairsHtml}</div>
      </div>
    </div>

    <div class="surface-block mt-4">
      <h2>${escapeHtml(t("rep.timeline"))}</h2>
      <div class="tl-list">${timelineHtml}</div>
    </div>

    <div class="surface-block mt-4">
      <h2>${escapeHtml(t("rep.metrics"))} <span class="cat-badge cat-measured">${escapeHtml(t("rep.catMeasured"))}</span></h2>
      <div class="table-scroll">
        <table class="stats-table">
          <thead>
            <tr>
              <th>${escapeHtml(t("rep.colAgent"))}</th>
              <th class="num">${escapeHtml(t("rep.colTurns"))}</th>
              <th class="num">${escapeHtml(t("rep.colShare"))}</th>
              <th class="num">${escapeHtml(t("rep.colBoard"))}</th>
              <th class="num">${escapeHtml(t("rep.colDm"))}</th>
              <th class="num">${escapeHtml(t("rep.colDoc"))}</th>
              <th class="num">${escapeHtml(t("rep.colWait"))}</th>
              <th class="num">${escapeHtml(t("rep.colMemory"))}</th>
              <th class="num">${escapeHtml(t("rep.colRepeat"))}</th>
              <th class="num">${escapeHtml(t("rep.colLatency"))}</th>
              ${hasTokenEcon ? `<th class="num">${escapeHtml(t("rep.colTokens"))}</th>` : ""}
              <th class="num">${escapeHtml(t("rep.colCost"))}</th>
            </tr>
          </thead>
          <tbody>${agentRows}</tbody>
        </table>
      </div>
    </div>

    ${finalHtml}
  `;
}

export function renderDocumentView() {
  const view = $("document-view");
  const stats = $("doc-stats");
  const copyDocBtn = $("btn-copy-doc");
  const btnMd = $("btn-export-doc-md");
  const btnHtml = $("btn-export-doc-html");
  const btnExpJson = $("btn-export-json");
  const btnExpMd = $("btn-export-md");
  const btnReportHtml = $("btn-export-report-html");
  const titleEl = $("doc-page-title");

  if (!view) return;
  const hasExp = Boolean(state.currentExpId);
  if (btnExpJson) btnExpJson.disabled = !hasExp;
  if (btnExpMd) btnExpMd.disabled = !hasExp;
  if (btnReportHtml) btnReportHtml.disabled = !hasExp;
  if (titleEl) titleEl.textContent = state.currentExp ? state.currentExp.title : t("nav.document");

  const sections = state.documentSections || [];
  const totalWords = sections.reduce(
    (acc, s) => acc + String(s.content || "").trim().split(/\s+/).filter(Boolean).length,
    0
  );
  if (stats) {
    const s = isEnglish() ? (sections.length === 1 ? "" : "s") : (sections.length === 1 ? "" : "e");
    stats.textContent = t("doc.statsFmt", { sec: sections.length, s, words: totalWords });
  }
  if (copyDocBtn) copyDocBtn.disabled = sections.length === 0;
  if (btnMd) btnMd.disabled = sections.length === 0;
  if (btnHtml) btnHtml.disabled = sections.length === 0;

  if (!sections.length) {
    view.innerHTML = `<div class="empty-card">${icon("fileText", 28)}<p>${escapeHtml(t("doc.empty"))}</p></div>`;
  } else if (state.docViewMode === "raw") {
    const rawMd = sections.map((s) => `## ${s.title}\n\n${s.content}`).join("\n\n");
    view.innerHTML = `<pre class="doc-raw">${escapeHtml(rawMd)}</pre>`;
  } else {
    view.innerHTML = sections
      .map((s, idx) => {
        const color = getAgentColor(s.author);
        let cleanedContent = String(s.content || "").trim();
        const firstNewline = cleanedContent.indexOf("\n");
        if (firstNewline > 0) {
          const firstLine = cleanedContent.slice(0, firstNewline).trim();
          const hStrip = firstLine.replace(/^#{1,4}\s+/, "").trim().toLowerCase();
          const titleClean = String(s.title || "").replace(/\s*\(v\d+[^)]*\)\s*$/i, "").trim().toLowerCase();
          if (firstLine.startsWith("#") && hStrip && titleClean && (hStrip === titleClean || titleClean.startsWith(hStrip))) {
            cleanedContent = cleanedContent.slice(firstNewline + 1).trim();
          }
        }
        const words = cleanedContent.split(/\s+/).filter(Boolean).length;
        return `
          <article class="doc-section" style="border-left-color: ${escapeHtml(color)}">
            <div class="doc-sec-head">
              <h3 class="doc-sec-title">${escapeHtml(s.title)}</h3>
              <div class="doc-sec-meta-wrap">
                <span class="doc-sec-meta">${escapeHtml(s.author)} · v${Number(s.version || 1)} · ${words} W.</span>
                <button class="icon-btn icon-btn-sm" data-copy-sec="${idx}" title="${escapeHtml(t("doc.copySection"))}" type="button">${icon("copy", 13)}</button>
              </div>
            </div>
            <div class="doc-body">${renderSafeMarkdown(cleanedContent)}</div>
          </article>
        `;
      })
      .join("");
  }

  if (state.activeView === "document" && state.docSubTab === "report") {
    loadAndRenderReport();
  }
}

export function bindDocumentEvents({ onJumpToMessage } = {}) {
  jumpToMessageHandler = onJumpToMessage || null;

  document.querySelectorAll("[data-doc-subtab]").forEach((btn) => {
    btn.addEventListener("click", () => setDocSubTab(btn.dataset.docSubtab));
  });

  const reportContent = $("report-content");
  if (reportContent) {
    reportContent.addEventListener("click", async (ev) => {
      const jumpEl = ev.target.closest("[data-report-jump]");
      if (jumpEl && jumpToMessageHandler) {
        jumpToMessageHandler(jumpEl.dataset.reportJump);
        return;
      }
      if (ev.target.closest("[data-open-full-doc]")) {
        setDocSubTab("doc");
        return;
      }
      if (ev.target.closest("[data-run-ai-analysis]")) {
        if (!state.currentExpId) return;
        if (state.currentExp && state.currentExp.status === "running") {
          showToast(t("rep.analysisRunningError"), "warning");
          return;
        }
        const targetId = state.currentExpId;
        analysisLoadingExpId = targetId;
        loadAndRenderReport();
        try {
          const res = await apiFetch(`/api/experiments/${encodeURIComponent(targetId)}/report/ai-analysis`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ language: state.lang === "de" ? "de" : "en", force: true }),
          });
          if (state.currentExp && state.currentExp.id === targetId && res && res.ai_analysis) {
            state.currentExp.ai_report = res.ai_analysis;
          }
          showToast(t("rep.readyToast"), "success", 2400);
        } catch (err) {
          showToast(t("rep.analysisFailed", { msg: err.message }), "danger", 5000);
        } finally {
          if (analysisLoadingExpId === targetId) analysisLoadingExpId = null;
          if (state.currentExpId === targetId) loadAndRenderReport();
        }
      }
    });
  }

  document.querySelectorAll(".doc-view-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".doc-view-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.docViewMode = btn.dataset.docView || "rendered";
      renderDocumentView();
    });
  });

  $("btn-copy-doc").addEventListener("click", () => {
    if (!state.documentSections.length) return;
    const title = state.currentExp ? `# ${state.currentExp.title}\n\n` : "";
    const body = state.documentSections.map((s) => `## ${s.title}\n\n${s.content}`).join("\n\n");
    copyToClipboard(title + body, $("btn-copy-doc"));
  });

  $("document-view").addEventListener("click", (ev) => {
    const codeBtn = ev.target.closest(".btn-copy-code");
    if (codeBtn) {
      const pre = codeBtn.parentElement && codeBtn.parentElement.querySelector("code");
      if (pre) copyToClipboard(pre.textContent || "", codeBtn);
      return;
    }
    const secBtn = ev.target.closest("[data-copy-sec]");
    if (secBtn) {
      const sec = state.documentSections[Number(secBtn.dataset.copySec)];
      if (sec) copyToClipboard(`## ${sec.title}\n\n${sec.content}`, secBtn);
    }
  });

  $("btn-export-report-html").addEventListener("click", () => {
    if (!state.currentExpId) return;
    const langParam = state.lang === "de" ? "de" : "en";
    triggerDownload(`/api/experiments/${encodeURIComponent(state.currentExpId)}/report?format=html&lang=${langParam}`);
  });
  $("btn-export-json").addEventListener("click", () => {
    if (!state.currentExpId) return;
    triggerDownload(`/api/experiments/${encodeURIComponent(state.currentExpId)}/export?format=json`);
  });
  $("btn-export-md").addEventListener("click", () => {
    if (!state.currentExpId) return;
    triggerDownload(`/api/experiments/${encodeURIComponent(state.currentExpId)}/export?format=markdown`);
  });
  $("btn-export-doc-md").addEventListener("click", () => {
    if (!state.currentExpId) return;
    triggerDownload(`/api/experiments/${encodeURIComponent(state.currentExpId)}/document?format=markdown`);
  });
  $("btn-export-doc-html").addEventListener("click", () => {
    if (!state.currentExpId) return;
    triggerDownload(`/api/experiments/${encodeURIComponent(state.currentExpId)}/document?format=html`);
  });
}
