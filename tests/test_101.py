"""Regression cases for the 1.0.0 upgrade, using only disposable databases."""

import contextlib
import os
import sqlite3
import threading
import time

import pytest
from alembic import command
from alembic.config import Config
from helpers import TestAdapter, upload

from studio.__main__ import backup
from studio.config import ROOT, Settings
from studio.service import housekeeping
from studio.store import Store
from studio.worker import process


def schema(path):
    with contextlib.closing(sqlite3.connect(path / "jobs.sqlite3")) as cx:
        return (
            cx.execute("SELECT version_num FROM alembic_version").fetchone()[0],
            [col[1] for col in cx.execute("PRAGMA table_info(jobs)")],
        )


def test_backup_before_upgrade_preserves_old_schema_and_restores(client, media, tmp_path):
    c, db = client
    ident = upload(c, media).json()["id"]
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    with db.engine.begin() as cx:
        cx.exec_driver_sql("BEGIN IMMEDIATE")
        config.attributes["connection"] = cx
        command.downgrade(config, "0001")
    db.close()
    original = schema(db.root)
    assert original[0] == "0001"
    before = (db.root / "jobs.sqlite3").read_bytes()
    dest = tmp_path / "snapshot"
    backup(db.s, dest)
    assert schema(db.root) == schema(dest) == original
    assert (db.root / "jobs.sqlite3").read_bytes() == before
    restored = Store(db.s.model_copy(update={"data": dest}))
    try:
        assert schema(dest)[0] == "0003"
        assert restored.path(ident).read_bytes() == media
        process(restored, restored.claim(), threading.Event(), TestAdapter())
        assert restored.get(ident)["state"] == "completed"
        assert schema(db.root) == original
    finally:
        restored.close()


def test_backup_never_creates_missing_source(tmp_path):
    s = Settings(data=tmp_path / "missing")
    with pytest.raises(SystemExit):
        backup(s, tmp_path / "snapshot")
    assert not s.data.exists()
    assert not (tmp_path / "snapshot").exists()


def test_backup_includes_committed_wal(client, media, tmp_path):
    c, db = client
    with contextlib.closing(sqlite3.connect(db.root / "jobs.sqlite3")) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM jobs").fetchall()
        ident = upload(c, media).json()["id"]
        dest = tmp_path / "wal"
        backup(db.s, dest)
    with contextlib.closing(sqlite3.connect(dest / "jobs.sqlite3")) as cx:
        assert cx.execute("SELECT id FROM jobs").fetchall() == [(ident,)]


def test_retention_uses_latest_saved_edit(client, media):
    c, db = client
    ident = upload(c, media).json()["id"]
    process(db, db.claim(), threading.Event(), TestAdapter())
    old = time.time() - (db.s.retention_days + 1) * 86400
    db.change("UPDATE jobs SET ended=:old,updated=:old", old=old)
    url = "/api/v1/jobs/" + ident
    edit = {"revision": 0, "texts": ["Сегодня исправлено"]}
    assert c.put(url + "/transcript", json=edit).status_code == 200
    housekeeping(db)
    assert c.get(url).status_code == 200
    assert db.get(ident)["ended"] == old
    assert "Сегодня исправлено" in c.get(url + "/export/txt").text
    assert db.path(ident).read_bytes() == media
    db.change("UPDATE jobs SET updated=:old", old=old)
    housekeeping(db)
    assert db.get(ident) is None and not db.path(ident).exists()


def test_same_model_name_size_and_timestamp_different_contents(client, media):
    c, db = client
    model = db.s.model
    model.write_bytes(b"model-a")
    original = model.stat()
    first = upload(c, media).json()["id"]
    process(db, db.claim(), threading.Event(), TestAdapter())
    assert upload(c, media).json() == {"duplicate": True, "id": first}
    model.write_bytes(b"model-b")
    os.utime(model, ns=(original.st_atime_ns, original.st_mtime_ns))
    second = upload(c, media).json()
    assert not second["duplicate"] and second["id"] != first
    assert db.get(first)["state"] == "completed"
    assert upload(c, media).json() == {"duplicate": True, "id": second["id"]}


def test_model_replaced_while_queued(client, media):
    c, db = client
    db.s.model.write_bytes(b"before")
    ident = upload(c, media).json()["id"]
    db.s.model.write_bytes(b"after")
    process(db, db.claim(), threading.Event(), TestAdapter())
    assert db.get(ident)["error"] == "model_changed"
    assert db.get(ident)["result"] is None
    assert upload(c, media).json()["id"] != ident


def test_model_replaced_during_inference(client, media):
    c, db = client
    db.s.model.write_bytes(b"before")
    ident = upload(c, media).json()["id"]

    class ReplacingAdapter(TestAdapter):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            db.s.model.write_bytes(b"after")
            return result

    process(db, db.claim(), threading.Event(), ReplacingAdapter())
    assert db.get(ident)["error"] == "model_changed"
    assert db.get(ident)["result"] is None
