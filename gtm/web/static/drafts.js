import {
  api,
  autoSizeTextarea,
  clear,
  copyText,
  el,
  formatWhen,
  intentUrl,
  toast,
  registerDirtyCheck,
} from "./api.js";

const STATUS_OPTIONS = ["new", "sent", "posted", "archived"];

function groupByBatch(drafts) {
  const groups = [];
  const byKey = new Map();
  for (const d of drafts) {
    const key = d.created_at || "unknown";
    if (!byKey.has(key)) {
      const g = { created_at: key, items: [] };
      byKey.set(key, g);
      groups.push(g);
    }
    byKey.get(key).items.push(d);
  }
  return groups;
}

function renderRunSteps(run) {
  const steps = Array.isArray(run.steps) ? run.steps : [];
  if (!steps.length) {
    return el(
      "div",
      { className: "section-meta" },
      run.status === "running" ? "Running chain steps…" : "No step outputs recorded."
    );
  }
  return el(
    "div",
    { style: { display: "flex", flexDirection: "column", gap: "8px" } },
    ...steps.map((st, idx) => {
      const badgeCls =
        st.status === "ok" ? "badge badge-ok" : st.status === "error" ? "badge badge-error" : "badge";
      const metrics = [];
      if (st.provider) metrics.push(st.provider);
      if (st.model) metrics.push(st.model);
      if (typeof st.seconds === "number") metrics.push(`${st.seconds}s`);
      if (st.tokens_in || st.tokens_out) metrics.push(`${st.tokens_in || 0}→${st.tokens_out || 0} tok`);

      return el(
        "div",
        { style: { display: "flex", flexDirection: "column", gap: "6px" } },
        el(
          "div",
          { className: "draft-head" },
          el(
            "div",
            { className: "draft-meta" },
            el("span", { className: "badge badge-accent" }, `Step ${idx + 1}`),
            el("strong", { style: { fontSize: "12.5px" } }, st.name || `Step ${idx + 1}`),
            el("span", { className: badgeCls }, st.status || "ok"),
            metrics.length ? el("span", { className: "section-meta mono" }, metrics.join(" · ")) : null
          ),
          st.output
            ? el(
                "button",
                {
                  type: "button",
                  className: "btn btn-sm",
                  onClick: () => copyText(st.output, `Copied ${st.name || "step"} output`),
                },
                "Copy Output"
              )
            : null
        ),
        st.error
          ? el("pre", { className: "chain-step-output", style: { color: "var(--error)" } }, st.error)
          : el("pre", { className: "chain-step-output" }, st.output || "(empty output)")
      );
    })
  );
}

export async function renderDrafts(root, { setTopbar }) {
  let activePlatform = "";
  let searchQuery = "";
  let drafts = [];
  let chains = [];
  let searchTimer = null;
  let disposed = false;
  const pollTimers = new Set();
  const openDrawers = new Set();
  let openDropdownMenu = null;
  const dirtyTextareas = new Set();
  const unregisterDirty = registerDirtyCheck(() => [...dirtyTextareas].some((item) => item.textarea.isConnected && item.textarea.value !== item.saved()));

  const closeOpenDropdown = () => {
    if (openDropdownMenu) {
      openDropdownMenu.classList.add("hidden");
      openDropdownMenu = null;
    }
  };
  const onDocClick = () => closeOpenDropdown();
  document.addEventListener("click", onDocClick);

  const registerPoll = (fn, ms = 1200) => {
    if (disposed) return null;
    const id = window.setInterval(fn, ms);
    pollTimers.add(id);
    return id;
  };
  const clearPoll = (id) => {
    window.clearInterval(id);
    pollTimers.delete(id);
  };

  setTopbar({
    title: "Drafts",
    subtitle: "Review latest batch, edit inline, post to X/LinkedIn, or run downstream chains",
    actions: [
      el(
        "button",
        {
          type: "button",
          className: "btn",
          onClick: () => loadData(),
        },
        "Refresh"
      ),
      el("a", { className: "btn btn-primary", href: "#prompts/chains" }, "Prompt Chains"),
    ],
  });

  const searchInput = el("input", {
    type: "search",
    className: "input search-input",
    placeholder: "Search drafts or rationale…",
    value: searchQuery,
    onInput: (e) => {
      searchQuery = e.target.value;
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(() => loadDraftsOnly(), 220);
    },
  });

  const platformPills = el("div", { className: "pill-group", role: "group", "aria-label": "Filter by platform" });
  const countBadge = el("span", { className: "badge" }, "0 drafts");

  const toolbar = el(
    "div",
    { className: "card toolbar" },
    el("div", { className: "toolbar-group" }, searchInput, platformPills),
    el("div", { className: "toolbar-group" }, countBadge)
  );

  const listHost = el("div", { style: { display: "flex", flexDirection: "column", gap: "22px" } });

  clear(root);
  root.appendChild(toolbar);
  root.appendChild(listHost);

  function renderPlatformPills() {
    clear(platformPills);
    const opts = [
      { value: "", label: "All" },
      { value: "x", label: "X" },
      { value: "linkedin", label: "LinkedIn" },
    ];
    for (const opt of opts) {
      platformPills.appendChild(
        el(
          "button",
          {
            type: "button",
            className: activePlatform === opt.value ? "pill active" : "pill",
            "aria-pressed": activePlatform === opt.value ? "true" : "false",
            onClick: () => {
              activePlatform = opt.value;
              renderPlatformPills();
              loadDraftsOnly();
            },
          },
          opt.label
        )
      );
    }
  }

  function buildDraftCard(draft) {
    let savedText = draft.text || "";
    const isX = (draft.platform || "").toLowerCase() === "x";

    const charLabel = el("span", { className: "char-count" });
    const saveBtn = el("button", { type: "button", className: "btn btn-primary btn-sm", disabled: true }, "Save");
    const postLink = el(
      "button",
      {
        className: "btn btn-sm",
        type: "button",
        onClick: async () => {
          if (
            isX &&
            textarea.value.length > 280 &&
            !window.confirm(
              `This post is ${textarea.value.length - 280} characters over X’s limit and may be truncated. Open composer anyway?`
            )
          ) {
            return;
          }
          const needsSave = textarea.value !== savedText;
          let popup = null;
          if (needsSave) {
            popup = window.open("about:blank", "_blank");
            if (popup) popup.opener = null;
          }
          try {
            if (needsSave) {
              const res = await api("PATCH", `/api/drafts/${draft.id}`, { text: textarea.value });
              savedText = res.draft.text;
              draft.text = savedText;
              syncCharAndDirty();
            }
            const url = intentUrl(draft.platform, savedText);
            if (popup && !popup.closed) {
              popup.location.href = url;
            } else {
              window.open(url, "_blank", "noopener,noreferrer");
            }
          } catch (err) {
            if (popup && !popup.closed) popup.close();
            toast(`Save before posting failed: ${err.message}`, "error");
          }
        },
      },
      isX ? "Post to X" : "Post to LinkedIn"
    );

    const textarea = el("textarea", {
      className: "textarea draft-textarea",
      value: savedText,
      rows: isX ? 4 : 6,
      "aria-label": `Draft #${draft.id} text`,
    });

    const syncCharAndDirty = () => {
      const len = textarea.value.length;
      if (isX) {
        charLabel.textContent = `${len}/280`;
        charLabel.classList.toggle("over", len > 280);
      } else {
        charLabel.textContent = `${len} chars`;
        charLabel.classList.remove("over");
      }
      saveBtn.disabled = textarea.value === savedText;
      postLink.href = intentUrl(draft.platform, textarea.value);
      autoSizeTextarea(textarea);
    };

    textarea.addEventListener("input", syncCharAndDirty);
    dirtyTextareas.add({ textarea, saved: () => savedText });

    saveBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      try {
        const res = await api("PATCH", `/api/drafts/${draft.id}`, { text: textarea.value });
        savedText = res.draft.text;
        draft.text = savedText;
        syncCharAndDirty();
        toast(`Saved draft #${draft.id}`, "ok");
      } catch (err) {
        saveBtn.disabled = false;
        toast(`Save failed: ${err.message}`, "error");
      }
    });

    const statusSelect = el(
      "select",
      {
        className: "select select-sm",
        "aria-label": `Draft #${draft.id} status`,
        onChange: async (e) => {
          try {
            const res = await api("PATCH", `/api/drafts/${draft.id}`, { status: e.target.value });
            draft.status = res.draft.status;
            toast(`Draft #${draft.id} marked ${draft.status}`, "ok");
          } catch (err) {
            e.target.value = draft.status || "new";
            toast(`Status update failed: ${err.message}`, "error");
          }
        },
      },
      ...STATUS_OPTIONS.map((st) =>
        el("option", { value: st, selected: (draft.status || "new") === st }, st)
      )
    );

    // Chain outputs drawer
    const drawer = el("div", { className: "chain-drawer hidden" });
    let runCount = Number(draft.chain_run_count || 0);
    const drawerBtn = el("button", { type: "button", className: "btn btn-sm" });
    const updateDrawerBtn = (running = false) => {
      const open = openDrawers.has(draft.id);
      if (running) {
        drawerBtn.textContent = "Chain Running…";
      } else {
        drawerBtn.textContent = `${open ? "Hide" : "Chain Outputs"} (${runCount})`;
      }
    };
    updateDrawerBtn(false);

    async function loadDrawerRuns() {
      clear(drawer);
      drawer.appendChild(el("div", { className: "section-meta" }, "Loading chain outputs…"));
      try {
        const res = await api("GET", `/api/chain-runs?draft_id=${draft.id}&limit=20`);
        const runs = res.runs || [];
        runCount = runs.length;
        draft.chain_run_count = runCount;
        const anyRunning = runs.some((r) => r.status === "running");
        updateDrawerBtn(anyRunning);
        clear(drawer);
        if (!runs.length) {
          drawer.appendChild(
            el("div", { className: "section-meta" }, "No chain runs yet for this draft. Use 'Run Chain' above.")
          );
          return runs;
        }
        for (const run of runs) {
          const stCls =
            run.status === "ok"
              ? "badge badge-ok"
              : run.status === "error"
                ? "badge badge-error"
                : "badge badge-warn";
          drawer.appendChild(
            el(
              "div",
              { className: "chain-run-item" },
              el(
                "div",
                { className: "draft-head" },
                el(
                  "div",
                  { className: "draft-meta" },
                  el("strong", null, run.chain_name || run.chain_id),
                  el("span", { className: stCls }, run.status),
                  el("span", { className: "badge" }, run.scope || "per_draft")
                ),
                el("span", { className: "section-meta" }, formatWhen(run.started_at))
              ),
              renderRunSteps(run)
            )
          );
        }
        return runs;
      } catch (err) {
        clear(drawer);
        drawer.appendChild(el("div", { className: "section-meta", style: { color: "var(--error)" } }, err.message));
        return [];
      }
    }

    drawerBtn.addEventListener("click", async () => {
      if (openDrawers.has(draft.id)) {
        openDrawers.delete(draft.id);
        drawer.classList.add("hidden");
        updateDrawerBtn(false);
      } else {
        openDrawers.add(draft.id);
        drawer.classList.remove("hidden");
        updateDrawerBtn(false);
        await loadDrawerRuns();
      }
    });

    // Run Chain dropdown
    const menu = el("div", { className: "dropdown-menu hidden" });
    if (!chains.length) {
      menu.appendChild(
        el(
          "a",
          { className: "dropdown-item", href: "#prompts/chains" },
          "Create a chain first →"
        )
      );
    } else {
      for (const ch of chains) {
        menu.appendChild(
          el(
            "button",
            {
              type: "button",
              className: "dropdown-item",
              onClick: async (e) => {
                e.stopPropagation();
                closeOpenDropdown();
                try {
                  const res = await api("POST", `/api/chains/${encodeURIComponent(ch.id)}/run`, {
                    draft_ids: [draft.id],
                  });
                  const runIds = res.run_ids || [];
                  toast(`Started "${ch.name}" on draft #${draft.id}`, "info");
                  openDrawers.add(draft.id);
                  drawer.classList.remove("hidden");
                  updateDrawerBtn(true);
                  await loadDrawerRuns();

                  if (runIds.length) {
                    const targetRunId = runIds[0];
                    const pollId = registerPoll(async () => {
                      try {
                        const r = await api("GET", `/api/chain-runs/${targetRunId}`);
                        await loadDrawerRuns();
                        if (!r.run || r.run.status !== "running") {
                          clearPoll(pollId);
                          updateDrawerBtn(false);
                          if (r.run && r.run.status === "ok") {
                            toast(`Chain "${ch.name}" completed`, "ok");
                          } else if (r.run && r.run.status === "error") {
                            toast(`Chain "${ch.name}" finished with error`, "error");
                          }
                        }
                      } catch (err) {
                        clearPoll(pollId);
                        drawer.appendChild(el("div", { className: "section-meta", role: "status" }, `Run status: running · Last updated ${formatWhen(new Date().toISOString())} · ${err.message}`));
                        drawer.appendChild(el("button", { type: "button", className: "btn btn-sm", onClick: async () => { await loadDrawerRuns(); } }, "Retry / Refresh"));
                      }
                    }, 1100);
                  }
                } catch (err) {
                  toast(`Chain run failed: ${err.message}`, "error");
                }
              },
            },
            el("span", null, ch.name),
            el("span", { className: "badge" }, ch.scope === "batch" ? "batch" : "1:1")
          )
        );
      }
    }

    const runChainBtn = el(
      "button",
      {
        type: "button",
        className: "btn btn-sm",
        onClick: (e) => {
          e.stopPropagation();
          const wasHidden = menu.classList.contains("hidden");
          closeOpenDropdown();
          if (wasHidden) {
            menu.classList.remove("hidden");
            openDropdownMenu = menu;
          }
        },
      },
      "Run Chain \u25BE"
    );

    const dropdown = el("div", { className: "dropdown" }, runChainBtn, menu);

    const deleteBtn = el(
      "button",
      {
        type: "button",
        className: "btn btn-sm btn-danger",
        onClick: async () => {
          if (!window.confirm(`Delete draft #${draft.id}?`)) return;
          try {
            await api("DELETE", `/api/drafts/${draft.id}`);
            drafts = drafts.filter((d) => d.id !== draft.id);
            renderList();
            toast(`Deleted draft #${draft.id}`, "ok");
          } catch (err) {
            toast(`Delete failed: ${err.message}`, "error");
          }
        },
      },
      "Delete"
    );

    const card = el(
      "article",
      { className: "card draft-card" },
      el(
        "div",
        { className: "draft-head" },
        el(
          "div",
          { className: "draft-meta" },
          el("span", { className: isX ? "badge badge-x" : "badge badge-linkedin" }, isX ? "X" : "LinkedIn"),
          el("span", { className: "section-meta mono" }, `#${draft.id}`),
          el("span", { className: "section-meta" }, formatWhen(draft.created_at))
        ),
        statusSelect
      ),
      draft.why ? el("div", { className: "draft-why" }, draft.why) : null,
      textarea,
      el(
        "div",
        { className: "draft-footer" },
        charLabel,
        el(
          "div",
          { className: "draft-actions" },
          saveBtn,
          el(
            "button",
            {
              type: "button",
              className: "btn btn-sm",
              onClick: () => copyText(textarea.value, "Copied draft text"),
            },
            "Copy"
          ),
          postLink,
          dropdown,
          drawerBtn,
          deleteBtn
        )
      ),
      drawer
    );

    // Sync initial char count and height once attached
    window.requestAnimationFrame(() => syncCharAndDirty());
    if (openDrawers.has(draft.id)) {
      drawer.classList.remove("hidden");
      loadDrawerRuns();
    }
    return card;
  }

  function renderList() {
    clear(listHost);
    countBadge.textContent = `${drafts.length} ${drafts.length === 1 ? "draft" : "drafts"}`;

    if (!drafts.length) {
      listHost.appendChild(
        el(
          "div",
          { className: "card empty-state" },
          el("h3", null, "No drafts found"),
          el(
            "p",
            null,
            searchQuery || activePlatform
              ? "Try clearing your search or platform filter."
              : "Run `code_gtm draft` to generate drafts from your recent coding sessions."
          )
        )
      );
      return;
    }

    const batches = groupByBatch(drafts);
    const [latest, ...older] = batches;

    function buildCollapsibleBatch(batch, { title, isLatest = false, startExpanded = false } = {}) {
      const batchGrid = el(
        "div",
        { className: "batch-grid", hidden: !startExpanded },
        ...batch.items.map(buildDraftCard)
      );
      const chevron = el("span", { className: "draft-history-chevron", "aria-hidden": "true" }, "▸");
      const label = title || formatWhen(batch.created_at);
      const toggle = el(
        "button",
        {
          type: "button",
          className: isLatest ? "draft-history-toggle card-highlight" : "draft-history-toggle",
          "aria-expanded": startExpanded ? "true" : "false",
          onClick: (event) => {
            const expanded = event.currentTarget.getAttribute("aria-expanded") !== "true";
            event.currentTarget.setAttribute("aria-expanded", String(expanded));
            batchGrid.hidden = !expanded;
            if (expanded) {
              batchGrid.querySelectorAll("textarea").forEach((ta) => autoSizeTextarea(ta));
            }
          },
        },
        el(
          "span",
          { className: "draft-history-toggle-left" },
          chevron,
          el("span", null, label),
          isLatest ? el("span", { className: "badge badge-accent" }, formatWhen(batch.created_at)) : null,
          el("span", { className: "badge" }, `${batch.items.length} ${batch.items.length === 1 ? "draft" : "drafts"}`)
        ),
        el("span", { className: "section-meta" }, isLatest ? "Most recently generated" : "Click to toggle")
      );
      return el("section", { className: "batch-group draft-history-batch" }, toggle, batchGrid);
    }

    // Highlighted Latest Batch (expanded by default, collapsible)
    listHost.appendChild(buildCollapsibleBatch(latest, { title: "Latest Batch", isLatest: true, startExpanded: true }));

    // Historical batches (collapsed by default, click to open/close)
    if (older.length) {
      const historyHeader = el(
        "div",
        { className: "section-header", style: { marginTop: "6px", marginBottom: "0" } },
        el("h2", { className: "section-title" }, "Draft History", el("span", { className: "badge" }, `${older.length} batches`))
      );
      listHost.appendChild(historyHeader);

      const visibleOlder = older.slice(0, 5);
      for (const batch of visibleOlder) {
        listHost.appendChild(buildCollapsibleBatch(batch, { startExpanded: false }));
      }
      if (older.length > 5) {
        const extra = older.slice(5).map((batch) => {
          const section = buildCollapsibleBatch(batch, { startExpanded: false });
          section.hidden = true;
          return section;
        });
        const more = el(
          "button",
          {
            type: "button",
            className: "btn btn-sm",
            "aria-expanded": "false",
            onClick: (event) => {
              const showing = event.currentTarget.getAttribute("aria-expanded") === "true";
              event.currentTarget.setAttribute("aria-expanded", String(!showing));
              extra.forEach((section) => {
                section.hidden = showing;
              });
              event.currentTarget.textContent = showing
                ? `Show ${extra.length} more batches`
                : "Show fewer batches";
            },
          },
          `Show ${extra.length} more batches`
        );
        extra.forEach((section) => listHost.appendChild(section));
        listHost.appendChild(more);
      }
    }
  }

  async function loadDraftsOnly() {
    const params = new URLSearchParams({ limit: "150" });
    if (activePlatform) params.set("platform", activePlatform);
    if (searchQuery.trim()) params.set("q", searchQuery.trim());
    try {
      const res = await api("GET", `/api/drafts?${params.toString()}`);
      drafts = res.drafts || [];
      renderList();
    } catch (err) {
      toast(`Failed to load drafts: ${err.message}`, "error");
    }
  }

  async function loadData() {
    clear(listHost);
    listHost.appendChild(el("div", { className: "card empty-state loading-state" }, el("p", null, "Loading drafts…")));
    try {
      const params = new URLSearchParams({ limit: "150" });
      if (activePlatform) params.set("platform", activePlatform);
      if (searchQuery.trim()) params.set("q", searchQuery.trim());
      const [dRes, cRes] = await Promise.all([
        api("GET", `/api/drafts?${params.toString()}`),
        api("GET", "/api/chains"),
      ]);
      drafts = dRes.drafts || [];
      chains = cRes.chains || [];
      renderList();
    } catch (err) {
      clear(listHost);
      listHost.appendChild(
        el("div", { className: "card empty-state" }, el("h3", null, "Error loading drafts"), el("p", null, err.message), el("button", { type: "button", className: "btn", onClick: loadData }, "Retry"))
      );
    }
  }

  renderPlatformPills();
  await loadData();

  return () => {
    disposed = true;
    unregisterDirty(); dirtyTextareas.clear();
    window.clearTimeout(searchTimer);
    for (const id of pollTimers) window.clearInterval(id);
    pollTimers.clear();
    document.removeEventListener("click", onDocClick);
  };
}
