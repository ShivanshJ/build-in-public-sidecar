import json
import re
from pathlib import Path
from typing import Iterable, Iterator

from .text import chunk_records, clean

INTERRUPTED = re.compile(r"^\[Request interrupted by user[^\]]*\]$")  # Claude Code's marker, not something you typed


class ClaudeSource:
    """Transcript adapter for Claude Code (~/.claude/projects/*/*.jsonl)."""

    name = "claude"

    def __init__(self, root: Path | None = None):
        self.root = root

    def discover(self) -> Iterable[Path]:
        root = self.root or (Path.home() / ".claude" / "projects")
        if not root.exists():
            return []
        return sorted(root.glob("*/*.jsonl"))

    def session_id(self, path: Path) -> str:
        return path.stem

    def parse(self, lines: Iterable[str], path: Path | None = None) -> Iterator[dict]:
        """Yield {uuid, role, text, ts, cwd} for human-readable text only.

        role is user, assistant, or summary (the recap Claude writes when it compacts a long session).
        """
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("type") not in ("user", "assistant") or r.get("isSidechain") or r.get("isMeta"):
                continue
            text = clean(_extract_text((r.get("message") or {}).get("content")))
            if not text or INTERRUPTED.match(text):
                continue
            role = "summary" if r.get("isCompactSummary") else r["type"]
            yield from chunk_records(str(r.get("uuid")), role, text, r.get("timestamp"), r.get("cwd"))


def _extract_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""
