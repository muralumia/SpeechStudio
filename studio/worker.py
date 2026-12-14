import contextlib
import json
import logging
import logging.handlers
import os
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .adapters import Cancelled, Failure, Interrupted, WhisperCLI, extract, probe
from . import notes, tracks
from .config import settings
from .service import housekeeping, model_digest, room
from .store import Store


def log_setup(root):
    logger = logging.getLogger("studio.worker")
    if not logger.handlers:
        handler = logging.handlers.RotatingFileHandler(
            root / "worker.log", maxBytes=1048576, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def process(db, job, stop, engine):
    s = db.s
    id = job["id"]
    attempt = job["attempt"]
    state = "validating"
    logger = log_setup(db.root)

    def emit(stage):
        logger.info(json.dumps({"time": time.time(), "job_id": id, "stage": stage}))

    def check():
        if stop.is_set():
            raise Interrupted()
        row = db.one("SELECT cancel FROM jobs WHERE id=:id AND attempt=:attempt", id=id, attempt=attempt)
        if not row or row["cancel"]:
            raise Cancelled()
        if not room(s):
            raise Failure("disk_reserve")

    def report(percent, eta, reason):
        db.change(
            """UPDATE jobs SET progress=:p,eta_seconds=:eta,
                  fallback_reason=COALESCE(:reason,fallback_reason),updated=:now
                  WHERE id=:id AND attempt=:attempt AND state='transcribing' AND cancel=0""",
            p=percent,
            attempt=attempt,
            eta=eta,
            reason=reason,
            now=time.time(),
            id=id,
        )

    def advance(new, **kwargs):
        nonlocal state
        changed = db.stage(id, state, new, attempt=attempt, **kwargs)
        if not changed or changed["state"] == "cancelled":
            raise Cancelled()
        state = new
        emit(new)

    try:
        emit(state)
        check()
        work = db.root / "work"
        work.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=id + "-", dir=work) as tmp:
            folder = Path(tmp)
            duration, index = probe(s, job, db.path(id), folder, check)
            if not room(s, round(duration * 32000) + 65536):
                raise Failure("disk_reserve")
            advance("extracting", duration=duration)
            wav, seconds = extract(s, job, db.path(id), folder, index, check)
            advance("transcribing", duration=seconds)
            # Legacy 1.0.0 rows have no recorded digest. Their results remain
            # readable, but new uploads never reuse an unverified fingerprint.
            fingerprint = job["fingerprint"]
            expected = fingerprint.split(":")[1] if fingerprint.startswith("v2:") else None
            try:
                digest = model_digest(s.model)
            except OSError as exc:
                raise Failure("engine_or_model_missing") from exc
            if expected not in (None, "missing", digest):
                raise Failure("model_changed")
            check()
            result = engine.transcribe(s, wav, folder, job["lang"], seconds, check, report)
            check()
            if digest != "missing":
                try:
                    if model_digest(s.model) != digest:
                        raise Failure("model_changed")
                except OSError as exc:
                    raise Failure("model_changed") from exc
                result["model_sha256"] = digest
            advance("postprocessing")
        check()
        advance("completed", result=result)
    except Exception as exc:
        if isinstance(exc, Cancelled):
            terminal, error = "cancelled", None
        elif isinstance(exc, Interrupted):
            terminal, error = "interrupted", None
        else:
            terminal, error = "failed", str(exc) if isinstance(exc, Failure) else "internal_error"
        changed = db.stage(id, state, terminal, attempt=attempt, error=error)
        if changed:
            emit(changed["state"])


def serve(s, stop, engine=None, lock_timeout=0):
    db = Store(s)
    try:
        with db.lock("worker", lock_timeout):
            db.recover()
            notes.recover(db)
            tracks.recover(db)
            log_setup(db.root)
            work = db.root / "work"
            if work.exists():
                for folder in work.iterdir():
                    if re.fullmatch(r"[0-9a-f]{32}-[\w-]+", folder.name) and not folder.is_symlink():
                        shutil.rmtree(folder)
            housekeeping(db)
            heartbeat = db.root / "worker.json"
            try:
                with ThreadPoolExecutor(s.parallel) as pool:
                    pending = set()
                    exclusive = None
                    next_clean = 0
                    pulse = 0
                    while not stop.is_set():
                        for fut in list(pending):
                            if fut.done():
                                fut.result()
                                pending.remove(fut)
                        now = time.monotonic()
                        if now >= next_clean:
                            housekeeping(db)
                            next_clean = now + 300
                        if now >= pulse:
                            temp = heartbeat.with_suffix(".tmp")
                            temp.write_text(
                                json.dumps(
                                    {
                                        "time": time.time(),
                                        "pid": os.getpid(),
                                        "active": len(pending),
                                        "instance": os.environ.get("STUDIO_WORKER_INSTANCE"),
                                    }
                                ),
                                "utf-8",
                            )
                            temp.replace(heartbeat)
                            pulse = now + 1
                        # Drain the entire Whisper pool before loading either text model.
                        if exclusive in pending:
                            stop.wait(0.25)
                            continue
                        queue = notes if notes.waiting(db) else tracks if tracks.waiting(db) else None
                        if queue:
                            if not pending and not stop.is_set():
                                item = queue.claim(db)
                                if item:
                                    exclusive = pool.submit(queue.generate, db, item, stop)
                                    pending.add(exclusive)
                            stop.wait(0.25)
                            continue
                        while not stop.is_set() and len(pending) < s.parallel:
                            job = db.claim()
                            if job is None:
                                break
                            pending.add(pool.submit(process, db, job, stop, engine or WhisperCLI()))
                        stop.wait(0.25)
            finally:
                heartbeat.unlink(missing_ok=True)
    finally:
        db.close()


def main():
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    if "--parent-pipe" in sys.argv:

        def watch():
            with contextlib.suppress(OSError):
                os.read(sys.stdin.fileno(), 1)
            stop.set()

        threading.Thread(target=watch, daemon=True).start()
    serve(settings(), stop, lock_timeout=20 if "--parent-pipe" in sys.argv else 0)


if __name__ == "__main__":
    main()
