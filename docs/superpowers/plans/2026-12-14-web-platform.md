# `code_gtm` Unified Web Platform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a zero-dependency, Neumorphism-themed local B2B SaaS web platform (`code_gtm web`) that unifies Drafts (latest + history), Prompt Studio (main prompt editor, `.md` guide toggle/CRUD, and multi-provider Prompt Chains), and Operations (status, logs, model calls, sessions/search, settings).

**Architecture:** Python stdlib `ThreadingHTTPServer` in `gtm/web/server.py` serves a modular native ES-module SPA from `gtm/web/static/` and exposes a local-only (`127.0.0.1`) JSON API backed by `gtm/prompts.py`, `gtm/chains.py`, and existing `gtm` SQLite/data modules. Prompt templates, `.md` guide config/overrides, and chain definitions live in `GTM_HOME` (`~/.agent_sessions_gtm/`); draft edits and `chain_runs` live in `gtm.db`.

**Tech Stack:** Python 3.11+, stdlib `http.server` / `sqlite3` / `threading` / `subprocess`, `requests` (already installed), vanilla HTML5 / CSS3 (Neumorphism) / native ES Modules, `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-14-web-platform-design.md`

## Global Constraints

- Zero new runtime dependencies in `pyproject.toml` (keep `fastembed>=0.4`, `numpy`, `requests` only).
- Bind HTTP server strictly to `127.0.0.1`.
- Reject mutating HTTP requests (`POST`, `PUT`, `PATCH`, `DELETE`) whose `Origin` header is present and not `http://127.0.0.1:<port>` or `http://localhost:<port>`.
- All `.md` filenames must match `^[A-Za-z0-9._-]+\.md$` with no path separators or `..`; never mutate shipped files under `gtm/guides/` (write overrides under `GTM_HOME/guides/`).
- Render all untrusted data (drafts, sessions, prompts, LLM outputs) in the frontend via `textContent` / safe DOM APIs — never raw `innerHTML`.
- Respect `GTM_HOME` for all file/DB state and `GTM_NO_OPEN=1` for headless/test execution (no orphan background servers spawned under `GTM_NO_OPEN=1`).
- Keep all 66 existing tests in `tests/test_core.py` and `tests/test_sources.py` passing.

## Review Focus

- Path traversal or invalid filename attempts on `.md` guide create/read/edit/delete endpoints (e.g. `../evil.md`, `foo/bar.md`, `noext`) must return HTTP 400 / raise `ValueError`.
- Malicious cross-origin `POST`/`PUT`/`PATCH`/`DELETE` requests (`Origin: https://evil.example`) must be rejected with HTTP 403.
- `openai_compat` chain step with missing API key or HTTP 4xx/5xx error must record `status='error'` in `chain_runs` with a clear message instead of crashing the worker thread or leaving the run stuck in `running`.
- `build_prompt()` with no `prompt_template.md` and no `prompt_config.json` must produce the exact same prompt text as before (including `post_guide.md` + `x_viral_idea_posts.md`, excluding `twitter_philosophy.md` by default).
- Under `GTM_NO_OPEN=1`, `code_gtm status --web` and `code_gtm log --web` must not spawn orphan background server processes and must keep `tests/test_core.py` passing.

---

### Task 1: Prompt & `.md` Guides Engine (`gtm/prompts.py` + `gtm/draft.py`)

**Files:**
- Create: `gtm/prompts.py`
- Modify: `gtm/draft.py:13-32,199-243`
- Test: `tests/test_prompts.py`

**Interfaces:**
- Consumes: `gtm.db.home() -> Path`, `gtm.draft.DEFAULT_STYLE`, `gtm.draft.examples(conn)`
- Produces:
  - `gtm.prompts.DEFAULT_PROMPT_TEMPLATE: str`
  - `gtm.prompts.PLACEHOLDERS: list[str]` (`["post_guide", "style", "rules", "examples", "drafted", "history", "material", "max_posts"]`)
  - `gtm.prompts.get_main_template() -> dict` (`{"template": str, "is_default": bool, "placeholders": list[str]}`)
  - `gtm.prompts.save_main_template(template: str) -> dict`
  - `gtm.prompts.reset_main_template() -> dict`
  - `gtm.prompts.list_guides() -> list[dict]` (each dict: `id`, `name`, `source` (`"shipped"|"home"|"custom"`), `slot` (`"post_guide"|"style"|"rules"`), `enabled`, `order`, `overridden`, `chars`, `updated_at`)
  - `gtm.prompts.get_guide(guide_id: str) -> dict` (same keys + `content: str`; raises `KeyError` if not found)
  - `gtm.prompts.create_guide(name: str, content: str, slot: str = "post_guide", enabled: bool = True) -> dict` (raises `ValueError` on invalid name, bad slot, or duplicate)
  - `gtm.prompts.update_guide(guide_id: str, *, content: str | None = None, enabled: bool | None = None, slot: str | None = None, order: int | None = None) -> dict` (raises `KeyError` if unknown, `ValueError` on bad slot)
  - `gtm.prompts.reset_guide(guide_id: str) -> dict` (removes `GTM_HOME/guides/<name>` override for a shipped guide; raises `ValueError` if not shipped)
  - `gtm.prompts.delete_guide(guide_id: str) -> None` (custom guides only; raises `ValueError` for shipped/home, `KeyError` if missing)
  - `gtm.prompts.assemble_prompt(material: str, conn, max_posts: int = 3, history: str = "") -> str`

- [ ] **Step 1: Write failing tests in `tests/test_prompts.py`**
  Cover:
  - `test_default_prompt_matches_legacy_structure`: with empty `GTM_HOME`, `assemble_prompt()` includes `post_guide.md` and `x_viral_idea_posts.md`, excludes `twitter_philosophy.md`, and includes `DEFAULT_STYLE`, `(none)` for rules, and `material`.
  - `test_main_template_save_and_reset`: `save_main_template` persists to `GTM_HOME/prompt_template.md`, `get_main_template()["is_default"]` becomes `False`, `assemble_prompt` uses the new template, `reset_main_template()` restores default.
  - `test_list_guides_and_toggle_shipped`: `list_guides()` returns `shipped:post_guide.md` (enabled), `shipped:x_viral_idea_posts.md` (enabled), `shipped:twitter_philosophy.md` (disabled), `home:style.md` (enabled), `home:rules.md` (enabled). Toggling `shipped:twitter_philosophy.md` enabled=True includes its content in `assemble_prompt()`.
  - `test_shipped_guide_override_and_reset`: `update_guide("shipped:post_guide.md", content="CUSTOM GUIDE")` writes `GTM_HOME/guides/post_guide.md` without modifying package `gtm/guides/post_guide.md`, marks `overridden=True`, and `reset_guide("shipped:post_guide.md")` restores the shipped content.
  - `test_custom_guide_crud_and_validation`: `create_guide("hooks.md", "Use numbers", slot="rules")` adds `custom:hooks.md` and injects into `{{rules}}`; `delete_guide("custom:hooks.md")` removes it; `delete_guide("shipped:post_guide.md")` raises `ValueError`; invalid names (`"../evil.md"`, `"a/b.md"`, `"notes.txt"`) raise `ValueError`.

- [ ] **Step 2: Run tests to verify failure**
  Run: `.venv/bin/pytest tests/test_prompts.py -v`
  Expected: FAIL (`ModuleNotFoundError: No module named 'gtm.prompts'`)

- [ ] **Step 3: Implement `gtm/prompts.py` and wire `gtm/draft.py:build_prompt`**
  - Store inclusion/slot/order overrides in `GTM_HOME/prompt_config.json`.
  - Store main template override in `GTM_HOME/prompt_template.md`.
  - Store custom guides and shipped-guide overrides in `GTM_HOME/guides/`.
  - Keep `gtm/draft.py`'s `build_prompt()` delegating to `prompts.assemble_prompt(...)` while keeping `style_text()`, `post_guide_text()`, and `rules_text()` intact for any callers/tests.

- [ ] **Step 4: Run tests**
  Run: `.venv/bin/pytest tests/test_prompts.py tests/test_core.py -v`
  Expected: All PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add gtm/prompts.py gtm/draft.py tests/test_prompts.py
  git commit -m "feat: add prompt template and .md guide management"
  ```

---

### Task 2: Prompt Chains Engine & SQLite `chain_runs` (`gtm/chains.py` + `gtm/db.py` + `gtm/draft.py`)

**Files:**
- Modify: `gtm/db.py:22-56`
- Create: `gtm/chains.py`
- Modify: `gtm/draft.py:310-324`
- Test: `tests/test_chains.py`

**Interfaces:**
- Consumes: `gtm.db.connect`, `gtm.db.home`, `gtm.db.iso_now`, `gtm.db.cfg`, `gtm.db.log_call`, `gtm.db.add_usage`, `gtm.db.record`, `gtm.llm.complete`
- Produces:
  - SQLite table `chain_runs(id INTEGER PRIMARY KEY, chain_id TEXT, chain_name TEXT, scope TEXT, draft_ids_json TEXT, started_at TEXT, finished_at TEXT, status TEXT, steps_json TEXT)`
  - `gtm.chains.list_chains() -> list[dict]`
  - `gtm.chains.get_chain(chain_id: str) -> dict | None`
  - `gtm.chains.create_chain(data: dict) -> dict`
  - `gtm.chains.update_chain(chain_id: str, data: dict) -> dict` (raises `KeyError` if missing)
  - `gtm.chains.delete_chain(chain_id: str) -> bool`
  - `gtm.chains.render_step_prompt(template: str, ctx: dict[str, str]) -> str`
  - `gtm.chains.execute_chain(conn, chain_id: str, draft_ids: list[int]) -> list[int]`
  - `gtm.chains.start_chain_async(chain_id: str, draft_ids: list[int]) -> list[int]`
  - `gtm.chains.list_chain_runs(conn, *, draft_id: int | None = None, chain_id: str | None = None, limit: int = 50) -> list[dict]`
  - `gtm.chains.get_chain_run(conn, run_id: int) -> dict | None`
  - `gtm.chains.run_auto_chains(conn, draft_ids: list[int]) -> None`

- [ ] **Step 1: Write failing tests in `tests/test_chains.py`**
  Cover:
  - `test_chain_crud`: create, list, update, delete chains persisted to `GTM_HOME/chains.json`; validates `scope` in `("per_draft", "batch")` and step `provider` in `("claude_cli", "openai_compat", "custom_cmd")`.
  - `test_execute_per_draft_chain_with_custom_cmd`: 2-step `per_draft` chain using `custom_cmd` (e.g. python one-liner transforming stdin) verifies step 1 receives `{{draft_text}}`, step 2 receives `{{previous_output}}`, creates 1 `chain_runs` row per draft, logs both calls in `llm_calls`, and `list_chain_runs(conn, draft_id=d1)` returns that draft's run.
  - `test_execute_batch_chain_and_draft_filter`: `batch` chain across 2 drafts creates 1 `chain_runs` row with `draft_ids_json == [d1, d2]`, injects `{{drafts_text}}` and `{{drafts_json}}`, and `list_chain_runs(conn, draft_id=d1)` returns it.
  - `test_openai_compat_provider_success_and_missing_key_error`: mocks `requests.post` to verify Bearer auth, model name (e.g. `gpt-6.3-astra`), messages payload, and token logging; verifies missing API key records `status='error'` with clear error text in `steps_json` rather than crashing.
  - `test_auto_run_chains_isolated_in_draft`: verifies `run_auto_chains` executes only `auto_run=True` chains and swallows errors inside `record(conn, "chains", swallow=True)`.

- [ ] **Step 2: Run tests to verify failure**
  Run: `.venv/bin/pytest tests/test_chains.py -v`
  Expected: FAIL (`ModuleNotFoundError: No module named 'gtm.chains'`)

- [ ] **Step 3: Implement `chain_runs` schema in `gtm/db.py`, `gtm/chains.py`, and `auto_run` hook in `gtm/draft.py`**
  - Add `chain_runs` table to `SCHEMA` in `gtm/db.py` and `"chains": "running prompt chains"` to `STEP_LABELS`.
  - Implement `gtm/chains.py` with `claude_cli` (passing optional `model` to `claude -p` or `llm.complete`), `openai_compat` (`requests.post` with 120s timeout, Bearer auth from `os.environ.get(api_key_env)` or `cfg("openai_api_key")`, logging to `llm_calls`), and `custom_cmd` (`subprocess.run` stdin->stdout, logging to `llm_calls`).
  - Wire `run_auto_chains` at the end of `gtm/draft.py:draft()`.

- [ ] **Step 4: Run tests**
  Run: `.venv/bin/pytest tests/test_chains.py tests/test_core.py -v`
  Expected: All PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add gtm/db.py gtm/chains.py gtm/draft.py tests/test_chains.py
  git commit -m "feat: add multi-provider prompt chains engine and chain_runs table"
  ```

---

### Task 3: Local Web Server & JSON API (`gtm/web/__init__.py`, `gtm/web/server.py`)

**Files:**
- Create: `gtm/web/__init__.py`
- Create: `gtm/web/server.py`
- Test: `tests/test_web_api.py`

**Interfaces:**
- Consumes: `gtm.db`, `gtm.prompts`, `gtm.chains`, `gtm.status`, `gtm.calls`, `gtm.draft`, `gtm.search`, `gtm.notify.open_file`
- Produces:
  - `gtm.web.server.make_server(port: int = 8765) -> ThreadingHTTPServer` (binds `127.0.0.1`)
  - `gtm.web.server.serve(port: int = 8765, open_browser: bool = True, tab: str = "drafts") -> None`
  - `gtm.web.server.ensure_server(port: int = 8765) -> str` (returns base URL `http://127.0.0.1:<port>`)
  - `gtm.web.server.open_app(tab: str = "drafts", port: int = 8765) -> str`
  - REST API endpoints as specified in `docs/superpowers/specs/2026-12-14-web-platform-design.md` Section 3.

- [ ] **Step 1: Write failing tests in `tests/test_web_api.py`**
  Spin up `make_server(port=0)` in a background thread against a temporary `GTM_HOME` and test:
  - `test_health_and_origin_guard`: `GET /api/health` returns 200 `{ok: true}`; `POST /api/guides` with `Origin: https://evil.example` returns 403; `Origin: http://127.0.0.1:<port>` succeeds.
  - `test_drafts_list_patch_delete`: lists drafts with chain run counts, `PATCH /api/drafts/<id>` updates text/status, `DELETE /api/drafts/<id>` removes it.
  - `test_prompts_and_guides_endpoints`: `GET/PUT/POST reset` on `/api/prompts/main`, `GET /api/prompts/preview`, `GET/POST/PUT/DELETE` on `/api/guides`, path traversal `POST /api/guides` with `../bad.md` returns 400.
  - `test_chains_and_runs_endpoints`: `POST /api/chains`, `PUT /api/chains/<id>`, `POST /api/chains/<id>/run` with a `custom_cmd` step returns `run_ids`, polling `GET /api/chain-runs/<run_id>` reaches `status='ok'`, `GET /api/chain-runs?draft_id=<id>` returns it.
  - `test_ops_endpoints`: `GET /api/status`, `GET /api/logs`, `GET /api/calls`, `GET /api/calls/<id>`, `GET /api/sessions`, `GET /api/sessions/<id>`, `GET /api/search?q=...`, `GET/PUT /api/config` (masks `openai_api_key` in GET while allowing updates).

- [ ] **Step 2: Run tests to verify failure**
  Run: `.venv/bin/pytest tests/test_web_api.py -v`
  Expected: FAIL (`ModuleNotFoundError: No module named 'gtm.web'`)

- [ ] **Step 3: Implement `gtm/web/__init__.py` and `gtm/web/server.py`**
  - Implement clean `BaseHTTPRequestHandler` subclass with JSON body parsing, route dispatch, Origin validation, static asset serving from `Path(__file__).parent / "static"`, and per-request SQLite connection (`connect()` closed in `finally`).
  - Implement `web.json` tracking (`pid`, `port`, `url`) and `ensure_server()` / `open_app()` / `if __name__ == "__main__":`.

- [ ] **Step 4: Run tests**
  Run: `.venv/bin/pytest tests/test_web_api.py -v`
  Expected: All PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add gtm/web/__init__.py gtm/web/server.py tests/test_web_api.py
  git commit -m "feat: add local HTTP server and JSON API for web platform"
  ```

---

### Task 4: Neumorphism B2B SaaS Frontend (`gtm/web/static/*`)

**Files:**
- Create: `gtm/web/static/index.html`
- Create: `gtm/web/static/styles.css`
- Create: `gtm/web/static/api.js`
- Create: `gtm/web/static/drafts.js`
- Create: `gtm/web/static/prompts.js`
- Create: `gtm/web/static/ops.js`
- Create: `gtm/web/static/app.js`
- Test: `tests/test_web_frontend.py`

**Interfaces:**
- Consumes: All `/api/*` endpoints from Task 3.
- Produces: Complete browser SPA served at `GET /` with hash routes `#drafts`, `#prompts`, `#prompts/chains`, `#ops/status`, `#ops/logs`, `#ops/calls`, `#ops/sessions`, `#ops/settings`.

- [ ] **Step 1: Write failing smoke tests in `tests/test_web_frontend.py`**
  Cover:
  - `test_static_assets_served`: `GET /` returns 200 HTML containing `<script type="module" src="/static/app.js">` and `<link rel="stylesheet" href="/static/styles.css">`; `GET /static/styles.css` contains `#e6ebf2` (Neumorphism base); all 5 JS modules return 200 `application/javascript`.
  - `test_static_path_traversal_blocked`: `GET /static/../../pyproject.toml` returns 403 or 404.
  - `test_js_modules_syntax_and_safety`: if `node` is installed, runs `node --check` on each JS file (or verifies non-empty valid module structure) and asserts no `innerHTML` assignments exist in `drafts.js`, `prompts.js`, `ops.js` (safe DOM construction via `textContent`).

- [ ] **Step 2: Run tests to verify failure**
  Run: `.venv/bin/pytest tests/test_web_frontend.py -v`
  Expected: FAIL (404 on `/` and static assets)

- [ ] **Step 3: Build the Neumorphism B2B SaaS frontend**
  - `index.html`: Clean SaaS shell with left sidebar (`code_gtm` brand, Drafts / Prompt Studio / Operations nav items, live status footer pill), main header bar, `#view` mount, modal overlay, and toast container.
  - `styles.css`: Polished Neumorphism system (`#e6ebf2` base, `--shadow-raised`, `--shadow-sm`, `--shadow-inset`, tactile toggle switches, pill sub-nav, cards, tables, pipeline connector lines, modal, responsive sidebar).
  - `api.js`: `api(method, path, body)` helper, `el(tag, attrs, ...children)` safe DOM builder (never uses `innerHTML`), `toast()`, `formatWhen()`, `intentUrl()`.
  - `drafts.js`: Latest Batch + Draft History grouped by batch, search + platform filter pills (`All`, `X`, `LinkedIn`), inline editable textarea with Save button + char counter (`n/280` for X), Copy, Post to X/LinkedIn, Delete, and Run Chain dropdown with live polling + collapsible chain output drawer per draft.
  - `prompts.js`:
    - Sub-tab **Main Prompt & `.md` Guides**: Main prompt textarea, clickable placeholder chips (`{{post_guide}}`, `{{style}}`, `{{rules}}`, etc.), Save, Reset to Default, Preview Assembled Prompt modal; right column listing all `.md` files with source badge, slot selector, Neumorphic include/exclude toggle switch, Edit modal (with Save + Reset to Shipped / Delete), and `+ Add .md File` modal.
    - Sub-tab **Prompt Chains**: Chain list + `+ New Chain` button, chain metadata form (name, description, scope `Per Draft` / `Batch`, `Auto-run after drafting` toggle), vertical pipeline starting with fixed Step 0 (`Main Draft Prompt`) -> editable downstream step cards (name, enabled toggle, provider `claude_cli` / `openai_compat` / `custom_cmd`, model, base_url, api_key_env, custom_cmd, system_prompt, prompt_template with variable chips, move up/down, remove), `+ Add Step`, Save Chain, `Run on Draft…` modal, and Recent Chain Runs output viewer.
  - `ops.js`: Sub-tabs for **Status** (KPI tiles, system health, accounts, last run of each step), **Logs** (status/step filters + table), **Model Calls** (expandable Answer & Prompt accordions), **Sessions & Search** (search bar + session list + chunk viewer modal), and **Settings** (`config.json` form + quick-edit links for `style.md` and `rules.md`).
  - `app.js`: Hash router, active nav highlighting, sidebar health polling.

- [ ] **Step 4: Run tests**
  Run: `.venv/bin/pytest tests/test_web_frontend.py -v`
  Expected: All PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add gtm/web/static tests/test_web_frontend.py
  git commit -m "feat: add Neumorphism B2B SaaS frontend for web platform"
  ```

---

### Task 5: CLI Integration, Packaging & Docs (`gtm/cli.py`, `pyproject.toml`, `README.md`)

**Files:**
- Modify: `gtm/cli.py:175-244,373-425`
- Modify: `pyproject.toml:18-19`
- Modify: `README.md:62-70`
- Test: `tests/test_cli_web.py`

**Interfaces:**
- Consumes: `gtm.web.server.serve`, `gtm.web.server.open_app`
- Produces:
  - CLI command `code_gtm web [--port 8765] [--no-open] [--tab drafts|prompts|ops]`
  - Updated `--web` flags on `drafts`, `status`, `log`, `calls` opening the unified web app to `#drafts`, `#ops/status`, `#ops/logs`, `#ops/calls` in interactive mode, while keeping static snapshot fallback when `GTM_NO_OPEN` is set and no server is running.

- [ ] **Step 1: Write failing tests in `tests/test_cli_web.py`**
  Cover:
  - `test_cli_web_subcommand_invokes_serve`: monkeypatches `gtm.web.server.serve` and verifies `code_gtm web --port 9123 --no-open --tab prompts` passes `(port=9123, open_browser=False, tab="prompts")`.
  - `test_web_flags_open_unified_app_when_interactive`: unsets `GTM_NO_OPEN`, monkeypatches `gtm.web.server.open_app`, verifies `drafts --web` -> `"drafts"`, `status --web` -> `"ops/status"`, `log --web` -> `"ops/logs"`, `calls --web` -> `"ops/calls"`.
  - `test_web_flags_headless_fallback_does_not_spawn_daemon`: with `GTM_NO_OPEN=1`, verifies `status --web` and `log --web` do not call `ensure_server` and still write `status.html`.

- [ ] **Step 2: Run tests to verify failure**
  Run: `.venv/bin/pytest tests/test_cli_web.py -v`
  Expected: FAIL (`invalid choice: 'web'`)

- [ ] **Step 3: Implement CLI integration, verify `pyproject.toml` wheel packaging, and update `README.md`**
  - Add `cmd_web` and `web` subparser to `gtm/cli.py`.
  - Update `cmd_drafts`, `cmd_status`, `cmd_log`, `cmd_calls` to call `open_app(...)` when `not os.environ.get("GTM_NO_OPEN")` (and keep static fallback when `GTM_NO_OPEN` is set).
  - Verify `hatchling` includes `gtm/web/static/*` (it includes all files inside `packages = ["gtm"]` by default; confirm via `pyproject.toml` or build check).
  - Document `code_gtm web` in `README.md`.

- [ ] **Step 4: Run full test suite**
  Run: `.venv/bin/pytest -v`
  Expected: All existing + new tests PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add gtm/cli.py pyproject.toml README.md tests/test_cli_web.py
  git commit -m "feat: add code_gtm web command and wire --web flags to unified platform"
  ```
