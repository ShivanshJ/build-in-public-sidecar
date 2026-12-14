import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

STATIC_DIR = Path(__file__).resolve().parent.parent / "gtm" / "web" / "static"
JS_MODULES = ("api.js", "drafts.js", "prompts.js", "ops.js", "app.js")


def _get(base_url: str, path: str) -> tuple[int, str, str]:
    req = urllib.request.Request(base_url + path, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.read().decode("utf-8")


@pytest.fixture
def frontend_server(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_HOME", str(tmp_path))
    monkeypatch.setenv("GTM_NO_OPEN", "1")

    from gtm.web.server import make_server

    srv = make_server(port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_static_assets_served(frontend_server):
    status, ctype, html = _get(frontend_server, "/")
    assert status == 200
    assert "text/html" in ctype
    assert '<script type="module" src="/static/app.js">' in html
    assert '<link rel="stylesheet" href="/static/styles.css">' in html

    status, ctype, css = _get(frontend_server, "/static/styles.css")
    assert status == 200
    assert "text/css" in ctype
    assert "#eef1f6" in css

    for name in JS_MODULES:
        status, ctype, body = _get(frontend_server, f"/static/{name}")
        assert status == 200, f"expected 200 for {name}, got {status}"
        assert "application/javascript" in ctype, f"expected application/javascript for {name}, got {ctype}"
        assert len(body.strip()) > 0


def test_static_path_traversal_blocked(frontend_server):
    for bad in (
        "/static/../../pyproject.toml",
        "/static/%2e%2e/%2e%2e/pyproject.toml",
        "/static/..%2f..%2fpyproject.toml",
    ):
        status, _, _ = _get(frontend_server, bad)
        assert status in (403, 404), f"path traversal {bad!r} returned {status}"


def test_js_modules_syntax_and_safety():
    node = shutil.which("node")
    for name in JS_MODULES:
        path = STATIC_DIR / name
        assert path.is_file(), f"missing {path}"
        src = path.read_text(encoding="utf-8")
        assert len(src.strip()) > 0
        assert "innerHTML" not in src, f"unsafe innerHTML found in {name}"
        if node:
            proc = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
            assert proc.returncode == 0, f"node --check failed for {name}: {proc.stderr}"
