"""Exercise an abrupt worker exit using only a newly created test database."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import psutil
import pytest

from studio.config import ROOT, Settings


def await_value(fn, timeout=25):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        value = fn()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("timed out waiting for test state")


def assert_owned(proc, worker, port, *, windows):
    """Match the entire chain, allowing one Windows redirector per Python invocation."""
    assert proc.poll() is None
    server_args = ["-m", "studio", "start", "--parent-pipe", "--port", str(port)]
    worker_args = ["-m", "studio.worker", "--parent-pipe"]
    chain = []
    node = worker
    for _ in range(4 if windows else 2):
        assert node is not None and node.is_running()
        chain.append(node.cmdline()[1:])
        if node.pid == proc.pid:
            break
        node = node.parent()
    assert node is not None and node.pid == proc.pid and proc.poll() is None
    counts = (1, 2) if windows else (1,)
    assert any(chain == [worker_args] * w + [server_args] * s for w in counts for s in counts)


def test_redirector_ancestry():
    from unittest.mock import Mock

    proc = Mock(pid=100)
    proc.poll.return_value = None
    server = ["python.exe", "-m", "studio", "start", "--parent-pipe", "--port", "9090"]
    worker = ["python.exe", "-m", "studio.worker", "--parent-pipe"]

    def chain(commands, first=100):
        parent = None
        for i, args in enumerate(commands):
            node = Mock(pid=first + i)
            node.parent.return_value = parent
            node.cmdline.return_value = args
            parent = node
        return parent

    assert_owned(proc, chain([server, worker]), 9090, windows=False)
    wrapped = chain([server, server, worker, worker])
    assert_owned(proc, wrapped, 9090, windows=True)
    with pytest.raises(AssertionError):
        assert_owned(proc, wrapped, 9090, windows=False)
    for other in [
        chain([server, worker], 200),
        chain([server, ["other"], worker]),
        chain([server, server, worker, worker, worker]),
    ]:
        with pytest.raises(AssertionError):
            assert_owned(proc, other, 9090, windows=True)


def test_worker_kill_stops_native_child_and_recovers(tmp_path):
    config = os.environ.get("STUDIO_REAL_CONFIG")
    sample = os.environ.get("STUDIO_REAL_SAMPLE")
    if not config or not sample:
        pytest.skip("Set STUDIO_REAL_CONFIG and STUDIO_REAL_SAMPLE for the native crash test")
    s = Settings.model_validate_json(Path(config).read_text("utf-8-sig"))
    cfg = tmp_path / "settings.json"
    cfg.write_text(s.model_copy(update={"data": tmp_path / "data"}).model_dump_json(), "utf-8")
    env = {**os.environ, "STUDIO_CONFIG": str(cfg)}
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    def launch():
        return subprocess.Popen(
            [sys.executable, "-m", "studio", "start", "--parent-pipe", "--port", str(port)],
            cwd=ROOT,
            env=env,
            stdin=subprocess.PIPE,
        )

    with httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1/", trust_env=False) as c:

        def ready():
            try:
                return c.get("ready").status_code == 200
            except httpx.TransportError:
                return False

        proc = launch()
        try:
            await_value(ready)
            c.headers["X-Studio-Token"] = c.get("session").json()["token"]
            f = Path(sample)
            with f.open("rb") as media:
                r = c.post(
                    "jobs",
                    params={"name": f.name},
                    content=media,
                    headers={"Content-Type": "application/octet-stream"},
                )
            r.raise_for_status()
            id = r.json()["id"]
            worker_pid = json.loads((tmp_path / "data/worker.json").read_text())["pid"]
            worker = psutil.Process(worker_pid)
            assert_owned(proc, worker, port, windows=os.name == "nt")

            def native_child():
                return next(
                    (
                        ch
                        for ch in worker.children(recursive=True)
                        if ch.name().lower().startswith("whisper-cli")
                    ),
                    None,
                )

            native = await_value(native_child)
            assert_owned(proc, worker, port, windows=os.name == "nt")
            worker.kill()
            assert proc.wait(timeout=30) != 0
            # A killed child may be visible briefly as a zombie until the init process reaps it.
            await_value(lambda: not native.is_running() or native.status() == psutil.STATUS_ZOMBIE)
            proc.stdin.close()
            proc = launch()
            await_value(ready)
            recovered = c.get("jobs/" + id).json()
            assert recovered["state"] == "interrupted"
            assert recovered["result"] is None
            assert not list((tmp_path / "data/work").iterdir())
        finally:
            proc.stdin.close()
            proc.wait(timeout=40)
