import json
import re
import sqlite3
from pathlib import Path
from typing import Iterable, Iterator
from urllib.parse import unquote, urlparse

from .text import chunk_records, clean

# T3 Code wraps Antigravity user prompts with harness instructions and metadata blocks.
USER_REQUEST_INNER = re.compile(r"<user_request>\s*(.*?)\s*</user_request>", re.S)
HARNESS_BLOCKS = re.compile(
    r"<(t3_code_instructions|runtime_info|ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>.*?</\1>",
    re.S,
)
OUTER_USER_TAG = re.compile(r"</?USER_REQUEST>", re.S)


TRANSCRIPT_FILENAMES = ("transcript_full.jsonl", "transcript.jsonl")


class AntigravitySource:
    """Transcript adapter for Antigravity (standalone ~/.gemini/antigravity and T3 Code ACP)."""

    name = "antigravity"

    def __init__(self, roots: Iterable[Path] | None = None):
        self.roots = tuple(roots) if roots is not None else None

    def discover(self) -> Iterable[Path]:
        found: list[Path] = []
        for root in self._brain_roots():
            if not root.exists():
                continue
            for logs_dir in sorted(root.glob("*/.system_generated/logs")):
                transcript = _pick_transcript(logs_dir)
                if transcript and not _is_subagent(transcript):
                    found.append(transcript)
        return found

    def session_id(self, path: Path) -> str:
        if path.name in TRANSCRIPT_FILENAMES and len(path.parents) >= 3 and path.parents[1].name == ".system_generated":
            return path.parents[2].name
        return path.stem

    def parse(self, lines: Iterable[str], path: Path | None = None) -> Iterator[dict]:
        """Yield normalized chunks from an Antigravity compact transcript.jsonl."""
        sid = self.session_id(path) if path else "antigravity"
        cwd = _lookup_workspace(path, sid) if path else None
        for idx, line in enumerate(lines):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            rec_type = r.get("type")
            raw = r.get("content")
            if not isinstance(raw, str) or not raw.strip():
                continue
            if rec_type == "USER_INPUT":
                role = "user"
                text = clean(_strip_harness_wrappers(raw))
            elif rec_type == "PLANNER_RESPONSE":
                role = "assistant"
                text = clean(raw)
            else:
                continue
            if not text:
                continue
            step = r.get("step_index", idx)
            yield from chunk_records(f"agy-{sid}-{step}", role, text, r.get("created_at"), cwd)

    def _brain_roots(self) -> list[Path]:
        if self.roots is not None:
            return list(self.roots)
        home_dir = Path.home()
        roots = [home_dir / ".gemini" / "antigravity" / "brain"]
        t3_root = home_dir / ".t3" / "userdata" / "providers" / "antigravity"
        if t3_root.exists():
            roots.extend(sorted(t3_root.glob("*/antigravity-acp/brain")))
        return roots


def _pick_transcript(logs_dir: Path) -> Path | None:
    """Prefer untruncated transcript_full.jsonl so T3 harness headers don't truncate the user prompt."""
    for name in TRANSCRIPT_FILENAMES:
        candidate = logs_dir / name
        if candidate.exists():
            return candidate
    return None


def _strip_harness_wrappers(text: str) -> str:
    match = USER_REQUEST_INNER.search(text)
    if match:
        return match.group(1).strip()
    stripped = HARNESS_BLOCKS.sub("", text)
    # Defensive fallback if a compact transcript truncated mid-<t3_code_instructions> without a closing tag.
    if "<t3_code_instructions>" in stripped:
        stripped = stripped.split("<t3_code_instructions>", 1)[0]
    return OUTER_USER_TAG.sub("", stripped).strip()


def _summaries_db(transcript_path: Path) -> Path | None:
    """Locate sibling conversation_summaries.db next to the brain/ directory."""
    if len(transcript_path.parents) < 5:
        return None
    db_path = transcript_path.parents[4] / "conversation_summaries.db"
    return db_path if db_path.exists() else None


def _is_subagent(transcript_path: Path) -> bool:
    db_path = _summaries_db(transcript_path)
    if not db_path:
        return False
    conv_id = transcript_path.parents[2].name
    try:
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2) as conn:
            row = conn.execute(
                "SELECT nesting_depth, parent_conversation_id FROM conversation_summaries WHERE conversation_id = ?",
                (conv_id,),
            ).fetchone()
            return bool(row and (row[0] or row[1]))
    except sqlite3.Error:
        return False


def _lookup_workspace(transcript_path: Path, conv_id: str) -> str | None:
    db_path = _summaries_db(transcript_path)
    if not db_path:
        return None
    try:
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2) as conn:
            row = conn.execute(
                "SELECT workspace_uris FROM conversation_summaries WHERE conversation_id = ?",
                (conv_id,),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row or not row[0]:
        return None
    try:
        uris = json.loads(row[0])
    except ValueError:
        return None
    for uri in uris:
        if isinstance(uri, str) and uri.startswith("file://"):
            return unquote(urlparse(uri).path)
    return None
