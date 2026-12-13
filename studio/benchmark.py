"""Run one isolated, real job through the same loopback service used by the UI."""

import argparse
import hashlib
import http.client
import json
import os
import platform
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

import portalocker

from .config import ROOT, settings


def main():
    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path)
    p.add_argument("--lang", choices=["auto", "ru", "en"], default="auto")
    args = p.parse_args()
    s = settings()
    s.data.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with portalocker.Lock(s.data / "service.lock", mode="a", timeout=0):
            benchmark(s, args.file, args.lang)
    except portalocker.exceptions.LockException as exc:
        raise SystemExit("Stop the running studio before benchmarking") from exc


def benchmark(s, file, lang):
    with s.model.open("rb") as stream:
        model_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="speechbench-") as tmp:
        root = Path(tmp)
        cfg = root / "config.json"
        cfg.write_text(s.model_copy(update={"data": root / "data"}).model_dump_json(), "utf-8")
        env = {**os.environ, "STUDIO_CONFIG": str(cfg)}
        proc = subprocess.Popen(
            [sys.executable, "-m", "studio", "start", "--parent-pipe", "--port", str(port)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stdin=subprocess.PIPE,
        )

        def request(method, path, body=None, headers=None):
            cx = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            try:
                cx.request(method, "/api/v1/" + path, body, headers or {})
                response = cx.getresponse()
                data = json.load(response)
                if response.status >= 400:
                    raise RuntimeError(str(data))
                return data
            finally:
                cx.close()

        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("service_start_failed")
                try:
                    token = request("GET", "session")["token"]
                    break
                except ConnectionError:
                    time.sleep(0.15)
            else:
                raise RuntimeError("service_timeout")
            path = file.resolve()
            with path.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
                f.seek(0)
                t = time.monotonic()
                job = request(
                    "POST",
                    "jobs?" + urlencode({"name": path.name, "lang": lang}),
                    f,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(path.stat().st_size),
                        "X-Studio-Token": token,
                    },
                )
            deadline = t + 2 * s.timeout_seconds + 120
            while time.monotonic() < deadline:
                j = request("GET", "jobs/" + job["id"])
                if j["state"] == "completed":
                    result = j["result"].copy()
                    segments = result.pop("segments")
                    elapsed = time.monotonic() - t
                    result.update(
                        input_sha256=digest,
                        model_sha256=model_digest,
                        system=platform.system(),
                        machine=platform.machine(),
                        segment_count=len(segments),
                        wall_seconds=round(elapsed, 3),
                        wall_rtf=round(elapsed / result["duration_seconds"], 4),
                    )
                    print(json.dumps(result, ensure_ascii=False, indent=2))
                    return
                if j["state"] in ("failed", "cancelled", "interrupted"):
                    raise RuntimeError(str(j["error"] or j["state"]))
                time.sleep(0.25)
            raise TimeoutError("benchmark_timeout")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=45)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=15)


if __name__ == "__main__":
    main()
