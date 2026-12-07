import json
import sqlite3
from pathlib import Path

import pytest

from gtm import db
from gtm.ingest import ingest_all, ingest_file
from gtm.sources import SOURCES, get_source
from gtm.sources.antigravity import AntigravitySource
from gtm.sources.claude import ClaudeSource
from gtm.sources.codex import CodexSource


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_HOME", str(tmp_path))
    c = db.connect()
    yield c
    c.close()


def _write_jsonl(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


def _make_summaries_db(db_path: Path, rows: list[tuple[str, list[str], int, str]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as c:
        c.execute(
            """CREATE TABLE conversation_summaries(
                conversation_id TEXT PRIMARY KEY,
                workspace_uris TEXT NOT NULL,
                nesting_depth INTEGER NOT NULL DEFAULT 0,
                parent_conversation_id TEXT NOT NULL DEFAULT ''
            )"""
        )
        for conv_id, uris, depth, parent in rows:
            c.execute(
                "INSERT INTO conversation_summaries VALUES(?,?,?,?)",
                (conv_id, json.dumps(uris), depth, parent),
            )


def test_registry_exposes_all_three_sources():
    names = [s.name for s in SOURCES]
    assert names == ["claude", "codex", "antigravity"]
    assert get_source("codex").name == "codex"
    with pytest.raises(ValueError, match="Unknown transcript source"):
        get_source("unknown-surface")


def test_codex_parses_item_completed_and_skips_injected_context(conn, tmp_path):
    f = _write_jsonl(
        tmp_path / "2026" / "12" / "04" / "rollout-2026-12-04T14-39-48-abc123.jsonl",
        [
            {"timestamp": "2026-12-04T19:39:48.852Z", "type": "session_meta",
             "payload": {"id": "abc123", "cwd": "/Users/dev/portfolio"}},
            # Injected environment context appears as response_item user message; must be ignored.
            {"timestamp": "2026-12-04T19:39:50.335Z", "type": "response_item",
             "payload": {"type": "message", "role": "user", "id": "env-1",
                         "content": [{"type": "input_text", "text": "<environment_context>noise</environment_context>"}]}},
            {"timestamp": "2026-12-04T19:39:50.346Z", "type": "event_msg",
             "payload": {"type": "item_completed", "item": {
                 "type": "UserMessage", "id": "u-codex-1",
                 "content": [{"type": "text", "text": "Write a post about survival skills for coding agents"}]}}},
            {"timestamp": "2026-12-04T19:39:51.755Z", "type": "event_msg",
             "payload": {"type": "item_completed", "item": {
                 "type": "AgentMessage", "id": "a-codex-1",
                 "content": [{"type": "Text", "text": "I will inspect the repo and draft a sharp post for you."}]}}},
        ],
    )
    src = CodexSource(root=tmp_path)
    assert list(src.discover()) == [f]
    assert ingest_file(conn, f, source=src) == 2
    assert ingest_file(conn, f, source=src) == 0  # idempotent incremental read

    session = conn.execute("SELECT source, project FROM sessions WHERE session_id = ?", (src.session_id(f),)).fetchone()
    assert session["source"] == "codex"
    assert session["project"] == "/Users/dev/portfolio"
    roles = [r["role"] for r in conn.execute("SELECT role FROM chunks ORDER BY id")]
    assert roles == ["user", "assistant"]


def test_antigravity_strips_t3_wrappers_resolves_workspace_and_skips_subagents(conn, tmp_path):
    acp_dir = tmp_path / "antigravity-acp"
    brain = acp_dir / "brain"
    _make_summaries_db(
        acp_dir / "conversation_summaries.db",
        [
            ("conv-main", ["file:///Users/dev/spotter-spotlight"], 0, ""),
            ("conv-sub", ["file:///Users/dev/spotter-spotlight"], 1, "conv-main"),
        ],
    )
    main_file = _write_jsonl(
        brain / "conv-main" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-04T22:31:04Z",
             "content": (
                 "<USER_REQUEST>\n<t3_code_instructions>\nInternal harness prompt\n</t3_code_instructions>\n\n"
                 "<user_request>\nLet's design a multi-surface transcript ingestor\n</user_request>"
                 "<runtime_info>harness</runtime_info>\n</USER_REQUEST>"
             )},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-04T22:31:47Z",
             "content": "We can use a TranscriptSource protocol and registry in gtm/sources."},
            {"step_index": 2, "type": "SYSTEM_MESSAGE", "created_at": "2026-12-04T22:32:00Z",
             "content": "Internal system wakeup message that should not be ingested."},
        ],
    )
    _write_jsonl(
        brain / "conv-sub" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"step_index": 0, "type": "PLANNER_RESPONSE", "created_at": "2026-12-04T22:33:00Z",
             "content": "Subagent output that should be skipped by discover()."},
        ],
    )

    src = AntigravitySource(roots=[brain])
    assert list(src.discover()) == [main_file]
    assert src.session_id(main_file) == "conv-main"
    assert ingest_file(conn, main_file, source=src) == 2

    rows = conn.execute("SELECT role, text, ts FROM chunks ORDER BY id").fetchall()
    assert rows[0]["role"] == "user"
    assert rows[0]["text"] == "Let's design a multi-surface transcript ingestor"
    assert rows[0]["ts"] == "2026-12-04T22:31:04.000Z"
    assert rows[1]["role"] == "assistant"

    session = conn.execute("SELECT source, project FROM sessions WHERE session_id = 'conv-main'").fetchone()
    assert session["source"] == "antigravity"
    assert session["project"] == "/Users/dev/spotter-spotlight"


def test_antigravity_prefers_untruncated_transcript_full(conn, tmp_path):
    logs_dir = tmp_path / "brain" / "conv-trunc" / ".system_generated" / "logs"
    # Compact transcript truncated mid-<t3_code_instructions> before <user_request> appears.
    _write_jsonl(
        logs_dir / "transcript.jsonl",
        [{"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-04T22:31:04Z",
          "truncated_fields": ["content"],
          "content": "<USER_REQUEST>\n<t3_code_instructions>\n## T3 Code interaction mode: Default..."}],
    )
    full_file = _write_jsonl(
        logs_dir / "transcript_full.jsonl",
        [{"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-04T22:31:04Z",
          "content": (
              "<USER_REQUEST>\n<t3_code_instructions>\n## T3 Code interaction mode: Default\n</t3_code_instructions>\n"
              "<user_request>\nBuild the real untruncated user prompt feature\n</user_request>\n</USER_REQUEST>"
          )}],
    )

    src = AntigravitySource(roots=[tmp_path / "brain"])
    assert list(src.discover()) == [full_file]
    assert src.session_id(full_file) == "conv-trunc"
    assert ingest_file(conn, full_file, source=src) == 1
    row = conn.execute("SELECT text FROM chunks WHERE session_id = 'conv-trunc'").fetchone()
    assert row["text"] == "Build the real untruncated user prompt feature"


def test_ingest_all_combines_multiple_sources(conn, tmp_path):
    claude_root = tmp_path / "claude"
    codex_root = tmp_path / "codex"
    agy_brain = tmp_path / "agy" / "brain"

    _write_jsonl(
        claude_root / "proj" / "c1.jsonl",
        [{"type": "user", "uuid": "cu1", "timestamp": "2026-12-04T10:00:00.000Z", "cwd": "/repo/a",
          "message": {"content": "Debugging why the scheduled tick skipped today"}}],
    )
    _write_jsonl(
        codex_root / "2026" / "12" / "04" / "rollout-x1.jsonl",
        [{"timestamp": "2026-12-04T11:00:00.000Z", "type": "session_meta", "payload": {"cwd": "/repo/b"}},
         {"timestamp": "2026-12-04T11:00:01.000Z", "type": "event_msg",
          "payload": {"type": "item_completed", "item": {
              "type": "UserMessage", "id": "xu1",
              "content": [{"type": "text", "text": "Draft a blog post about agent UX"}]}}}],
    )
    _write_jsonl(
        agy_brain / "agy-1" / ".system_generated" / "logs" / "transcript.jsonl",
        [{"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-04T12:00:00Z",
          "content": "<USER_REQUEST>\nAdd Codex and Antigravity transcript adapters\n</USER_REQUEST>"}],
    )

    total = ingest_all(conn, sources=[ClaudeSource(claude_root), CodexSource(codex_root), AntigravitySource([agy_brain])])
    assert total == 3
    by_src = dict(conn.execute("SELECT source, count(*) FROM sessions GROUP BY source").fetchall())
    assert by_src == {"claude": 1, "codex": 1, "antigravity": 1}
