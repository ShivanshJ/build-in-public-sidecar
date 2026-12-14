import {
  api,
  clear,
  closeModal,
  copyText,
  el,
  formatCost,
  formatDateTime,
  formatNumber,
  formatWhen,
  openModal,
  toast,
} from "./api.js";

const OPS_TABS = [
  { id: "status", label: "Status", href: "#ops/status" },
  { id: "logs", label: "Logs", href: "#ops/logs" },
  { id: "calls", label: "Model Calls", href: "#ops/calls" },
  { id: "sessions", label: "Sessions & Search", href: "#ops/sessions" },
];

function statusBadge(st) {
  const s = String(st || "").toLowerCase();
  const cls =
    s === "ok"
      ? "badge badge-ok"
      : s === "skip" || s === "skipped" || s === "running"
        ? "badge badge-warn"
        : s === "error"
          ? "badge badge-error"
          : "badge";
  return el("span", { className: cls }, st || "—");
}

export async function renderOps(root, { subtab = "status", setTopbar }) {
  if (subtab === "settings") {
    setTopbar({
      title: "Settings",
      subtitle: "Configure pipeline schedule, model defaults, API keys, and voice guides",
      actions: [],
    });
    clear(root);
    await renderSettingsView(root);
    return;
  }

  const active = OPS_TABS.some((t) => t.id === subtab) ? subtab : "status";

  setTopbar({
    title: "Operations",
    subtitle: "Monitor pipeline health, inspect run logs & model calls, and search sessions",
    actions: [
      el(
        "div",
        { className: "pill-group", role: "navigation", "aria-label": "Operations sections" },
        ...OPS_TABS.map((t) =>
          el(
            "a",
            {
              className: t.id === active ? "pill active" : "pill",
              href: t.href,
              "aria-current": t.id === active ? "page" : null,
            },
            t.label
          )
        )
      ),
    ],
  });

  clear(root);

  if (active === "status") {
    await renderStatusView(root);
  } else if (active === "logs") {
    await renderLogsView(root);
  } else if (active === "calls") {
    await renderCallsView(root);
  } else if (active === "sessions") {
    await renderSessionsView(root);
  } else if (active === "settings") {
    await renderSettingsView(root);
  }

  return () => {};
}

/* ==================== 1. Status ==================== */

async function renderStatusView(root) {
  root.appendChild(el("div", { className: "card empty-state" }, el("p", null, "Loading system status…")));
  try {
    const d = await api("GET", "/api/status");
    clear(root);

    const [sessionsN, chunksN, embeddedN, newestChunk] = d.transcripts || [0, 0, 0, "never"];
    const [draftsN, lastTick, lastDraft] = d.drafts || [0, "never", "never"];
    const totals = d.totals || { calls: 0, tin: 0, tout: 0, cost: 0 };
    const totalTokens = (totals.tin || 0) + (totals.tout || 0);

    // KPI Tiles
    root.appendChild(
      el(
        "div",
        { className: "kpi-grid" },
        el(
          "div",
          { className: "card kpi-card" },
          el("span", { className: "kpi-label" }, "Sessions"),
          el("span", { className: "kpi-value" }, formatNumber(sessionsN)),
          el("span", { className: "kpi-sub" }, `${formatNumber(chunksN)} chunks · ${formatNumber(embeddedN)} embedded`)
        ),
        el(
          "div",
          { className: "card kpi-card" },
          el("span", { className: "kpi-label" }, "Drafts"),
          el("span", { className: "kpi-value" }, formatNumber(draftsN)),
          el("span", { className: "kpi-sub" }, `Last draft ${lastDraft || "never"}`)
        ),
        el(
          "div",
          { className: "card kpi-card" },
          el("span", { className: "kpi-label" }, "Model Calls"),
          el("span", { className: "kpi-value" }, formatNumber(totals.calls || 0)),
          el("span", { className: "kpi-sub" }, `${formatNumber(totalTokens)} total tokens`)
        ),
        el(
          "div",
          { className: "card kpi-card" },
          el("span", { className: "kpi-label" }, "Total Spend"),
          el("span", { className: "kpi-value" }, formatCost(totals.cost)),
          el("span", { className: "kpi-sub" }, `Last tick ${lastTick || "never"}`)
        )
      )
    );

    // System Health + Accounts
    const sched = d.schedule || { loaded: false, times: "", command: "" };
    const healthRows = [
      el(
        "div",
        { className: "health-row" },
        el(
          "div",
          { className: "draft-meta" },
          el("span", { className: d.hook ? "status-dot dot-ok" : "status-dot dot-warn" }),
          el("strong", null, "Capture Hook")
        ),
        el("span", { className: "section-meta" }, d.hook ? "Installed" : "Not installed (`code_gtm setup`)")
      ),
      el(
        "div",
        { className: "health-row" },
        el(
          "div",
          { className: "draft-meta" },
          el("span", { className: sched.loaded ? "status-dot dot-ok" : "status-dot dot-warn" }),
          el("strong", null, "Scheduler")
        ),
        el("span", { className: "section-meta" }, sched.loaded ? `Loaded (${sched.times || "scheduled"})` : "Not loaded (`code_gtm schedule`)")
      ),
      el(
        "div",
        { className: "health-row" },
        el("strong", null, "Newest Transcript"),
        el("span", { className: "section-meta" }, newestChunk || "never")
      ),
      el(
        "div",
        { className: "health-row" },
        el("strong", null, "Home / Notify"),
        el("span", { className: "section-meta mono" }, `${d.home || ""} (${d.notify || "popup"})`)
      ),
    ];

    const accounts = d.accounts || [];
    const accountRows = accounts.map(([site, count, how, connected, synced]) =>
      el(
        "div",
        { className: "health-row" },
        el(
          "div",
          { className: "draft-meta" },
          el("span", { className: connected ? "status-dot dot-ok" : "status-dot dot-muted" }),
          el("span", { className: site === "x" ? "badge badge-x" : "badge badge-linkedin" }, site),
          el("strong", null, `${formatNumber(count)} past posts`)
        ),
        el("span", { className: "section-meta" }, `${how} · sync ${synced || "never"}`)
      )
    );

    const sources = d.sources || [];
    const sourcesRow = sources.length
      ? el(
          "div",
          { className: "draft-meta", style: { marginTop: "10px" } },
          el("span", { className: "field-label" }, "Sources:"),
          ...sources.map(([src, n]) => el("span", { className: "badge" }, `${src}: ${n}`))
        )
      : null;

    root.appendChild(
      el(
        "div",
        { className: "ops-grid" },
        el(
          "section",
          { className: "card" },
          el("div", { className: "section-header" }, el("h2", { className: "section-title" }, "System Health")),
          el("div", { className: "health-list" }, ...healthRows)
        ),
        el(
          "section",
          { className: "card" },
          el("div", { className: "section-header" }, el("h2", { className: "section-title" }, "Connected Accounts & Sources")),
          el("div", { className: "health-list" }, ...accountRows),
          sourcesRow
        )
      )
    );

    // Last Run of Each Step table
    const latest = d.latest || [];
    const latestCard = el(
      "section",
      { className: "card" },
      el("div", { className: "section-header" }, el("h2", { className: "section-title" }, "Last Run of Each Step"))
    );

    if (!latest.length) {
      latestCard.appendChild(el("div", { className: "section-meta" }, "No pipeline runs recorded yet."));
    } else {
      const tbody = el(
        "tbody",
        null,
        ...latest.map((r) => {
          const toks = (r.tokens_in || 0) + (r.tokens_out || 0);
          return el(
            "tr",
            null,
            el("td", { className: "mono" }, r.step),
            el("td", null, statusBadge(r.status)),
            el("td", { className: "section-meta" }, r.trigger || "—"),
            el("td", { className: "section-meta" }, formatWhen(r.finished_at || r.started_at)),
            el("td", { className: "mono" }, toks ? `${formatNumber(toks)} / ${formatCost(r.cost_usd)}` : "—"),
            el("td", null, r.detail || "—")
          );
        })
      );
      latestCard.appendChild(
        el(
          "div",
          { className: "table-wrap", tabindex: "0", role: "region", "aria-label": "Latest pipeline step runs" },
          el(
            "table",
            { className: "table" },
            el(
              "thead",
              null,
              el(
                "tr",
                null,
                el("th", null, "Step"),
                el("th", null, "Status"),
                el("th", null, "Trigger"),
                el("th", null, "When"),
                el("th", null, "Usage"),
                el("th", null, "Detail")
              )
            ),
            tbody
          )
        )
      );
    }
    root.appendChild(latestCard);
  } catch (err) {
    clear(root);
    root.appendChild(el("div", { className: "card empty-state" }, el("h3", null, "Failed to load status"), el("p", null, err.message)));
  }
}

/* ==================== 2. Logs ==================== */

async function renderLogsView(root) {
  let statusFilter = "";
  let stepFilter = "";

  const statusPills = el("div", { className: "pill-group", role: "group", "aria-label": "Filter logs by status" });
  const stepSelect = el(
    "select",
    {
      className: "select select-sm",
      onChange: (e) => {
        stepFilter = e.target.value;
        loadLogs();
      },
    },
    ...["", "tick", "capture", "embed", "sync", "draft", "chains", "learn"].map((s) =>
      el("option", { value: s }, s ? `Step: ${s}` : "All steps")
    )
  );
  const tableHost = el("section", { className: "card" });

  root.appendChild(
    el(
      "div",
      { className: "card toolbar" },
      el("div", { className: "toolbar-group" }, statusPills, stepSelect),
      el("button", { type: "button", className: "btn btn-sm", onClick: () => loadLogs() }, "Refresh")
    )
  );
  root.appendChild(tableHost);

  function renderPills() {
    clear(statusPills);
    const opts = [
      { value: "", label: "All" },
      { value: "ok", label: "OK" },
      { value: "skip", label: "Skip" },
      { value: "error", label: "Error" },
    ];
    for (const o of opts) {
      statusPills.appendChild(
        el(
          "button",
          {
            type: "button",
            className: statusFilter === o.value ? "pill active" : "pill",
            "aria-pressed": statusFilter === o.value ? "true" : "false",
            onClick: () => {
              statusFilter = o.value;
              renderPills();
              loadLogs();
            },
          },
          o.label
        )
      );
    }
  }

  async function loadLogs() {
    clear(tableHost);
    tableHost.appendChild(el("div", { className: "loading-state" }, "Loading logs…"));
    try {
      const params = new URLSearchParams({ limit: "150" });
      if (statusFilter) params.set("status", statusFilter);
      if (stepFilter) params.set("step", stepFilter);
      const res = await api("GET", `/api/logs?${params.toString()}`);
      const logs = res.logs || [];
      clear(tableHost);

      if (!logs.length) {
        tableHost.appendChild(
          el("div", { className: "empty-state" }, el("h3", null, "No matching runs"), el("p", null, "Adjust filters or run a pipeline step."))
        );
        return;
      }

      const tbody = el(
        "tbody",
        null,
        ...logs.map((r) => {
          const toks = (r.tokens_in || 0) + (r.tokens_out || 0);
          return el(
            "tr",
            null,
            el("td", { className: "section-meta" }, formatDateTime(r.started_at || r.finished_at)),
            el("td", { className: "mono" }, r.step),
            el("td", { className: "section-meta" }, r.trigger || "—"),
            el("td", null, statusBadge(r.status)),
            el("td", { className: "mono" }, toks ? formatNumber(toks) : "—"),
            el("td", { className: "mono" }, r.cost_usd ? formatCost(r.cost_usd) : "—"),
            el("td", null, r.detail || "—")
          );
        })
      );

      tableHost.appendChild(
        el(
          "div",
          { className: "table-wrap", tabindex: "0", role: "region", "aria-label": "Pipeline run logs" },
          el(
            "table",
            { className: "table" },
            el(
              "thead",
              null,
              el(
                "tr",
                null,
                el("th", null, "Time"),
                el("th", null, "Step"),
                el("th", null, "Trigger"),
                el("th", null, "Status"),
                el("th", null, "Tokens"),
                el("th", null, "Cost"),
                el("th", null, "Detail")
              )
            ),
            tbody
          )
        )
      );
    } catch (err) {
      clear(tableHost);
      tableHost.appendChild(el("div", { className: "loading-state" }, el("p", null, err.message), el("button", { type: "button", className: "btn btn-sm", onClick: loadLogs }, "Retry")));
    }
  }

  renderPills();
  await loadLogs();
}

/* ==================== 3. Model Calls ==================== */

async function renderCallsView(root) {
  root.appendChild(el("div", { className: "card empty-state loading-state" }, el("p", null, "Loading model calls…")));
  try {
    const res = await api("GET", "/api/calls?limit=50");
    const calls = res.calls || [];
    clear(root);

    if (!calls.length) {
      root.appendChild(
        el("div", { className: "card empty-state" }, el("h3", null, "No model calls yet"), el("p", null, "LLM calls made during drafting, learning, or prompt chains appear here."))
      );
      return;
    }

    const list = el("div", { style: { display: "flex", flexDirection: "column", gap: "14px" } });
    for (const c of calls) {
      const detailBox = el("div", { className: "hidden", style: { display: "flex", flexDirection: "column", gap: "12px" } });
      let loaded = false;
      let expanded = false;

      const toggleBtn = el("button", { type: "button", className: "btn btn-sm" }, "Inspect");

      const toggle = async () => {
        expanded = !expanded;
        detailBox.classList.toggle("hidden", !expanded);
        toggleBtn.textContent = expanded ? "Hide" : "Inspect";
        if (expanded && !loaded) {
          clear(detailBox);
          detailBox.appendChild(el("div", { className: "section-meta" }, "Loading prompt & answer…"));
          try {
            const full = await api("GET", `/api/calls/${c.id}`);
            const item = full.call || {};
            loaded = true;
            clear(detailBox);
            detailBox.appendChild(
              el(
                "div",
                { className: "field" },
                el(
                  "div",
                  { className: "draft-head" },
                  el("span", { className: "field-label" }, `Answer (${(item.output || "").length.toLocaleString()} chars)`),
                  el("button", { type: "button", className: "btn btn-sm", onClick: () => copyText(item.output || "", "Copied answer") }, "Copy Answer")
                ),
                el("div", { className: "well" }, el("pre", { className: "code-block" }, item.output || "(empty)"))
              ),
              el(
                "div",
                { className: "field" },
                el(
                  "div",
                  { className: "draft-head" },
                  el("span", { className: "field-label" }, `Prompt (${(item.prompt || "").length.toLocaleString()} chars)`),
                  el("button", { type: "button", className: "btn btn-sm", onClick: () => copyText(item.prompt || "", "Copied prompt") }, "Copy Prompt")
                ),
                el("div", { className: "well" }, el("pre", { className: "code-block" }, item.prompt || "(empty)"))
              )
            );
          } catch (err) {
            clear(detailBox);
            detailBox.appendChild(el("div", { className: "section-meta", style: { color: "var(--error)" } }, err.message));
          }
        }
      };

      toggleBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        toggle();
      });

      const head = el(
        "button",
        { type: "button", className: "accordion-head", "aria-expanded": "false", onClick: () => { toggle(); head.setAttribute("aria-expanded", String(!expanded)); } },
        el(
          "div",
          { className: "draft-meta" },
          el("span", { className: c.ok ? "badge badge-ok" : "badge badge-error" }, c.ok ? "OK" : "ERROR"),
          el("strong", null, c.purpose || c.step || `Call #${c.id}`),
          c.step ? el("span", { className: "badge" }, c.step) : null,
          el("span", { className: "section-meta mono" }, `${Number(c.seconds || 0).toFixed(1)}s`),
          el("span", { className: "section-meta mono" }, `${formatNumber(c.tokens_in)}→${formatNumber(c.tokens_out)} tok`),
          el("span", { className: "section-meta mono" }, formatCost(c.cost_usd))
        ),
        el(
          "div",
          { className: "draft-meta" },
          el("span", { className: "section-meta" }, formatWhen(c.started_at)),
          toggleBtn
        )
      );

      list.appendChild(
        el(
          "article",
          { className: "card accordion-card" },
          head,
          c.output_preview
            ? el("div", { className: "section-meta", style: { whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" } }, c.output_preview)
            : null,
          detailBox
        )
      );
    }

    root.appendChild(list);
  } catch (err) {
    clear(root);
    root.appendChild(el("div", { className: "card empty-state loading-state" }, el("h3", null, "Failed to load calls"), el("p", null, err.message), el("button", { type: "button", className: "btn", onClick: () => renderCallsView(root) }, "Retry")));
  }
}

/* ==================== 4. Sessions & Search ==================== */

async function openSessionModal(sessionId) {
  try {
    const res = await api("GET", `/api/sessions/${encodeURIComponent(sessionId)}`);
    const sess = res.session || {};
    const chunks = res.chunks || [];

    const body = el(
      "div",
      { style: { display: "flex", flexDirection: "column", gap: "10px" } },
      chunks.length
        ? chunks.map((ch) =>
            el(
              "div",
              { className: "well", style: { display: "flex", flexDirection: "column", gap: "6px" } },
              el(
                "div",
                { className: "draft-head" },
                el(
                  "span",
                  { className: ch.role === "user" ? "badge badge-accent" : ch.role === "summary" ? "badge badge-warn" : "badge" },
                  ch.role || "chunk"
                ),
                el("span", { className: "section-meta" }, formatDateTime(ch.ts))
              ),
              el("pre", { className: "code-block", style: { maxHeight: "220px" } }, ch.text || "")
            )
          )
        : el("div", { className: "section-meta" }, "No transcript chunks recorded for this session.")
    );

    openModal({
      title: sess.project || sessionId,
      subtitle: `Session ${sessionId} · ${chunks.length} chunks`,
      wide: true,
      body,
      footer: [el("button", { type: "button", className: "btn btn-primary", onClick: closeModal }, "Close")],
    });
  } catch (err) {
    toast(`Could not load session: ${err.message}`, "error");
  }
}

async function renderSessionsView(root) {
  const searchInput = el("input", {
    type: "search",
    className: "input",
    style: { flex: "1", minWidth: "240px" },
    placeholder: "Search across captured coding sessions…",
  });
  const searchResults = el("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } });

  async function runSearch() {
    const q = searchInput.value.trim();
    clear(searchResults);
    if (!q) return;
    searchResults.appendChild(el("div", { className: "section-meta" }, "Searching…"));
    try {
      const res = await api("GET", `/api/search?q=${encodeURIComponent(q)}&k=15`);
      const hits = res.results || [];
      clear(searchResults);
      if (!hits.length) {
        searchResults.appendChild(el("div", { className: "section-meta" }, `No results for "${q}".`));
        return;
      }
      for (const h of hits) {
        searchResults.appendChild(
          el(
            "div",
            { className: "card-sm", style: { display: "flex", flexDirection: "column", gap: "6px" } },
            el(
              "div",
              { className: "draft-head" },
              el(
                "div",
                { className: "draft-meta" },
                el("span", { className: "badge badge-accent" }, h.project || "session"),
                el("span", { className: "badge" }, h.role || "chunk"),
                el("span", { className: "section-meta" }, formatWhen(h.ts))
              ),
              el(
                "button",
                { type: "button", className: "btn btn-sm", onClick: () => openSessionModal(h.session_id) },
                "Inspect Session"
              )
            ),
            el("pre", { className: "code-block", style: { maxHeight: "140px" } }, h.text || "")
          )
        );
      }
    } catch (err) {
      clear(searchResults);
      searchResults.appendChild(el("div", { className: "section-meta", style: { color: "var(--error)" } }, err.message));
    }
  }

  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") runSearch();
  });

  root.appendChild(
    el(
      "section",
      { className: "card", style: { display: "flex", flexDirection: "column", gap: "12px" } },
      el("div", { className: "section-header", style: { marginBottom: "0" } }, el("h2", { className: "section-title" }, "Search Transcripts")),
      el(
        "div",
        { className: "toolbar" },
        searchInput,
        el("button", { type: "button", className: "btn btn-primary", onClick: runSearch }, "Search")
      ),
      searchResults
    )
  );

  const sessionsCard = el("section", { className: "card" });
  sessionsCard.appendChild(el("div", { className: "loading-state" }, "Loading sessions…"));
  root.appendChild(sessionsCard);

  try {
    const res = await api("GET", "/api/sessions?limit=50");
    const sessions = res.sessions || [];
    clear(sessionsCard);
    sessionsCard.appendChild(
      el(
        "div",
        { className: "section-header" },
        el("h2", { className: "section-title" }, "Captured Sessions", el("span", { className: "badge" }, String(sessions.length))),
        el("span", { className: "section-meta" }, "Click any row to inspect transcript chunks")
      )
    );
    if (!sessions.length) {
      sessionsCard.appendChild(el("div", { className: "empty-state" }, el("p", null, "No captured sessions yet.")));
      return;
    }

    const tbody = el(
      "tbody",
      null,
      ...sessions.map((s) =>
        el(
          "tr",
          { className: "clickable" },
          el("td", null, el("button", { type: "button", className: "btn btn-sm", onClick: () => openSessionModal(s.session_id) }, el("strong", null, s.project || "(unknown)"))),
          el("td", { className: "mono" }, `${s.prompts || 0} (${s.new || 0} new)`),
          el("td", { className: "section-meta" }, formatWhen(s.last_ts)),
          el("td", null, (s.latest || s.first || "").slice(0, 140))
        )
      )
    );

    sessionsCard.appendChild(
      el(
        "div",
        { className: "table-wrap", tabindex: "0", role: "region", "aria-label": "Captured coding sessions" },
        el(
          "table",
          { className: "table" },
          el(
            "thead",
            null,
            el(
              "tr",
              null,
              el("th", null, "Project"),
              el("th", null, "Prompts"),
              el("th", null, "Last Active"),
              el("th", null, "Latest Prompt")
            )
          ),
          tbody
        )
      )
    );
  } catch (err) {
    clear(sessionsCard);
    sessionsCard.appendChild(el("div", { className: "loading-state" }, el("p", null, err.message), el("button", { type: "button", className: "btn btn-sm", onClick: () => renderSessionsView(root) }, "Retry")));
  }
}

/* ==================== 5. Settings ==================== */

async function renderSettingsView(root) {
  root.appendChild(el("div", { className: "card empty-state" }, el("p", null, "Loading settings…")));
  try {
    const res = await api("GET", "/api/config");
    const cfg = res.config || {};
    clear(root);

    const fields = {
      hours: el("input", { type: "number", className: "input", value: cfg.hours ?? 24, min: 1 }),
      max_posts: el("input", { type: "number", className: "input", value: cfg.max_posts ?? 6, min: 1 }),
      min_gap_hours: el("input", { type: "number", className: "input", value: cfg.min_gap_hours ?? 12, min: 0 }),
      catchup_max_hours: el("input", { type: "number", className: "input", value: cfg.catchup_max_hours ?? 72, min: 1 }),
      sync_hours: el("input", { type: "number", className: "input", value: cfg.sync_hours ?? 24, min: 1 }),
      model: el("input", { type: "text", className: "input mono", value: cfg.model ?? "", placeholder: "claude-sonnet-4-6" }),
      notify: el(
        "select",
        { className: "select" },
        ...["popup", "print", "none"].map((m) => el("option", { value: m, selected: (cfg.notify || "popup") === m }, m))
      ),
      openai_base_url: el("input", {
        type: "text",
        className: "input mono",
        value: cfg.openai_base_url ?? "",
        placeholder: "https://api.openai.com/v1/chat/completions",
      }),
      openai_model: el("input", {
        type: "text",
        className: "input mono",
        value: cfg.openai_model ?? "",
        placeholder: "gpt-4o-mini",
      }),
      openai_api_key_env: el("input", {
        type: "text",
        className: "input mono",
        value: cfg.openai_api_key_env ?? "OPENAI_API_KEY",
        placeholder: "OPENAI_API_KEY",
      }),
      openai_api_key: el("input", {
        type: "password",
        className: "input mono",
        value: "",
        placeholder: cfg.has_openai_api_key ? "•••••••• (configured — leave blank to keep)" : "sk-… (optional fallback)",
      }),
    };

    const form = el(
      "form",
      {
        className: "card",
        style: { display: "flex", flexDirection: "column", gap: "18px" },
        onSubmit: async (e) => {
          e.preventDefault();
          const payload = {
            hours: Number(fields.hours.value) || 24,
            max_posts: Number(fields.max_posts.value) || 6,
            min_gap_hours: Number(fields.min_gap_hours.value) || 0,
            catchup_max_hours: Number(fields.catchup_max_hours.value) || 72,
            sync_hours: Number(fields.sync_hours.value) || 24,
            model: fields.model.value.trim() || null,
            notify: fields.notify.value,
            openai_base_url: fields.openai_base_url.value.trim() || null,
            openai_model: fields.openai_model.value.trim() || null,
            openai_api_key_env: fields.openai_api_key_env.value.trim() || "OPENAI_API_KEY",
          };
          if (fields.openai_api_key.value.trim()) {
            payload.openai_api_key = fields.openai_api_key.value.trim();
          }
          try {
            await api("PUT", "/api/config", payload);
            toast("Settings saved to config.json", "ok");
            await renderSettingsView(root);
          } catch (err) {
            toast(`Save failed: ${err.message}`, "error");
          }
        },
      },
      el(
        "div",
        { className: "section-header", style: { marginBottom: "0" } },
        el(
          "h2",
          { className: "section-title" },
          "Workspace Configuration",
          el("span", { className: cfg.has_openai_api_key ? "badge badge-ok" : "badge" }, cfg.has_openai_api_key ? "OpenAI Key Configured" : "No OpenAI Key")
        ),
        el("button", { type: "submit", className: "btn btn-primary" }, "Save Settings")
      ),
      el(
        "div",
        { className: "form-grid" },
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Lookback Window (hours)"), fields.hours),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Max Posts per Run"), fields.max_posts),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Min Gap Between Runs (hours)"), fields.min_gap_hours),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Catchup Max Window (hours)"), fields.catchup_max_hours),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Sync Interval (hours)"), fields.sync_hours),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Notification Mode"), fields.notify),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Default Claude Model"), fields.model),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "OpenAI-Compat Base URL"), fields.openai_base_url),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Default OpenAI-Compat Model"), fields.openai_model),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "OpenAI API Key Env Var"), fields.openai_api_key_env),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "OpenAI API Key (optional override)"), fields.openai_api_key)
      )
    );

    const quickEditCard = el(
      "section",
      { className: "card" },
      el("div", { className: "section-header" }, el("h2", { className: "section-title" }, "Personal Voice & Rules")),
      el(
        "p",
        { className: "section-meta", style: { marginTop: "0", marginBottom: "14px" } },
        "Jump directly into Prompt Studio to edit your learned voice guide or personal posting rules."
      ),
      el(
        "div",
        { className: "toolbar-group" },
        el("a", { className: "btn", href: "#prompts?edit=home:style.md" }, "Edit style.md →"),
        el("a", { className: "btn", href: "#prompts?edit=home:rules.md" }, "Edit rules.md →")
      )
    );

    root.appendChild(form);
    root.appendChild(quickEditCard);
  } catch (err) {
    clear(root);
    root.appendChild(el("div", { className: "card empty-state" }, el("h3", null, "Failed to load settings"), el("p", null, err.message)));
  }
}
