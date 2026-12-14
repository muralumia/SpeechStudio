"""Exercise the Start Menu path with a disposable service and native CLI tools."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import sys
import threading
from types import SimpleNamespace

import pytest

from studio import launcher as app


def report():
    tool = {"exit": 0}
    return dict(
        model_present=True,
        ffmpeg=tool,
        ffprobe=tool,
        whisper=tool,
        requested_backend="vulkan",
        gpu_index=1,
        missing_cli_flags=[],
        vulkan_inventory=dict(
            exit=0,
            output=[
                "GPU0:",
                "    deviceName = AMD Radeon(TM) Graphics",
                "GPU1:",
                "    deviceName     = AMD Radeon RX 6650 XT",
            ],
        ),
    )


@pytest.mark.parametrize(
    "bad,reason",
    [
        (dict(gpu_index=5), "GPU 5"),
        (dict(vulkan_inventory=None), "Vulkan"),
        (dict(ffmpeg=None), "FFmpeg"),
        (dict(whisper={"exit": 1}), "whisper-cli"),
        (dict(model_present=False), "Модель Whisper отсутствует"),
        (dict(missing_cli_flags=["--file"]), "несовместима"),
    ],
)
def test_preflight(bad, reason):
    with pytest.raises(app.LaunchError, match=reason):
        app.validate({**report(), **bad})


def test_radeon_selection_does_not_override_settings():
    cfg = {**report(), "gpu_index": 0}
    assert "6650 XT" in app.validate(cfg) and cfg["gpu_index"] == 0
    cfg["vulkan_inventory"]["output"] = cfg["vulkan_inventory"]["output"][:2]
    assert "драйвер" in app.validate(cfg)


def test_selected_vulkan_and_cpu():
    app.validate(report())
    app.validate({**report(), "requested_backend": "cpu", "vulkan_inventory": None})


def test_unrelated_server_never_opens():
    with socket.create_server((app.HOST, 0)) as sock:
        port = sock.getsockname()[1]

        def answer():
            client, _ = sock.accept()
            with client:
                client.recv(4096)
                client.sendall(
                    b"HTTP/1.1 302 Found\r\nLocation: /elsewhere\r\nContent-Length: 0\r\n\r\n"
                )

        task = threading.Thread(target=answer, daemon=True)
        task.start()
        with pytest.raises(app.LaunchError, match=str(port)):
            app.launch(port, open_browser=lambda _: pytest.fail("unrelated site"))
        task.join(3)
        assert not task.is_alive()


def test_windows_exclusive_probe_closes_before_launch(monkeypatch):
    events = []

    class Probe:
        def __enter__(self):
            return self

        def setsockopt(self, level, option, value):
            events.append((level, option, value))

        def bind(self, address):
            events.append(address)

        def __exit__(self, *args):
            events.append("closed")

    fake = SimpleNamespace(
        AF_INET=socket.AF_INET,
        SOCK_STREAM=socket.SOCK_STREAM,
        SOL_SOCKET=socket.SOL_SOCKET,
        SO_EXCLUSIVEADDRUSE=object(),
        socket=lambda family, kind: Probe(),
    )
    monkeypatch.setattr(app, "socket", fake)
    monkeypatch.setattr(app, "os", SimpleNamespace(name="nt"))
    assert app.readiness(8765) is None
    assert events == [(socket.SOL_SOCKET, fake.SO_EXCLUSIVEADDRUSE, 1), (app.HOST, 8765), "closed"]


def test_windows_timeout_free_port_then_start(monkeypatch):
    with socket.create_server((app.HOST, 0)) as sock:
        port = sock.getsockname()[1]
    events = []
    child = SimpleNamespace(poll=lambda: None)

    def connect(conn):
        if "timeout" not in events:
            events.append("timeout")
            raise TimeoutError("timed out")
        events.append("connected")

    def start(chosen):
        assert chosen == port
        events.append("spawn")
        return child

    ready = SimpleNamespace(
        status=200,
        getheader=lambda name: "local",
        read=lambda size: json.dumps(dict.fromkeys(app.REQUIRED, True)).encode(),
    )
    http = app.http.client.HTTPConnection
    monkeypatch.setattr(http, "connect", connect)
    monkeypatch.setattr(http, "request", lambda *args: None)
    monkeypatch.setattr(http, "getresponse", lambda conn: ready)
    monkeypatch.setattr(app, "preflight", lambda: events.append("check"))
    monkeypatch.setattr(app, "spawn", start)
    assert app.ensure(port, 3) is child
    assert events == ["check", "spawn", "timeout", "connected"]


@pytest.mark.parametrize("listening", [False, True])
def test_connect_timeout_never_overrides_busy_port(monkeypatch, listening):
    def timeout(conn):
        raise TimeoutError("timed out")

    monkeypatch.setattr(app.http.client.HTTPConnection, "connect", timeout)
    monkeypatch.setattr(app, "preflight", lambda: pytest.fail("busy port"))
    monkeypatch.setattr(app, "spawn", lambda _: pytest.fail("occupied port"))
    with socket.socket() as owner:
        owner.bind((app.HOST, 0))
        if listening:
            owner.listen()
        port = owner.getsockname()[1]
        with pytest.raises(app.LaunchError, match=str(port)):
            app.ensure(port, 1)


def test_port_taken_during_preflight(monkeypatch):
    with socket.socket() as owner:
        with socket.create_server((app.HOST, 0)) as free:
            address = free.getsockname()
        monkeypatch.setattr(app, "preflight", lambda: owner.bind(address))
        monkeypatch.setattr(app, "spawn", lambda _: pytest.fail("port taken during preflight"))
        with pytest.raises(app.LaunchError, match=str(address[1])):
            app.ensure(address[1], 3)


def test_http_read_timeout_is_not_a_free_port(monkeypatch):
    def timeout(conn):
        assert conn.sock is not None
        raise TimeoutError("timed out")

    monkeypatch.setattr(app.http.client.HTTPConnection, "getresponse", timeout)
    monkeypatch.setattr(app, "spawn", lambda _: pytest.fail("silent server"))
    with socket.create_server((app.HOST, 0)) as owner:
        port = owner.getsockname()[1]
        with pytest.raises(app.LaunchError, match=str(port)):
            app.ensure(port, 1)


def test_wait_timeout_and_child_exit(monkeypatch):
    monkeypatch.setattr(app, "readiness", lambda _, **kwargs: ["worker"])
    monkeypatch.setattr(app, "spawn", lambda _: pytest.fail("duplicate"))
    with pytest.raises(app.LaunchError, match="обработчик"):
        app.ensure(8765, 0)
    monkeypatch.setattr(app, "readiness", lambda _, **kwargs: None)
    monkeypatch.setattr(app, "preflight", lambda: None)
    monkeypatch.setattr(app, "spawn", lambda _: SimpleNamespace(poll=lambda: 1))
    with pytest.raises(app.LaunchError, match="завершил"):
        app.ensure(8765, 1)


def test_windowless_error(monkeypatch):
    errors = []
    monkeypatch.setattr(app, "message", errors.append)
    monkeypatch.setattr(sys, "argv", ["launcher"])

    def broken():
        raise ImportError()

    monkeypatch.setattr(app, "launch", broken)
    assert app.main() == 1 and "библиотек" in errors[0]


def test_shortcut_contract():
    script = (app.ROOT / "AddMenu.ps1").read_text("utf-8-sig")
    assert "SpecialFolder]::Programs" in script and "CreateShortcut(" in script
    assert "WorkingDirectory = $PSScriptRoot" in script
    assert "pythonw.exe" in script and "'-E -s -m studio.launcher'" in script
    assert "'-E -s -m studio.launcher stop'" in script
    assert "Install.ps1" not in script and "InstallNotes.ps1" not in script
    install = (app.ROOT / "Install.cmd").read_text("utf-8")
    assert install.index("goto existing") < install.index("Install.ps1") < install.index("AddMenu.cmd")


def test_real_double_launch(tmp_path, monkeypatch):
    from studio.__main__ import stop_service
    from studio.config import settings

    config = os.environ.get("STUDIO_REAL_CONFIG")
    if not config:
        pytest.skip("Set STUDIO_REAL_CONFIG to run the real service")
    cfg = json.loads(Path(config).read_text("utf-8-sig"))
    cfg["data"] = str(tmp_path / "отдельные данные")
    local = tmp_path / "test.json"
    local.write_text(json.dumps(cfg), "utf-8")
    monkeypatch.setenv("STUDIO_CONFIG", str(local))
    with socket.create_server((app.HOST, 0)) as sock:
        port = sock.getsockname()[1]
    calls = []
    children = []
    start = app.spawn

    def count(port):
        child = start(port)
        children.append(child)
        return child

    monkeypatch.setattr(app, "spawn", count)

    def opened(url):
        assert app.readiness(port) == []
        calls.append(url)
        return True

    url = f"http://127.0.0.1:{port}/"
    try:
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: app.launch(port, open_browser=opened), range(2)))
        assert len(children) == 1 and results.count(None) == 1 and calls == [url, url]
        assert app.launch(port, open_browser=opened) is None and len(children) == 1
        with pytest.raises(app.LaunchError, match="Откройте"):
            app.launch(port, open_browser=lambda _: False)
        if browser_path := os.environ.get("STUDIO_CHROMIUM"):
            from playwright.sync_api import sync_playwright, expect

            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=browser_path)
                page = browser.new_page()
                page.route(
                    "**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort()
                )

                def visit(link):
                    page.goto(link)
                    expect(page.locator("#new")).to_be_visible()
                    expect(page.locator("#detail")).to_have_class("empty")
                    return True

                assert app.launch(port, open_browser=visit) is None
                browser.close()
        assert len(children) == 1 and children[0].poll() is None
    finally:
        stop_service(settings())
        for proc in children:
            assert proc.wait(timeout=25) == 0
    assert app.readiness(port) is None
