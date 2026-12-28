import { apiFetch } from "../api.js";
import { promptRename, showToast } from "../components/modals.js";
import { getStatusLabel, t } from "../i18n.js";
import { icon } from "../icons.js";
import { escapeHtml } from "../markdown.js";
import { $, formatCost, formatDateTime, shortModelName, state } from "../state.js";

export function renderOverview() {
  const listEl = $("overview-list");
  const kpiEl = $("overview-kpis");
  if (!listEl || !kpiEl) return;

  const all = state.experiments || [];
  const runningCount = all.filter((e) => e.status === "running").length;
  const favCount = all.filter((e) => e.is_favorite && !e.is_archived).length;
  const liveSpend = all
    .filter((e) => e.mode === "live")
    .reduce((acc, e) => acc + Number(e.total_cost_usd || 0), 0);

  kpiEl.innerHTML = `
    <div class="kpi-card">
      <span class="kpi-label">${escapeHtml(t("ov.kpiTotal"))}</span>
      <span class="kpi-value mono">${all.filter((e) => !e.is_archived).length}</span>
    </div>
    <div class="kpi-card">
      <span class="kpi-label">${escapeHtml(t("ov.kpiActive"))}</span>
      <span class="kpi-value mono ${runningCount > 0 ? "accent-ok" : ""}">${runningCount}</span>
    </div>
    <div class="kpi-card">
      <span class="kpi-label">${escapeHtml(t("ov.kpiFavs"))}</span>
      <span class="kpi-value mono">${favCount}</span>
    </div>
    <div class="kpi-card">
      <span class="kpi-label">${escapeHtml(t("ov.kpiSpend"))}</span>
      <span class="kpi-value mono">${formatCost(liveSpend)}</span>
    </div>
  `;

  const q = state.overviewSearch.trim().toLowerCase();
  const filtered = all.filter((exp) => {
    if (state.overviewFilter === "favorites" && (!exp.is_favorite || exp.is_archived)) return false;
    if (state.overviewFilter === "archived" && !exp.is_archived) return false;
    if (state.overviewFilter === "all" && exp.is_archived) return false;
    if (q) {
      const hay = `${exp.title} ${exp.prompt} ${exp.model} ${exp.sandbox_env || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (!filtered.length) {
    const msg = q
      ? t("ov.emptySearch")
      : state.overviewFilter === "favorites"
      ? t("ov.emptyFav")
      : state.overviewFilter === "archived"
      ? t("ov.emptyArch")
      : t("ov.emptyAll");
    listEl.innerHTML = `<div class="empty-card">${icon("grid", 28)}<p>${escapeHtml(msg)}</p></div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map((exp) => {
      const isSelected = exp.id === state.currentExpId;
      const statusLabel = exp.is_paused ? getStatusLabel("paused") : getStatusLabel(exp.status);
      const statusClass = exp.is_paused ? "paused" : exp.status;
      const costText = exp.cost_missing ? "MISSING!" : formatCost(exp.total_cost_usd);
      const sandboxTag =
        exp.sandbox_env && exp.sandbox_env !== "none"
          ? `<span class="tag tag-subtle">${escapeHtml(exp.sandbox_env)}</span>`
          : "";
      const promptPreview = String(exp.prompt || "").replace(/\s+/g, " ").slice(0, 120);
      return `
        <article class="exp-card ${isSelected ? "selected" : ""}" data-open-exp="${escapeHtml(exp.id)}">
          <div class="exp-card-top">
            <div class="exp-card-title-wrap">
              <span class="status-badge status-${escapeHtml(statusClass)}">${escapeHtml(statusLabel)}</span>
              <span class="tag ${exp.mode === "live" ? "tag-live" : exp.mode === "local" ? "tag-subtle" : "tag-demo"}">${exp.mode === "live" ? "LIVE" : exp.mode === "local" ? "LOCAL" : "DEMO"}</span>
              ${sandboxTag}
            </div>
            <div class="exp-card-actions">
              <button class="icon-btn icon-btn-sm ${exp.is_favorite ? "is-fav" : ""}" type="button" data-fav-id="${escapeHtml(exp.id)}" title="${escapeHtml(t(exp.is_favorite ? "ov.favRemove" : "ov.favAdd"))}">${icon("star", 14)}</button>
              <button class="icon-btn icon-btn-sm" type="button" data-dup-id="${escapeHtml(exp.id)}" title="${escapeHtml(t("ov.dup"))}">${icon("duplicate", 14)}</button>
              <button class="icon-btn icon-btn-sm" type="button" data-rename-id="${escapeHtml(exp.id)}" title="${escapeHtml(t("ov.rename"))}">${icon("edit", 14)}</button>
              <button class="icon-btn icon-btn-sm" type="button" data-archive-id="${escapeHtml(exp.id)}" title="${escapeHtml(t(exp.is_archived ? "ov.unarchive" : "ov.archive"))}">${icon("archive", 14)}</button>
              ${exp.status === "running" ? "" : `<button class="icon-btn icon-btn-sm danger-hover" type="button" data-delete-id="${escapeHtml(exp.id)}" title="${escapeHtml(t("ov.delete"))}">${icon("trash", 14)}</button>`}
            </div>
          </div>
          <h3 class="exp-card-title">${escapeHtml(exp.title)}</h3>
          <p class="exp-card-desc">${escapeHtml(promptPreview)}${promptPreview.length >= 120 ? "…" : ""}</p>
          <div class="exp-card-meta">
            <span class="mono">${escapeHtml(shortModelName(exp.model))}</span>
            <span>${escapeHtml(t("ov.round", { n: exp.current_round }))}</span>
            <span>${escapeHtml(t("ov.calls", { done: exp.calls_made, max: exp.max_calls }))}</span>
            <span class="mono ${exp.cost_missing ? "accent-danger" : ""}">${escapeHtml(costText)}</span>
            <span class="meta-date">${escapeHtml(formatDateTime(exp.created_at))}</span>
          </div>
        </article>
      `;
    })
    .join("");
}

export function bindOverviewEvents({ onOpenExperiment, onDuplicateExperiment, onRefreshHistory, onNewExperiment }) {
  const searchEl = $("overview-search");
  if (searchEl) {
    searchEl.addEventListener("input", () => {
      state.overviewSearch = searchEl.value;
      renderOverview();
    });
  }

  document.querySelectorAll("[data-overview-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-overview-filter]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.overviewFilter = btn.dataset.overviewFilter || "all";
      renderOverview();
    });
  });

  const newBtn = $("btn-overview-new");
  if (newBtn) newBtn.addEventListener("click", () => onNewExperiment?.());

  const importBtn = $("btn-overview-import");
  const importInput = $("import-json-input");
  if (importBtn && importInput) {
    importBtn.addEventListener("click", () => importInput.click());
    importInput.addEventListener("change", async () => {
      const file = importInput.files && importInput.files[0];
      importInput.value = "";
      if (!file) return;
      try {
        const text = await file.text();
        const data = JSON.parse(text);
        const imported = await apiFetch("/api/experiments/import", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        });
        showToast(t("ov.importedToast"), "success");
        await onRefreshHistory();
        if (imported && imported.experiment && onOpenExperiment) {
          onOpenExperiment(imported.experiment.id);
        }
      } catch (err) {
        showToast(t("ov.importFailed", { msg: err.message }), "danger");
      }
    });
  }

  const listEl = $("overview-list");
  if (!listEl) return;

  listEl.addEventListener("click", async (ev) => {
    const favBtn = ev.target.closest("[data-fav-id]");
    if (favBtn) {
      ev.stopPropagation();
      const id = favBtn.dataset.favId;
      const exp = state.experiments.find((e) => e.id === id);
      if (!exp) return;
      try {
        await apiFetch(`/api/experiments/${encodeURIComponent(id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_favorite: !exp.is_favorite }),
        });
        await onRefreshHistory();
      } catch (err) {
        showToast(t("ov.errPrefix", { msg: err.message }), "danger");
      }
      return;
    }

    const archiveBtn = ev.target.closest("[data-archive-id]");
    if (archiveBtn) {
      ev.stopPropagation();
      const id = archiveBtn.dataset.archiveId;
      const exp = state.experiments.find((e) => e.id === id);
      if (!exp) return;
      try {
        await apiFetch(`/api/experiments/${encodeURIComponent(id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_archived: !exp.is_archived }),
        });
        showToast(exp.is_archived ? t("ov.restoredToast") : t("ov.archivedToast"), "success");
        await onRefreshHistory();
      } catch (err) {
        showToast(t("ov.errPrefix", { msg: err.message }), "danger");
      }
      return;
    }

    const renameBtn = ev.target.closest("[data-rename-id]");
    if (renameBtn) {
      ev.stopPropagation();
      const id = renameBtn.dataset.renameId;
      const exp = state.experiments.find((e) => e.id === id);
      if (!exp) return;
      const newTitle = await promptRename(exp.title);
      if (!newTitle || newTitle === exp.title) return;
      try {
        await apiFetch(`/api/experiments/${encodeURIComponent(id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: newTitle }),
        });
        if (state.currentExp && state.currentExp.id === id) {
          state.currentExp.title = newTitle;
          const activeTitleEl = $("active-title");
          if (activeTitleEl) activeTitleEl.textContent = newTitle;
        }
        showToast(t("ov.renamedToast"), "success");
        await onRefreshHistory();
      } catch (err) {
        showToast(t("ov.renameFailed", { msg: err.message }), "danger");
      }
      return;
    }

    const dupBtn = ev.target.closest("[data-dup-id]");
    if (dupBtn) {
      ev.stopPropagation();
      const id = dupBtn.dataset.dupId;
      const exp = state.experiments.find((e) => e.id === id);
      if (exp && onDuplicateExperiment) {
        onDuplicateExperiment(exp);
      }
      return;
    }

    const delBtn = ev.target.closest("[data-delete-id]");
    if (delBtn) {
      ev.stopPropagation();
      const id = delBtn.dataset.deleteId;
      try {
        await apiFetch(`/api/experiments/${encodeURIComponent(id)}`, { method: "DELETE" });
        showToast(t("ov.deletedToast"), "info");
        await onRefreshHistory(id);
      } catch (err) {
        showToast(t("ov.deleteFailed", { msg: err.message }), "danger");
      }
      return;
    }

    const card = ev.target.closest("[data-open-exp]");
    if (card && onOpenExperiment) {
      onOpenExperiment(card.dataset.openExp);
    }
  });
}
