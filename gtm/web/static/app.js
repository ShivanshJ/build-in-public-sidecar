import { api, clear, closeModal, hasUnsavedChanges } from "./api.js";
import { renderDrafts } from "./drafts.js";
import { renderOps } from "./ops.js";
import { renderPrompts } from "./prompts.js";

const viewRoot = document.getElementById("view");
const pageTitle = document.getElementById("page-title");
const pageSubtitle = document.getElementById("page-subtitle");
const topbarActions = document.getElementById("topbar-actions");
const sidebar = document.getElementById("sidebar");
const sidebarBackdrop = document.getElementById("sidebar-backdrop");
const mobileMenuBtn = document.getElementById("mobile-menu-btn");

let currentCleanup = null;
let routeSeq = 0;

function setTopbar({ title, subtitle = "", actions = [] }) {
  if (pageTitle) pageTitle.textContent = title || "code_gtm";
  if (pageSubtitle) pageSubtitle.textContent = subtitle || "";
  if (topbarActions) {
    clear(topbarActions);
    for (const node of actions) {
      if (node) topbarActions.appendChild(node);
    }
  }
}

function closeMobileSidebar() {
  if (sidebar) sidebar.classList.remove("open");
  if (sidebarBackdrop) sidebarBackdrop.classList.add("hidden");
  if (mobileMenuBtn) { mobileMenuBtn.setAttribute("aria-expanded", "false"); if (document.activeElement !== mobileMenuBtn) mobileMenuBtn.focus(); }
}

if (mobileMenuBtn) {
  mobileMenuBtn.addEventListener("click", () => {
    const isOpen = sidebar.classList.toggle("open");
    sidebarBackdrop.classList.toggle("hidden", !isOpen);
    mobileMenuBtn.setAttribute("aria-expanded", String(isOpen));
    if (isOpen) sidebar.querySelector("a")?.focus();
  });
}
if (sidebarBackdrop) {
  sidebarBackdrop.addEventListener("click", closeMobileSidebar);
}

function parseHash() {
  const raw = (window.location.hash || "#drafts").replace(/^#\/?/, "");
  const [pathPart, queryPart = ""] = raw.split("?");
  const segments = (pathPart || "drafts").split("/").filter(Boolean);
  const query = {};
  if (queryPart) {
    const params = new URLSearchParams(queryPart);
    for (const [k, v] of params.entries()) query[k] = v;
  }
  return {
    section: segments[0] || "drafts",
    subtab: segments[1] || "",
    query,
  };
}

function highlightNav(section) {
  const links = document.querySelectorAll(".sidebar .nav-item");
  for (const link of links) {
    link.classList.toggle("active", link.dataset.nav === section);
    if (link.dataset.nav === section) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  }
}

async function route() {
  closeMobileSidebar();
  const seq = ++routeSeq;

  closeModal();
  if (typeof currentCleanup === "function") {
    try {
      currentCleanup();
    } catch {
      // ignore cleanup errors
    }
    currentCleanup = null;
  }

  const { section, subtab, query } = parseHash();
  const isSettings = section === "settings" || (section === "ops" && subtab === "settings");
  const normalized = isSettings
    ? "settings"
    : section === "prompts" || section === "ops"
      ? section
      : "drafts";
  highlightNav(normalized);

  let cleanupFn = null;
  if (normalized === "drafts") {
    cleanupFn = await renderDrafts(viewRoot, { setTopbar, query });
  } else if (normalized === "prompts") {
    cleanupFn = await renderPrompts(viewRoot, { subtab: subtab || "main", query, setTopbar });
  } else if (normalized === "settings") {
    cleanupFn = await renderOps(viewRoot, { subtab: "settings", query, setTopbar });
  } else if (normalized === "ops") {
    cleanupFn = await renderOps(viewRoot, { subtab: subtab || "status", query, setTopbar });
  }

  if (seq === routeSeq) {
    currentCleanup = cleanupFn;
  } else if (typeof cleanupFn === "function") {
    cleanupFn();
  }
}

async function pollHealth() {
  const dot = document.getElementById("health-dot");
  const title = document.getElementById("health-title");
  const meta = document.getElementById("health-meta");
  if (!dot || !title || !meta) return;

  try {
    const d = await api("GET", "/api/status");
    const hookOk = Boolean(d.hook);
    const schedOk = Boolean(d.schedule && d.schedule.loaded);
    const [sessionsN] = d.transcripts || [0];
    const [draftsN] = d.drafts || [0];

    dot.className =
      hookOk && schedOk
        ? "status-dot dot-ok"
        : hookOk || schedOk
          ? "status-dot dot-warn"
          : "status-dot dot-muted";

    title.textContent =
      hookOk && schedOk
        ? "Pipeline Healthy"
        : hookOk
          ? "Hook On · Sched Off"
          : schedOk
            ? "Sched On · Hook Off"
            : "Manual Mode";

    meta.textContent = `${sessionsN} sessions · ${draftsN} drafts`;
  } catch {
    dot.className = "status-dot dot-error";
    title.textContent = "Server Offline";
    meta.textContent = "Check `code_gtm web`";
  }
}

let lastAcceptedHash = window.location.hash || "#drafts";
let suppressNextHashChange = false;
window.addEventListener("hashchange", () => {
  if (suppressNextHashChange) {
    suppressNextHashChange = false;
    return;
  }
  const nextHash = window.location.hash || "#drafts";
  if (nextHash === lastAcceptedHash) return;
  if (hasUnsavedChanges() && !window.confirm("You have unsaved changes. Discard them and navigate?")) {
    suppressNextHashChange = true;
    window.location.hash = lastAcceptedHash;
    return;
  }
  lastAcceptedHash = nextHash;
  route();
});

if (!window.location.hash) {
  window.location.hash = "#drafts";
} else {
  route();
}

pollHealth();
window.setInterval(pollHealth, 30000);
