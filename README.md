# build-in-public-sidecar

Turn what you actually build in Claude Code, Codex, and Antigravity into ready-to-post X and LinkedIn drafts — written in your own voice, managed from a clean local web studio.

**Nothing is ever posted for you.** Clicking **Post** simply opens the X or LinkedIn composer prefilled with your edited draft.

```
Coding sessions ──► local SQLite DB ──► local Web Studio (code_gtm web) ──► you edit & post
                          ▲
          your past posts & .md guides
```

> Early-stage, tested on macOS. Live X/LinkedIn browser pulls are experimental — see [Limitations](docs/reference.md#limitations).

**Requirements:** Python 3.11+, [uv](https://docs.astral.sh/uv/), and [Claude Code](https://claude.com/claude-code) on your `PATH` (uses `claude -p`, no separate API key needed). Google Chrome is only needed if you want to pull your past X/LinkedIn posts.

---

## Quick start

### 1. Install
```sh
uv tool install "build-in-public-sidecar[browser] @ git+https://github.com/ShivanshJ/build-in-public-sidecar"
```

### 2. Try it safely first *(optional, installs nothing)*
```sh
code_gtm demo
```
Runs once on a project you pick inside a temporary folder it prints at the end, so you can see sample drafts before installing anything.

### 3. Turn on session capture & generate drafts
```sh
code_gtm setup      # installs Claude Code hooks and backfills existing sessions
code_gtm draft      # pick recent sessions (or press Enter for everything since last draft)
```

### 4. Open the Web Studio
```sh
code_gtm web
```
Opens the local web app (`http://127.0.0.1:8765`) in your browser with four areas:

- **Drafts** — Review your latest batch, expand/collapse older draft history, edit inline, post to X/LinkedIn, or run a Prompt Chain on any draft.
- **Prompt Studio** — Edit the main drafting prompt, toggle `.md` guides on/off, add custom `.md` files and place them anywhere with `{{<file_name>}}`, and build multi-step **Prompt Chains** (Claude CLI, OpenAI-compatible APIs, or custom CLI commands).
- **Operations** — Check pipeline status, filter run logs, inspect every model call (full prompt + answer), and search captured sessions.
- **Settings** *(bottom-left sidebar)* — Configure schedule hours, post limits, model defaults, API settings, and jump straight to `style.md` / `rules.md`.

**Handy shortcuts to open specific tabs directly:**
```sh
code_gtm web --tab prompts  # jump straight to Prompt Studio (--tab drafts|prompts|ops)
code_gtm web --port 9000    # use a custom port (--no-open starts the server without opening a browser)
code_gtm drafts --web       # open Drafts tab
code_gtm status --web       # open Operations → Status
code_gtm log --web          # open Operations → Logs
code_gtm calls --web        # open Operations → Model Calls
```

### 5. Optional: teach it your voice & run on a schedule
```sh
code_gtm login x            # reuse your browser login or sign in once
code_gtm login linkedin     # same
code_gtm sync               # pull your past posts & engagement metrics
code_gtm schedule           # macOS: auto-run at 09:30, 13:30, and 18:30 daily
```
No Chrome or prefer manual import? Use `code_gtm import-x tweets.js` or `code_gtm import-posts posts.txt --platform linkedin`.

---

## Details & Reference

### Customizing Prompts, `.md` Guides, and Prompt Chains
- **Main prompt & `.md` files:** Open `code_gtm web --tab prompts` to edit the main prompt template and manage `.md` files. Any `.md` file in `gtm/guides/` or `~/.agent_sessions_gtm/guides/` can be placed directly in your prompt using `{{<file_name>}}` (for example `{{x_viral_idea_posts}}` or `{{my_hooks}}`) and toggled on or off without touching repo files.
- **Prompt preview:** Click **Preview Assembled Prompt** in the web studio, or run `code_gtm draft --show-prompt` in the terminal to inspect the exact prompt without spending tokens.
- **Prompt Chains:** Chain downstream prompts after drafting (e.g., turning generated posts into 2D video scripts or threads) using Claude CLI, any OpenAI-compatible endpoint, or a custom stdin→stdout CLI command. Run chains on-demand per draft or batch, or toggle `auto_run` to run them automatically after `code_gtm draft`.

### How It Runs Under the Hood

Two background pieces keep everything up to date automatically:

- **Capture hook (`python -m gtm.hook`):** Installed by `code_gtm setup` on Claude Code's `Stop` and `SessionEnd` hooks. Incrementally saves new messages (with secrets redacted) to `~/.agent_sessions_gtm/gtm.db` and never blocks your session.
- **Scheduler (`code_gtm schedule`):** A macOS `launchd` job running `code_gtm tick` at 09:30, 13:30, and 18:30 (Linux: use cron — see [reference](docs/reference.md#scheduling-on-linux)).

**What `code_gtm tick` does, in order:**
1. Skips if another tick is already running (`tick.lock`) or the last tick was under 3 hours ago (`min_gap_hours`).
2. **Ingest** any transcript text the hook missed (Claude Code, Codex, and Antigravity).
3. **Sync** X and LinkedIn posts (at most once every 20 hours per site, `sync_hours`).
4. **Embed** new text locally so past work is searchable.
5. **Draft** if there are at least 3 new user prompts since your last successful draft (reads everything since your last successful draft, at least 24h and up to 7 days, so missed days catch up cleanly in one run).
6. **Learn** your writing style from your top posts (`style.md`), once per day after a successful draft.

**What the model sees:** For each active session (most recent first): Claude's compaction recap (if any), the opening prompt, your latest 10 prompts in the window, and the last 2 replies — plus related older passages retrieved by local search. Each draft run makes 2 model calls.

**Catching up / forcing runs:**
- Run the full pipeline immediately (ignoring the 3-hour gap): `code_gtm tick --force`
- Draft further back than a week: `code_gtm draft --hours 336`
- Inspect results in the terminal: `code_gtm status`, `code_gtm log`, `code_gtm calls`, `code_gtm drafts`

### Where Things Live

| What | Where |
|---|---|
| SQLite database (sessions, posts, drafts, runs, model calls, chain runs) | `~/.agent_sessions_gtm/gtm.db` |
| Settings | `~/.agent_sessions_gtm/config.json` ([reference](docs/reference.md#configuration)) |
| Main prompt template & `.md` toggle config | `~/.agent_sessions_gtm/prompt_template.md`, `prompt_config.json` |
| Custom `.md` guides & shipped-guide overrides | `~/.agent_sessions_gtm/guides/` |
| Shipped posting guides (read-only defaults) | `gtm/guides/` (`post_guide.md`, `x_viral_idea_posts.md`, `twitter_philosophy.md`) |
| Learned voice (rewritten daily) | `~/.agent_sessions_gtm/style.md` |
| Personal extra rules (never overwritten) | `~/.agent_sessions_gtm/rules.md` |
| Prompt chains | `~/.agent_sessions_gtm/chains.json` |
| Archived static draft popups | `~/.agent_sessions_gtm/drafts/` |
| Scheduled run log | `~/.agent_sessions_gtm/tick.log` |
| Browser profile for X / LinkedIn pulls | `~/.agent_sessions_gtm/browser` *(treat like a credential)* |

### Troubleshooting, Reference & Uninstall

- **Not running?** Check `code_gtm status` (or `code_gtm status --web`). After moving or reinstalling the tool, re-run `code_gtm setup` and `code_gtm schedule` since both store the Python path.
- **Full CLI & config reference:** [docs/reference.md](docs/reference.md) (all commands, privacy, configuration, limitations, Linux scheduling).
- **Uninstall:** Run `code_gtm schedule --remove`, remove the `gtm.hook` entries from `~/.claude/settings.json`, and delete `~/.agent_sessions_gtm`.
