import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from gtm import db


def _req(base_url: str, method: str, path: str, body=None, headers: dict | None = None) -> tuple[int, dict | str]:
    url = base_url + path
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, json.loads(raw) if "application/json" in ctype else raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        ctype = e.headers.get("Content-Type", "")
        try:
            payload = json.loads(raw) if "application/json" in ctype or raw.startswith("{") else raw
        except ValueError:
            payload = raw
        return e.code, payload


@pytest.fixture
def api_server(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_HOME", str(tmp_path))
    monkeypatch.setenv("GTM_NO_OPEN", "1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    from gtm.web.server import make_server

    srv = make_server(port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}", port, tmp_path
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_health_and_origin_guard(api_server):
    base, port, _ = api_server

    status, body = _req(base, "GET", "/api/health")
    assert status == 200
    assert body["ok"] is True
    assert "version" in body

    # Mutating request with foreign Origin -> 403
    status, body = _req(
        base,
        "POST",
        "/api/guides",
        body={"name": "evil.md", "content": "nope"},
        headers={"Origin": "https://evil.example"},
    )
    assert status == 403
    assert body == {"error": "forbidden origin"}

    # Mutating request with allowed localhost/127.0.0.1 Origin -> succeeds
    status, body = _req(
        base,
        "POST",
        "/api/guides",
        body={"name": "good.md", "content": "hello world", "slot": "post_guide", "enabled": True},
        headers={"Origin": f"http://127.0.0.1:{port}"},
    )
    assert status == 201
    assert body["guide"]["id"] == "custom:good.md"


def test_drafts_list_patch_delete(api_server):
    base, _, _ = api_server

    conn = db.connect()
    try:
        cur1 = conn.execute(
            "INSERT INTO drafts(created_at, platform, text, why, status) VALUES(?,?,?,?,?)",
            ("2026-12-14T10:00:00.000Z", "x", "Shipped a fast SQLite FTS search", "Concrete win", "new"),
        )
        d1 = cur1.lastrowid
        cur2 = conn.execute(
            "INSERT INTO drafts(created_at, platform, text, why, status) VALUES(?,?,?,?,?)",
            ("2026-12-14T10:00:00.000Z", "linkedin", "Longer LinkedIn reflection on zero-dependency servers", "Deep dive", "sent"),
        )
        d2 = cur2.lastrowid
        conn.execute(
            "INSERT INTO chain_runs(chain_id, chain_name, scope, draft_ids_json, started_at, finished_at, status, steps_json) VALUES(?,?,?,?,?,?,?,?)",
            ("c1", "Video", "per_draft", json.dumps([d1]), "2026-12-14T10:05:00.000Z", "2026-12-14T10:05:01.000Z", "ok", "[]"),
        )
        conn.execute(
            "INSERT INTO chain_runs(chain_id, chain_name, scope, draft_ids_json, started_at, finished_at, status, steps_json) VALUES(?,?,?,?,?,?,?,?)",
            ("c2", "Batch", "batch", json.dumps([d1, d2]), "2026-12-14T10:06:00.000Z", "2026-12-14T10:06:01.000Z", "ok", "[]"),
        )
        conn.commit()
    finally:
        conn.close()

    # List all
    status, body = _req(base, "GET", "/api/drafts")
    assert status == 200
    drafts = {d["id"]: d for d in body["drafts"]}
    assert drafts[d1]["chain_run_count"] == 2
    assert drafts[d2]["chain_run_count"] == 1

    # Filter by platform and q
    status, body = _req(base, "GET", "/api/drafts?platform=x&q=sqlite")
    assert status == 200
    assert [d["id"] for d in body["drafts"]] == [d1]

    # PATCH text and status
    status, body = _req(base, "PATCH", f"/api/drafts/{d1}", body={"text": "Updated X draft", "status": "posted"})
    assert status == 200
    assert body["draft"]["text"] == "Updated X draft"
    assert body["draft"]["status"] == "posted"

    # Invalid status -> 400
    status, _ = _req(base, "PATCH", f"/api/drafts/{d1}", body={"status": "bogus"})
    assert status == 400

    # DELETE draft
    status, body = _req(base, "DELETE", f"/api/drafts/{d2}")
    assert status == 200
    assert body["deleted"] is True

    # Deleting again -> 404
    status, _ = _req(base, "DELETE", f"/api/drafts/{d2}")
    assert status == 404


def test_prompts_and_guides_endpoints(api_server):
    base, _, _ = api_server

    # Main prompt GET / PUT / reset
    status, body = _req(base, "GET", "/api/prompts/main")
    assert status == 200
    assert body["is_default"] is True
    assert "post_guide" in body["placeholders"]

    status, body = _req(base, "PUT", "/api/prompts/main", body={"template": "Custom {{material}} / {{post_guide}}"})
    assert status == 200
    assert body["is_default"] is False
    assert body["template"].startswith("Custom ")

    # Preview
    status, body = _req(base, "GET", "/api/prompts/preview")
    assert status == 200
    assert body["prompt"].startswith("Custom ")
    assert body["chars"] == len(body["prompt"])

    # Reset main prompt
    status, body = _req(base, "POST", "/api/prompts/main/reset")
    assert status == 200
    assert body["is_default"] is True

    # Guides list
    status, body = _req(base, "GET", "/api/guides")
    assert status == 200
    ids = {g["id"] for g in body["guides"]}
    assert "shipped:post_guide.md" in ids
    assert "home:style.md" in ids

    # Path traversal rejected with 400
    status, _ = _req(base, "POST", "/api/guides", body={"name": "../bad.md", "content": "x"})
    assert status == 400

    # Create custom guide
    status, body = _req(base, "POST", "/api/guides", body={"name": "notes.md", "content": "Rule 1", "slot": "rules", "enabled": True})
    assert status == 201
    gid = body["guide"]["id"]
    assert gid == "custom:notes.md"

    # GET & PUT URL-encoded guide id
    enc = urllib.parse.quote(gid, safe="")
    status, body = _req(base, "GET", f"/api/guides/{enc}")
    assert status == 200
    assert body["guide"]["content"] == "Rule 1"

    status, body = _req(base, "PUT", f"/api/guides/{enc}", body={"content": "Rule 2", "enabled": False})
    assert status == 200
    assert body["guide"]["content"] == "Rule 2"
    assert body["guide"]["enabled"] is False

    # Override & reset shipped guide
    shipped_enc = urllib.parse.quote("shipped:post_guide.md", safe="")
    status, body = _req(base, "PUT", f"/api/guides/{shipped_enc}", body={"content": "Overridden shipped guide"})
    assert status == 200
    assert body["guide"]["overridden"] is True

    status, body = _req(base, "POST", f"/api/guides/{shipped_enc}/reset")
    assert status == 200
    assert body["guide"]["overridden"] is False

    # Deleting shipped guide -> 400
    status, _ = _req(base, "DELETE", f"/api/guides/{shipped_enc}")
    assert status == 400

    # Delete custom guide -> 200
    status, body = _req(base, "DELETE", f"/api/guides/{enc}")
    assert status == 200
    assert body["deleted"] is True


def test_chains_and_runs_endpoints(api_server):
    base, _, _ = api_server

    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO drafts(created_at, platform, text, why, status) VALUES(?,?,?,?,?)",
            ("2026-12-14T11:00:00.000Z", "x", "Zero-dependency local web server", "Clean", "new"),
        )
        draft_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    py = sys.executable
    cmd = f"{py} -c 'import sys; print(\"SCRIPT:\" + sys.stdin.read().strip())'"

    # Create chain
    status, body = _req(
        base,
        "POST",
        "/api/chains",
        body={
            "name": "Video Script",
            "description": "Test chain",
            "scope": "per_draft",
            "auto_run": False,
            "steps": [
                {
                    "name": "Echo Step",
                    "provider": "custom_cmd",
                    "command": cmd,
                    "prompt_template": "Draft: {{draft_text}}",
                }
            ],
        },
    )
    assert status == 201
    chain_id = body["chain"]["id"]

    # Update chain
    status, body = _req(base, "PUT", f"/api/chains/{chain_id}", body={"description": "Updated description"})
    assert status == 200
    assert body["chain"]["description"] == "Updated description"

    # Run chain
    status, body = _req(base, "POST", f"/api/chains/{chain_id}/run", body={"draft_ids": [draft_id]})
    assert status == 200
    assert body["status"] == "running"
    assert len(body["run_ids"]) == 1
    run_id = body["run_ids"][0]

    # Poll GET /api/chain-runs/<run_id> until finished
    run_data = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        status, body = _req(base, "GET", f"/api/chain-runs/{run_id}")
        assert status == 200
        run_data = body["run"]
        if run_data["status"] != "running":
            break
        time.sleep(0.05)

    assert run_data is not None
    assert run_data["status"] == "ok"
    assert run_data["steps"][0]["output"] == "SCRIPT:Draft: Zero-dependency local web server"

    # List by draft_id
    status, body = _req(base, "GET", f"/api/chain-runs?draft_id={draft_id}")
    assert status == 200
    assert any(r["id"] == run_id for r in body["runs"])

    # Delete chain
    status, body = _req(base, "DELETE", f"/api/chains/{chain_id}")
    assert status == 200
    assert body["deleted"] is True


def test_ops_endpoints(api_server):
    base, _, _ = api_server

    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO sessions(session_id, path, project, source, offset, first_ts, last_ts) VALUES(?,?,?,?,?,?,?)",
            ("sess-1", "/tmp/s1.jsonl", "/repo/demo", "claude", 0, "2026-12-14T09:00:00.000Z", "2026-12-14T09:10:00.000Z"),
        )
        conn.execute(
            "INSERT INTO chunks(session_id, uuid, role, text, ts) VALUES(?,?,?,?,?)",
            ("sess-1", "m1:0", "user", "Let us build a neumorphic dashboard with sqlite fts5", "2026-12-14T09:00:00.000Z"),
        )
        conn.execute(
            "INSERT INTO chunks(session_id, uuid, role, text, ts) VALUES(?,?,?,?,?)",
            ("sess-1", "m2:0", "assistant", "Sounds great, starting with the local server.", "2026-12-14T09:01:00.000Z"),
        )
        conn.execute(
            "INSERT INTO runs(started_at, finished_at, step, status, detail, trigger, command, llm_calls, tokens_in, tokens_out, cost_usd) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("2026-12-14T09:05:00.000Z", "2026-12-14T09:05:02.000Z", "draft", "ok", "2 drafts", "manual", "code_gtm draft", 1, 100, 50, 0.01),
        )
        cur_call = conn.execute(
            "INSERT INTO llm_calls(run_key, step, purpose, started_at, seconds, ok, prompt, output, tokens_in, tokens_out, cost_usd) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("rk1", "draft", "write posts", "2026-12-14T09:05:00.000Z", 1.5, 1, "FULL PROMPT TEXT", "FULL OUTPUT TEXT", 100, 50, 0.01),
        )
        call_id = cur_call.lastrowid
        conn.commit()
    finally:
        conn.close()

    # Status
    status, body = _req(base, "GET", "/api/status")
    assert status == 200
    assert isinstance(body["latest"], list)
    assert isinstance(body["recent"], list)
    assert body["totals"]["calls"] == 1

    # Logs
    status, body = _req(base, "GET", "/api/logs?step=draft&status=ok")
    assert status == 200
    assert len(body["logs"]) == 1
    assert body["logs"][0]["step"] == "draft"

    # Calls list & detail
    status, body = _req(base, "GET", "/api/calls")
    assert status == 200
    assert len(body["calls"]) == 1
    assert body["calls"][0]["id"] == call_id

    status, body = _req(base, "GET", f"/api/calls/{call_id}")
    assert status == 200
    assert body["call"]["prompt"] == "FULL PROMPT TEXT"
    assert body["call"]["output"] == "FULL OUTPUT TEXT"

    # Sessions list & detail
    status, body = _req(base, "GET", "/api/sessions")
    assert status == 200
    assert len(body["sessions"]) == 1
    assert body["sessions"][0]["session_id"] == "sess-1"

    status, body = _req(base, "GET", "/api/sessions/sess-1")
    assert status == 200
    assert len(body["chunks"]) == 2

    # Search (without embeddings -> fast FTS5/LIKE fallback)
    status, body = _req(base, "GET", "/api/search?q=neumorphic&k=5")
    assert status == 200
    assert len(body["results"]) == 1
    assert "neumorphic" in body["results"][0]["text"]

    # Config GET/PUT masks secrets
    db.save_config({"hours": 24, "x_bearer_token": "super-secret-x", "openai_api_key": "sk-secret-123"})
    status, body = _req(base, "GET", "/api/config")
    assert status == 200
    cfg_out = body["config"]
    assert cfg_out["hours"] == 24
    assert cfg_out["has_openai_api_key"] is True
    assert "openai_api_key" not in cfg_out
    assert "x_bearer_token" not in cfg_out

    # PUT config updates fields and preserves existing key when omitted
    status, body = _req(base, "PUT", "/api/config", body={"hours": 48, "model": "sonnet", "openai_api_key": ""})
    assert status == 200
    assert body["config"]["hours"] == 48
    assert body["config"]["model"] == "sonnet"
    assert body["config"]["has_openai_api_key"] is True
    assert "openai_api_key" not in body["config"]
    assert db.load_config()["openai_api_key"] == "sk-secret-123"

    # PUT config with new non-empty openai_api_key updates stored key without echoing it
    status, body = _req(base, "PUT", "/api/config", body={"openai_api_key": "sk-new-456"})
    assert status == 200
    assert body["config"]["has_openai_api_key"] is True
    assert "openai_api_key" not in body["config"]
    assert db.load_config()["openai_api_key"] == "sk-new-456"


def test_static_path_traversal_blocked(api_server):
    base, _, _ = api_server
    # Attempt to escape static directory
    status, _ = _req(base, "GET", "/static/%2e%2e/server.py")
    assert status in (403, 404)
