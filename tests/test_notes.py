import threading
import pytest
from fastapi import HTTPException
from helpers import TestAdapter, upload
from studio import notes
from studio.worker import process
from studio.service import housekeeping


@pytest.fixture
def ready(client, media):
    c, db = client
    id = upload(c, media).json()["id"]
    process(db, db.claim(), threading.Event(), TestAdapter())
    return c, db, id


def test_note_lifecycle(ready):
    c, db, id = ready
    original = db.get(id)
    notes.request_notes(db, id, 0, "9B")
    with pytest.raises(HTTPException):
        notes.request_notes(db, id, 0, "4B")
    assert notes.claim(db)["model"] == "9B"
    assert not notes.claim(db)
    notes.finish(db, id, "completed", markdown="# Первый")
    assert db.get(id) == original
    notes.request_notes(db, id, 0, "4B")
    notes.claim(db)
    notes.cancel_notes(db, id)
    notes.finish(db, id, "completed", markdown="late")
    assert db.one("SELECT state,markdown FROM notes") == {"state": "cancelled", "markdown": "# Первый"}
    notes.request_notes(db, id, 0, "4B")
    notes.claim(db)
    notes.recover(db)
    assert db.one("SELECT state FROM notes")["state"] == "interrupted"
    notes.request_notes(db, id, 0, "9B")
    notes.claim(db)
    assert c.put(
        f"/api/v1/jobs/{id}/transcript", json={"revision": 0, "texts": ["Новый текст"]}
    ).is_success
    notes.finish(db, id, "completed", markdown="stale")
    assert db.one("SELECT error,markdown FROM notes") == {
        "error": "notes_changed",
        "markdown": "# Первый",
    }
    db.change("UPDATE jobs SET ended=0,updated=0")
    housekeeping(db)
    assert db.get(id)
    assert c.delete(f"/api/v1/jobs/{id}").is_success
    assert not db.one("SELECT * FROM notes")
