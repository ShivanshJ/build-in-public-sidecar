import json
import sys
import time
from unittest.mock import MagicMock

import pytest

from gtm import chains
from gtm.db import connect, iso_now


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_HOME", str(tmp_path / "gtm"))
    c = connect()
    yield c
    c.close()


def _insert_draft(conn, platform="x", text="Shipped a fast SQLite FTS5 search today.", why="concrete ship") -> int:
    cur = conn.execute(
        "INSERT INTO drafts(created_at, platform, text, why, status) VALUES(?,?,?,?,?)",
        (iso_now(), platform, text, why, "new"),
    )
    conn.commit()
    return cur.lastrowid


def test_chain_crud(conn, tmp_path):
    assert chains.list_chains() == []

    created = chains.create_chain({
        "name": "Critique & Polish",
        "description": "Two-step editor",
        "scope": "per_draft",
        "auto_run": False,
        "steps": [
            {"name": "Critique", "provider": "claude_cli", "prompt_template": "Critique: {{draft_text}}"},
            {"name": "Rewrite", "provider": "openai_compat", "model": "gpt-6.3-astra", "prompt_template": "Fix: {{previous_output}}"},
        ],
    })
    cid = created["id"]
    assert cid
    assert created["name"] == "Critique & Polish"
    assert created["scope"] == "per_draft"
    assert len(chains.list_chains()) == 1
    assert chains.get_chain(cid)["name"] == "Critique & Polish"

    # Persisted to GTM_HOME/chains.json
    chains_file = tmp_path / "gtm" / "chains.json"
    assert chains_file.exists()
    persisted = json.loads(chains_file.read_text())
    assert len(persisted) == 1 and persisted[0]["id"] == cid

    # Update
    updated = chains.update_chain(cid, {"name": "Batch Ranker", "scope": "batch", "auto_run": True})
    assert updated["id"] == cid
    assert updated["name"] == "Batch Ranker"
    assert updated["scope"] == "batch"
    assert updated["auto_run"] is True
    assert chains.get_chain(cid)["name"] == "Batch Ranker"

    # Update missing raises KeyError
    with pytest.raises(KeyError):
        chains.update_chain("does-not-exist", {"name": "Nope"})

    # Validation: invalid scope
    with pytest.raises(ValueError):
        chains.create_chain({
            "name": "Bad Scope",
            "scope": "per_project",
            "steps": [{"name": "S1", "provider": "custom_cmd", "command": "cat", "prompt_template": "{{draft_text}}"}],
        })

    # Validation: invalid provider
    with pytest.raises(ValueError):
        chains.create_chain({
            "name": "Bad Provider",
            "scope": "per_draft",
            "steps": [{"name": "S1", "provider": "unknown_llm", "prompt_template": "{{draft_text}}"}],
        })

    # Delete
    assert chains.delete_chain(cid) is True
    assert chains.delete_chain(cid) is False
    assert chains.list_chains() == []


def test_render_step_prompt_single_pass_no_reexpansion():
    template = "Draft: {{draft_text}}\nPrev: {{previous_output}}\nKeep: {{unknown}}"
    ctx = {
        "draft_text": "Hello {{previous_output}} world",
        "previous_output": "SECRET_VALUE",
    }
    rendered = chains.render_step_prompt(template, ctx)
    assert rendered == "Draft: Hello {{previous_output}} world\nPrev: SECRET_VALUE\nKeep: {{unknown}}"


def test_execute_per_draft_chain_with_custom_cmd(conn):
    d1 = _insert_draft(conn, platform="x", text="first draft body")
    d2 = _insert_draft(conn, platform="linkedin", text="second draft body")

    py = sys.executable
    c = chains.create_chain({
        "name": "Upper then Prefix",
        "scope": "per_draft",
        "steps": [
            {
                "name": "Uppercase",
                "provider": "custom_cmd",
                "command": f'{py} -c "import sys; print(sys.stdin.read().strip().upper())"',
                "prompt_template": "{{draft_text}}",
            },
            {
                "name": "Prefix",
                "provider": "custom_cmd",
                "command": f'{py} -c "import sys; print(\'FINAL: \' + sys.stdin.read().strip())"',
                "prompt_template": "{{previous_output}}",
            },
        ],
    })

    run_ids = chains.execute_chain(conn, c["id"], [d1, d2])
    assert len(run_ids) == 2

    run1 = chains.get_chain_run(conn, run_ids[0])
    assert run1 is not None
    assert run1["status"] == "ok"
    assert json.loads(run1["draft_ids_json"]) == [d1]
    steps1 = json.loads(run1["steps_json"])
    assert len(steps1) == 2
    assert steps1[0]["output"] == "FIRST DRAFT BODY"
    assert steps1[1]["output"] == "FINAL: FIRST DRAFT BODY"

    # Both calls per draft (4 total) logged in llm_calls
    call_count = conn.execute("SELECT count(*) FROM llm_calls").fetchone()[0]
    assert call_count == 4

    # list_chain_runs filtered by draft_id=d1 returns only d1's run
    d1_runs = chains.list_chain_runs(conn, draft_id=d1)
    assert len(d1_runs) == 1
    assert d1_runs[0]["id"] == run_ids[0]


def test_execute_batch_chain_and_draft_filter(conn):
    d1 = _insert_draft(conn, platform="x", text="Alpha post")
    d2 = _insert_draft(conn, platform="linkedin", text="Beta post")

    py = sys.executable
    c = chains.create_chain({
        "name": "Batch Inspector",
        "scope": "batch",
        "steps": [
            {
                "name": "Echo Batch",
                "provider": "custom_cmd",
                "command": f'{py} -c "import sys; print(sys.stdin.read().strip())"',
                "prompt_template": "TEXT:\n{{drafts_text}}\nJSON:\n{{drafts_json}}",
            },
        ],
    })

    run_ids = chains.execute_chain(conn, c["id"], [d1, d2])
    assert len(run_ids) == 1

    run = chains.get_chain_run(conn, run_ids[0])
    assert run["status"] == "ok"
    assert run["scope"] == "batch"
    assert json.loads(run["draft_ids_json"]) == [d1, d2]
    steps = json.loads(run["steps_json"])
    assert "Alpha post" in steps[0]["output"]
    assert "Beta post" in steps[0]["output"]
    assert '"text": "Alpha post"' in steps[0]["output"]

    # list_chain_runs(conn, draft_id=d1) returns the batch run containing d1
    by_d1 = chains.list_chain_runs(conn, draft_id=d1)
    assert len(by_d1) == 1
    assert by_d1[0]["id"] == run_ids[0]

    # Non-matching draft_id returns empty
    assert chains.list_chain_runs(conn, draft_id=999999) == []


def test_openai_compat_provider_success_and_missing_key_error(conn, monkeypatch):
    d1 = _insert_draft(conn, platform="x", text="Shipped prompt chains")

    c = chains.create_chain({
        "name": "OpenAI Critic",
        "scope": "per_draft",
        "steps": [
            {
                "name": "Review",
                "provider": "openai_compat",
                "model": "gpt-6.3-astra",
                "base_url": "https://api.example.test/v1/chat/completions",
                "api_key_env": "TEST_CUSTOM_OPENAI_KEY",
                "system": "Be concise.",
                "prompt_template": "Review: {{draft_text}}",
            },
        ],
    })

    # 1. Success path with mocked requests.post
    monkeypatch.setenv("TEST_CUSTOM_OPENAI_KEY", "sk-test-secret-123")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": "Sharp hook, ready to post."}}],
        "usage": {"prompt_tokens": 42, "completion_tokens": 11},
    }
    captured = {}

    def fake_post(url, *, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        captured["timeout"] = timeout
        return mock_resp

    monkeypatch.setattr(chains.requests, "post", fake_post)

    run_ids = chains.execute_chain(conn, c["id"], [d1])
    assert len(run_ids) == 1
    run = chains.get_chain_run(conn, run_ids[0])
    assert run["status"] == "ok"
    steps = json.loads(run["steps_json"])
    assert steps[0]["output"] == "Sharp hook, ready to post."

    assert captured["url"] == "https://api.example.test/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-test-secret-123"
    assert captured["json"]["model"] == "gpt-6.3-astra"
    assert captured["json"]["messages"] == [
        {"role": "system", "content": "Be concise."},
        {"role": "user", "content": "Review: Shipped prompt chains"},
    ]
    assert captured["timeout"] == 120

    call_row = conn.execute("SELECT ok, tokens_in, tokens_out FROM llm_calls ORDER BY id DESC LIMIT 1").fetchone()
    assert call_row["ok"] == 1
    assert call_row["tokens_in"] == 42
    assert call_row["tokens_out"] == 11

    # 2. Missing API key records status='error' with clear error text rather than crashing
    monkeypatch.delenv("TEST_CUSTOM_OPENAI_KEY", raising=False)
    err_run_ids = chains.execute_chain(conn, c["id"], [d1])
    assert len(err_run_ids) == 1
    err_run = chains.get_chain_run(conn, err_run_ids[0])
    assert err_run["status"] == "error"
    assert err_run["finished_at"] is not None
    err_steps = json.loads(err_run["steps_json"])
    assert err_steps[0]["status"] == "error"
    assert "TEST_CUSTOM_OPENAI_KEY" in err_steps[0]["error"]


def test_auto_run_chains_isolated_in_draft(conn, monkeypatch):
    d1 = _insert_draft(conn, platform="x", text="Draft for auto chain")
    py = sys.executable

    auto_c = chains.create_chain({
        "name": "Auto Chain",
        "scope": "per_draft",
        "auto_run": True,
        "steps": [
            {
                "name": "Tag",
                "provider": "custom_cmd",
                "command": f'{py} -c "import sys; print(\'AUTO:\' + sys.stdin.read().strip())"',
                "prompt_template": "{{draft_text}}",
            },
        ],
    })
    manual_c = chains.create_chain({
        "name": "Manual Chain",
        "scope": "per_draft",
        "auto_run": False,
        "steps": [
            {
                "name": "Tag",
                "provider": "custom_cmd",
                "command": f'{py} -c "import sys; print(\'MANUAL:\' + sys.stdin.read().strip())"',
                "prompt_template": "{{draft_text}}",
            },
        ],
    })

    chains.run_auto_chains(conn, [d1])

    auto_runs = chains.list_chain_runs(conn, chain_id=auto_c["id"])
    manual_runs = chains.list_chain_runs(conn, chain_id=manual_c["id"])
    assert len(auto_runs) == 1
    assert auto_runs[0]["status"] == "ok"
    assert manual_runs == []

    # Verify errors inside run_auto_chains are swallowed by record(conn, "chains", swallow=True)
    def boom(*args, **kwargs):
        raise RuntimeError("simulated chain engine crash")

    monkeypatch.setattr(chains, "execute_chain", boom)
    chains.run_auto_chains(conn, [d1])  # must not raise

    run_log = conn.execute("SELECT step, status, detail FROM runs WHERE step='chains' ORDER BY id DESC LIMIT 1").fetchone()
    assert run_log is not None
    assert run_log["status"] == "error"
    assert "simulated chain engine crash" in run_log["detail"]


def test_start_chain_async_creates_running_rows_and_completes(conn):
    d1 = _insert_draft(conn, platform="x", text="async test draft")
    py = sys.executable
    c = chains.create_chain({
        "name": "Async Chain",
        "scope": "per_draft",
        "steps": [
            {
                "name": "Echo",
                "provider": "custom_cmd",
                "command": f'{py} -c "import sys; print(\'DONE:\' + sys.stdin.read().strip())"',
                "prompt_template": "{{draft_text}}",
            },
        ],
    })

    run_ids = chains.start_chain_async(c["id"], [d1])
    assert len(run_ids) == 1
    # Row exists immediately (either running or already finished if fast)
    initial = chains.get_chain_run(conn, run_ids[0])
    assert initial is not None
    assert initial["status"] in ("running", "ok")

    # Wait for background daemon thread to finish
    deadline = time.monotonic() + 5.0
    final = initial
    while final["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        final = chains.get_chain_run(conn, run_ids[0])

    assert final["status"] == "ok"
    assert json.loads(final["steps_json"])[0]["output"] == "DONE:async test draft"


def test_claude_cli_provider_default_and_model_override(conn, monkeypatch):
    d1 = _insert_draft(conn, platform="x", text="claude cli test draft")

    # 1. Default (no model override) delegates to llm.complete
    seen_calls = []

    def fake_complete(prompt, timeout=300, schema=None, system=None, purpose=""):
        seen_calls.append({"prompt": prompt, "system": system, "purpose": purpose})
        return "polished by default claude"

    monkeypatch.setattr(chains.llm, "complete", fake_complete)
    c1 = chains.create_chain({
        "name": "Claude Default",
        "scope": "per_draft",
        "steps": [{"name": "Polish", "provider": "claude_cli", "prompt_template": "Polish: {{draft_text}}"}],
    })
    run_ids = chains.execute_chain(conn, c1["id"], [d1])
    run1 = chains.get_chain_run(conn, run_ids[0])
    assert run1["status"] == "ok"
    assert run1["steps"][0]["output"] == "polished by default claude"
    assert seen_calls[0]["prompt"] == "Polish: claude cli test draft"

    # 2. Step-level model override invokes claude -p --model <override> without mutating config
    captured_cmd = []

    def fake_run(cmd, **kwargs):
        captured_cmd.append(cmd)
        res = MagicMock()
        res.returncode = 0
        res.stdout = json.dumps({
            "result": "polished by haiku",
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "total_cost_usd": 0.001,
        })
        res.stderr = ""
        return res

    monkeypatch.setattr(chains.subprocess, "run", fake_run)
    c2 = chains.create_chain({
        "name": "Claude Override",
        "scope": "per_draft",
        "steps": [{
            "name": "Fast Critique",
            "provider": "claude_cli",
            "model": "claude-haiku-4-5",
            "prompt_template": "Critique: {{draft_text}}",
        }],
    })
    run_ids2 = chains.execute_chain(conn, c2["id"], [d1])
    run2 = chains.get_chain_run(conn, run_ids2[0])
    assert run2["status"] == "ok"
    assert run2["steps"][0]["output"] == "polished by haiku"
    assert run2["steps"][0]["tokens_in"] == 10
    assert run2["steps"][0]["tokens_out"] == 5
    assert "--model" in captured_cmd[0]
    assert "claude-haiku-4-5" in captured_cmd[0]
    assert chains.cfg("model") is None



def test_disabled_chain_steps_are_skipped(conn):
    d1 = _insert_draft(conn, platform="x", text="hello")
    py = sys.executable
    c = chains.create_chain({
        "name": "Skip Test",
        "scope": "per_draft",
        "steps": [
            {
                "name": "Enabled Step",
                "enabled": True,
                "provider": "custom_cmd",
                "command": f'{py} -c "import sys; print(sys.stdin.read().strip().upper())"',
                "prompt_template": "{{draft_text}}",
            },
            {
                "name": "Disabled Step",
                "enabled": False,
                "provider": "custom_cmd",
                "command": f'{py} -c "import sys; sys.exit(1)"',
                "prompt_template": "{{previous_output}}",
            },
        ],
    })
    run_ids = chains.execute_chain(conn, c["id"], [d1])
    run = chains.get_chain_run(conn, run_ids[0])
    assert run["status"] == "ok"
    steps = json.loads(run["steps_json"])
    assert len(steps) == 1
    assert steps[0]["name"] == "Enabled Step"
    assert steps[0]["output"] == "HELLO"
