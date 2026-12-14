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
            lesson.section(raw, ["Тема"])
    units = ["Скорость — путь за единицу времени.", "Формула v = s / t.", "Пример: 60 км/ч."]
    title, roles = lesson.section("Лишние узлы и 1000 метров\n1D 2F 3E 49A [end of text]", units)
    body = lesson.render(units, roles)
    assert "узлы" not in title and "1000" not in body and "$v = s / t$" in body
    assert "60 км/ч" in body
    with pytest.raises(Failure):
        lesson.section("Тема\n99A", units)
    assert "| Термин |" in lesson.render(["А — первое", "Б — второе"], {0: "D", 1: "D"})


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
            "Тест\n1A".encode(),
            "offloaded 33/33 layers to GPU\nVulkan0 model buffer size = 5",
        )

    monkeypatch.setattr(lesson, "run_tool", run)
    notes.generate(db, notes.claim(db), threading.Event())
    info = c.get(path).json()
    assert info["state"] == "completed" and info["total"] == 1
    assert db.get(id) == original
    downloaded = c.get(path + ".md")
    assert downloaded.text == info["markdown"] and "00:00:00.000" in downloaded.text
    assert "Проверка" in downloaded.text and "Тест" not in downloaded.text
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
        assert "180" in source and "Дальше" in source
        return "Решение за три часа\n1A 3A"

    monkeypatch.setattr(lesson, "infer", fake)
    _, body = lesson.study_part(
        None, None, "Формула. Задание: найти время для 180 км. Дальше тема.", None, None, 10
    )
    assert body.count("180") == 1 and "> Задание: найти время для 180 км." in body


def test_edited_markdown_is_independent(ready):
    c, db, id = ready
    original = db.get(id)
    notes.request_notes(db, id, 0, "9B")
    notes.claim(db)
    notes.finish(db, id, "completed", markdown="# Исходный")
    path = f"/api/v1/jobs/{id}/notes"
    edit = dict(markdown="# Исправлено", saved_at=c.get(path).json()["saved_at"])
    assert c.put(path, json=edit).is_success
    assert c.put(path, json=edit).status_code == 409
    assert c.get(path + ".md").text == edit["markdown"]
    assert db.get(id) == original


def test_note_dialog(tmp_path, media, monkeypatch):
    import os
    import socket
    import sys
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from studio.api import create_app
    from studio import lesson
    from studio.config import Settings
    from studio.worker import serve
    from test_ui import seed

    path = os.environ.get("STUDIO_CHROMIUM")
    if not path:
        pytest.skip("Set STUDIO_CHROMIUM")
    s = Settings(
        data=tmp_path / "data",
        llama=sys.executable,
        note_models={"9B": tmp_path / "fixture.gguf"},
        backend="cpu",
    )
    s.note_models["9B"].touch()
    seed(s, media)
    monkeypatch.setattr(lesson, "infer", lambda *a: "Внимание\n1D 2E 3A 4C 5S 6T")
    stop = threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        app = create_app(s, port)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        worker = threading.Thread(target=serve, args=(s, stop))
        thread.start()
        worker.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=path)
                page = browser.new_page()
                base = f"http://127.0.0.1:{port}"
                page.route(
                    "**/*",
                    lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort(),
                )
                page.goto(base)
                loc = page.locator
                loc("#notes").click()
                loc("#noteModel").select_option("4B")
                expect(loc("#makeNote")).to_be_disabled()
                loc("#noteModel").select_option("9B")
                loc("#makeNote").click()
                expect(loc("#noteText")).to_contain_text("Внимание", timeout=15000)
                if shots := os.getenv("STUDIO_TEST_SHOTS"):
                    page.screenshot(path=shots + "/notes.png")
                loc("#editNote").click()
                loc("#noteDraft").fill("# Тема\n\n**Правка** <b>пример</b>")
                loc("#saveNote").click()
                expect(loc("#noteText")).to_contain_text("Правка")
                expect(loc("#noteText b")).to_have_count(0)
                with page.expect_download() as dl:
                    loc("#getNote").click()
                assert "**Правка**" in dl.value.path().read_text("utf-8")
                page.reload()
                loc("#notes").click()
                expect(loc("#noteText")).to_contain_text("Правка")
                page.set_viewport_size({"width": 320, "height": 660})
                assert loc("#noteDialog").evaluate("el=>el.scrollWidth<=el.clientWidth")
                page.keyboard.press("Escape")
                page.set_viewport_size({"width": 1180, "height": 810})

                def translate(*args, **kwargs):
                    return "\n".join(f"{i}. Line {i}" for i in range(1, 7)) + "\nEND"

                monkeypatch.setattr(lesson, "infer", translate)
                loc(".jobrow").nth(3).click()
                expect(loc("#picture")).to_be_visible(timeout=12000)
                loc("#tracks").click()
                expect(loc("#target")).to_have_value("en")
                loc("#startTrack").click()
                expect(loc("#trackFiles")).to_be_visible(timeout=12000)
                loc("#trackChoice").select_option("translation")
                if shots:
                    page.screenshot(path=shots + "/translate.png")
                with page.expect_download() as dl:
                    loc("#getsrt").click()
                assert "Line 6" in dl.value.path().read_text("utf-8")
                page.keyboard.press("Escape")
                expect(loc("#caption")).to_have_text("Line 1")
                loc("#player").evaluate("e=>e.currentTime=15")
                expect(loc("#caption")).to_have_text("Line 3")
                loc("#quickTrack").select_option("original")
                expect(loc("#caption")).to_contain_text("Вокруг")
                loc("#quickTrack").select_option("translation")
                loc("#subtitles").click()
                expect(loc("#caption")).to_be_hidden()
                loc("#subtitles").click()
                expect(loc("#caption")).to_have_text("Line 3")
                loc("#segments textarea").nth(2).fill("Изменено")
                expect(loc("#caption")).to_have_text("Изменено")
                expect(loc("#quickTrack")).to_be_hidden()
                loc("#save").click()
                expect(loc("#notice")).to_have_text("Правки сохранены")
                loc("#tracks").click()
                expect(loc("#trackState")).to_contain_text("изменился")
                expect(loc("#trackFiles")).to_be_hidden()
                browser.close()
        finally:
            stop.set()
            server.should_exit = True
            thread.join(20)
            worker.join(20)
            assert not worker.is_alive() and not thread.is_alive()


def test_worker_exclusive(ready, monkeypatch, media):
    import time
    from studio import worker

    c, db, id = ready
    s = db.s.model_copy(update={"parallel": 2})
    entered = threading.Event()
    release = threading.Event()
    note = threading.Event()
    finish = threading.Event()
    second = threading.Event()
    stop = threading.Event()
    events = []

    def whisper(db, job, *a):
        events.append("whisper")
        if not entered.is_set():
            entered.set()
            release.wait(12)
            events.append("released")
        else:
            second.set()

    def generate(db, job, stop):
        events.append("qwen")
        note.set()
        finish.wait(12)
        events.append("unloaded")
        notes.finish(db, job["id"], "completed", markdown="Тест")

    monkeypatch.setattr(worker, "process", whisper)
    monkeypatch.setattr(notes, "generate", generate)
    upload(c, media, lang="en")
    thread = threading.Thread(target=worker.serve, args=(s, stop))
    thread.start()
    try:
        assert entered.wait(8)
        notes.request_notes(db, id, 0, "9B")
        time.sleep(0.6)
        assert not note.is_set()
        release.set()
        assert note.wait(8)
        upload(c, media, lang="de")
        time.sleep(0.6)
        assert not second.is_set()
        finish.set()
        assert second.wait(8)
        assert events == ["whisper", "released", "qwen", "unloaded", "whisper"]
    finally:
        release.set()
        finish.set()
        stop.set()
        thread.join(12)


def test_long_lecture_source_coverage(monkeypatch):
    from studio import lesson

    segments = [
        dict(
            start_ms=i * 6000,
            end_ms=(i + 1) * 6000,
            text=f"Определение величины {i}. Пример: измерение {i}. Задание: найти {i}.",
        )
        for i in range(1200)
    ]
    monkeypatch.setattr(lesson, "infer", lambda *args: "Topic: Лишнее утверждение\n1D 2E 3T")
    parts = [
        (a, b, *lesson.study_part(None, None, text, None, None, 1))
        for a, b, text in lesson.split_source(segments)
    ]
    md = lesson.compose(parts)
    assert len(parts) > 20 and "## Содержание" in md and "Лишнее утверждение" not in md
    assert all(f"Задание: найти {i}." in md for i in range(1200))
    assert "02:00:00.000" in md


def test_note_model_acceptance(tmp_path, media):
    import os
    import json
    import time
    from studio.config import settings
    from studio.api import create_app
    from fastapi.testclient import TestClient
    from studio.worker import serve

    selected = os.getenv("STUDIO_NOTE_TEST_MODEL")
    if not selected:
        pytest.skip("Set STUDIO_NOTE_TEST_MODEL=9B or 4B to run local inference")
    s = settings().model_copy(update={"data": tmp_path / "data"})
    source = [
        "Скорость — это путь за единицу времени. Формула v = s / t. Пример: 120 км за 2 часа, получаем 60 км/ч. Задание: найти время для 180 км при той же скорости.",
        "Плотность — масса единицы объёма. Формула ρ = m / V. Пример: 200 граммов на 50 кубических сантиметров дают 4 грамма на кубический сантиметр. Задание: найти массу 10 кубических сантиметров.",
        "Работа постоянной силы вдоль перемещения равна произведению силы на путь. A = F s. Пример: 5 Н на пути 3 м дают 15 Дж. Задание: вычислить работу для 7 Н и 4 м.",
    ]
    with TestClient(create_app(s), base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50001)) as c:
        c.headers["X-Studio-Token"] = c.get("/api/v1/session").json()["token"]
        id = upload(c, media).json()["id"]
        db = c.app.state.db
        result = {
            "segments": [
                dict(start_ms=i * 1800000, end_ms=i * 1800000 + 25000, text=t)
                for i, t in enumerate(source)
            ]
        }
        db.change(
            "UPDATE jobs SET state='completed',ended=:now,result=:result WHERE id=:id",
            now=time.time(),
            id=id,
            result=json.dumps(result),
        )
        stop = threading.Event()
        worker = threading.Thread(target=serve, args=(s, stop))
        worker.start()
        try:
            path = f"/api/v1/jobs/{id}/notes"
            start = time.monotonic()
            assert c.post(path + "?revision=0&model=" + selected).is_success
            while time.monotonic() - start < 1200:
                item = c.get(path).json()
                if item["state"] == "completed":
                    break
                assert item["state"] in ("queued", "generating"), item.get("error")
                time.sleep(0.4)
            else:
                pytest.fail("generation timeout")
            print(selected, round(time.monotonic() - start, 1), "s")
            md = c.get(path + ".md").text
            assert item["total"] == item["done"] == 3
            assert c.get(f"/api/v1/jobs/{id}").json()["result"] == result
            assert all(
                x in md
                for x in [
                    "00:00:00",
                    "00:30:00",
                    "01:00:00",
                    "v = s / t",
                    "ρ = m / V",
                    "A = F s",
                    "60 км/ч",
                    "4 грамма",
                    "15 Дж",
                ]
            )
            assert all(t.split("Задание:")[1] in md for t in source)
            assert not any(x in md for x in ["1000", "узлы", "3 часа", "отрицательна", "косинус"])
        finally:
            stop.set()
            worker.join(30)
