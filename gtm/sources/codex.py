import json
from pathlib import Path
from typing import Iterable, Iterator

from .text import chunk_records, clean

ITEM_ROLES = {
    "UserMessage": "user",
    "AgentMessage": "assistant",
}


class CodexSource:
    """Transcript adapter for Codex CLI / app-server (~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl)."""

    name = "codex"

    def __init__(self, root: Path | None = None):
        self.root = root

    def discover(self) -> Iterable[Path]:
        root = self.root or (Path.home() / ".codex" / "sessions")
        if not root.exists():
            return []
        return sorted(root.glob("*/*/*/*.jsonl"))

    def session_id(self, path: Path) -> str:
        return path.stem

    def parse(self, lines: Iterable[str], path: Path | None = None) -> Iterator[dict]:
        """Yield normalized chunks from Codex rollout JSONL.

        Uses `event_msg` (`item_completed` -> `UserMessage` / `AgentMessage`) rather than raw `response_item`
        messages so injected `<environment_context>` and context-handoff preambles are excluded.
        """
        sid = self.session_id(path) if path else "codex"
        cwd: str | None = None
        for idx, line in enumerate(lines):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            rec_type = r.get("type")
            payload = r.get("payload") or {}
            if rec_type == "session_meta":
                cwd = payload.get("cwd") or cwd
                continue
            if rec_type != "event_msg" or payload.get("type") != "item_completed":
                continue
            item = payload.get("item") or {}
            role = ITEM_ROLES.get(item.get("type"))
            if not role:
                continue
            text = clean(_extract_text(item.get("content")))
            if not text:
                continue
            msg_id = item.get("id") or f"codex-{sid}-{r.get('ordinal', idx)}"
            yield from chunk_records(str(msg_id), role, text, r.get("timestamp"), cwd)


def _extract_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and str(block.get("type", "")).lower() in ("text", "input_text", "output_text"):
                parts.append(block.get("text", ""))
        return "\n".join(parts)
    return ""
