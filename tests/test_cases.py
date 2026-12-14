import concurrent.futures
import json
import subprocess
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from studio.__main__ import backup
from studio.adapters import Failure, Progress, WhisperCLI, parse_result, run_tool
from studio.api import create_app
from studio.config import Settings
from studio.export import export, stamp
from studio.service import housekeeping
from studio.store import Store
from studio.worker import process
from helpers import TestAdapter, upload

BASE = "http://127.0.0.1:8765"


def execute(db):
    job = db.claim()
    process(db, job, threading.Event(), TestAdapter())
    return db.get(job["id"])


@pytest.mark.parametrize(
    ("ext", "codec"),
    [
        ("mp4", "aac"),
        ("mkv", "flac"),
        ("avi", "pcm_s16le"),
        ("mov", "aac"),
        ("webm", "libopus"),
        ("mp3", "libmp3lame"),
        ("wav", "pcm_s16le"),
        ("flac", "flac"),
        ("ogg", "libvorbis"),
        ("m4a", "aac"),
    ],
)
def test_media_containers(client, tmp_path, ext, codec):
    c, db = client
    path = tmp_path / ("sample." + ext)
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=800:duration=0.35",
            "-c:a",
            codec,
            str(path),
        ],
        check=True,
    )
    assert upload(c, path.read_bytes(), path.name, lang="ru").status_code == 202
    job = execute(db)
    assert job["state"] == "completed", job["error"]
    assert 0.25 <= job["duration"] <= 0.5


def test_track_selection(client, tmp_path):
    c, db = client
    path = tmp_path / "multi.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=duration=0.32",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=250:duration=0.85",
            "-f",
            "lavfi",
            "-i",
            "color=size=64x48:duration=0.85",
            "-map",
            "2:v",
            "-c:v",
            "ffv1",
            "-map",
            "0:a",
            "-map",
            "1:a",
            "-c:a",
            "flac",
            str(path),
        ],
        check=True,
    )
    raw = path.read_bytes()
    for track, duration in [(0, 0.32), (1, 0.85)]:
        assert upload(c, raw, path.name, track=track).status_code == 202
        job = execute(db)
        assert job["state"] == "completed", job["error"]
        assert abs(job["duration"] - duration) < 0.02


def test_limits_and_cleanup(client, media, monkeypatch):
    c, db = client
    assert upload(c, b"").status_code == 422
    assert upload(c, media, "readme.txt").status_code == 422
    assert upload(c, media, lang="unknown").status_code == 422
    assert upload(c, media, track=-1).status_code == 422
    assert upload(c, b"x" * (1048576 + 1)).status_code == 413
    assert upload(c, iter([b"x" * 650000, b"x" * 650000])).status_code == 413
    monkeypatch.setattr("studio.service.room", lambda *args: False)
    assert upload(c, media).status_code == 507
    assert list(db.files.iterdir()) == []
    assert db.history() == []


def test_validation_and_retry(client, media):
    c, db = client
    id = upload(c, b"ordinary text").json()["id"]
    assert execute(db)["error"] == "invalid_media"
    root = "/api/v1/jobs/" + id
    assert c.post(root + "/retry").status_code == 200
    assert c.post(root + "/retry").status_code == 409
    assert c.post(root + "/cancel").status_code == 200
    assert db.get(id)["state"] == "cancelled"
    assert db.get(id)["attempt"] == 2
    upload(c, media, track=1)
    assert execute(db)["error"] == "audio_track_missing"


def test_api_boundary(client):
    c, _ = client
    assert c.get("/").status_code == 200
    assert c.get("/api/v1/openapi.json").json()["info"]["title"] == "Расшифровка"
    assert c.get("/api/v1/health").json() == {"status": "ok"}
    assert c.get("/api/v1/ready").status_code == 503
    assert c.get("/api/v1/session", headers={"Host": "example.org"}).status_code == 403
    assert c.get("/api/v1/session", headers={"Origin": "http://localhost:1234"}).status_code == 403
    assert c.post("/api/v1/jobs?name=a.wav", headers={"x-studio-token": ""}).status_code == 403
    assert c.get("/api/v1/jobs/does-not-exist").status_code == 404
    assert c.get("/api/v1/jobs?limit=10000").status_code == 422


def enqueue(db, n):
    for _ in range(n):
        id = uuid.uuid4().hex
        db.change(
            """INSERT INTO jobs(id,fingerprint,name,lang,track,bytes,state,created,updated)
             VALUES(:id,:id,'sample.wav','auto',0,1,'queued',:now,:now)""",
            id=id,
            now=time.time(),
        )


def test_racing_claims_recovery_retention(client):
    _, db = client
    enqueue(db, 60)

    def consume():
        rows = []
        while row := db.claim():
            rows.append(row["id"])
        return rows

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        ids = [id for group in pool.map(lambda _: consume(), range(8)) for id in group]
    assert len(ids) == len(set(ids)) == 60
    db.cancel(ids[0])
    db.recover()
    assert db.get(ids[0])["state"] == "cancelled"
    assert db.get(ids[1])["state"] == "interrupted"
    assert db.retry(ids[1]) == 1
    db.change("UPDATE jobs SET ended=0 WHERE id=:id", id=ids[0])
    db.path(ids[0]).touch()
    stray = db.files / (uuid.uuid4().hex + ".part")
    stray.touch()
    housekeeping(db)
    assert not stray.exists()
    assert not db.path(ids[0]).exists()
    assert db.get(ids[0]) is None
    assert db.get(ids[1])["state"] == "queued"


def test_cancel_precedes_completion(client):
    _, db = client
    enqueue(db, 1)
    id = db.claim()["id"]
    db.cancel(id)
    assert db.stage(id, "validating", "extracting", attempt=1)["state"] == "cancelled"
    assert db.stage(id, "validating", "failed", attempt=1) is None
    assert db.retry(id) == 1
    assert db.claim()["attempt"] == 2
    assert db.stage(id, "validating", "cancelled", attempt=1) is None
    assert db.get(id)["state"] == "validating"
    assert db.get(id)["result"] is None


def test_recover_backup_restore(client, media, tmp_path):
    c, db = client
    id = upload(c, media).json()["id"]
    db.claim()
    dest = tmp_path / "snapshot"
    (db.files / "unfinished.part").touch()
    backup(db.s, dest)
    assert not (dest / "media" / "unfinished.part").exists()
    restored = Store(db.s.model_copy(update={"data": dest}))
    try:
        restored.recover()
        assert restored.get(id)["state"] == "interrupted"
        assert restored.path(id).read_bytes() == media
        assert restored.retry(id) == 1
        assert execute(restored)["state"] == "completed"
    finally:
        restored.close()


def test_duration_cap(tmp_path, media):
    s = Settings(data=tmp_path / "small", max_seconds=1, reserve_mib=1)
    app = create_app(s)
    f = tmp_path / "long.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=duration=1.5", str(f)], check=True
    )
    with TestClient(app, base_url=BASE, client=("127.0.0.1", 50001)) as c:
        c.headers["X-Studio-Token"] = c.get("/api/v1/session").json()["token"]
        upload(c, f.read_bytes())
        assert execute(app.state.db)["error"] == "duration_limit"


def test_run_tool_aborts_child(tmp_path):
    import sys
    from studio.adapters import Cancelled

    marker = tmp_path / "child.pid"

    def check():
        if marker.exists():
            raise Cancelled()

    with pytest.raises(Cancelled):
        run_tool(
            [
                sys.executable,
                "-c",
                "import os,time,sys,pathlib;pathlib.Path(sys.argv[1]).write_text(str(os.getpid()));time.sleep(20)",
                marker,
            ],
            tmp_path,
            check,
            10,
        )
    import psutil

    assert not psutil.pid_exists(int(marker.read_text()))


def test_adapter_fallback_and_gpu_evidence(tmp_path, monkeypatch):
    import sys
    from studio import adapters

    model = tmp_path / "test.bin"
    model.touch()
    s = Settings(model=model, whisper=sys.executable, backend="vulkan", gpu=2)
    calls = []
    observed = []
    raw = {
        "result": {"language": "ru"},
        "transcription": [{"offsets": {"from": 0, "to": 250}, "text": " речь"}],
    }

    def mocked(argv, folder, check, timeout, env, require_gpu, progress):
        calls.append((env.get("GGML_VK_VISIBLE_DEVICES"), "-ng" in argv))
        if require_gpu:
            return 1, b"", "out of memory", 0, 0.01
        (folder / "output-cpu.json").write_text(json.dumps(raw), "utf-8")
        return 0, b"", "", 0, 0.2

    monkeypatch.setattr(adapters, "run_tool", mocked)

    def attempt(settings):
        return WhisperCLI().transcribe(
            settings, model, tmp_path, "ru", 1, lambda: None, lambda *args: observed.append(args)
        )

    with pytest.raises(Failure, match="out_of_memory"):
        attempt(s)
    assert calls == [("2", False)]
    r = attempt(s.model_copy(update={"cpu_fallback": True}))
    assert r["backend"] == "CPU" and r["fallback_reason"] == "out_of_memory"
    assert observed == [(None, None, "out_of_memory")]

    def unverified(argv, folder, *args):
        (folder / "output-vulkan.json").write_text(json.dumps(raw), "utf-8")
        return 0, b"", "whisper_backend_init_gpu: using Vulkan0 backend", 0, 1

    monkeypatch.setattr(adapters, "run_tool", unverified)
    with pytest.raises(Failure, match="vulkan_unavailable"):
        attempt(s)


def test_progress_requires_observation():
    reports = []
    p = Progress(lambda *values: reports.append(values))
    for percent, now in [(5, 0), (5, 2), (9, 3), (30, 10), (100, 40)]:
        p.update(percent, now)
    assert reports == [(5, None, None), (9, None, None), (30, 28, None), (100, None, None)]


def test_export_stamps():
    assert stamp(3600123) == "01:00:00.123"
    result = {"segments": [{"start_ms": 123, "end_ms": 3600123, "text": "А & Б"}]}
    assert b"00:00:00,123 --> 01:00:00,123" in export(result, "srt", False)
    assert "А &amp; Б" in export(result, "vtt", True).decode()
    with pytest.raises(Failure):
        parse_result(b"{}", 1)


def test_delete_only_terminal(client, media):
    c, db = client
    id = upload(c, media).json()["id"]
    url = "/api/v1/jobs/" + id
    assert c.delete(url).status_code == 409
    assert c.post(url + "/cancel").status_code == 200
    assert c.delete(url).json() == {"deleted": True}
    assert c.get(url).status_code == 404
    assert not db.path(id).exists()


@pytest.mark.parametrize("parallel", [1, 2])
def test_worker_parallel_bound(client, media, parallel):
    from studio.worker import serve

    c, db = client
    for language in ("auto", "ru", "en"):
        assert upload(c, media, lang=language).status_code == 202
    stop = threading.Event()
    gate = threading.Event()
    full = threading.Event()
    lock = threading.Lock()
    active = peak = 0

    class MeasuringAdapter(TestAdapter):
        def transcribe(self, *args):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                if active == parallel:
                    full.set()
            try:
                if not gate.wait(10):
                    raise RuntimeError("test barrier timeout")
                return super().transcribe(*args)
            finally:
                with lock:
                    active -= 1

    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        future = pool.submit(
            serve, db.s.model_copy(update={"parallel": parallel}), stop, MeasuringAdapter()
        )
        try:
            assert full.wait(10)
            assert sum(row["state"] == "transcribing" for row in db.history()) == parallel
            gate.set()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and any(
                row["state"] != "completed" for row in db.history()
            ):
                time.sleep(0.05)
            assert all(row["state"] == "completed" for row in db.history())
            assert peak == parallel
        finally:
            gate.set()
            stop.set()
            future.result(timeout=12)


def test_migration_failure_rolls_back_ddl(tmp_path, monkeypatch):
    import sqlite3
    import contextlib

    s = Settings(data=tmp_path / "migrate")

    def fail_after_ddl(cfg, version):
        cfg.attributes["connection"].exec_driver_sql("CREATE TABLE partial_migration(id INTEGER)")
        raise RuntimeError("test migration failure")

    with monkeypatch.context() as patch:
        patch.setattr("studio.store.command.upgrade", fail_after_ddl)
        with pytest.raises(RuntimeError, match="test migration failure"):
            Store(s)
    with contextlib.closing(sqlite3.connect(s.data / "jobs.sqlite3")) as cx:
        assert (
            cx.execute("SELECT name FROM sqlite_master WHERE name='partial_migration'").fetchone()
            is None
        )
    db = Store(s)
    assert db.one("SELECT version_num FROM alembic_version")["version_num"] == "0003"
    db.close()


def test_search_entire_history_before_pagination(client):
    c, db = client
    enqueue(db, 62)
    oldest = db.history(61)[0]["id"]
    db.change("UPDATE jobs SET name='Ёж 100%_1.WAV',state='completed' WHERE id=:id", id=oldest)
    url = "/api/v1/jobs"
    assert oldest not in {j["id"] for j in c.get(url, params={"limit": 50}).json()}
    for term in ("ёж", "100%", "%_", "1.wav"):
        hits = c.get(url, params={"q": term, "limit": 1, "group": "done"}).json()
        assert [j["id"] for j in hits] == [oldest]
        assert "result" not in hits[0]
    assert c.get(url, params={"q": "_"}).json() == hits
    assert c.get(url, params={"q": "Ёж", "group": "active"}).json() == []
    assert len(c.get(url, params={"q": "SAMPLE", "offset": 50}).json()) == 11
    assert c.get(url, params={"group": "unknown"}).status_code == 422
    assert c.get(url, params={"q": "a" * 201}).status_code == 422
