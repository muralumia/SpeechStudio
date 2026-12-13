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
            assert worker.ppid() == proc.pid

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
