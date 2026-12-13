import io
import threading
from docx import Document
from studio.worker import process
from helpers import upload, TestAdapter


def test_editor_exports_and_dedup(client, media):
    c, db = client
    new = upload(c, media)
    assert new.status_code == 202
    id = new.json()["id"]
    assert upload(c, media).json() == {"id": id, "duplicate": True}
    assert db.claim()["id"] == id
    process(db, db.get(id), threading.Event(), TestAdapter())
    root = "/api/v1/jobs/" + id
    assert c.get(root).json()["state"] == "completed"
    edit = {"revision": 0, "texts": ["Готовый текст"]}
    assert c.put(root + "/transcript", json=edit).json()["revision"] == 1
    assert c.put(root + "/transcript", json=edit).status_code == 409
    for fmt in ["srt", "vtt", "md", "txt", "json", "docx"]:
        r = c.get(root + "/export/" + fmt)
        assert r.status_code == 200
        if fmt == "docx":
            assert Document(io.BytesIO(r.content)).paragraphs[0].text.endswith("Готовый текст")
        else:
            assert "Готовый текст" in r.text
    assert "start_ms" not in c.get(root + "/export/json?times=false").json()["segments"][0]
    assert c.get(root + "/media").content == media
    assert not list((db.root / "work").iterdir())
