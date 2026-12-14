import argparse
import contextlib
import json
import os
import shutil
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

import portalocker
import psutil
import uvicorn

from .api import create_app
from .config import ROOT, settings, write_defaults
from .store import Store


def setup_path():
    if os.name == "nt":
        extra = [ROOT / "tools/ffmpeg/bin", ROOT / "tools/whisper-build/bin/Release"]
        os.environ["PATH"] = os.pathsep.join([*map(str, extra), os.environ["PATH"]])


def start(s, port, parent_pipe=False):
    db = Store(s)
    stop = s.data / "stop.request"
    try:
        with db.lock("service"), socket.create_server(("127.0.0.1", port), backlog=64) as listener:
            stop.unlink(missing_ok=True)
            worker_instance = uuid.uuid4().hex
            server = uvicorn.Server(
                uvicorn.Config(
                    create_app(s, port, expected_worker=worker_instance),
                    host="127.0.0.1",
                    port=port,
                    proxy_headers=False,
                    access_log=False,
                    server_header=False,
                    limit_concurrency=32,
                    timeout_keep_alive=5,
                    timeout_graceful_shutdown=12,
                )
            )
            worker = subprocess.Popen(
                [sys.executable, "-m", "studio.worker", "--parent-pipe"],
                cwd=ROOT,
                stdin=subprocess.PIPE,
                env={**os.environ, "STUDIO_WORKER_INSTANCE": worker_instance},
            )
            done = threading.Event()

            def watch():
                while not done.wait(0.2):
                    if stop.exists() or worker.poll() is not None:
                        server.should_exit = True
                        return

            if parent_pipe:

                def watch_parent():
                    with contextlib.suppress(OSError):
                        os.read(sys.stdin.fileno(), 1)
                    server.should_exit = True

                threading.Thread(target=watch_parent, daemon=True).start()

            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            try:
                print(f"http://127.0.0.1:{port}", flush=True)
                server.run(sockets=[listener])
            finally:
                done.set()
                worker.stdin.close()
                try:
                    worker.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
                stop.unlink(missing_ok=True)
            if worker.returncode:
                raise SystemExit("Worker exited unsuccessfully")
    finally:
        db.close()


def stop_service(s):
    if not s.data.is_dir():
        return
    lock = portalocker.Lock(s.data / "service.lock", mode="a", timeout=0)
    try:
        with lock:
            return
    except portalocker.exceptions.LockException:
        (s.data / "stop.request").touch()
    with portalocker.Lock(s.data / "service.lock", mode="a", timeout=45):
        pass


def diagnostics(s):
    def version(argv, limit=20):
        try:
            cp = subprocess.run(
                argv,
                capture_output=True,
                timeout=20,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            info = (cp.stdout + cp.stderr).decode("utf-8", "replace").splitlines()
            return {"exit": cp.returncode, "output": info[:limit]}
        except (OSError, subprocess.TimeoutExpired):
            return None

    help_report = version([s.whisper, "--help"], 256)
    help_text = " ".join(help_report["output"]) if help_report else ""
    required = {
        "--model",
        "--file",
        "--language",
        "--threads",
        "--output-json",
        "--output-file",
        "--print-progress",
        "--no-gpu",
    }
    flags = set(re.findall(r"--[a-z][a-z-]*", help_text))
    result = {
        "missing_cli_flags": sorted(required - flags),
        "ffmpeg": version(["ffmpeg", "-version"]),
        "ffprobe": version(["ffprobe", "-version"]),
        "whisper": version([s.whisper, "--version"]),
        "vulkan_inventory": version(["vulkaninfo", "--summary"], 1024),
        "requested_backend": s.backend,
        "gpu_index": s.gpu,
        "model": s.model.name,
        "model_present": s.model.is_file(),
        "ram_gib": round(psutil.virtual_memory().total / 2**30, 1),
        "cpu_logical": os.cpu_count(),
        "measurement": "Инвентаризация. Для проверки вычислений выполните benchmark.",
    }

    needed = ["ffmpeg", "ffprobe", "whisper"]
    if s.backend == "vulkan":
        needed.append("vulkan_inventory")
    result["checks_ok"] = (
        result["model_present"]
        and not result["missing_cli_flags"]
        and all(result[key] and result[key]["exit"] == 0 for key in needed)
    )
    return result


def backup(s, dest):
    root = s.data.resolve()
    database = root / "jobs.sqlite3"
    dest = dest.resolve()
    if dest.is_relative_to(root) or dest.exists():
        raise SystemExit("Choose a new backup directory outside data")
    if not database.is_file() or database.is_symlink():
        raise SystemExit("Missing or invalid source database")

    # Store() runs Alembic. A snapshot must be possible before opening the
    # existing database with any newer version of the application.
    with contextlib.ExitStack() as locks:
        for name in ("service", "worker", "upload", "schema"):
            locks.enter_context(portalocker.Lock(root / (name + ".lock"), mode="a", timeout=0))
        dest.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            snapshot = Path(tmp) / "snapshot"
            snapshot.mkdir()
            # Read committed WAL pages as well. immutable=1 would skip the WAL.
            uri = database.as_uri() + "?mode=ro"
            with (
                contextlib.closing(sqlite3.connect(uri, uri=True)) as src,
                contextlib.closing(sqlite3.connect(snapshot / "jobs.sqlite3")) as target,
            ):
                src.backup(target)
                if target.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise RuntimeError("integrity_check")
                media = snapshot / "media"
                media.mkdir()
                for (id,) in target.execute("SELECT id FROM jobs"):
                    if not re.fullmatch("[a-f0-9]{32}", id):
                        raise ValueError("invalid_job_id_in_backup")
                    source = root / "media" / (id + ".src")
                    if source.is_symlink() or not source.is_file():
                        raise ValueError("missing_or_invalid_source_in_backup")
                    shutil.copy2(source, media / source.name)
            snapshot.rename(dest)


def main():
    setup_path()
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="cmd", required=True)
    p = subs.add_parser("start")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--parent-pipe", action="store_true", help=argparse.SUPPRESS)
    for name in ("stop", "init", "doctor"):
        subs.add_parser(name)
    subs.add_parser("backup").add_argument("destination", type=Path)
    args = parser.parse_args()
    s = settings()
    if args.cmd == "init":
        write_defaults()
    elif args.cmd == "start":
        if not 1024 <= args.port <= 65535:
            parser.error("port range: 1024..65535")
        start(s, args.port, args.parent_pipe)
    elif args.cmd == "stop":
        stop_service(s)
    elif args.cmd == "doctor":
        report = diagnostics(s)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not report["checks_ok"]:
            raise SystemExit(2)
    else:
        backup(s, args.destination)


if __name__ == "__main__":
    main()
