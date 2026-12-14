import pytest

from gtm import cli
from gtm.db import connect, home, iso_now
from gtm.web import server


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_HOME", str(tmp_path / "gtm"))
    return connect()


def test_cli_web_subcommand_invokes_serve(conn, monkeypatch):
    calls: list[dict] = []

    def fake_serve(*, port=server.DEFAULT_PORT, open_browser=True, tab="drafts"):
        calls.append({"port": port, "open_browser": open_browser, "tab": tab})

    monkeypatch.setattr(server, "serve", fake_serve)

    cli.main(["web", "--port", "9123", "--no-open", "--tab", "prompts"])
    assert calls == [{"port": 9123, "open_browser": False, "tab": "prompts"}]

    calls.clear()
    cli.main(["web"])
    assert calls == [{"port": 8765, "open_browser": True, "tab": "drafts"}]


def test_web_flags_open_unified_app_when_interactive(conn, monkeypatch, capsys):
    monkeypatch.delenv("GTM_NO_OPEN", raising=False)
    conn.execute(
        "INSERT INTO drafts(created_at, platform, text, why) VALUES(?,?,?,?)",
        (iso_now(), "x", "hello world", "why"),
    )
    conn.commit()

    opened: list[str] = []

    def fake_open_app(tab="drafts", port=server.DEFAULT_PORT):
        opened.append(tab)
        return f"http://127.0.0.1:{port}/#{tab}"

    monkeypatch.setattr(server, "open_app", fake_open_app)

    for argv, expected_tab in [
        (["drafts", "--web"], "drafts"),
        (["status", "--web"], "ops/status"),
        (["log", "--web"], "ops/logs"),
        (["calls", "--web"], "ops/calls"),
    ]:
        cli.main(argv)
        out = capsys.readouterr().out
        assert f"opened http://127.0.0.1:8765/#{expected_tab}" in out

    assert opened == ["drafts", "ops/status", "ops/logs", "ops/calls"]


def test_web_flags_headless_fallback_does_not_spawn_daemon(conn, monkeypatch):
    monkeypatch.setenv("GTM_NO_OPEN", "1")

    def fail_ensure_server(*args, **kwargs):
        raise AssertionError("ensure_server must not be called when GTM_NO_OPEN is set")

    monkeypatch.setattr(server, "ensure_server", fail_ensure_server)

    status_html = home() / "status.html"
    cli.main(["status", "--web"])
    assert status_html.exists()
    status_html.unlink()

    cli.main(["log", "--web"])
    assert status_html.exists()
