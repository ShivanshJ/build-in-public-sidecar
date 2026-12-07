import os
from pathlib import Path
from typing import Iterable

from .sources import CLAUDE, SOURCES, TranscriptSource
from .sources.text import MAX_CHUNK, MIN_CHUNK, clean, redact, split_text

# Default parser re-exported for backward compatibility with callers and tests.
parse = CLAUDE.parse


def ingest_all(conn, root=None, sources: Iterable[TranscriptSource] | None = None) -> int:
    """Incrementally ingest transcripts from all registered sources (or a single Claude root)."""
    from .db import relabel_summaries

    if root is not None:
        from .sources.claude import ClaudeSource

        active: Iterable[TranscriptSource] = (ClaudeSource(Path(root)),)
    else:
        active = sources if sources is not None else SOURCES

    total = 0
    for src in active:
        for path in src.discover():
            total += ingest_file(conn, path, source=src)
    relabel_summaries(conn)
    return total


def ingest_file(conn, path, source: TranscriptSource = CLAUDE) -> int:
    """Incrementally ingest one transcript JSONL using the given source adapter; returns new chunk count."""
    path = Path(path)
    sid = source.session_id(path)
    row = conn.execute("SELECT offset FROM sessions WHERE session_id=?", (sid,)).fetchone()
    off = row["offset"] if row else 0
    if off > os.path.getsize(path):
        off = 0
    with open(path, "rb") as f:
        f.seek(off)
        data = f.read()
    end = data.rfind(b"\n")
    if end < 0:
        return 0
    lines = data[: end + 1].decode("utf-8", "replace").splitlines()
    n, project, first, last = 0, None, None, None
    for rec in source.parse(lines, path=path):
        cur = conn.execute(
            "INSERT OR IGNORE INTO chunks(session_id, uuid, role, text, ts) VALUES(?,?,?,?,?)",
            (sid, rec["uuid"], rec["role"], rec["text"], rec["ts"]),
        )
        n += cur.rowcount
        project = project or rec["cwd"]
        first = first or rec["ts"]
        last = rec["ts"]
    conn.execute(
        """INSERT INTO sessions(session_id, path, project, source, offset, first_ts, last_ts)
           VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(session_id) DO UPDATE SET
             offset=excluded.offset,
             path=excluded.path,
             source=COALESCE(excluded.source, sessions.source),
             project=COALESCE(sessions.project, excluded.project),
             first_ts=COALESCE(sessions.first_ts, excluded.first_ts),
             last_ts=COALESCE(excluded.last_ts, sessions.last_ts)""",
        (sid, str(path), project, source.name, off + end + 1, first, last),
    )
    conn.commit()
    return n


__all__ = [
    "MAX_CHUNK",
    "MIN_CHUNK",
    "clean",
    "ingest_all",
    "ingest_file",
    "parse",
    "redact",
    "split_text",
]
