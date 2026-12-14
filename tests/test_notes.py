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


def test_chunks_and_structure():
    from studio import lesson
    from studio.adapters import Failure

    text = "Сохрани это предложение. " * 600
    segments = [
        dict(start_ms=0, end_ms=1000, text=text),
        dict(start_ms=85000, end_ms=86000, text="Финал"),
    ]
    parts = list(lesson.split_source(segments))
    assert len(parts) > 3 and parts[-1] == (85000, 86000, "Финал")
    assert all(len(body.encode()) <= 4250 for _, _, body in parts)
    assert "".join("".join(p[2].split()) for p in parts) == "".join(text.split()) + "Финал"
    for raw in ["обрыв", "[КОНЕЦ]", "Тема\n<think>тайна</think>[КОНЕЦ]"]:
        with pytest.raises(Failure):
            lesson.section(raw)
    title, body = lesson.section("Тема\n![x](https://example.org/x) <img src=a> $x^2$ [КОНЕЦ]")
    assert "<img" not in body and "https:" not in body and "$x^2$" in body


def test_notes_api(ready, monkeypatch):
    from studio import lesson
    import sys

    c, db, id = ready
    path = f"/api/v1/jobs/{id}/notes"
    post = path + "?revision=0"
    assert c.post(post).status_code == 503
    assert c.post(post + "&model=2B").status_code == 422
    assert c.post(post, headers={"X-Studio-Token": "bad"}).status_code == 403
    assert c.get(path + ".md").status_code == 404
    model = db.root / "model.gguf"
    model.touch()
    monkeypatch.setattr(lesson.shutil, "which", lambda _: sys.executable)
    monkeypatch.setitem(db.s.note_models, "9B", model)
    assert c.post(post).status_code == 202
    assert c.post(post).status_code == 409
    assert c.post(path + "/cancel").is_success
    assert c.get(path).json()["state"] == "cancelled"
    assert c.post(post).is_success
    original = db.get(id)

    def run(argv, folder, check, timeout, env):
        assert "Проверка" not in str(argv)
        assert "Проверка" in (folder / "source.txt").read_text("utf-8")
        assert "--offline" in argv and "Vulkan0" in argv
        return (
            0,
            "Тест\n### Пример\n- Слово [КОНЕЦ]".encode(),
            "offloaded 33/33 layers to GPU\nVulkan0 model buffer size = 5",
        )

    monkeypatch.setattr(lesson, "run_tool", run)
    notes.generate(db, notes.claim(db), threading.Event())
    info = c.get(path).json()
    assert info["state"] == "completed" and info["total"] == 1
    assert db.get(id) == original
    downloaded = c.get(path + ".md")
    assert downloaded.text == info["markdown"] and "00:00:00.000" in downloaded.text
    assert "Слово" in downloaded.text
    assert not list((db.root / "work").iterdir())
    assert c.post(post).is_success
    monkeypatch.setattr(lesson, "run_tool", lambda *a, **kw: (1, b"", "out of device memory"))
    notes.generate(db, notes.claim(db), threading.Event())
    assert c.get(path).json()["error"] == "notes_oom"
    assert c.get(path + ".md").content == downloaded.content
    assert c.put(
        f"/api/v1/jobs/{id}/transcript", json={"revision": 0, "texts": ["Новый текст"]}
    ).is_success
    assert c.get(path).json()["stale"]
    assert c.post(post).status_code == 409


def test_exercises_are_quoted_not_solved(monkeypatch):
    from studio import lesson

    def fake(s, model, source, *a):
        assert "180" not in source and "Дальше" in source
        return "Тема\n### Формула\n$v=s/t$\n[КОНЕЦ]"

    monkeypatch.setattr(lesson, "infer", fake)
    _, body = lesson.study_part(
        None, None, "Формула. Задание: найти время для 180 км. Дальше тема.", None, None, 10
    )
    assert body.count("180") == 1 and "> Задание: найти время для 180 км." in body
