import json
import os
import threading
import time

import pytest
from helpers import TestAdapter, upload
from studio import lesson, tracks, translate
from studio.worker import process


@pytest.fixture
def track_job(client, media):
    c, db = client
    id = upload(c, media).json()["id"]
    process(db, db.claim(), threading.Event(), TestAdapter())
    return c, db, id


def test_translation_track(track_job, monkeypatch):
    c, db, id = track_job
    base = f"/api/v1/jobs/{id}"
    url = base + "/track"
    post = url + "?revision=0&target=en"
    assert c.post(post).status_code == 503
    assert c.post(url + "?revision=0&target=xx").status_code == 422
    assert c.post(post, headers={"X-Studio-Token": "invalid"}).status_code == 403
    monkeypatch.setattr(lesson, "paths", lambda *a: None)
    before = db.get(id)
    assert c.post(post).status_code == 202
    assert c.post(post).status_code == 409
    assert c.post(url + "/cancel").is_success
    assert not tracks.claim(db)
    assert c.post(post).is_success
    monkeypatch.setattr(lesson, "infer", lambda *a, **kw: "1. Check\nEND")
    item = tracks.claim(db)
    assert not tracks.claim(db)
    tracks.generate(db, item, threading.Event())
    info = c.get(url).json()
    assert info["lines"] == ["Check"] and info["saved_target"] == "en"
    for fmt in ["srt", "vtt"]:
        lines = c.get(url + "/" + fmt + "?revision=0").text
        original = c.get(base + "/export/" + fmt).text
        assert lines == original.replace("Проверка", "Check")
    assert before == db.get(id)
    assert c.post(post).is_success
    monkeypatch.setattr(lesson, "infer", lambda *a, **kw: "2. Wrong index\nEND")
    tracks.generate(db, tracks.claim(db), threading.Event())
    assert c.get(url).json()["error"] == "tracks_invalid"
    assert c.get(url).json()["lines"] == ["Check"]
    assert c.post(post).is_success
    job = tracks.claim(db)
    assert c.put(base + "/transcript", json={"revision": 0, "texts": ["Правка"]}).is_success
    tracks.generate(db, job, threading.Event())
    info = c.get(url).json()
    assert info["stale"] and not info["lines"] and info["error"] == "tracks_changed"
    assert c.get(url + "/srt?revision=0").status_code == 409
    assert c.post(post).status_code == 409
    assert c.delete(base).is_success and not db.one("SELECT * FROM tracks")


def test_track_recovery_and_cancel(track_job, monkeypatch):
    _, db, id = track_job
    tracks.request(db, id, 0, "4B", "en")
    tracks.claim(db)
    tracks.recover(db)
    assert db.one("SELECT state FROM tracks")["state"] == "interrupted"
    tracks.request(db, id, 0, "9B", "ru")

    def cancel(*args, **kw):
        tracks.cancel(db, id)
        return "1. Late\nEND"

    monkeypatch.setattr(lesson, "infer", cancel)
    tracks.generate(db, tracks.claim(db), threading.Event())
    assert db.one("SELECT state,lines FROM tracks") == dict(state="cancelled", lines=None)
    assert not list((db.root / "work").iterdir())


def test_split_track():
    segments = [{"text": "Длинная фраза " + str(i)} for i in range(1250)]
    segments[7]["text"] = "слово " * 2500
    groups = list(translate.batches(segments))
    assert all(len(g) <= 24 and sum(len(v.encode()) for i, v in g) <= 1900 for g in groups)
    for i in [0, 7, 625, 1249]:
        assert " ".join(v for g in groups for n, v in g if n == i) == segments[i]["text"].strip()


def test_track_migration(track_job, tmp_path):
    from alembic import command
    from alembic.config import Config
    from studio.__main__ import backup
    from studio.config import ROOT
    from studio.store import Store
    from studio import notes

    _, db, id = track_job
    notes.request_notes(db, id, 0, "4B")
    notes.claim(db)
    notes.finish(db, id, "completed", markdown="# Мой конспект")
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    with db.engine.begin() as cx:
        cx.exec_driver_sql("BEGIN IMMEDIATE")
        cfg.attributes["connection"] = cx
        command.downgrade(cfg, "0003")
    before = db.get(id)
    db.close()
    dest = tmp_path / "snapshot"
    backup(db.s, dest)
    copy = Store(db.s.model_copy(update={"data": dest}))
    try:
        assert copy.get(id) == before
        assert copy.one("SELECT markdown FROM notes")["markdown"] == "# Мой конспект"
        assert copy.path(id).read_bytes() == db.path(id).read_bytes()
        assert not copy.one("SELECT id FROM tracks")
        assert db.one("SELECT version_num FROM alembic_version")["version_num"] == "0003"
    finally:
        copy.close()


@pytest.mark.parametrize(
    "target,lines",
    [
        ("ru", ["The red book is on the table.", "Do not add 12 grams of salt."]),
        ("en", ["Синяя книга лежит на столе.", "Ответ равен 42."]),
    ],
)
def test_real_translation(tmp_path, media, target, lines):
    from studio.config import settings
    from studio.api import create_app
    from studio.worker import serve
    from fastapi.testclient import TestClient

    size = os.getenv("STUDIO_NOTE_TEST_MODEL")
    if not size:
        pytest.skip("Set STUDIO_NOTE_TEST_MODEL")
    s = settings().model_copy(update={"data": tmp_path / "real"})
    with TestClient(create_app(s), base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50001)) as c:
        c.headers["X-Studio-Token"] = c.get("/api/v1/session").json()["token"]
        db = c.app.state.db
        id = upload(c, media).json()["id"]
        result = {
            "segments": [
                dict(text=t, start_ms=n * 150, end_ms=(n + 1) * 150) for n, t in enumerate(lines)
            ]
        }
        db.change(
            "UPDATE jobs SET state='completed',result=:result WHERE id=:id",
            id=id,
            result=json.dumps(result),
        )
        before = db.get(id)
        stop = threading.Event()
        thread = threading.Thread(target=serve, args=(s, stop))
        thread.start()
        try:
            url = f"/api/v1/jobs/{id}/track"
            assert c.post(url + f"?target={target}&model={size}&revision=0").is_success
            deadline = time.monotonic() + 360
            while time.monotonic() < deadline:
                info = c.get(url).json()
                if info["state"] not in ("queued", "generating"):
                    break
                time.sleep(0.3)
            assert info["state"] == "completed", info.get("error")
            a, b = info["lines"]
            if target == "ru":
                assert "книг" in a.lower() and "12" in b and "не " in b.lower()
            else:
                assert "blue" in a.lower() and "book" in a.lower() and "42" in b
            assert (
                db.get(id) == before
                and "00:00:00,150 --> 00:00:00,300" in c.get(url + "/srt?revision=0").text
            )
        finally:
            stop.set()
            thread.join(15)
            assert not thread.is_alive()
