"""Local-only HTTP server and JSON API for the unified `code_gtm` web platform."""

from __future__ import annotations

import argparse
import errno
import json
import mimetypes
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .. import chains, draft, prompts, search, status
from ..db import cfg, connect, home, load_config, save_config
from ..notify import open_file

VERSION = "0.1.0"
DEFAULT_PORT = 8765
STATIC_DIR = Path(__file__).parent / "static"
MAX_BODY_BYTES = 10 * 1024 * 1024  # 10 MiB

VALID_DRAFT_STATUSES = frozenset({"new", "sent", "posted", "archived"})
ALLOWED_CONFIG_KEYS = (
    "hours",
    "max_posts",
    "min_gap_hours",
    "catchup_max_hours",
    "sync_hours",
    "model",
    "notify",
    "openai_base_url",
    "openai_api_key_env",
    "openai_model",
)
_EXTRA_MIME = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
}


class _LocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _parse_int(value: str | None, default: int, *, minimum: int = 1, maximum: int = 1000) -> int:
    if value is None or value == "":
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


def _draft_chain_counts(conn) -> dict[int, int]:
    counts: dict[int, int] = {}
    for row in conn.execute("SELECT draft_ids_json FROM chain_runs"):
        try:
            ids = json.loads(row["draft_ids_json"] or "[]")
        except ValueError:
            continue
        if isinstance(ids, list):
            for did in ids:
                if isinstance(did, int) and not isinstance(did, bool):
                    counts[did] = counts.get(did, 0) + 1
    return counts


def _public_config() -> dict:
    raw = load_config()
    out = {k: raw[k] for k in ALLOWED_CONFIG_KEYS if k in raw}
    key_env = str(raw.get("openai_api_key_env") or "OPENAI_API_KEY")
    out["has_openai_api_key"] = bool(raw.get("openai_api_key") or os.environ.get(key_env))
    out["has_x_bearer_token"] = bool(raw.get("x_bearer_token"))
    return out


def _search_chunks(conn, query: str, k: int) -> list[dict]:
    q = query.strip()
    if not q:
        return []

    has_emb = conn.execute("SELECT 1 FROM chunks WHERE emb IS NOT NULL LIMIT 1").fetchone() is not None
    hits: list[dict] = []
    if has_emb:
        try:
            hits = search.search(conn, q, k=k, rerank=False)
        except Exception:
            hits = []

    if not hits:
        ids = search.bm25(conn, q, n=k)
        if not ids:
            like = f"%{q.lower()}%"
            ids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM chunks WHERE lower(text) LIKE ? ORDER BY ts DESC LIMIT ?",
                    (like, k),
                )
            ]
        if ids:
            placeholders = ",".join("?" * len(ids))
            by_id = {
                r["id"]: dict(r)
                for r in conn.execute(
                    f"SELECT id, session_id, role, text, ts FROM chunks WHERE id IN ({placeholders})",
                    ids,
                )
            }
            hits = [by_id[i] for i in ids if i in by_id]

    if hits:
        sids = list({h["session_id"] for h in hits if h.get("session_id")})
        if sids:
            placeholders = ",".join("?" * len(sids))
            projs = {
                r["session_id"]: r["project"]
                for r in conn.execute(
                    f"SELECT session_id, project FROM sessions WHERE session_id IN ({placeholders})",
                    sids,
                )
            }
            for h in hits:
                h["project"] = projs.get(h.get("session_id"), "")
    return hits[:k]


class GTMRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:
        if os.environ.get("GTM_WEB_DEBUG"):
            super().log_message(format, *args)

    # --- Low-level response & request helpers ---

    def _send_bytes(self, status_code: int, body: bytes, content_type: str) -> None:
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status_code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status_code, data, "application/json; charset=utf-8")

    def _send_error_json(self, status_code: int, message: str) -> None:
        self._send_json(status_code, {"error": message})

    def _check_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        port = self.server.server_address[1]
        allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        if origin not in allowed:
            self._send_error_json(HTTPStatus.FORBIDDEN, "forbidden origin")
            return False
        return True

    def _read_json_body(self) -> dict | None:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return {}
        try:
            length = int(raw_len)
        except ValueError:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid Content-Length")
            return None
        if length < 0 or length > MAX_BODY_BYTES:
            self._send_error_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body too large")
            return None
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid json")
            return None
        if not isinstance(parsed, dict):
            self._send_error_json(HTTPStatus.BAD_REQUEST, "expected JSON object")
            return None
        return parsed

    # --- Static file serving ---

    def _serve_static_file(self, target: Path) -> None:
        if not target.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "not found")
            return
        ctype = _EXTRA_MIME.get(target.suffix.lower())
        if not ctype:
            guessed, _ = mimetypes.guess_type(str(target))
            ctype = guessed or "application/octet-stream"
        self._send_bytes(HTTPStatus.OK, target.read_bytes(), ctype)

    def _handle_static(self, relpath: str) -> None:
        decoded = urllib.parse.unquote(relpath)
        if not decoded or "\x00" in decoded or decoded.startswith("/") or "\\" in decoded:
            self._send_error_json(HTTPStatus.FORBIDDEN, "forbidden path")
            return
        static_root = STATIC_DIR.resolve()
        candidate = (static_root / decoded).resolve()
        if not candidate.is_relative_to(static_root):
            self._send_error_json(HTTPStatus.FORBIDDEN, "forbidden path")
            return
        self._serve_static_file(candidate)

    # --- HTTP verbs ---

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        if not self._check_origin():
            return
        self._dispatch("POST")

    def do_PUT(self) -> None:
        if not self._check_origin():
            return
        self._dispatch("PUT")

    def do_PATCH(self) -> None:
        if not self._check_origin():
            return
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:
        if not self._check_origin():
            return
        self._dispatch("DELETE")

    # --- Router ---

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)

        if method == "GET":
            if path in ("/", "/index.html"):
                self._serve_static_file(STATIC_DIR / "index.html")
                return
            if path.startswith("/static/"):
                self._handle_static(path[len("/static/"):])
                return

        if path == "/api/health" and method == "GET":
            self._send_json(HTTPStatus.OK, {"ok": True, "version": VERSION})
            return

        if not path.startswith("/api/"):
            self._send_error_json(HTTPStatus.NOT_FOUND, "not found")
            return

        conn = connect()
        try:
            self._route_api(method, path, qs, conn)
        except KeyError as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, f"not found: {exc.args[0] if exc.args else ''}".strip())
        except ValueError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))
        finally:
            conn.close()

    def _route_api(self, method: str, path: str, qs: dict[str, list[str]], conn) -> None:
        # Drafts
        if path == "/api/drafts" and method == "GET":
            self._api_list_drafts(qs, conn)
            return
        if path.startswith("/api/drafts/"):
            raw_id = path[len("/api/drafts/"):]
            if "/" not in raw_id and raw_id.isdigit():
                draft_id = int(raw_id)
                if method == "PATCH":
                    self._api_patch_draft(draft_id, conn)
                    return
                if method == "DELETE":
                    self._api_delete_draft(draft_id, conn)
                    return

        # Prompts
        if path == "/api/prompts/main":
            if method == "GET":
                self._send_json(HTTPStatus.OK, prompts.get_main_template())
                return
            if method == "PUT":
                body = self._read_json_body()
                if body is None:
                    return
                template = body.get("template")
                if not isinstance(template, str):
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "'template' must be a string")
                    return
                self._send_json(HTTPStatus.OK, prompts.save_main_template(template))
                return
        if path == "/api/prompts/main/reset" and method == "POST":
            self._send_json(HTTPStatus.OK, prompts.reset_main_template())
            return
        if path == "/api/prompts/preview" and method == "GET":
            self._api_prompt_preview(conn)
            return

        # Guides
        if path == "/api/guides":
            if method == "GET":
                self._send_json(HTTPStatus.OK, {"guides": prompts.list_guides()})
                return
            if method == "POST":
                body = self._read_json_body()
                if body is None:
                    return
                guide = prompts.create_guide(
                    name=str(body.get("name") or ""),
                    content=str(body.get("content") or ""),
                    slot=str(body.get("slot") or "post_guide"),
                    enabled=bool(body.get("enabled", True)),
                )
                self._send_json(HTTPStatus.CREATED, {"guide": guide})
                return
        if path.startswith("/api/guides/"):
            rest = path[len("/api/guides/"):]
            if rest.endswith("/reset") and method == "POST":
                gid = urllib.parse.unquote(rest[: -len("/reset")])
                self._send_json(HTTPStatus.OK, {"guide": prompts.reset_guide(gid)})
                return
            if "/" not in rest:
                gid = urllib.parse.unquote(rest)
                if method == "GET":
                    self._send_json(HTTPStatus.OK, {"guide": prompts.get_guide(gid)})
                    return
                if method == "PUT":
                    body = self._read_json_body()
                    if body is None:
                        return
                    guide = prompts.update_guide(
                        gid,
                        content=body["content"] if "content" in body else None,
                        enabled=body["enabled"] if "enabled" in body else None,
                        slot=body["slot"] if "slot" in body else None,
                        order=body["order"] if "order" in body else None,
                    )
                    self._send_json(HTTPStatus.OK, {"guide": guide})
                    return
                if method == "DELETE":
                    prompts.delete_guide(gid)
                    self._send_json(HTTPStatus.OK, {"deleted": True, "id": gid})
                    return

        # Chains
        if path == "/api/chains":
            if method == "GET":
                self._send_json(HTTPStatus.OK, {"chains": chains.list_chains()})
                return
            if method == "POST":
                body = self._read_json_body()
                if body is None:
                    return
                self._send_json(HTTPStatus.CREATED, {"chain": chains.create_chain(body)})
                return
        if path.startswith("/api/chains/"):
            rest = path[len("/api/chains/"):]
            if rest.endswith("/run") and method == "POST":
                cid = urllib.parse.unquote(rest[: -len("/run")])
                self._api_run_chain(cid)
                return
            if "/" not in rest:
                cid = urllib.parse.unquote(rest)
                if method == "GET":
                    chain = chains.get_chain(cid)
                    if chain is None:
                        raise KeyError(cid)
                    self._send_json(HTTPStatus.OK, {"chain": chain})
                    return
                if method == "PUT":
                    body = self._read_json_body()
                    if body is None:
                        return
                    self._send_json(HTTPStatus.OK, {"chain": chains.update_chain(cid, body)})
                    return
                if method == "DELETE":
                    if not chains.delete_chain(cid):
                        raise KeyError(cid)
                    self._send_json(HTTPStatus.OK, {"deleted": True, "id": cid})
                    return

        # Chain runs
        if path == "/api/chain-runs" and method == "GET":
            draft_id_raw = (qs.get("draft_id") or [None])[0]
            draft_id = int(draft_id_raw) if draft_id_raw and draft_id_raw.isdigit() else None
            chain_id = (qs.get("chain_id") or [None])[0] or None
            limit = _parse_int((qs.get("limit") or [None])[0], 50)
            runs = chains.list_chain_runs(conn, draft_id=draft_id, chain_id=chain_id, limit=limit)
            self._send_json(HTTPStatus.OK, {"runs": runs})
            return
        if path.startswith("/api/chain-runs/") and method == "GET":
            raw_id = path[len("/api/chain-runs/"):]
            if raw_id.isdigit():
                run = chains.get_chain_run(conn, int(raw_id))
                if run is None:
                    raise KeyError(raw_id)
                self._send_json(HTTPStatus.OK, {"run": run})
                return

        # Operations & Workspace
        if path == "/api/status" and method == "GET":
            self._api_status(conn)
            return
        if path == "/api/logs" and method == "GET":
            self._api_logs(qs, conn)
            return
        if path == "/api/calls" and method == "GET":
            self._api_list_calls(qs, conn)
            return
        if path.startswith("/api/calls/") and method == "GET":
            raw_id = path[len("/api/calls/"):]
            if raw_id.isdigit():
                row = conn.execute("SELECT * FROM llm_calls WHERE id = ?", (int(raw_id),)).fetchone()
                if not row:
                    raise KeyError(raw_id)
                self._send_json(HTTPStatus.OK, {"call": dict(row)})
                return
        if path == "/api/sessions" and method == "GET":
            limit = _parse_int((qs.get("limit") or [None])[0], 50)
            self._send_json(HTTPStatus.OK, {"sessions": draft.recent_sessions(conn)[:limit]})
            return
        if path.startswith("/api/sessions/") and method == "GET":
            sid = urllib.parse.unquote(path[len("/api/sessions/"):])
            self._api_get_session(sid, conn)
            return
        if path == "/api/search" and method == "GET":
            q = (qs.get("q") or [""])[0]
            k = _parse_int((qs.get("k") or [None])[0], 10, maximum=100)
            self._send_json(HTTPStatus.OK, {"query": q, "results": _search_chunks(conn, q, k)})
            return
        if path == "/api/config":
            if method == "GET":
                self._send_json(HTTPStatus.OK, {"config": _public_config()})
                return
            if method == "PUT":
                self._api_put_config()
                return

        self._send_error_json(HTTPStatus.NOT_FOUND, "not found")

    # --- Endpoint handlers ---

    def _api_list_drafts(self, qs: dict[str, list[str]], conn) -> None:
        limit = _parse_int((qs.get("limit") or [None])[0], 100)
        platform = ((qs.get("platform") or [""])[0]).strip().lower()
        q = ((qs.get("q") or [""])[0]).strip().lower()

        sql = "SELECT id, created_at, platform, text, why, status FROM drafts"
        clauses: list[str] = []
        params: list = []
        if platform in ("x", "linkedin"):
            clauses.append("platform = ?")
            params.append(platform)
        if q:
            clauses.append("(lower(text) LIKE ? OR lower(coalesce(why, '')) LIKE ?)")
            like = f"%{q}%"
            params.extend([like, like])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        counts = _draft_chain_counts(conn)
        items = []
        for row in conn.execute(sql, params):
            item = dict(row)
            item["chain_run_count"] = counts.get(item["id"], 0)
            items.append(item)
        self._send_json(HTTPStatus.OK, {"drafts": items})

    def _api_patch_draft(self, draft_id: int, conn) -> None:
        body = self._read_json_body()
        if body is None:
            return
        row = conn.execute(
            "SELECT id, created_at, platform, text, why, status FROM drafts WHERE id = ?",
            (draft_id,),
        ).fetchone()
        if not row:
            raise KeyError(str(draft_id))

        updates: list[str] = []
        params: list = []
        if "text" in body:
            if not isinstance(body["text"], str):
                raise ValueError("'text' must be a string")
            updates.append("text = ?")
            params.append(body["text"])
        if "status" in body:
            new_status = body["status"]
            if new_status not in VALID_DRAFT_STATUSES:
                raise ValueError(f"invalid status {new_status!r}; expected one of {sorted(VALID_DRAFT_STATUSES)}")
            updates.append("status = ?")
            params.append(new_status)
        if not updates:
            raise ValueError("must provide 'text' or 'status'")

        params.append(draft_id)
        conn.execute(f"UPDATE drafts SET {', '.join(updates)} WHERE id = ?", params)
        conn.commit()
        updated = dict(
            conn.execute(
                "SELECT id, created_at, platform, text, why, status FROM drafts WHERE id = ?",
                (draft_id,),
            ).fetchone()
        )
        updated["chain_run_count"] = _draft_chain_counts(conn).get(draft_id, 0)
        self._send_json(HTTPStatus.OK, {"draft": updated})

    def _api_delete_draft(self, draft_id: int, conn) -> None:
        cur = conn.execute("DELETE FROM drafts WHERE id = ?", (draft_id,))
        conn.commit()
        if cur.rowcount == 0:
            raise KeyError(str(draft_id))
        self._send_json(HTTPStatus.OK, {"deleted": True, "id": draft_id})

    def _api_prompt_preview(self, conn) -> None:
        hours = int(cfg("hours", 24))
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        real_material = draft.digest(conn, since)
        has_real = bool(real_material.strip())
        material = (
            real_material
            if has_real
            else "## project: sample-project\nWhat I asked for (1 prompt in this window):\n- (No recent sessions in this window; sample preview)"
        )
        assembled = prompts.assemble_prompt(material, conn, max_posts=int(cfg("max_posts", 6)))
        self._send_json(
            HTTPStatus.OK,
            {"prompt": assembled, "chars": len(assembled), "has_real_material": has_real},
        )

    def _api_run_chain(self, chain_id: str) -> None:
        body = self._read_json_body()
        if body is None:
            return
        raw_ids = body.get("draft_ids")
        if (
            not isinstance(raw_ids, list)
            or not raw_ids
            or not all(isinstance(x, int) and not isinstance(x, bool) for x in raw_ids)
        ):
            raise ValueError("'draft_ids' must be a non-empty list of integers")
        run_ids = chains.start_chain_async(chain_id, raw_ids)
        if not run_ids:
            self._send_error_json(HTTPStatus.NOT_FOUND, "no matching drafts found")
            return
        self._send_json(HTTPStatus.OK, {"run_ids": run_ids, "status": "running"})

    def _api_status(self, conn) -> None:
        data = status.collect(conn)
        data["latest"] = [dict(r) for r in data["latest"]]
        data["recent"] = [dict(r) for r in data["recent"]]
        self._send_json(HTTPStatus.OK, data)

    def _api_logs(self, qs: dict[str, list[str]], conn) -> None:
        limit = _parse_int((qs.get("limit") or [None])[0], 100)
        log_status = ((qs.get("status") or [""])[0]).strip()
        step = ((qs.get("step") or [""])[0]).strip()

        sql = "SELECT * FROM runs"
        clauses: list[str] = []
        params: list = []
        if log_status:
            clauses.append("status = ?")
            params.append(log_status)
        if step:
            clauses.append("step = ?")
            params.append(step)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        self._send_json(HTTPStatus.OK, {"logs": rows})

    def _api_list_calls(self, qs: dict[str, list[str]], conn) -> None:
        limit = _parse_int((qs.get("limit") or [None])[0], 50)
        rows = conn.execute(
            """SELECT id, run_key, step, purpose, started_at, seconds, ok,
                      tokens_in, tokens_out, cost_usd,
                      length(coalesce(prompt, '')) AS prompt_chars,
                      length(coalesce(output, '')) AS output_chars,
                      substr(coalesce(output, ''), 1, 200) AS output_preview
               FROM llm_calls ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        self._send_json(HTTPStatus.OK, {"calls": [dict(r) for r in rows]})

    def _api_get_session(self, sid: str, conn) -> None:
        sess = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (sid,)).fetchone()
        if not sess:
            raise KeyError(sid)
        chunks = [
            dict(r)
            for r in conn.execute(
                "SELECT id, session_id, uuid, role, text, ts FROM chunks WHERE session_id = ? ORDER BY ts, id",
                (sid,),
            ).fetchall()
        ]
        self._send_json(HTTPStatus.OK, {"session": dict(sess), "chunks": chunks})

    def _api_put_config(self) -> None:
        body = self._read_json_body()
        if body is None:
            return
        current = load_config()
        for key in ALLOWED_CONFIG_KEYS:
            if key in body:
                if body[key] is None:
                    current.pop(key, None)
                else:
                    current[key] = body[key]
        if "openai_api_key" in body:
            val = str(body["openai_api_key"] or "").strip()
            if val:
                current["openai_api_key"] = val
        save_config(current)
        self._send_json(HTTPStatus.OK, {"config": _public_config()})


# --- Server lifecycle helpers ---


def _web_state_path() -> Path:
    return home() / "web.json"


def _write_web_state(port: int) -> dict:
    info = {"pid": os.getpid(), "port": port, "url": f"http://127.0.0.1:{port}"}
    p = _web_state_path()
    p.write_text(json.dumps(info, indent=2))
    p.chmod(0o600)
    return info


def _clear_web_state() -> None:
    p = _web_state_path()
    if not p.exists():
        return
    try:
        data = json.loads(p.read_text())
        if data.get("pid") == os.getpid():
            p.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def _health_ok(url: str, timeout: float = 0.5) -> bool:
    if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        return False
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("ok"))
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _open_url(url: str) -> None:
    if os.environ.get("GTM_NO_OPEN"):
        return
    try:
        open_file(url)
    except Exception:
        webbrowser.open(url)


def make_server(port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    return _LocalHTTPServer(("127.0.0.1", port), GTMRequestHandler)


def _bind_available(port: int, max_tries: int = 20) -> ThreadingHTTPServer:
    if port == 0:
        return make_server(0)
    last_err: OSError | None = None
    for offset in range(max_tries):
        try:
            return make_server(port + offset)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            last_err = exc
    raise last_err or OSError("Could not bind local web server port")


def serve(port: int = DEFAULT_PORT, open_browser: bool = True, tab: str = "drafts") -> None:
    srv = _bind_available(port)
    actual_port = srv.server_address[1]
    info = _write_web_state(actual_port)
    url = info["url"]
    if open_browser:
        _open_url(f"{url}/#{tab}" if tab else url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        _clear_web_state()


def ensure_server(port: int = DEFAULT_PORT) -> str:
    state_path = _web_state_path()
    if state_path.exists():
        try:
            data = json.loads(state_path.read_text())
            url = str(data.get("url") or "")
            if url and _health_ok(url):
                return url
        except (OSError, ValueError):
            pass

    candidate = f"http://127.0.0.1:{port}"
    if _health_ok(candidate):
        return candidate

    subprocess.Popen(
        [sys.executable, "-m", "gtm.web.server", "--port", str(port), "--no-open"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=os.environ.copy(),
    )

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if state_path.exists():
            try:
                data = json.loads(state_path.read_text())
                url = str(data.get("url") or "")
                if url and _health_ok(url, timeout=0.3):
                    return url
            except (OSError, ValueError):
                pass
        if _health_ok(candidate, timeout=0.3):
            return candidate
        time.sleep(0.1)

    raise RuntimeError(f"Timed out waiting for gtm web server on port {port}")


def open_app(tab: str = "drafts", port: int = DEFAULT_PORT) -> str:
    base = ensure_server(port=port)
    target = f"{base}/#{tab}" if tab else base
    _open_url(target)
    return target


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the local code_gtm web server.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--tab", default="drafts")
    args = parser.parse_args(argv)
    serve(port=args.port, open_browser=not args.no_open, tab=args.tab)


if __name__ == "__main__":
    main()
