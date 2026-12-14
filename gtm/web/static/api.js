// Shared API client, safe DOM builder, modal, toast, and formatting helpers.
// Safe DOM construction only: all nodes are built via document.createElement + textContent.

export async function api(method, path, body) {
  const opts = {
    method,
    headers: { Accept: "application/json" },
  };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  const ctype = resp.headers.get("content-type") || "";
  const data = ctype.includes("application/json") ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const msg =
      data && typeof data === "object" && data.error
        ? data.error
        : typeof data === "string" && data
          ? data
          : `HTTP ${resp.status}`;
    throw new Error(msg);
  }
  return data;
}

export function clear(node) {
  if (node) node.replaceChildren();
}

export function el(tag, attrs = null, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [key, val] of Object.entries(attrs)) {
      if (val === undefined || val === null || val === false) continue;
      if (key === "className") {
        node.className = val;
      } else if (key === "style" && typeof val === "object") {
        Object.assign(node.style, val);
      } else if (key === "dataset" && typeof val === "object") {
        for (const [dk, dv] of Object.entries(val)) {
          if (dv !== undefined && dv !== null) node.dataset[dk] = String(dv);
        }
      } else if (key.startsWith("on") && typeof val === "function") {
        node.addEventListener(key.slice(2).toLowerCase(), val);
      } else if (key in node && (typeof val === "boolean" || key === "value" || key === "textContent")) {
        node[key] = val;
      } else if (val === true) {
        node.setAttribute(key, "");
      } else {
        node.setAttribute(key, String(val));
      }
    }
  }
  const append = (child) => {
    if (child === undefined || child === null || child === false) return;
    if (Array.isArray(child)) {
      child.forEach(append);
    } else if (child instanceof Node) {
      node.appendChild(child);
    } else {
      node.appendChild(document.createTextNode(String(child)));
    }
  };
  children.forEach(append);
  return node;
}

const dirtyChecks = new Set();
export function registerDirtyCheck(check) { dirtyChecks.add(check); return () => dirtyChecks.delete(check); }
export function hasUnsavedChanges() { return [...dirtyChecks].some((check) => { try { return Boolean(check()); } catch { return false; } }); }
export function confirmDiscardIfDirty() { return !hasUnsavedChanges() || window.confirm("You have unsaved changes. Discard them?"); }
window.addEventListener("beforeunload", (event) => { if (hasUnsavedChanges()) { event.preventDefault(); event.returnValue = ""; } });

export function toast(message, kind = "info") {
  const root = document.getElementById("toast-root");
  if (!root) return;
  const urgent = kind === "error" || kind === "warn";
  const item = el("div", { className: `toast toast-${kind}`, role: urgent ? "alert" : "status", "aria-live": urgent ? "assertive" : "polite" }, message,
    el("button", { type: "button", className: "toast-dismiss", "aria-label": "Dismiss notification", onClick: () => item.remove() }, "×"));
  root.appendChild(item);
  window.setTimeout(() => {
    item.remove();
  }, urgent ? 5500 : 3800);
}

let _modalKeyHandler = null;
let modalTrigger = null;
let modalCanClose = null;

export function closeModal() {
  if (modalCanClose && !modalCanClose()) return false;
  const root = document.getElementById("modal-root");
  if (!root) return;
  clear(root);
  root.classList.add("hidden");
  if (_modalKeyHandler) {
    window.removeEventListener("keydown", _modalKeyHandler);
    _modalKeyHandler = null;
  }
  modalCanClose = null;
  const trigger = modalTrigger; modalTrigger = null;
  if (trigger?.isConnected) trigger.focus();
  return true;
}

export function openModal({ title, subtitle = "", body, footer = null, wide = false, canClose = null, isDirty = null }) {
  const root = document.getElementById("modal-root");
  if (!root) return;
  clear(root);
  modalTrigger = document.activeElement;
  modalCanClose = canClose || (isDirty ? () => !isDirty() || window.confirm("Discard unsaved changes?") : null);

  const closeBtn = el(
    "button",
    { type: "button", className: "icon-btn", "aria-label": "Close modal", onClick: closeModal },
    "\u2715"
  );
  const head = el(
    "div",
    { className: "modal-head" },
    el(
      "div",
      null,
      el("h2", { id: "modal-title", className: "modal-title" }, title),
      subtitle ? el("p", { className: "modal-subtitle" }, subtitle) : null
    ),
    closeBtn
  );

  const bodyWrap = el("div", { className: "modal-body" }, body);
  const card = el(
    "div",
    { className: wide ? "modal-card modal-wide" : "modal-card", tabindex: "-1", onClick: (e) => e.stopPropagation() },
    head,
    bodyWrap,
    footer ? el("div", { className: "modal-foot" }, footer) : null
  );

  root.onclick = () => closeModal();
  root.appendChild(card);
  root.classList.remove("hidden");
  const focusables = () => [...card.querySelectorAll('button:not([disabled]),a[href],input:not([disabled]),textarea:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])')];
  (focusables()[0] || card).focus();

  if (_modalKeyHandler) window.removeEventListener("keydown", _modalKeyHandler);
  _modalKeyHandler = (e) => {
    if (e.key === "Escape") closeModal();
    if (e.key === "Tab") { const nodes = focusables(); if (!nodes.length) { e.preventDefault(); card.focus(); return; } const first = nodes[0], last = nodes[nodes.length - 1]; if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); } }
  };
  window.addEventListener("keydown", _modalKeyHandler);
}

export function toggleSwitch({ checked, label = "", onChange, disabled = false, title = "" }) {
  const input = el("input", {
    type: "checkbox",
    className: "toggle-input",
    checked: Boolean(checked),
    disabled,
    onChange: (e) => {
      if (onChange) onChange(e.target.checked, e);
    },
  });
  const track = el("span", { className: "toggle-track" }, el("span", { className: "toggle-knob" }));
  return el(
    "label",
    { className: "toggle-wrap", title },
    input,
    track,
    label ? el("span", { className: "toggle-label" }, label) : null
  );
}

export function formatWhen(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const target = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const diffDays = Math.round((today - target) / 86400000);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  if (diffDays === 0) return `Today ${hh}:${mm}`;
  if (diffDays === 1) return `Yesterday ${hh}:${mm}`;
  const mon = d.toLocaleString(undefined, { month: "short" });
  return `${mon} ${d.getDate()} ${hh}:${mm}`;
}

export function formatDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatCost(usd) {
  const n = Number(usd || 0);
  if (!Number.isFinite(n)) return "$0.00";
  return n > 0 && n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

export function formatNumber(n) {
  const num = Number(n || 0);
  return Number.isFinite(num) ? num.toLocaleString() : "0";
}

export function intentUrl(platform, text) {
  const encoded = encodeURIComponent(text || "");
  if ((platform || "").toLowerCase() === "linkedin") {
    return `https://www.linkedin.com/feed/?shareActive=true&text=${encoded}`;
  }
  return `https://x.com/intent/tweet?text=${encoded}`;
}

export async function copyText(text, label = "Copied to clipboard") {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text || "");
    } else {
      const ta = el("textarea", { value: text || "", style: { position: "fixed", opacity: "0" } });
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    toast(label, "ok");
  } catch {
    toast("Could not copy to clipboard", "error");
  }
}

export function insertAtCursor(textarea, snippet) {
  const start = textarea.selectionStart ?? textarea.value.length;
  const end = textarea.selectionEnd ?? textarea.value.length;
  const before = textarea.value.slice(0, start);
  const after = textarea.value.slice(end);
  textarea.value = before + snippet + after;
  const pos = start + snippet.length;
  textarea.focus();
  textarea.setSelectionRange(pos, pos);
  textarea.dispatchEvent(new Event("input", { bubbles: true }));
}

export function autoSizeTextarea(textarea) {
  if (!textarea) return;
  textarea.style.height = "auto";
  textarea.style.height = `${Math.max(110, textarea.scrollHeight + 4)}px`;
}
