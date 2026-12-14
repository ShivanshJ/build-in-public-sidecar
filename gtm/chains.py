import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

import requests

from . import llm
from .db import USAGE, add_usage, cfg, connect, home, iso_now, log_call, record

VALID_SCOPES = ("per_draft", "batch")
VALID_PROVIDERS = ("claude_cli", "openai_compat", "custom_cmd")
DEFAULT_OPENAI_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_OPENAI_TIMEOUT = 120
DEFAULT_CMD_TIMEOUT = 300

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
_CHAINS_LOCK = threading.Lock()


def _chains_path() -> Path:
    return home() / "chains.json"


def _load_chains_raw() -> list[dict]:
    p = _chains_path()
    if not p.exists():
        return []
    data = json.loads(p.read_text())
    return data if isinstance(data, list) else []


def _save_chains_raw(chains: list[dict]) -> None:
    p = _chains_path()
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(chains, indent=2, ensure_ascii=False))
    os.replace(tmp, p)


def _validate_step(step: dict, idx: int) -> dict:
    if not isinstance(step, dict):
        raise ValueError(f"step {idx + 1} must be an object")
    provider = step.get("provider")
    if provider not in VALID_PROVIDERS:
        raise ValueError(f"step {idx + 1} has invalid provider {provider!r}; expected one of {VALID_PROVIDERS}")
    cleaned = dict(step)
    cleaned["name"] = str(step.get("name") or f"Step {idx + 1}").strip()
    cleaned["provider"] = provider
    cleaned["prompt_template"] = str(step.get("prompt_template") or "")
    return cleaned


def _validate_chain(data: dict, *, chain_id: str | None = None, created_at: str | None = None) -> dict:
    if not isinstance(data, dict):
        raise ValueError("chain definition must be an object")
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("chain 'name' is required")
    scope = data.get("scope", "per_draft")
    if scope not in VALID_SCOPES:
        raise ValueError(f"invalid chain scope {scope!r}; expected one of {VALID_SCOPES}")
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ValueError("chain 'steps' must be a non-empty list")
    steps = [_validate_step(s, i) for i, s in enumerate(raw_steps)]
    now = iso_now()
    return {
        "id": chain_id or str(data.get("id") or uuid.uuid4().hex[:12]),
        "name": name,
        "description": str(data.get("description") or "").strip(),
        "scope": scope,
        "auto_run": bool(data.get("auto_run", False)),
        "steps": steps,
        "created_at": created_at or data.get("created_at") or now,
        "updated_at": now,
    }


def list_chains() -> list[dict]:
    with _CHAINS_LOCK:
        return _load_chains_raw()


def get_chain(chain_id: str) -> dict | None:
    for c in list_chains():
        if c.get("id") == chain_id:
            return c
    return None


def create_chain(data: dict) -> dict:
    with _CHAINS_LOCK:
        chains = _load_chains_raw()
        chain = _validate_chain(data)
        if any(c.get("id") == chain["id"] for c in chains):
            raise ValueError(f"chain with id {chain['id']!r} already exists")
        chains.append(chain)
        _save_chains_raw(chains)
        return chain


def update_chain(chain_id: str, data: dict) -> dict:
    with _CHAINS_LOCK:
        chains = _load_chains_raw()
        for i, existing in enumerate(chains):
            if existing.get("id") == chain_id:
                merged = {**existing, **data}
                updated = _validate_chain(merged, chain_id=chain_id, created_at=existing.get("created_at"))
                chains[i] = updated
                _save_chains_raw(chains)
                return updated
    raise KeyError(chain_id)


def delete_chain(chain_id: str) -> bool:
    with _CHAINS_LOCK:
        chains = _load_chains_raw()
        kept = [c for c in chains if c.get("id") != chain_id]
        if len(kept) == len(chains):
            return False
        _save_chains_raw(kept)
        return True


def render_step_prompt(template: str, ctx: dict[str, str]) -> str:
    """Single-pass placeholder substitution so untrusted draft text or LLM outputs
    containing `{{...}}` are never re-expanded."""
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return str(ctx[key]) if key in ctx else match.group(0)

    return _PLACEHOLDER_RE.sub(_replace, template)


def _run_claude_cli(step: dict, prompt: str, purpose: str) -> tuple[str, int, int]:
    timeout = int(step.get("timeout") or DEFAULT_CMD_TIMEOUT)
    system = step.get("system") or None
    step_model = (step.get("model") or "").strip() or None

    # Reuse llm.complete directly when no distinct step-level model override is needed.
    if not step_model or cfg("llm_cmd") or step_model == cfg("model"):
        in_before, out_before = USAGE["tokens_in"], USAGE["tokens_out"]
        out = llm.complete(prompt, timeout=timeout, system=system, purpose=purpose)
        return out, max(0, USAGE["tokens_in"] - in_before), max(0, USAGE["tokens_out"] - out_before)

    exe = shutil.which("claude") or next((p for p in llm.CLAUDE_CANDIDATES if os.path.exists(p)), "claude")
    cmd = [
        exe, "-p", "--no-session-persistence",
        "--model", step_model,
        "--output-format", "json",
        *llm.LEAN,
        "--system-prompt", system or llm.DEFAULT_SYSTEM,
    ]
    env = {**os.environ, "GTM_DRAFTING": "1"}
    t0 = time.monotonic()
    for attempt in (1, 2):
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, env=env, timeout=timeout, cwd=home())
        if r.returncode == 0:
            break
        if attempt == 2:
            why = f"LLM command failed ({r.returncode}): {llm._why_failed(r)}"
            log_call(purpose, prompt, why, False, time.monotonic() - t0)
            raise RuntimeError(why)
        time.sleep(5)
    out, usage = llm._read(r.stdout, custom=None)
    add_usage(*usage)
    log_call(purpose, prompt, out, True, time.monotonic() - t0, *usage)
    tokens_in = usage[0] if len(usage) >= 1 else 0
    tokens_out = usage[1] if len(usage) >= 2 else 0
    return out, tokens_in, tokens_out


def _run_openai_compat(step: dict, prompt: str, purpose: str) -> tuple[str, int, int]:
    t0 = time.monotonic()
    url = (step.get("base_url") or cfg("openai_base_url") or DEFAULT_OPENAI_URL).strip()
    api_key_env = (step.get("api_key_env") or "OPENAI_API_KEY").strip()
    api_key = os.environ.get(api_key_env) or cfg("openai_api_key")
    if not api_key:
        err = f"Missing API key for openai_compat step: set env {api_key_env} or config 'openai_api_key'"
        log_call(purpose, prompt, err, False, time.monotonic() - t0)
        raise RuntimeError(err)

    model = (step.get("model") or cfg("openai_model") or DEFAULT_OPENAI_MODEL).strip()
    timeout = int(step.get("timeout") or DEFAULT_OPENAI_TIMEOUT)
    messages = []
    if step.get("system"):
        messages.append({"role": "system", "content": str(step["system"])})
    messages.append({"role": "user", "content": prompt})
    payload: dict = {"model": model, "messages": messages}
    if step.get("temperature") is not None:
        payload["temperature"] = float(step["temperature"])

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if resp.status_code >= 400:
            snippet = " ".join(str(getattr(resp, "text", "") or "").split())[:300]
            raise RuntimeError(f"HTTP {resp.status_code}: {snippet}" if snippet else f"HTTP {resp.status_code}")
        body = resp.json()
        content = str(body["choices"][0]["message"].get("content") or "").strip()
    except Exception as exc:
        err = f"openai_compat request failed: {exc}"
        log_call(purpose, prompt, err, False, time.monotonic() - t0)
        raise RuntimeError(err) from exc

    usage = body.get("usage") or {}
    tokens_in = int(usage.get("prompt_tokens") or 0)
    tokens_out = int(usage.get("completion_tokens") or 0)
    cost_usd = float(usage.get("cost_usd") or 0.0)
    add_usage(tokens_in, tokens_out, cost_usd)
    log_call(purpose, prompt, content, True, time.monotonic() - t0, tokens_in, tokens_out, cost_usd)
    return content, tokens_in, tokens_out


def _run_custom_cmd(step: dict, prompt: str, purpose: str) -> tuple[str, int, int]:
    t0 = time.monotonic()
    cmd_str = (step.get("command") or "").strip()
    if not cmd_str:
        err = "custom_cmd step is missing 'command'"
        log_call(purpose, prompt, err, False, time.monotonic() - t0)
        raise RuntimeError(err)
    timeout = int(step.get("timeout") or DEFAULT_CMD_TIMEOUT)
    cmd = shlex.split(cmd_str)
    env = {**os.environ, "GTM_DRAFTING": "1"}
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, env=env, timeout=timeout, cwd=home())
    except Exception as exc:
        err = f"custom_cmd execution failed: {exc}"
        log_call(purpose, prompt, err, False, time.monotonic() - t0)
        raise RuntimeError(err) from exc
    if r.returncode != 0:
        detail = " ".join((r.stderr or r.stdout or "no output").split())[:500]
        err = f"custom_cmd failed ({r.returncode}): {detail}"
        log_call(purpose, prompt, err, False, time.monotonic() - t0)
        raise RuntimeError(err)
    out = r.stdout.strip()
    add_usage()
    log_call(purpose, prompt, out, True, time.monotonic() - t0)
    return out, 0, 0


def _run_step(step: dict, prompt: str, purpose: str) -> tuple[str, int, int]:
    provider = step["provider"]
    if provider == "claude_cli":
        return _run_claude_cli(step, prompt, purpose)
    if provider == "openai_compat":
        return _run_openai_compat(step, prompt, purpose)
    if provider == "custom_cmd":
        return _run_custom_cmd(step, prompt, purpose)
    raise RuntimeError(f"Unsupported provider: {provider!r}")


def _fetch_drafts(conn, draft_ids: list[int]) -> list[dict]:
    if not draft_ids:
        return []
    placeholders = ",".join("?" * len(draft_ids))
    rows = conn.execute(
        f"SELECT id, created_at, platform, text, why, status FROM drafts WHERE id IN ({placeholders})",
        list(draft_ids),
    ).fetchall()
    by_id = {r["id"]: dict(r) for r in rows}
    return [by_id[did] for did in draft_ids if did in by_id]


def _initial_context(scope: str, group_drafts: list[dict]) -> dict[str, str]:
    if scope == "per_draft":
        d = group_drafts[0]
        return {
            "draft_id": str(d["id"]),
            "draft_platform": str(d["platform"] or ""),
            "draft_text": str(d["text"] or ""),
            "draft_why": str(d["why"] or ""),
            "draft_created_at": str(d["created_at"] or ""),
            "previous_output": "",
        }
    drafts_text = "\n\n".join(f"[{d['platform']} #{d['id']}] {d['text']}" for d in group_drafts)
    drafts_json = json.dumps(group_drafts, ensure_ascii=False, indent=2)
    return {
        "drafts_text": drafts_text,
        "drafts_json": drafts_json,
        "draft_count": str(len(group_drafts)),
        "previous_output": "",
    }


def _plan_runs(conn, chain: dict, draft_ids: list[int]) -> list[tuple[int, list[dict]]]:
    drafts = _fetch_drafts(conn, draft_ids)
    if not drafts:
        return []
    groups = [[d] for d in drafts] if chain["scope"] == "per_draft" else [drafts]
    now = iso_now()
    planned: list[tuple[int, list[dict]]] = []
    for group in groups:
        cur = conn.execute(
            """INSERT INTO chain_runs(chain_id, chain_name, scope, draft_ids_json, started_at, finished_at, status, steps_json)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                chain["id"],
                chain["name"],
                chain["scope"],
                json.dumps([d["id"] for d in group]),
                now,
                None,
                "running",
                "[]",
            ),
        )
        planned.append((cur.lastrowid, group))
    conn.commit()
    return planned


def _mark_run_error(conn, run_id: int, error_msg: str, step_results: list[dict] | None = None) -> None:
    steps = list(step_results or [])
    if not steps or steps[-1].get("status") != "error":
        steps.append({
            "index": len(steps),
            "name": "chain",
            "provider": None,
            "model": None,
            "status": "error",
            "prompt": "",
            "output": "",
            "error": error_msg,
            "seconds": 0.0,
            "tokens_in": 0,
            "tokens_out": 0,
        })
    conn.execute(
        "UPDATE chain_runs SET finished_at=?, status=?, steps_json=? WHERE id=?",
        (iso_now(), "error", json.dumps(steps, ensure_ascii=False), run_id),
    )
    conn.commit()


def _run_steps_for_row(conn, run_id: int, chain: dict, group_drafts: list[dict]) -> None:
    ctx = _initial_context(chain["scope"], group_drafts)
    step_results: list[dict] = []

    for idx, step in enumerate(chain["steps"]):
        if step.get("enabled") is False:
            continue
        rendered = render_step_prompt(step["prompt_template"], ctx)
        purpose = f"chain:{chain['name']}:{step['name']}"
        t0 = time.monotonic()
        try:
            out, tokens_in, tokens_out = _run_step(step, rendered, purpose)
            elapsed = round(time.monotonic() - t0, 2)
            step_results.append({
                "index": idx,
                "name": step["name"],
                "provider": step["provider"],
                "model": step.get("model"),
                "status": "ok",
                "prompt": rendered,
                "output": out,
                "error": None,
                "seconds": elapsed,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
            })
            ctx["previous_output"] = out
            ctx[f"step_{idx + 1}_output"] = out
            conn.execute(
                "UPDATE chain_runs SET steps_json=? WHERE id=?",
                (json.dumps(step_results, ensure_ascii=False), run_id),
            )
            conn.commit()
        except Exception as exc:
            elapsed = round(time.monotonic() - t0, 2)
            step_results.append({
                "index": idx,
                "name": step["name"],
                "provider": step["provider"],
                "model": step.get("model"),
                "status": "error",
                "prompt": rendered,
                "output": "",
                "error": str(exc),
                "seconds": elapsed,
                "tokens_in": 0,
                "tokens_out": 0,
            })
            conn.execute(
                "UPDATE chain_runs SET finished_at=?, status=?, steps_json=? WHERE id=?",
                (iso_now(), "error", json.dumps(step_results, ensure_ascii=False), run_id),
            )
            conn.commit()
            return

    conn.execute(
        "UPDATE chain_runs SET finished_at=?, status=?, steps_json=? WHERE id=?",
        (iso_now(), "ok", json.dumps(step_results, ensure_ascii=False), run_id),
    )
    conn.commit()


def execute_chain(conn, chain_id: str, draft_ids: list[int]) -> list[int]:
    chain = get_chain(chain_id)
    if chain is None:
        raise KeyError(chain_id)
    planned = _plan_runs(conn, chain, draft_ids)
    for run_id, group in planned:
        try:
            _run_steps_for_row(conn, run_id, chain, group)
        except Exception as exc:
            _mark_run_error(conn, run_id, str(exc))
    return [run_id for run_id, _ in planned]


def start_chain_async(chain_id: str, draft_ids: list[int]) -> list[int]:
    chain = get_chain(chain_id)
    if chain is None:
        raise KeyError(chain_id)
    conn = connect()
    try:
        planned = _plan_runs(conn, chain, draft_ids)
    finally:
        conn.close()
    if not planned:
        return []

    def _worker() -> None:
        wconn = connect()
        try:
            for run_id, group in planned:
                try:
                    _run_steps_for_row(wconn, run_id, chain, group)
                except Exception as exc:
                    _mark_run_error(wconn, run_id, str(exc))
        finally:
            wconn.close()

    threading.Thread(target=_worker, daemon=True).start()
    return [run_id for run_id, _ in planned]


def _row_to_run(row) -> dict:
    d = dict(row)
    try:
        d["draft_ids"] = json.loads(d.get("draft_ids_json") or "[]")
    except ValueError:
        d["draft_ids"] = []
    try:
        d["steps"] = json.loads(d.get("steps_json") or "[]")
    except ValueError:
        d["steps"] = []
    return d


def get_chain_run(conn, run_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM chain_runs WHERE id = ?", (run_id,)).fetchone()
    return _row_to_run(row) if row else None


def list_chain_runs(conn, *, draft_id: int | None = None, chain_id: str | None = None, limit: int = 50) -> list[dict]:
    sql = "SELECT * FROM chain_runs"
    params: list = []
    if chain_id is not None:
        sql += " WHERE chain_id = ?"
        params.append(chain_id)
    sql += " ORDER BY id DESC"
    if draft_id is None:
        sql += " LIMIT ?"
        params.append(limit)
        return [_row_to_run(r) for r in conn.execute(sql, params).fetchall()]

    out: list[dict] = []
    for r in conn.execute(sql, params):
        item = _row_to_run(r)
        if draft_id in item["draft_ids"]:
            out.append(item)
            if len(out) >= limit:
                break
    return out


def run_auto_chains(conn, draft_ids: list[int]) -> None:
    if not draft_ids:
        return
    auto_chains = [c for c in list_chains() if c.get("auto_run")]
    if not auto_chains:
        return
    with record(conn, "chains", swallow=True) as r:
        total_runs = 0
        for c in auto_chains:
            total_runs += len(execute_chain(conn, c["id"], draft_ids))
        r.detail = f"{len(auto_chains)} chain(s), {total_runs} run(s)"
