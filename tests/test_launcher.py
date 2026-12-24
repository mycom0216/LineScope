"""실제 루프백 연결로 실행기를 검사한다. 기본 브라우저와 개인 DB는 사용하지 않는다."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import socket
import threading

from fastapi import FastAPI
import pytest

import launcher


@pytest.fixture(autouse=True)
def browser(monkeypatch):
    # 실행 테스트가 실패하더라도 운영체제의 실제 브라우저를 호출하지 않도록
    # 모든 테스트에서 기본 실행 함수를 기록용 대역으로 교체한다.
    calls = []
    opened = threading.Event()

    def fake_open(url):
        calls.append(url)
        opened.set()
        return True

    monkeypatch.setattr(launcher.webbrowser, "open", fake_open)
    return calls, opened


def test_default_path(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    suffix = Path("LineScope") / "reviews.sqlite3"
    assert launcher.default_db_path() == tmp_path / "local" / suffix
    monkeypatch.delenv("LOCALAPPDATA")
    assert launcher.default_db_path() == tmp_path / "AppData" / "Local" / suffix
    monkeypatch.setattr(launcher.sys, "platform", "linux")
    assert launcher.default_db_path() == tmp_path / ".local" / "share" / suffix
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("use_browser", [True, False])
def test_ready_and_serving(monkeypatch, tmp_path, capsys, browser, use_browser):
    calls, opened = browser
    db = tmp_path / "검토 자료" / "test.sqlite3"
    urls = []

    @asynccontextmanager
    async def lifespan(app):
        # 서버 초기화 중 브라우저가 먼저 열리지 않았고 준비 메시지도 아직 없어야 한다.
        assert not calls
        assert "LineScope ready" not in capsys.readouterr().out
        yield

    def create_app(path):
        assert path == db.resolve()
        assert path.parent.is_dir()
        app = FastAPI(lifespan=lifespan)

        @app.get("/")
        def index():
            return {"ok": True}

        return app

    async def probe(server):
        # Uvicorn의 메인 대기 루프만 한 번의 HTTP 요청으로 교체한다.
        # 실제 소켓 바인딩, 요청 수신, 서버 종료는 운영 코드 그대로 수행한다.
        assert server.started
        assert server.config.host == "127.0.0.1"
        assert 0 < server.config.port <= 65535
        urls.append(f"http://127.0.0.1:{server.config.port}")
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", server.config.port), timeout=5
        )
        try:
            writer.write(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), timeout=5)
            assert response.startswith(b"HTTP/1.1 200")
            assert b'{"ok":true}' in response
        finally:
            writer.close()
            await writer.wait_closed()
        if use_browser:
            assert await asyncio.to_thread(opened.wait, 3)

    monkeypatch.setattr(launcher, "create_app", create_app)
    monkeypatch.setattr(launcher.LocalServer, "main_loop", probe)
    args = ["--db", str(db), "--port", "0"]
    if not use_browser:
        args.append("--no-browser")
    assert launcher.main(args) == 0
    assert len(urls) == 1
    assert calls == (urls if use_browser else [])
    assert capsys.readouterr().out.splitlines().count(f"LineScope ready at {urls[0]}") == 1


def test_occupied_port_does_not_change_data(tmp_path, browser, capsys):
    db = tmp_path / "uncreated" / "unused.sqlite3"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        port = occupied.getsockname()[1]
        assert launcher.main(["--db", str(db), "--port", str(port)]) == 1
    assert not db.parent.exists()
    assert not browser[0]
    assert "LineScope ready" not in capsys.readouterr().out


@pytest.mark.parametrize("value", ["-1", "65536", "invalid"])
def test_invalid_port(value, tmp_path, browser):
    with pytest.raises(SystemExit) as exc:
        launcher.main(["--port", value, "--db", str(tmp_path / "test.sqlite3")])
    assert exc.value.code == 2
    assert not browser[0]
    assert not list(tmp_path.iterdir())


def test_browser_error_is_nonfatal(monkeypatch, capsys):
    def fail(url):
        raise launcher.webbrowser.Error("No registered browser")

    monkeypatch.setattr(launcher.webbrowser, "open", fail)
    launcher._open_browser("http://127.0.0.1:8000")
    assert "manually" in capsys.readouterr().err
