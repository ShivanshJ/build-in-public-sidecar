# `code_gtm` Unified Web Platform Design

**Date:** 2026-12-14
**Status:** Draft (pending approval)

## Intent & Why

Today `code_gtm` exposes four separate `--web` commands (`drafts --web`, `status --web`, `log --web`, `calls --web`), each generating a static `file://` HTML page with no backend. Because there is no local server, users cannot save edits to drafts, edit the main drafting prompt, toggle `.md` guide files on/off, or chain downstream LLM workflows from the browser.

This project unifies those views into a single, zero-bloat local B2B SaaS-style web platform (`code_gtm web`) styled in **Neumorphism**, built around the user's actual day-to-day workflow:
1. Reviewing **latest drafts** and browsing **older draft history** (editing, copying, and opening X/LinkedIn composers).
2. Iterating on the **main prompt** and managing all attached **`.md` guide/context files** (seeing what is included, toggling files on/off, adding/editing custom `.md` files).
3. Building and running **Prompt Chains** — taking the drafts produced by the main prompt and feeding them into downstream prompt steps with configurable models/providers (e.g., an OpenAI-compatible model like GPT 6.3 Astra, Claude CLI, or a custom CLI command to generate 2D video scripts/storyboards or repurposed formats).
4. Monitoring and inspecting **Operations** (system status, run logs, model calls, captured sessions/search, learned voice, and settings).

## Goals, Non-Goals, and Anti-Goals

### Goals
- **Zero new runtime dependencies**: keep `pyproject.toml` dependencies unchanged (`fastembed`, `numpy`, `requests`); use Python stdlib `http.server.ThreadingHTTPServer` and native browser ES modules (`<script type="module">`) with no Node/npm build step.
- **One unified local app**: `code_gtm web` launches a local-only (`127.0.0.1`) server and opens the browser. Existing `--web` flags (`drafts --web`, `status --web`, `log --web`, `calls --web`) reuse the running server (or start it in the background) and open directly to the matching view.
- **Unified Prompt & `.md` Source of Truth**: CLI (`code_gtm draft`, `code_gtm tick`, `code_gtm draft --show-prompt`) and the web app share the exact same prompt template and `.md` inclusion config stored under `GTM_HOME` (`~/.agent_sessions_gtm/`).
- **Multi-provider Prompt Chains**: Define ordered downstream workflow steps after drafting, run them on-demand against any draft or batch, and persist their outputs in SQLite (`chain_runs`) and `llm_calls`.
- **Neumorphism B2B SaaS UI**: Cohesive light-cool neutral surface (`#e6ebf2`), soft extruded cards and inset inputs/wells, tactile toggle switches and pill tabs, sidebar navigation, high-contrast typography, and crisp status indicators.

### Non-Goals
- Multi-user authentication, cloud deployment, or LAN/public network exposure.
- Auto-posting to X or LinkedIn (preserves the core invariant: *nothing is ever posted for you*).
- Built-in video rendering engine (prompt chains produce text/JSON/code outputs from LLMs or capture stdout from a user-supplied CLI command).
- Replacing static HTML archival in `notify.popup()` for headless scheduled `tick` notifications (scheduled popups continue to work even when the web server is not running).

### Anti-Goals
- Adding heavy dependencies (FastAPI, Uvicorn, React, Vite, Node) that bloat `uv tool install`.
- Breaking existing CLI commands or existing `pytest` tests (`tests/test_core.py`, `tests/test_sources.py`).
- Mutating installed package files under `gtm/guides/` when the user edits a shipped guide (edits must write user overrides under `GTM_HOME`).
- Low-contrast "muddy gray" Neumorphism that hurts readability of drafts, prompts, and logs.

## Approaches Considered

### Approach A: Zero-dependency Python `ThreadingHTTPServer` + Modular Vanilla ES-Module SPA *(Selected)*
- **How it works**: A stdlib HTTP + JSON API server in `gtm/web/server.py` serves static HTML/CSS/ES-module JS files from `gtm/web/static/`. Prompt/guide state lives in `GTM_HOME` JSON/Markdown files; draft edits and chain runs live in SQLite (`gtm.db`).
- **Trade-offs**: Slightly more manual DOM rendering than React, in exchange for zero new runtime dependencies, zero build toolchain, instant startup, and frictionless `uv tool install`.
- **Why selected**: `code_gtm` is a lightweight local devtool; keeping it near-zero bloat is a top priority.

### Approach B: FastAPI Backend + React/Vite SPA
- **How it works**: FastAPI + `uvicorn` API serving a pre-built React/TypeScript bundle in `gtm/web/dist/`.
- **Trade-offs**: Better ergonomics for a complex node-graph canvas, but adds Node/npm build steps and extra Python packages to a 3-dependency repo.

### Approach C: Unified Static `file://` HTML Page
- **How it works**: Combine the existing static HTML generators into one multi-tab HTML file.
- **Why rejected**: Static `file://` pages cannot persist prompt edits, toggle `.md` files, save draft edits, or invoke LLM prompt chains from the browser.

## Constraints & Security

- **Local-only binding**: Bind strictly to `127.0.0.1` (default port `8765`, auto-incrementing if busy when starting a new instance).
- **Origin check**: Reject mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`) whose `Origin` header is present and not `http://127.0.0.1:<port>` or `http://localhost:<port>`.
- **Path safety**: All `.md` file create/read/edit/delete endpoints validate filenames (strictly `[A-Za-z0-9._-]+\.md`, no slashes or `..`) and resolve strictly within `GTM_HOME/guides/` or the fixed known paths (`style.md`, `rules.md`, shipped `gtm/guides/`).
- **XSS safety**: Session chunks, draft texts, and LLM outputs are untrusted data; the frontend must render them via `textContent` / safe DOM APIs (never raw `innerHTML` with unescaped content).
- **Respect `GTM_HOME` and `GTM_NO_OPEN`**: All state uses `gtm.db.home()`, and browser launching respects `GTM_NO_OPEN=1` for tests.
- **Packaging**: `pyproject.toml` / `hatchling` must bundle `gtm/web/static/*` inside the wheel.

## Architecture & Data Model

### 1. Prompt & `.md` Guide Management (`gtm/prompts.py`)

Replaces hardcoded prompt assembly in `gtm/draft.py` while preserving identical default output when no user customization exists.

- **Main prompt template**:
  - Stored at `GTM_HOME/prompt_template.md`.
  - If absent, uses `DEFAULT_PROMPT_TEMPLATE` (matching current `build_prompt()` in `gtm/draft.py` verbatim).
  - Supported template variables: `{{post_guide}}`, `{{style}}`, `{{rules}}`, `{{examples}}`, `{{drafted}}`, `{{history}}`, `{{material}}`, `{{max_posts}}`.
  - Users can edit and save `prompt_template.md`, or reset to default (deletes the override file).
- **`.md` file registry & inclusion state (`GTM_HOME/prompt_config.json`)**:
  - Discovers all `.md` sources automatically:
    1. **Shipped guides** (`gtm/guides/*.md`): `post_guide.md` (default `enabled: true`, slot `post_guide`), `x_viral_idea_posts.md` (default `enabled: true`, slot `post_guide`), `twitter_philosophy.md` (default `enabled: false`, slot `post_guide` — visible in UI so user can toggle it on).
    2. **Personal files** (`GTM_HOME/style.md` -> slot `style`, default `enabled: true`; `GTM_HOME/rules.md` -> slot `rules`, default `enabled: true`).
    3. **Custom user `.md` files** (`GTM_HOME/guides/*.md`): any `.md` file added via the UI (or placed in `GTM_HOME/guides/`), default `enabled: true`, slot `post_guide` (user can assign slot `post_guide`, `rules`, or `style`).
  - Editing a shipped guide writes a user override to `GTM_HOME/guides/<filename>` (flagged `overridden: true` in API responses) so package files are never modified; "Reset to shipped" removes the override.
  - `prompt_config.json` stores per-file `{ "enabled": bool, "slot": "post_guide"|"style"|"rules", "order": int }` keyed by stable file ID (e.g., `shipped:post_guide.md`, `home:style.md`, `custom:my_notes.md`).
  - `assemble_prompt(material, conn, max_posts=3, history="")` renders the enabled files into their respective slots (ordered by `order`, joined by `\n\n`, falling back to `DEFAULT_STYLE` for `style` if empty/missing, and `(none)` for `post_guide`/`rules` if empty) and interpolates into the main prompt template.
  - `gtm/draft.py`'s `build_prompt()` calls `prompts.assemble_prompt(...)`.

### 2. Prompt Chains Engine (`gtm/chains.py` & SQLite `chain_runs`)

- **Chain definitions (`GTM_HOME/chains.json`)**:
  - `scope` is **chain-level** (`"per_draft"` or `"batch"`), avoiding ambiguous per-draft ↔ batch transitions mid-chain. *(Builder/design call)*
  ```json
  {
    "chains": [
      {
        "id": "chain_video_2d",
        "name": "2D Video Script",
        "description": "Turn drafts into 2D explainer video scripts",
        "scope": "per_draft",
        "auto_run": false,
        "steps": [
          {
            "id": "step_1",
            "name": "2D Video Concept & Script",
            "enabled": true,
            "provider": "openai_compat",
            "model": "gpt-6.3-astra",
            "base_url": "https://api.openai.com/v1/chat/completions",
            "api_key_env": "OPENAI_API_KEY",
            "custom_cmd": "",
            "system_prompt": "You create concise 2D motion-graphics video scripts from social posts.",
            "prompt_template": "Turn this {{draft_platform}} post into a 30-second 2D video storyboard:\n\n{{draft_text}}"
          }
        ]
      }
    ]
  }
  ```
- **Providers**:
  1. `claude_cli`: invokes `claude -p` (reusing `gtm/llm.py` logic, honoring optional step-level `model` override).
  2. `openai_compat`: HTTP POST via `requests` to `base_url` (default `https://api.openai.com/v1/chat/completions`) with Bearer token from `os.environ.get(api_key_env)` or fallback `config.json` key `openai_api_key`, sending `model` and `messages`, parsing `choices[0].message.content` and token usage, and logging to `llm_calls`.
  3. `custom_cmd`: runs a configured shell command (`shlex.split(custom_cmd)`), piping the rendered prompt on stdin and capturing stdout, logging to `llm_calls`.
- **Template variables in chain steps**:
  - `per_draft` scope: `{{draft_text}}`, `{{draft_platform}}`, `{{draft_why}}`, `{{previous_output}}`, `{{step_<index>_output}}`.
  - `batch` scope: `{{drafts_text}}`, `{{drafts_json}}`, `{{previous_output}}`, `{{step_<index>_output}}`.
- **Execution & Persistence**:
  - New SQLite table in `gtm/db.py`:
    ```sql
    CREATE TABLE IF NOT EXISTS chain_runs(
      id INTEGER PRIMARY KEY,
      chain_id TEXT,
      chain_name TEXT,
      scope TEXT,
      draft_ids_json TEXT,
      started_at TEXT,
      finished_at TEXT,
      status TEXT,
      steps_json TEXT
    );
    ```
  - When `POST /api/chains/<id>/run` receives `{ "draft_ids": [...] }`:
    - If `chain.scope == "batch"`: creates **one** `chain_runs` row with `draft_ids_json = json.dumps(draft_ids)` and executes all enabled steps once on the combined batch.
    - If `chain.scope == "per_draft"`: creates **one** `chain_runs` row per draft ID (`draft_ids_json = json.dumps([did])`) and executes them sequentially in the background worker thread.
    - Returns `{ "run_ids": [...], "status": "running" }` immediately so the HTTP server stays responsive; the UI polls `GET /api/chain-runs/<run_id>` until `status != 'running'`.
  - `GET /api/chain-runs?draft_id=X` returns all runs whose `draft_ids_json` includes `X` (so both per-draft runs and batch runs that included draft `X` appear in draft `X`'s card drawer).
  - Running a chain executes enabled steps sequentially, passing each step's output as `{{previous_output}}` to the next step. If a step fails, the run records `status='error'` with the error message in `steps_json` and stops.
  - **`auto_run` hook** *(design call)*: At the end of `gtm/draft.py`'s `draft()` (when `drafts` is non-empty and `not show_prompt`), any chains with `auto_run: true` execute synchronously inside `with record(conn, "chains", swallow=True)` so chain errors never break drafting or notifications. Default is `auto_run: false`.

### 3. Local Web Server & API (`gtm/web/server.py`)

- **Server lifecycle**:
  - `code_gtm web [--port 8765] [--no-open] [--tab drafts|prompts|ops]` starts the server in the foreground (blocking until Ctrl-C) and writes `GTM_HOME/web.json` (`{"pid": ..., "port": ..., "url": "http://127.0.0.1:..."}`).
  - `ensure_server(port=8765)` checks `GTM_HOME/web.json` + hits `GET /api/health`; if not running, spawns a detached background `sys.executable -m gtm.web.server --port ...` process, waits up to 3s for `/api/health`, and returns the URL.
  - `drafts --web`, `status --web`, `log --web`, `calls --web` call `ensure_server()` and open `http://127.0.0.1:<port>/#<tab>` (with `#drafts`, `#ops/status`, `#ops/logs`, `#ops/calls`).
  - **Headless / test compatibility (`GTM_NO_OPEN=1`)** *(design call)*: When `GTM_NO_OPEN` is set and no server is already running, `--web` flags do **not** spawn a detached background daemon (preventing orphan server processes in tests) and instead fall back to writing the legacy static HTML snapshot (`status.html`, `calls.html`, `drafts/history.html`), keeping all existing `tests/test_core.py` assertions passing untouched. `code_gtm web --no-open` starts the server normally without opening a browser.
- **REST API endpoints**:
  - `GET /api/health` — `{ "ok": true, "version": "0.1.0" }`
  - **Drafts**:
    - `GET /api/drafts?limit=100&platform=&q=` — latest batch + all historical batches with associated chain run counts.
    - `PATCH /api/drafts/<id>` — update `text` or `status` (`new`, `sent`, `posted`, `archived`).
    - `DELETE /api/drafts/<id>` — delete a draft.
  - **Prompt & `.md` Files**:
    - `GET /api/prompts/main` — returns `{ "template": str, "is_default": bool, "placeholders": [...] }`.
    - `PUT /api/prompts/main` — save `prompt_template.md`.
    - `POST /api/prompts/main/reset` — reset to default template.
    - `GET /api/prompts/preview` — returns assembled prompt using latest material (or sample placeholder if no recent sessions) + active `.md` files.
    - `GET /api/guides` — list all `.md` files (shipped, home, custom) with `id`, `name`, `source`, `slot`, `enabled`, `order`, `overridden`, `chars`, `updated_at`.
    - `GET /api/guides/<id>` — get full markdown content.
    - `POST /api/guides` — create a new custom `.md` file (`name`, `content`, `slot`, `enabled`).
    - `PUT /api/guides/<id>` — update content, `enabled`, `slot`, or `order`.
    - `POST /api/guides/<id>/reset` — remove override for a shipped guide.
    - `DELETE /api/guides/<id>` — delete a custom `.md` file (400 if shipped/home).
  - **Prompt Chains**:
    - `GET /api/chains` — list all chains.
    - `POST /api/chains` — create a chain.
    - `PUT /api/chains/<id>` — update chain name, description, `auto_run`, and `steps`.
    - `DELETE /api/chains/<id>` — delete a chain.
    - `POST /api/chains/<id>/run` — trigger a chain run with `{ "draft_ids": [...] }`, returns `{ "run_ids": [...], "status": "running" }`.
    - `GET /api/chain-runs?draft_id=&chain_id=&limit=50` — list chain runs.
    - `GET /api/chain-runs/<run_id>` — get single chain run with full `steps_json`.
  - **Operations & Workspace**:
    - `GET /api/status` — JSON version of `status.collect(conn)` (hook, schedule, transcripts, sources, accounts, drafts, totals, latest runs).
    - `GET /api/logs?limit=100&status=&step=` — `runs` table rows.
    - `GET /api/calls?limit=50` — `llm_calls` rows (summary list); `GET /api/calls/<id>` for full prompt & output.
    - `GET /api/sessions?limit=50` — `draft.recent_sessions(conn)` list; `GET /api/sessions/<id>` for chunks; `GET /api/search?q=...&k=10` for hybrid/keyword search.
    - `GET /api/config` & `PUT /api/config` — read/update non-secret `config.json` fields (with masked indicator for API keys if set).

### 4. Frontend Layout & Neumorphism Design System (`gtm/web/static/`)

- **App Shell**:
  - Left fixed sidebar (230px, collapses cleanly on narrow viewports) with `code_gtm` brand badge, 3 primary nav items (**Drafts**, **Prompt Studio**, **Operations**), and a subtle footer status pill (hook + scheduler green/amber dot).
  - Main workspace with top header bar (page title, contextual primary action button, quick stats pill).
- **Tab 1 — Drafts (`#drafts`)**:
  - Top highlighted **Latest Batch** section + **Draft History** grouped by timestamp below.
  - Filter bar: search input (inset Neumorphic field), platform pills (`All`, `X`, `LinkedIn`).
  - Each draft card: platform badge, timestamp, "why" rationale, auto-sizing inset textarea, live char counter (`n/280` red if over for X), **Save** (appears/enables when dirty), **Copy**, **Post to X / LinkedIn** intent link, and **Run Chain ▾** dropdown + collapsible drawer showing past chain outputs for that draft.
- **Tab 2 — Prompt Studio & Chains (`#prompts`)**:
  - Sub-tabs or split sections:
    1. **Main Prompt & `.md` Guides**: Two-column layout — left column is the main prompt editor (inset monospace textarea, placeholder variable chips, Save / Reset / Preview Assembled Prompt buttons); right column is the **Included `.md` Files** panel with "+ Add `.md` File" button, file cards showing source badge (`shipped` / `voice` / `rules` / `custom`), slot tag, Neumorphic toggle switch (include/disinclude), and click-to-edit drawer/modal.
    2. **Prompt Chains**: Chain selector sidebar/pills + vertical pipeline visualization starting with the fixed **Step 0: Main Draft Prompt** node connected by a soft line to editable downstream step cards (drag/arrow reorder, enable toggle, provider/model fields, scope toggle `Per Draft` / `Batch`, prompt template editor with variable chips, and "Test / Run on Draft…" button + recent chain run outputs viewer).
- **Tab 3 — Operations (`#ops`)**:
  - Pill sub-navigation: **Status**, **Logs**, **Model Calls**, **Sessions & Search**, **Settings**.
  - **Status**: Neumorphic KPI tiles (Sessions, Drafts, LLM Calls, Total Spend) + System Health card (Hook, Scheduler, X & LinkedIn accounts) + Last Run of Each Step table.
  - **Logs**: Filterable run history table (`All` / `OK` / `Skip` / `Error`, step filter) with status badges and token/cost columns.
  - **Model Calls**: Expandable accordion cards showing purpose, step, latency, tokens, cost, and inset scrollable Answer & Prompt blocks.
  - **Sessions & Search**: Search bar + session list with click-to-inspect transcript drawer.
  - **Settings**: Clean form for `config.json` fields (`hours`, `max_posts`, `min_gap_hours`, `model`, default OpenAI-compatible `base_url`, API key env var name) plus quick links to edit `style.md` and `rules.md`.
- **Neumorphism Visual Tokens**:
  - Base surface: `#e6ebf2`
  - Raised shadow: `6px 6px 14px #c5cdd9, -6px -6px 14px #ffffff`
  - Subtle raised (buttons/pills): `4px 4px 9px #c8d0dc, -4px -4px 9px #ffffff`
  - Inset shadow (inputs, textareas, wells, active tabs): `inset 4px 4px 8px #c5cdd9, inset -4px -4px 8px #ffffff`
  - Text primary: `#1e293b`, secondary: `#526074`, muted: `#7b8798`
  - Accent: `#4f6ef7` (soft indigo-blue) for active states, toggles, and primary actions; semantic `#1f8a5b` (ok), `#b45309` (skip/warn), `#c0392b` (error).

## What Is Left to the Builder

- Exact CSS spacing, responsive breakpoints, and micro-interaction transitions within the Neumorphism token system.
- Exact pagination limits and debounce timings on search/filter inputs.
- Internal helper decomposition and pytest fixture organization (all backend modules `prompts.py`, `chains.py`, `web/server.py` must have unit & HTTP integration tests).
