import { t } from "./i18n.js";

export function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function renderInlineMd(escapedText) {
  return escapedText
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(?<!\*)\*([^*]+)\*(?!\*)/g, "<em>$1</em>");
}

export function renderSafeMarkdown(mdText) {
  const lines = String(mdText ?? "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let inCode = false;
  let codeBuf = [];
  let inUl = false;
  let inOl = false;
  let inTable = false;

  const closeLists = () => {
    if (inUl) { out.push("</ul>"); inUl = false; }
    if (inOl) { out.push("</ol>"); inOl = false; }
  };
  const closeTable = () => {
    if (inTable) { out.push("</tbody></table>"); inTable = false; }
  };

  for (const rawLine of lines) {
    const stripped = rawLine.trim();
    if (stripped.startsWith("```")) {
      closeLists();
      closeTable();
      if (inCode) {
        out.push(`<div class="code-wrap"><button class="btn-copy-code" type="button">${escapeHtml(t("doc.copy"))}</button><pre><code>${escapeHtml(codeBuf.join("\n"))}</code></pre></div>`);
        codeBuf = [];
        inCode = false;
      } else {
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      codeBuf.push(rawLine);
      continue;
    }
    if (!stripped) {
      closeLists();
      closeTable();
      continue;
    }
    if (stripped.startsWith("|") && stripped.endsWith("|") && stripped.slice(1, -1).includes("|")) {
      closeLists();
      const cells = stripped.slice(1, -1).split("|").map((c) => c.trim());
      if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
      if (!inTable) {
        inTable = true;
        out.push(`<table><thead><tr>${cells.map((c) => `<th>${renderInlineMd(escapeHtml(c))}</th>`).join("")}</tr></thead><tbody>`);
      } else {
        out.push(`<tr>${cells.map((c) => `<td>${renderInlineMd(escapeHtml(c))}</td>`).join("")}</tr>`);
      }
      continue;
    } else {
      closeTable();
    }
    const hMatch = stripped.match(/^(#{1,4})\s+(.*)$/);
    if (hMatch) {
      closeLists();
      const lvl = hMatch[1].length;
      out.push(`<h${lvl}>${renderInlineMd(escapeHtml(hMatch[2]))}</h${lvl}>`);
      continue;
    }
    const ulMatch = stripped.match(/^[-*•]\s+(.*)$/);
    if (ulMatch) {
      if (inOl) { out.push("</ol>"); inOl = false; }
      if (!inUl) { out.push("<ul>"); inUl = true; }
      out.push(`<li>${renderInlineMd(escapeHtml(ulMatch[1]))}</li>`);
      continue;
    }
    const olMatch = stripped.match(/^\d+[.)]\s+(.*)$/);
    if (olMatch) {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (!inOl) { out.push("<ol>"); inOl = true; }
      out.push(`<li>${renderInlineMd(escapeHtml(olMatch[1]))}</li>`);
      continue;
    }
    closeLists();
    out.push(`<p>${renderInlineMd(escapeHtml(stripped))}</p>`);
  }
  if (inCode) {
    out.push(`<div class="code-wrap"><button class="btn-copy-code" type="button">${escapeHtml(t("doc.copy"))}</button><pre><code>${escapeHtml(codeBuf.join("\n"))}</code></pre></div>`);
  }
  closeLists();
  closeTable();
  return out.join("\n");
}

export async function copyToClipboard(text, buttonEl = null) {
  let ok = false;
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch {
      ok = false;
    }
  }
  if (!ok) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      ok = document.execCommand("copy");
      ta.remove();
    } catch {
      ok = false;
    }
  }
  if (buttonEl && ok) {
    const prevHtml = buttonEl.innerHTML;
    buttonEl.textContent = "Kopiert";
    buttonEl.classList.add("btn-copied");
    window.setTimeout(() => {
      buttonEl.innerHTML = prevHtml;
      buttonEl.classList.remove("btn-copied");
    }, 1400);
  }
  return ok;
}
