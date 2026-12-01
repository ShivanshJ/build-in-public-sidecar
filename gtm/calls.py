"""`code_gtm calls`: every model call gtm made, with its full prompt and answer, so you can see what it was told."""
import html

from .db import home
from .status import local

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>code_gtm model calls</title><style>
body{font:14px/1.5 -apple-system,system-ui,sans-serif;background:#f6f6f4;color:#1a1a1a;margin:0;padding:32px 16px}
main{max-width:1000px;margin:0 auto}h1{font-size:20px;margin:0 0 4px}.sub{color:#777;margin:0 0 20px;font-size:13px}
.call{background:#fff;border:1px solid #e3e3df;border-radius:12px;padding:12px 16px;margin-bottom:12px}
.head{display:flex;flex-wrap:wrap;gap:10px;align-items:baseline}.head b{font-size:15px}.m{color:#777;font-size:13px}
.err{color:#c0392b;font-weight:600}details{margin-top:8px}summary{cursor:pointer;color:#555;font-size:13px}
pre{white-space:pre-wrap;word-break:break-word;background:#fafaf8;border:1px solid #f0f0ec;border-radius:8px;
padding:10px;font:12px/1.45 ui-monospace,Menlo,monospace;max-height:520px;overflow:auto}
</style></head><body><main><h1>Model calls, newest first</h1>
<p class="sub">What gtm sent to the model and what came back. Prompts contain excerpts of your sessions; this page stays on your machine.</p>
__BODY__</main></body></html>"""


def _meta(r) -> str:
    tok = f"{r['tokens_in'] + r['tokens_out']:,} tok ${r['cost_usd']:.2f}" if r["tokens_in"] or r["tokens_out"] else "tokens unknown"
    return f"{local(r['started_at'])} · {r['step'] or 'no step'} · {r['seconds']:.0f}s · {tok}"


def rows(conn, limit: int = 20):
    return conn.execute("SELECT * FROM llm_calls ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def print_list(conn, limit: int) -> None:
    rs = rows(conn, limit)
    if not rs:
        print("No model calls logged yet. They appear after the next `code_gtm draft` or scheduled run.")
        return
    for r in rs:
        status = "" if r["ok"] else "FAILED  "
        first = " ".join((r["output"] or "").split())[:70]
        print(f"#{r['id']:<4} {(r['purpose'] or '?'):<16} {_meta(r)}  {status}{first}")
    print("\n`code_gtm calls <id>` prints one in full; `code_gtm calls --web` opens them all in your browser.")


def print_one(conn, call_id: int) -> None:
    r = conn.execute("SELECT * FROM llm_calls WHERE id = ?", (call_id,)).fetchone()
    if not r:
        print(f"No call #{call_id}. `code_gtm calls` lists them.")
        return
    print(f"#{r['id']} {r['purpose']} · {_meta(r)}{'' if r['ok'] else ' · FAILED'}\n")
    print("=" * 30 + " PROMPT " + "=" * 30 + f"\n{r['prompt']}\n")
    print("=" * 30 + " ANSWER " + "=" * 30 + f"\n{r['output']}")


def open_page(conn, limit: int):
    from .notify import open_file

    e = html.escape
    body = "".join(
        f'<section class="call"><div class="head"><b>#{r["id"]} {e(r["purpose"] or "?")}</b>'
        f'<span class="m">{e(_meta(r))}</span>{"" if r["ok"] else "<span class=err>failed</span>"}</div>'
        f'<details open><summary>Answer</summary><pre>{e(r["output"] or "")}</pre></details>'
        f'<details><summary>Prompt ({len(r["prompt"] or ""):,} chars)</summary><pre>{e(r["prompt"] or "")}</pre></details></section>'
        for r in rows(conn, limit)) or "<p>No model calls logged yet.</p>"
    path = home() / "calls.html"
    path.write_text(PAGE.replace("__BODY__", body), encoding="utf-8")
    path.chmod(0o600)
    open_file(path)
    return path
