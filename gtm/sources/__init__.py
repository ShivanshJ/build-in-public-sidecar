"""Transcript source registry.

To add a new coding-agent surface (e.g. T3 Code, Cursor, OpenCode):
1. Add `<surface>.py` implementing `TranscriptSource`.
2. Register an instance in `SOURCES` below.
"""

from pathlib import Path
from typing import Iterable, Iterator, Protocol, runtime_checkable

from .antigravity import AntigravitySource
from .claude import ClaudeSource
from .codex import CodexSource


@runtime_checkable
class TranscriptSource(Protocol):
    name: str

    def discover(self) -> Iterable[Path]: ...
    def session_id(self, path: Path) -> str: ...
    def parse(self, lines: Iterable[str], path: Path | None = None) -> Iterator[dict]: ...


SOURCES: tuple[TranscriptSource, ...] = (
    ClaudeSource(),
    CodexSource(),
    AntigravitySource(),
)

CLAUDE = SOURCES[0]


def get_source(name: str) -> TranscriptSource:
    for src in SOURCES:
        if src.name == name:
            return src
    known = ", ".join(s.name for s in SOURCES)
    raise ValueError(f"Unknown transcript source {name!r}; expected one of: {known}")
