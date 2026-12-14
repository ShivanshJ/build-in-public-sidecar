import {
  api,
  clear,
  closeModal,
  copyText,
  el,
  formatWhen,
  insertAtCursor,
  openModal,
  toast,
  toggleSwitch,
  registerDirtyCheck,
  confirmDiscardIfDirty,
} from "./api.js";

const SLOTS = ["post_guide", "style", "rules"];
const PROVIDERS = [
  { value: "claude_cli", label: "Claude CLI (claude -p)" },
  { value: "openai_compat", label: "OpenAI-Compatible API" },
  { value: "custom_cmd", label: "Custom Shell Command" },
];

function defaultStep(index = 1) {
  return {
    id: `step_${Date.now()}_${index}`,
    name: index === 1 ? "Downstream Transform" : `Step ${index}`,
    enabled: true,
    provider: "openai_compat",
    model: "gpt-4o-mini",
    base_url: "https://api.openai.com/v1/chat/completions",
    api_key_env: "OPENAI_API_KEY",
    command: "",
    system: "",
    prompt_template: "Transform this {{draft_platform}} post:\n\n{{draft_text}}",
  };
}

function sourceBadgeClass(source) {
  if (source === "shipped") return "badge badge-accent";
  if (source === "home") return "badge badge-ok";
  return "badge badge-warn";
}

export async function renderPrompts(root, { subtab = "main", query = {}, setTopbar }) {
  const isChains = subtab === "chains";
  const pollTimers = new Set();
  const unregisterChecks = [];

  const cleanup = () => {
    for (const id of pollTimers) window.clearInterval(id);
    pollTimers.clear();
    unregisterChecks.forEach((unregister) => unregister());
  };

  setTopbar({
    title: "Prompt Studio",
    subtitle: isChains
      ? "Build multi-step LLM and CLI pipelines downstream of your drafts"
      : "Edit the main drafting prompt and toggle included .md guide files",
    actions: [
      el(
        "div",
        { className: "pill-group", role: "navigation", "aria-label": "Prompt Studio sections" },
        el(
          "a",
          {
            className: !isChains ? "pill active" : "pill",
            href: "#prompts",
            "aria-current": !isChains ? "page" : null,
          },
          "Main Prompt & .md Guides"
        ),
        el(
          "a",
          {
            className: isChains ? "pill active" : "pill",
            href: "#prompts/chains",
            "aria-current": isChains ? "page" : null,
          },
          "Prompt Chains"
        )
      ),
    ],
  });

  clear(root);

  if (isChains) {
    await renderChainsSubtab(root, pollTimers, unregisterChecks);
  } else {
    await renderMainGuidesSubtab(root, query, unregisterChecks);
  }

  return cleanup;
}

/* ==================== Sub-tab 1: Main Prompt & .md Guides ==================== */

async function renderMainGuidesSubtab(root, query, unregisterChecks) {
  const grid = el("div", { className: "prompts-grid" });
  const leftCard = el("section", { className: "card" });
  const rightCard = el("section", { className: "card" });
  grid.appendChild(leftCard);
  grid.appendChild(rightCard);
  root.appendChild(grid);

  let mainState = null;
  let guides = [];
  let mainTextarea = null;
  let savedMain = "";
  const unregisterMainDirty = registerDirtyCheck(() => Boolean(mainTextarea?.isConnected && mainTextarea.value !== savedMain));
  unregisterChecks.push(unregisterMainDirty);

  function guidePlaceholder(g) {
    if (g.placeholder) return g.placeholder;
    return String(g.name || "").replace(/\.md$/i, "");
  }

  function isGuideReferencedInPrompt(g) {
    const text = mainTextarea ? mainTextarea.value : mainState?.template || "";
    const ph = guidePlaceholder(g);
    return text.includes(`{{${ph}}}`) || text.includes(`{{${g.name}}}`);
  }

  async function loadMain() {
    mainState = await api("GET", "/api/prompts/main");
    renderLeft();
    if (guides.length) renderRight();
  }

  async function loadGuides() {
    const res = await api("GET", "/api/guides");
    guides = res.guides || [];
    renderRight();
  }

  function renderLeft() {
    clear(leftCard);
    if (!mainState) return;

    let savedTemplate = mainState.template || "";
    savedMain = savedTemplate;
    const charsBadge = el("span", { className: "badge" }, `${savedTemplate.length} chars`);
    const statusBadge = el(
      "span",
      { className: mainState.is_default ? "badge" : "badge badge-accent" },
      mainState.is_default ? "Default" : "Customized"
    );

    const textarea = el("textarea", {
      className: "textarea textarea-mono",
      rows: 24,
      value: savedTemplate,
      "aria-label": "Main prompt template",
    });

    mainTextarea = textarea;
    const saveBtn = el("button", { type: "button", className: "btn btn-primary", disabled: true }, "Save Prompt");
    const resetBtn = el(
      "button",
      { type: "button", className: "btn", disabled: Boolean(mainState.is_default) },
      "Reset to Default"
    );
    const previewBtn = el("button", { type: "button", className: "btn" }, "Preview Assembled Prompt");

    const syncDirty = () => {
      charsBadge.textContent = `${textarea.value.length} chars`;
      saveBtn.disabled = textarea.value === savedTemplate;
      if (guides.length) renderRight();
    };
    textarea.addEventListener("input", syncDirty);

    saveBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      try {
        mainState = await api("PUT", "/api/prompts/main", { template: textarea.value });
        savedTemplate = mainState.template; savedMain = savedTemplate;
        toast("Main prompt saved", "ok");
        renderLeft();
      } catch (err) {
        saveBtn.disabled = false;
        toast(`Save failed: ${err.message}`, "error");
      }
    });

    resetBtn.addEventListener("click", async () => {
      if (!window.confirm("Reset main prompt back to the shipped default template?")) return;
      try {
        mainState = await api("POST", "/api/prompts/main/reset");
        toast("Main prompt reset to default", "ok");
        renderLeft();
      } catch (err) {
        toast(`Reset failed: ${err.message}`, "error");
      }
    });

    previewBtn.addEventListener("click", async () => {
      previewBtn.disabled = true;
      try {
        const res = await api("GET", "/api/prompts/preview");
        openModal({
          title: "Assembled Prompt Preview",
          subtitle: `${res.chars.toLocaleString()} characters · ${
            res.has_real_material ? "Using latest captured sessions" : "Using sample material (no recent sessions)"
          }`,
          wide: true,
          body: el("div", { className: "well" }, el("pre", { className: "code-block" }, res.prompt || "")),
          footer: [
            el(
              "button",
              { type: "button", className: "btn", onClick: () => copyText(res.prompt || "", "Copied assembled prompt") },
              "Copy Prompt"
            ),
            el("button", { type: "button", className: "btn btn-primary", onClick: closeModal }, "Close"),
          ],
        });
      } catch (err) {
        toast(`Preview failed: ${err.message}`, "error");
      } finally {
        previewBtn.disabled = false;
      }
    });

    const placeholders = mainState.placeholders || [];
    const guidePlaceholders = mainState.guide_placeholders || [];
    const allChips = [...placeholders, ...guidePlaceholders.filter((p) => !placeholders.includes(p))];
    const chipRow = el(
      "div",
      { className: "chip-row" },
      ...allChips.map((ph) =>
        el(
          "button",
          {
            type: "button",
            className: "chip",
            title: `Insert {{${ph}}} at cursor`,
            onClick: () => insertAtCursor(textarea, `{{${ph}}}`),
          },
          `{{${ph}}}`
        )
      )
    );

    leftCard.appendChild(
      el(
        "div",
        { className: "section-header" },
        el("h2", { className: "section-title" }, "Main Draft Prompt", statusBadge, charsBadge),
        el("div", { className: "toolbar-group" }, previewBtn, resetBtn, saveBtn)
      )
    );
    leftCard.appendChild(
      el("div", { className: "field-hint", style: { marginBottom: "8px" } }, "Click a placeholder chip to insert it at the cursor:")
    );
    leftCard.appendChild(chipRow);
    leftCard.appendChild(textarea);
  }

  async function openEditGuideModal(guideId) {
    try {
      const res = await api("GET", `/api/guides/${encodeURIComponent(guideId)}`);
      const g = res.guide;
      const editor = el("textarea", {
        className: "textarea textarea-mono",
        rows: 20,
        value: g.content || "",
        "aria-label": `Content for ${g.name}`,
      });

      const footerBtns = [];
      if (g.source === "shipped" && g.overridden) {
        footerBtns.push(
          el(
            "button",
            {
              type: "button",
              className: "btn",
              onClick: async () => {
                if (!window.confirm(`Reset ${g.name} back to the shipped version?`)) return;
                try {
                  await api("POST", `/api/guides/${encodeURIComponent(g.id)}/reset`);
                  closeModal();
                  toast(`Reset ${g.name} to shipped default`, "ok");
                  await loadGuides();
                } catch (err) {
                  toast(`Reset failed: ${err.message}`, "error");
                }
              },
            },
            "Reset to Shipped"
          )
        );
      }
      if (g.source === "custom") {
        footerBtns.push(
          el(
            "button",
            {
              type: "button",
              className: "btn btn-danger",
              onClick: async () => {
                if (!window.confirm(`Delete custom guide ${g.name}?`)) return;
                try {
                  await api("DELETE", `/api/guides/${encodeURIComponent(g.id)}`);
                  closeModal();
                  toast(`Deleted ${g.name}`, "ok");
                  await Promise.all([loadMain(), loadGuides()]);
                } catch (err) {
                  toast(`Delete failed: ${err.message}`, "error");
                }
              },
            },
            "Delete File"
          )
        );
      }
      footerBtns.push(el("button", { type: "button", className: "btn", onClick: closeModal }, "Cancel"));
      footerBtns.push(
        el(
          "button",
          {
            type: "button",
            className: "btn btn-primary",
            onClick: async () => {
              try {
                await api("PUT", `/api/guides/${encodeURIComponent(g.id)}`, { content: editor.value });
                closeModal();
                toast(`Saved ${g.name}`, "ok");
                await loadGuides();
              } catch (err) {
                toast(`Save failed: ${err.message}`, "error");
              }
            },
          },
          "Save Changes"
        )
      );

      openModal({
        title: g.name,
        subtitle: `Source: ${g.source} · Slot: ${g.slot}${g.overridden ? " · Overridden" : ""}`,
        wide: true,
        body: editor,
        isDirty: () => editor.value !== (g.content || ""),
        footer: footerBtns,
      });
    } catch (err) {
      toast(`Could not load guide: ${err.message}`, "error");
    }
  }

  function openAddGuideModal() {
    const tokenHint = el(
      "div",
      { className: "field-hint" },
      "Reference this file directly in the Main Prompt as {{launch_angles}}."
    );
    const nameInput = el("input", {
      type: "text",
      className: "input mono",
      placeholder: "e.g. launch_angles.md",
      onInput: (e) => {
        const stem = e.target.value.trim().replace(/\.md$/i, "") || "file_name";
        tokenHint.textContent = `Reference this file directly in the Main Prompt as {{${stem}}}.`;
      },
    });
    const slotSelect = el(
      "select",
      { className: "select" },
      ...SLOTS.map((s) => el("option", { value: s }, s))
    );
    let enabledVal = true;
    const contentArea = el("textarea", {
      className: "textarea textarea-mono",
      rows: 12,
      placeholder: "# Custom guidelines\n\nWrite markdown instructions to inject into the prompt…",
    });

    openModal({
      title: "Add .md Guide File",
      subtitle: "Stored under your local GTM_HOME/guides/ directory",
      body: el(
        "div",
        { style: { display: "flex", flexDirection: "column", gap: "12px" } },
        el(
          "div",
          { className: "form-grid" },
          el("div", { className: "field" }, el("label", { className: "field-label" }, "Filename (.md)"), nameInput, tokenHint),
          el("div", { className: "field" }, el("label", { className: "field-label" }, "Prompt Slot"), slotSelect)
        ),
        toggleSwitch({
          checked: enabledVal,
          label: "Include in assembled prompt immediately",
          onChange: (v) => {
            enabledVal = v;
          },
        }),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Markdown Content"), contentArea)
      ),
      footer: [
        el("button", { type: "button", className: "btn", onClick: closeModal }, "Cancel"),
        el(
          "button",
          {
            type: "button",
            className: "btn btn-primary",
            onClick: async () => {
              let filename = nameInput.value.trim();
              if (filename && !filename.endsWith(".md")) filename += ".md";
              if (!filename) {
                toast("Filename is required", "warn");
                return;
              }
              try {
                await api("POST", "/api/guides", {
                  name: filename,
                  slot: slotSelect.value,
                  enabled: enabledVal,
                  content: contentArea.value,
                });
                closeModal();
                toast(`Created ${filename}`, "ok");
                await Promise.all([loadMain(), loadGuides()]);
              } catch (err) {
                toast(`Create failed: ${err.message}`, "error");
              }
            },
          },
          "Create .md File"
        ),
      ],
    });
  }

  function renderRight() {
    clear(rightCard);
    const enabledCount = guides.filter((g) => g.enabled).length;
    rightCard.appendChild(
      el(
        "div",
        { className: "section-header" },
        el(
          "h2",
          { className: "section-title" },
          "Included .md Files",
          el("span", { className: "badge badge-ok" }, `${enabledCount}/${guides.length} active`)
        ),
        el(
          "button",
          { type: "button", className: "btn btn-primary btn-sm", onClick: openAddGuideModal },
          "+ Add .md File"
        )
      )
    );

    const list = el("div", { className: "guide-list" });
    for (const g of guides) {
      const slotSelect = el(
        "select",
        {
          className: "select select-sm",
          "aria-label": `Slot for ${g.name}`,
          onChange: async (e) => {
            try {
              await api("PUT", `/api/guides/${encodeURIComponent(g.id)}`, { slot: e.target.value });
              toast(`Moved ${g.name} to {{${e.target.value}}}`, "ok");
              await loadGuides();
            } catch (err) {
              toast(`Update failed: ${err.message}`, "error");
            }
          },
        },
        ...SLOTS.map((s) => el("option", { value: s, selected: g.slot === s }, s))
      );

      const sw = toggleSwitch({
        checked: g.enabled,
        label: g.enabled ? "Included" : "Excluded",
        onChange: async (checked) => {
          try {
            await api("PUT", `/api/guides/${encodeURIComponent(g.id)}`, { enabled: checked });
            toast(`${g.name} ${checked ? "included" : "excluded"}`, "ok");
            await loadGuides();
          } catch (err) {
            toast(`Toggle failed: ${err.message}`, "error");
            await loadGuides();
          }
        },
      });

      const ph = guidePlaceholder(g);
      const inPrompt = isGuideReferencedInPrompt(g);
      const insertBtn = el(
        "button",
        {
          type: "button",
          className: "btn btn-sm mono",
          title: `Insert {{${ph}}} into the Main Prompt`,
          onClick: () => {
            if (mainTextarea) {
              insertAtCursor(mainTextarea, `{{${ph}}}`);
              toast(`Inserted {{${ph}}} into Main Prompt`, "info");
            }
          },
        },
        `+ {{${ph}}}`
      );

      list.appendChild(
        el(
          "div",
          { className: g.enabled ? "card-sm guide-card" : "card-sm guide-card disabled-guide" },
          el(
            "div",
            { className: "guide-top" },
            el(
              "div",
              { style: { display: "flex", flexDirection: "column", gap: "5px", minWidth: "0" } },
              el("div", { className: "guide-name" }, g.name),
              el(
                "div",
                { className: "draft-meta" },
                el("span", { className: sourceBadgeClass(g.source) }, g.source),
                inPrompt
                  ? el("span", { className: "badge badge-accent mono" }, `{{${ph}}} in prompt`)
                  : el("span", { className: "badge" }, `via {{${g.slot}}}`),
                g.overridden ? el("span", { className: "badge badge-warn" }, "overridden") : null,
                el("span", { className: "section-meta mono" }, `${(g.chars || 0).toLocaleString()} chars`)
              )
            ),
            el(
              "div",
              { className: "toolbar-group" },
              !inPrompt ? insertBtn : null,
              el(
                "button",
                { type: "button", className: "btn btn-sm", onClick: () => openEditGuideModal(g.id) },
                "Edit"
              )
            )
          ),
          el("div", { className: "guide-controls" }, slotSelect, sw)
        )
      );
    }
    rightCard.appendChild(list);
  }

  try {
    await Promise.all([loadMain(), loadGuides()]);
    if (query.edit) {
      await openEditGuideModal(query.edit);
    }
  } catch (err) {
    clear(root);
    root.appendChild(el("div", { className: "card empty-state" }, el("h3", null, "Could not load Prompt Studio"), el("p", null, err.message), el("button", { type: "button", className: "btn", onClick: () => renderMainGuidesSubtab(root, query, unregisterChecks) }, "Retry")));
  }
}

/* ==================== Sub-tab 2: Prompt Chains ==================== */

async function renderChainsSubtab(root, pollTimers, unregisterChecks) {
  let chains = [];
  let selectedId = null;
  let draftChain = null; // working copy of selected or new chain
  let isNew = false;
  let savedChain = "";
  const unregisterChainDirty = registerDirtyCheck(() => Boolean(draftChain && JSON.stringify(draftChain) !== savedChain));
  unregisterChecks.push(unregisterChainDirty);

  const layout = el("div", { className: "chains-layout" });
  const sidebarCard = el("aside", { className: "card" });
  const editorHost = el("div", { style: { display: "flex", flexDirection: "column", gap: "18px", minWidth: "0" } });
  layout.appendChild(sidebarCard);
  layout.appendChild(editorHost);
  root.appendChild(layout);

  function cloneChain(ch) {
    return {
      id: ch.id || null,
      name: ch.name || "",
      description: ch.description || "",
      scope: ch.scope || "per_draft",
      auto_run: Boolean(ch.auto_run),
      steps: (ch.steps || []).map((st, idx) => ({
        id: st.id || `step_${idx + 1}`,
        name: st.name || `Step ${idx + 1}`,
        enabled: st.enabled !== false,
        provider: st.provider || "openai_compat",
        model: st.model || "",
        base_url: st.base_url || "",
        api_key_env: st.api_key_env || "OPENAI_API_KEY",
        command: st.command || st.custom_cmd || "",
        system: st.system || st.system_prompt || "",
        prompt_template: st.prompt_template || "",
      })),
    };
  }

  function startNewChain() {
    isNew = true;
    selectedId = null;
    draftChain = {
      id: null,
      name: "2D Video Script",
      description: "Turn drafts into 2D explainer video scripts",
      scope: "per_draft",
      auto_run: false,
      steps: [defaultStep(1)],
    };
    renderChainSidebar();
    renderChainEditor();
  }

  function selectChain(chain) {
    if (draftChain && JSON.stringify(draftChain) !== savedChain && !confirmDiscardIfDirty()) return;
    isNew = false;
    selectedId = chain.id;
    draftChain = cloneChain(chain);
    savedChain = JSON.stringify(draftChain);
    renderChainSidebar();
    renderChainEditor();
  }

  function renderChainSidebar() {
    clear(sidebarCard);
    sidebarCard.appendChild(
      el(
        "div",
        { className: "section-header" },
        el("h2", { className: "section-title" }, "Chains"),
        el("button", { type: "button", className: "btn btn-primary btn-sm", onClick: startNewChain }, "+ New Chain")
      )
    );

    const list = el("div", { className: "chain-list" });
    if (!chains.length) {
      list.appendChild(el("div", { className: "section-meta" }, "No chains yet. Click '+ New Chain' to create one."));
    } else {
      for (const ch of chains) {
        list.appendChild(
          el(
            "button",
            {
              type: "button",
              className: !isNew && selectedId === ch.id ? "chain-list-item active" : "chain-list-item",
              onClick: () => selectChain(ch),
            },
            el("strong", { style: { fontSize: "13.5px" } }, ch.name),
            el(
              "div",
              { className: "draft-meta" },
              el("span", { className: "badge" }, ch.scope === "batch" ? "Batch" : "Per Draft"),
              el("span", { className: "section-meta" }, `${(ch.steps || []).length} steps`),
              ch.auto_run ? el("span", { className: "badge badge-ok" }, "auto") : null
            )
          )
        );
      }
    }
    sidebarCard.appendChild(list);
  }

  async function openRunOnDraftModal(chain) {
    try {
      const res = await api("GET", "/api/drafts?limit=40");
      const allDrafts = res.drafts || [];
      if (!allDrafts.length) {
        toast("No drafts available to run this chain on", "warn");
        return;
      }
      const selectedDraftIds = new Set([allDrafts[0].id]);
      const listEl = el(
        "div",
        { style: { display: "flex", flexDirection: "column", gap: "8px" } },
        ...allDrafts.map((d) => {
          const cb = el("input", {
            type: "checkbox",
            checked: selectedDraftIds.has(d.id),
            onChange: (e) => {
              if (e.target.checked) selectedDraftIds.add(d.id);
              else selectedDraftIds.delete(d.id);
            },
          });
          return el(
            "label",
            {
              className: "card-sm",
              style: { display: "flex", alignItems: "flex-start", gap: "10px", cursor: "pointer" },
            },
            cb,
            el(
              "div",
              { style: { display: "flex", flexDirection: "column", gap: "4px", minWidth: "0" } },
              el(
                "div",
                { className: "draft-meta" },
                el("span", { className: d.platform === "x" ? "badge badge-x" : "badge badge-linkedin" }, d.platform),
                el("span", { className: "section-meta mono" }, `#${d.id}`),
                el("span", { className: "section-meta" }, formatWhen(d.created_at))
              ),
              el(
                "div",
                { style: { fontSize: "12.5px", color: "var(--text-secondary)" } },
                (d.text || "").slice(0, 160) + ((d.text || "").length > 160 ? "…" : "")
              )
            )
          );
        })
      );

      openModal({
        title: `Run "${chain.name}"`,
        subtitle:
          chain.scope === "batch"
            ? "Select one or more drafts to combine into a single batch run"
            : "Select one or more drafts (runs once per selected draft)",
        body: listEl,
        footer: [
          el("button", { type: "button", className: "btn", onClick: closeModal }, "Cancel"),
          el(
            "button",
            {
              type: "button",
              className: "btn btn-primary",
              onClick: async () => {
                const ids = Array.from(selectedDraftIds);
                if (!ids.length) {
                  toast("Select at least one draft", "warn");
                  return;
                }
                try {
                  await api("POST", `/api/chains/${encodeURIComponent(chain.id)}/run`, { draft_ids: ids });
                  closeModal();
                  toast(`Started "${chain.name}" on ${ids.length} draft(s)`, "ok");
                  renderChainEditor();
                } catch (err) {
                  toast(`Run failed: ${err.message}`, "error");
                }
              },
            },
            "Run Chain"
          ),
        ],
      });
    } catch (err) {
      toast(`Could not load drafts: ${err.message}`, "error");
    }
  }

  function renderChainEditor() {
    for (const id of pollTimers) window.clearInterval(id);
    pollTimers.clear();
    clear(editorHost);

    if (!draftChain) {
      editorHost.appendChild(
        el(
          "div",
          { className: "card empty-state" },
          el("h3", null, "Select or create a Prompt Chain"),
          el("p", null, "Chain downstream LLMs or custom CLI scripts directly after drafting.")
        )
      );
      return;
    }

    // 1. Metadata card
    const nameInput = el("input", {
      type: "text",
      className: "input",
      placeholder: "Chain name (e.g. 2D Video Script)",
      value: draftChain.name,
      onInput: (e) => {
        draftChain.name = e.target.value;
      },
    });
    const descInput = el("input", {
      type: "text",
      className: "input",
      placeholder: "Short description of what this chain outputs",
      value: draftChain.description,
      onInput: (e) => {
        draftChain.description = e.target.value;
      },
    });

    const scopePills = el(
      "div",
      { className: "pill-group", role: "group", "aria-label": "Chain execution scope" },
      el(
        "button",
        {
          type: "button",
          className: draftChain.scope === "per_draft" ? "pill active" : "pill",
          "aria-pressed": draftChain.scope === "per_draft" ? "true" : "false",
          onClick: () => {
            draftChain.scope = "per_draft";
            renderChainEditor();
          },
        },
        "Per Draft"
      ),
      el(
        "button",
        {
          type: "button",
          className: draftChain.scope === "batch" ? "pill active" : "pill",
          "aria-pressed": draftChain.scope === "batch" ? "true" : "false",
          onClick: () => {
            draftChain.scope = "batch";
            renderChainEditor();
          },
        },
        "Batch"
      )
    );

    const saveBtn = el(
      "button",
      {
        type: "button",
        className: "btn btn-primary",
        onClick: async () => {
          if (!draftChain.name.trim()) {
            toast("Chain name is required", "warn");
            return;
          }
          if (!draftChain.steps.length) {
            toast("Add at least one step", "warn");
            return;
          }
          const payload = {
            name: draftChain.name.trim(),
            description: draftChain.description.trim(),
            scope: draftChain.scope,
            auto_run: draftChain.auto_run,
            steps: draftChain.steps.map((s) => ({
              id: s.id,
              name: s.name,
              enabled: s.enabled,
              provider: s.provider,
              model: s.model,
              base_url: s.base_url,
              api_key_env: s.api_key_env,
              command: s.command,
              system: s.system,
              prompt_template: s.prompt_template,
            })),
          };
          try {
            let res;
            if (isNew || !draftChain.id) {
              res = await api("POST", "/api/chains", payload);
              toast(`Created chain "${res.chain.name}"`, "ok");
            } else {
              res = await api("PUT", `/api/chains/${encodeURIComponent(draftChain.id)}`, payload);
              toast(`Saved chain "${res.chain.name}"`, "ok");
            }
            savedChain = JSON.stringify(res.chain);
            const listRes = await api("GET", "/api/chains");
            chains = listRes.chains || [];
            selectChain(res.chain);
          } catch (err) {
            toast(`Save failed: ${err.message}`, "error");
          }
        },
      },
      isNew ? "Create Chain" : "Save Chain"
    );

    const metaActions = [saveBtn];
    if (!isNew && draftChain.id) {
      metaActions.unshift(
        el(
          "button",
          { type: "button", className: "btn", onClick: () => openRunOnDraftModal(draftChain) },
          "Run on Draft…"
        )
      );
      metaActions.push(
        el(
          "button",
          {
            type: "button",
            className: "btn btn-danger",
            onClick: async () => {
              if (!window.confirm(`Delete chain "${draftChain.name}"?`)) return;
              try {
                await api("DELETE", `/api/chains/${encodeURIComponent(draftChain.id)}`);
                toast(`Deleted "${draftChain.name}"`, "ok");
                await loadChains();
              } catch (err) {
                toast(`Delete failed: ${err.message}`, "error");
              }
            },
          },
          "Delete"
        )
      );
    }

    const metaCard = el(
      "section",
      { className: "card" },
      el(
        "div",
        { className: "section-header" },
        el("h2", { className: "section-title" }, isNew ? "New Prompt Chain" : draftChain.name),
        el("div", { className: "toolbar-group" }, ...metaActions)
      ),
      el(
        "div",
        { className: "form-grid", style: { marginBottom: "14px" } },
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Chain Name"), nameInput),
        el("div", { className: "field" }, el("label", { className: "field-label" }, "Description"), descInput)
      ),
      el(
        "div",
        { className: "toolbar" },
        el("div", { className: "toolbar-group" }, el("span", { className: "field-label" }, "Scope:"), scopePills),
        toggleSwitch({
          checked: draftChain.auto_run,
          label: "Auto-run after drafting",
          onChange: (v) => {
            draftChain.auto_run = v;
          },
        })
      )
    );
    editorHost.appendChild(metaCard);

    // 2. Pipeline Visualization (Step 0 -> Step 1..N)
    const pipeline = el("div", { className: "pipeline" });

    // Fixed Step 0 node
    pipeline.appendChild(
      el(
        "div",
        { className: "card step-origin" },
        el(
          "div",
          { className: "draft-head" },
          el(
            "div",
            { className: "draft-meta" },
            el("span", { className: "badge badge-accent" }, "Step 0"),
            el("strong", null, "Main Draft Prompt"),
            el("span", { className: "badge" }, "Fixed Origin")
          ),
          el("a", { className: "btn btn-sm", href: "#prompts" }, "Edit Main Prompt →")
        ),
        el(
          "p",
          { className: "section-meta", style: { margin: "8px 0 0" } },
          draftChain.scope === "batch"
            ? "Outputs the selected batch of drafts ({{drafts_text}}, {{drafts_json}}) into Step 1."
            : "Outputs each generated draft ({{draft_text}}, {{draft_platform}}, {{draft_why}}) into Step 1."
        )
      )
    );

    const baseVars =
      draftChain.scope === "batch"
        ? ["drafts_text", "drafts_json", "previous_output"]
        : ["draft_text", "draft_platform", "draft_why", "previous_output"];

    draftChain.steps.forEach((step, idx) => {
      pipeline.appendChild(el("div", { className: "pipeline-connector" }));

      const prevStepVars = [];
      for (let i = 1; i <= idx; i += 1) prevStepVars.push(`step_${i}_output`);
      const allVars = [...baseVars, ...prevStepVars];

      const stepNameInput = el("input", {
        type: "text",
        className: "input",
        style: { maxWidth: "280px", padding: "7px 11px" },
        value: step.name,
        placeholder: `Step ${idx + 1} name`,
        onInput: (e) => {
          step.name = e.target.value;
        },
      });

      const providerSelect = el(
        "select",
        {
          className: "select",
          onChange: (e) => {
            step.provider = e.target.value;
            renderChainEditor();
          },
        },
        ...PROVIDERS.map((p) => el("option", { value: p.value, selected: step.provider === p.value }, p.label))
      );

      const providerFields = [];
      providerFields.push(el("div", { className: "field" }, el("label", { className: "field-label" }, "Provider"), providerSelect));

      if (step.provider === "claude_cli" || step.provider === "openai_compat") {
        providerFields.push(
          el(
            "div",
            { className: "field" },
            el("label", { className: "field-label" }, "Model"),
            el("input", {
              type: "text",
              className: "input mono",
              placeholder: step.provider === "claude_cli" ? "default (optional)" : "gpt-4o-mini / gpt-6.3-astra",
              value: step.model || "",
              onInput: (e) => {
                step.model = e.target.value;
              },
            })
          )
        );
      }

      if (step.provider === "openai_compat") {
        providerFields.push(
          el(
            "div",
            { className: "field" },
            el("label", { className: "field-label" }, "Base URL"),
            el("input", {
              type: "text",
              className: "input mono",
              placeholder: "https://api.openai.com/v1/chat/completions",
              value: step.base_url || "",
              onInput: (e) => {
                step.base_url = e.target.value;
              },
            })
          ),
          el(
            "div",
            { className: "field" },
            el("label", { className: "field-label" }, "API Key Env Var"),
            el("input", {
              type: "text",
              className: "input mono",
              placeholder: "OPENAI_API_KEY",
              value: step.api_key_env || "OPENAI_API_KEY",
              onInput: (e) => {
                step.api_key_env = e.target.value;
              },
            })
          )
        );
      }

      if (step.provider === "custom_cmd") {
        providerFields.push(
          el(
            "div",
            { className: "field" },
            el("label", { className: "field-label" }, "Shell Command (reads prompt on stdin)"),
            el("input", {
              type: "text",
              className: "input mono",
              placeholder: "python3 scripts/render_storyboard.py",
              value: step.command || "",
              onInput: (e) => {
                step.command = e.target.value;
              },
            })
          )
        );
      }

      const systemArea =
        step.provider !== "custom_cmd"
          ? el(
              "div",
              { className: "field" },
              el("label", { className: "field-label" }, "System Prompt (optional)"),
              el("textarea", {
                className: "textarea textarea-mono",
                rows: 2,
                placeholder: "Role or formatting instructions…",
                value: step.system || "",
                onInput: (e) => {
                  step.system = e.target.value;
                },
              })
            )
          : null;

      const templateArea = el("textarea", {
        className: "textarea textarea-mono",
        rows: 5,
        placeholder: "Write the prompt template for this step…",
        value: step.prompt_template || "",
        onInput: (e) => {
          step.prompt_template = e.target.value;
        },
      });

      const varChips = el(
        "div",
        { className: "chip-row", style: { marginBottom: "6px" } },
        ...allVars.map((v) =>
          el(
            "button",
            {
              type: "button",
              className: "chip",
              onClick: () => insertAtCursor(templateArea, `{{${v}}}`),
            },
            `{{${v}}}`
          )
        )
      );

      pipeline.appendChild(
        el(
          "div",
          { className: step.enabled ? "card step-card" : "card step-card step-disabled" },
          el(
            "div",
            { className: "draft-head" },
            el(
              "div",
              { className: "draft-meta" },
              el("span", { className: "badge badge-accent" }, `Step ${idx + 1}`),
              stepNameInput
            ),
            el(
              "div",
              { className: "toolbar-group" },
              toggleSwitch({
                checked: step.enabled,
                label: step.enabled ? "Enabled" : "Disabled",
                onChange: (v) => {
                  step.enabled = v;
                  renderChainEditor();
                },
              }),
              el(
                "button",
                {
                  type: "button",
                  className: "icon-btn",
                  title: "Move up",
                  disabled: idx === 0,
                  onClick: () => {
                    const tmp = draftChain.steps[idx - 1];
                    draftChain.steps[idx - 1] = draftChain.steps[idx];
                    draftChain.steps[idx] = tmp;
                    renderChainEditor();
                  },
                },
                "\u2191"
              ),
              el(
                "button",
                {
                  type: "button",
                  className: "icon-btn",
                  title: "Move down",
                  disabled: idx === draftChain.steps.length - 1,
                  onClick: () => {
                    const tmp = draftChain.steps[idx + 1];
                    draftChain.steps[idx + 1] = draftChain.steps[idx];
                    draftChain.steps[idx] = tmp;
                    renderChainEditor();
                  },
                },
                "\u2193"
              ),
              el(
                "button",
                {
                  type: "button",
                  className: "btn btn-sm btn-danger",
                  disabled: draftChain.steps.length <= 1,
                  onClick: () => {
                    draftChain.steps.splice(idx, 1);
                    renderChainEditor();
                  },
                },
                "Remove"
              )
            )
          ),
          el("details", { className: "step-advanced" }, el("summary", null, "Advanced options"), el("div", { className: "step-grid" }, ...providerFields), systemArea),
          el(
            "div",
            { className: "field" },
            el("label", { className: "field-label" }, "Prompt Template"),
            varChips,
            templateArea
          )
        )
      );
    });

    pipeline.appendChild(
      el(
        "div",
        { style: { display: "flex", justifyContent: "center", marginTop: "14px" } },
        el(
          "button",
          {
            type: "button",
            className: "btn",
            onClick: () => {
              draftChain.steps.push(defaultStep(draftChain.steps.length + 1));
              renderChainEditor();
            },
          },
          "+ Add Step"
        )
      )
    );

    editorHost.appendChild(pipeline);

    // 3. Recent Chain Runs viewer (only for saved chains)
    if (!isNew && draftChain.id) {
      const runsCard = el("section", { className: "card" });
      editorHost.appendChild(runsCard);
      const chainId = draftChain.id;

      async function loadRecentRuns() {
        try {
          const res = await api("GET", `/api/chain-runs?chain_id=${encodeURIComponent(chainId)}&limit=15`);
          const runs = res.runs || [];
          clear(runsCard);
          runsCard.appendChild(
            el(
              "div",
              { className: "section-header" },
              el("h3", { className: "section-title" }, "Recent Chain Runs", el("span", { className: "badge" }, String(runs.length))),
              el("button", { type: "button", className: "btn btn-sm", onClick: loadRecentRuns }, "Refresh")
            )
          );
          if (!runs.length) {
            runsCard.appendChild(
              el("div", { className: "section-meta" }, "No runs yet. Click 'Run on Draft…' above to test this chain.")
            );
            return false;
          }
          const list = el("div", { style: { display: "flex", flexDirection: "column", gap: "12px" } });
          for (const run of runs) {
            const stCls =
              run.status === "ok"
                ? "badge badge-ok"
                : run.status === "error"
                  ? "badge badge-error"
                  : "badge badge-warn";
            const steps = Array.isArray(run.steps) ? run.steps : [];
            list.appendChild(
              el(
                "div",
                { className: "chain-run-item" },
                el(
                  "div",
                  { className: "draft-head" },
                  el(
                    "div",
                    { className: "draft-meta" },
                    el("span", { className: stCls }, run.status),
                    el("span", { className: "section-meta mono" }, `Run #${run.id}`),
                    el("span", { className: "badge" }, `Drafts: ${(run.draft_ids || []).map((x) => `#${x}`).join(", ")}`)
                  ),
                  el("span", { className: "section-meta" }, formatWhen(run.started_at))
                ),
                steps.length
                  ? el(
                      "div",
                      { style: { display: "flex", flexDirection: "column", gap: "8px" } },
                      ...steps.map((st, idx) =>
                        el(
                          "div",
                          { style: { display: "flex", flexDirection: "column", gap: "4px" } },
                          el(
                            "div",
                            { className: "draft-head" },
                            el(
                              "div",
                              { className: "draft-meta" },
                              el("span", { className: "badge badge-accent" }, `Step ${idx + 1}`),
                              el("strong", { style: { fontSize: "12.5px" } }, st.name || `Step ${idx + 1}`),
                              el(
                                "span",
                                { className: st.status === "ok" ? "badge badge-ok" : "badge badge-error" },
                                st.status
                              )
                            ),
                            st.output
                              ? el(
                                  "button",
                                  {
                                    type: "button",
                                    className: "btn btn-sm",
                                    onClick: () => copyText(st.output, "Copied step output"),
                                  },
                                  "Copy"
                                )
                              : null
                          ),
                          st.error
                            ? el("pre", { className: "chain-step-output", style: { color: "var(--error)" } }, st.error)
                            : el("pre", { className: "chain-step-output" }, st.output || "(empty)")
                        )
                      )
                    )
                  : el(
                      "div",
                      { className: "section-meta" },
                      run.status === "running" ? "Executing steps…" : "No step output recorded."
                    )
              )
            );
          }
          runsCard.appendChild(list);
          return runs.some((r) => r.status === "running");
        } catch (err) {
          clear(runsCard);
          runsCard.appendChild(el("div", { className: "section-meta", role: "status" }, `Run status unavailable · Last updated ${formatWhen(new Date().toISOString())} · ${err.message}`));
          runsCard.appendChild(el("button", { type: "button", className: "btn btn-sm", onClick: loadRecentRuns }, "Retry / Refresh"));
          return true;
        }
      }

      loadRecentRuns().then((stillRunning) => {
        if (stillRunning && runsCard.isConnected) {
          const pollId = window.setInterval(async () => {
            if (!runsCard.isConnected) {
              window.clearInterval(pollId);
              pollTimers.delete(pollId);
              return;
            }
            const running = await loadRecentRuns();
            if (!running) {
              window.clearInterval(pollId);
              pollTimers.delete(pollId);
            }
          }, 1200);
          pollTimers.add(pollId);
        }
      });
    }
  }

  async function loadChains() {
    try {
      const res = await api("GET", "/api/chains");
      chains = res.chains || [];
      if (chains.length) {
        const keep = chains.find((c) => c.id === selectedId) || chains[0];
        selectChain(keep);
      } else {
        draftChain = null;
        selectedId = null;
        isNew = false;
        renderChainSidebar();
        renderChainEditor();
      }
    } catch (err) {
      clear(sidebarCard);
      sidebarCard.appendChild(el("div", { className: "empty-state" }, el("p", null, `Failed to load chains: ${err.message}`), el("button", { type: "button", className: "btn", onClick: loadChains }, "Retry")));
    }
  }

  await loadChains();
}
