import re
from typing import Iterator

STRIP = re.compile(
    r"<(system-reminder|local-command-caveat|local-command-stdout|command-message|command-args|command-name)>.*?</\1>",
    re.S,
)
SECRETS = re.compile(
    r"(sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9\-]{10,}"
    r"|Bearer\s+[A-Za-z0-9._\-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----"
    r"|(?i:api[_-]?key|token|secret|password|passwd)\s*[=:]\s*\S{6,})",
    re.S,
)
MAX_CHUNK = 1200
MIN_CHUNK = 20


def redact(text: str) -> str:
    return SECRETS.sub("[REDACTED]", text)


def clean(text: str) -> str:
    return redact(STRIP.sub("", text)).strip()


def split_text(text: str, limit: int = MAX_CHUNK) -> list[str]:
    out, cur = [], ""
    for para in re.split(r"\n\s*\n", text):
        while len(para) > limit:
            if cur:
                out.append(cur)
                cur = ""
            out.append(para[:limit])
            para = para[limit:]
        if cur and len(cur) + len(para) + 2 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        out.append(cur)
    return [c for c in out if len(c) >= MIN_CHUNK]


def normalize_ts(ts: str | None) -> str | None:
    """Normalize ISO-8601 UTC timestamps to millisecond precision so SQLite string comparisons match."""
    if not ts:
        return None
    if ts.endswith("Z") and "." not in ts:
        return ts[:-1] + ".000Z"
    return ts


def chunk_records(msg_id: str, role: str, text: str, ts: str | None, cwd: str | None) -> Iterator[dict]:
    """Split a cleaned message into indexed chunk dicts matching the shared ChunkRecord contract."""
    norm_ts = normalize_ts(ts)
    for i, piece in enumerate(split_text(text)):
        yield {
            "uuid": f"{msg_id}:{i}",
            "role": role,
            "text": piece,
            "ts": norm_ts,
            "cwd": cwd,
        }
