"""Offline link acceptance. Only the YouTube metadata and HTTP responses are fixtures."""

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from studio import downloads, youtube
from studio.api import create_app
from studio.config import ROOT, Settings

PATH = "/api/v1/youtube"
BODY = {"url": "https://youtu.be/abcdEFGH-12?si=discard", "lang": "ru", "permitted": True}
AUDIO = dict(
    url="https://test.googlevideo.com/audio",
    ext="m4a",
    protocol="https",
    vcodec="none",
    acodec="mp4a.40.2",
)
MUXED = dict(AUDIO, url="https://test.googlevideo.com/both", ext="mp4", vcodec="avc1.42", height=360)
WEBM = dict(AUDIO, url="https://test.googlevideo.com/opus", ext="webm", acodec="opus")
INFO = dict(
    id="abcdEFGH-12", extractor_key="Youtube", live_status="not_live", availability="public", duration=11
)


def test_audio_selection():
    def select(*formats):
        return youtube.select(dict(INFO, formats=formats), INFO["id"], 30, 1024, 360, audio_only=True)

    assert select(AUDIO, MUXED, WEBM) == [AUDIO]
    assert select(MUXED, WEBM) == [WEBM]
    assert select(dict(MUXED, height=720), MUXED) == [MUXED]
    with pytest.raises(youtube.Rejected) as failure:
        select(dict(AUDIO, filesize=1025), MUXED)
    assert failure.value.args == (6,)
    for invalid in [
        dict(AUDIO, has_drm=True),
        dict(WEBM, protocol="m3u8"),
        dict(AUDIO, url="https://example.org/media"),
    ]:
        with pytest.raises(youtube.Rejected):
            select(invalid)


def fixture_source(tmp_path, monkeypatch, source, fmt, *, deny=False):
    # Wrap the real child entry point in a test-only module outside the project.
    # The production CLI has no test switch, external URL or command override.
    folder = tmp_path / "fixture"
    (folder / "studio").mkdir(parents=True)
    payload = folder / ("sample." + fmt["ext"])
    args = ["ffmpeg", "-v", "error", "-nostdin"]
    if fmt == MUXED:
        args += ["-f", "lavfi", "-i", "color=c=blue:size=160x90:duration=1"]
    if source:
        args += ["-i", str(source), "-vn"]
    else:
        args += ["-f", "lavfi", "-i", "sine=frequency=500:duration=1"]
    if fmt == MUXED:
        args += ["-c:v", "libx264"]
    subprocess.run([*args, "-c:a", "libopus" if fmt == WEBM else "aac", str(payload)], check=True)
    requests = folder / "requested"
    info = dict(INFO, formats=[fmt] if fmt == MUXED else [fmt, MUXED])
    (folder / "studio/youtube.py").write_text(
        f"""
import io,runpy
from pathlib import Path
from yt_dlp import YoutubeDL
from yt_dlp.networking import Response

def extract(self,url,**kwargs):
    assert url=="https://www.youtube.com/watch?v=abcdEFGH-12" and not kwargs["download"]
    assert self.params["format"]=="bestaudio/best"
    return {info!r}

def respond(self,request):
    with Path({str(requests)!r}).open("a") as fp: print(request.url,file=fp)
    assert request.url=={fmt["url"]!r}
    if {deny!r}: raise RuntimeError("HTTP Error 403: Forbidden")
    raw=Path({str(payload)!r}).read_bytes()
    return Response(io.BytesIO(raw),request.url,{{"Content-Length":str(len(raw))}})

YoutubeDL.extract_info=extract
YoutubeDL.urlopen=respond
runpy.run_path({str(ROOT / "studio/youtube.py")!r},run_name="__main__")
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(downloads, "ROOT", folder)
    return requests


@pytest.fixture
def api(tmp_path):
    s = Settings(
        data=tmp_path / "data", whisper=sys.executable, model=tmp_path / "dummy.bin", reserve_mib=1
    )
    s.model.write_bytes(b"fixture model identity")
    app = create_app(s)
    with TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 52131)) as c:
        c.headers["X-Studio-Token"] = c.get("/api/v1/session").json()["token"]
        yield c, app.state.db


def wait(c, target):
    for _ in range(300):
        item = c.get(PATH).json()
        if item["state"] == target:
            return item
        if item["state"] == "failed":
            break
        time.sleep(0.05)
    pytest.fail(str(item))


def test_validation(api):
    c, db = api
    for invalid in [
        {"lang": "other"},
        {"permitted": False},
        {"url": BODY["url"] + "&list=a"},
        {"url": "https://example.org/"},
        {"cookies": "file"},
        {"height": 360},
    ]:
        assert c.post(PATH, json=BODY | invalid).status_code == 422
    assert c.post(PATH, json=BODY, headers={"X-Studio-Token": "no"}).status_code == 403
    assert c.post(PATH, json=BODY, headers={"Origin": "https://example.org"}).status_code == 403
    assert c.post(PATH, json=BODY | {"url": "a" * 4300}).status_code == 413
    db.s.model.unlink()
    assert c.post(PATH, json=BODY).json()["detail"] == "engine_or_model_missing"
    assert c.get(PATH).json() == {"state": "idle"}


@pytest.mark.parametrize("fmt", [AUDIO, WEBM, MUXED])
def test_audio_queue_and_cancel(api, tmp_path, monkeypatch, fmt):
    c, db = api
    calls = fixture_source(tmp_path, monkeypatch, None, fmt)
    requested = c.post(PATH, json=BODY)
    assert requested.status_code == 202 and "discard" not in requested.text
    status = wait(c, "queued")
    c.app.state.links.thread.join(timeout=10)
    assert not c.app.state.links.thread.is_alive()
    assert status["audio_only"] == (fmt != MUXED)
    assert calls.read_text().splitlines() == [fmt["url"]]
    job = db.get(status["job_id"])
    assert job["lang"] == "ru" and job["track"] == 0
    raw = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "json",
            str(db.path(job["id"])),
        ]
    )
    assert json.loads(raw)["streams"] == [{"codec_type": "audio"}]
    assert not list((db.root / "youtube-audio").iterdir())
    assert c.get("/api/v1/video").json() == {"state": "idle"}
    if fmt == AUDIO:
        second = c.post(PATH, json=BODY).json()
        dup = wait(c, "queued")
        assert dup["duplicate"] and dup["job_id"] == job["id"]
        assert c.post(f"{PATH}/{second['id']}/cancel").status_code == 409
        assert db.get(job["id"])["state"] == "queued"
        assert len(list(db.files.glob("*.src"))) == 1
        assert c.post(f"/api/v1/jobs/{job['id']}/cancel").status_code == 200
    else:
        assert c.post(f"{PATH}/{status['id']}/cancel").status_code == 200
    assert wait(c, "cancelled")["job_id"] == job["id"]
    assert c.post(f"/api/v1/jobs/{job['id']}/retry").status_code == 200
    assert wait(c, "queued")["job_id"] == job["id"]


def test_audio_denied_no_video_fallback(api, tmp_path, monkeypatch):
    c, db = api
    calls = fixture_source(tmp_path, monkeypatch, None, AUDIO, deny=True)
    assert c.post(PATH, json=BODY).status_code == 202
    assert wait(c, "failed")["error"] == "youtube_access"
    assert calls.read_text().splitlines() == [AUDIO["url"]]
    assert not list((db.root / "youtube-audio").iterdir())
    assert not db.history(0, 20, "", "all")


def test_cancel_import_before_queue(api, monkeypatch):
    c, db = api

    def slow(folder, video, height, s, check, stage, *, audio_only):
        assert audio_only
        (folder / "track0.mp4.part").write_bytes(b"partial")
        stage("downloading")
        while True:
            check()
            time.sleep(0.02)

    monkeypatch.setattr(downloads, "receive", slow)
    imp = c.post(PATH, json=BODY).json()
    wait(c, "downloading")
    assert c.post(PATH, json=BODY).status_code == 409
    assert c.post(f"{PATH}/{imp['id']}/cancel").status_code == 200
    wait(c, "cancelled")
    assert not list((db.root / "youtube-audio").iterdir())
    assert c.get("/api/v1/jobs").json() == []


def test_cancel_during_local_upload(api, tmp_path, monkeypatch):
    c, db = api
    fixture_source(tmp_path, monkeypatch, None, AUDIO)
    with db.lock("upload"):
        imp = c.post(PATH, json=BODY).json()
        wait(c, "registering")
        assert c.post(f"{PATH}/{imp['id']}/cancel").status_code == 200
        wait(c, "cancelled")
    assert not list((db.root / "youtube-audio").iterdir())
    assert not list(db.files.glob("*.src"))
    assert not db.history(0, 20, "", "all")


def test_import_restart_cleanup(api):
    _, db = api
    cache = db.root / "youtube-audio"
    stale = cache / ("session-" + "a" * 32)
    stale.mkdir()
    (stale / "track0.mp4.part").touch()
    keep = [cache / "session-other", db.root / "youtube-cache" / stale.name]
    for path in keep:
        path.mkdir()
        (path / "keep").touch()
    downloads.session_cache(db.s, "youtube-audio")
    assert not stale.exists()
    assert all((path / "keep").exists() for path in keep)


def test_link_to_real_whisper_browser(tmp_path, monkeypatch):
    config, source, chromium = (
        os.getenv(k) for k in ("STUDIO_REAL_CONFIG", "STUDIO_REAL_SAMPLE", "STUDIO_CHROMIUM")
    )
    if not all([config, source, chromium]):
        pytest.skip("Set STUDIO_REAL_CONFIG, STUDIO_REAL_SAMPLE and STUDIO_CHROMIUM")
    requests = fixture_source(tmp_path, monkeypatch, source, AUDIO)
    s = Settings.model_validate_json(Path(config).read_text("utf-8-sig")).model_copy(
        update={"data": tmp_path / "data"}
    )
    cfg = tmp_path / "settings.json"
    cfg.write_text(s.model_dump_json(), encoding="utf-8")
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        app = create_app(s, port)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        worker = None
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=chromium)
                page = browser.new_page()
                page.route(
                    "**/*", lambda r: r.continue_() if r.request.url.startswith(url + "/") else r.abort()
                )
                errors = []
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.goto(url)
                loc = page.locator

                def shot(name):
                    if path := os.getenv("STUDIO_TEST_SHOTS"):
                        page.screenshot(path=str(Path(path) / (name + ".png")))

                loc("#new").click()
                loc("#fromLink").click()
                loc("#linkUrl").fill(BODY["url"])
                loc("#linkLang").select_option(os.getenv("STUDIO_REAL_LANG", "auto"))
                loc("#linkAllowed").check()
                shot("link")
                loc("#startLink").click()
                expect(loc("#stopLink")).to_be_visible()
                page.reload()
                loc("#videos").click()
                loc("#linkMode").click()
                expect(loc("#openLinkJob")).to_be_visible(timeout=20000)
                expect(loc("#linkStage")).to_have_text("В очереди")
                expect(loc("#linkDetail")).to_contain_text("только звук")
                page.set_viewport_size({"width": 320, "height": 690})
                assert loc("#videoDialog").evaluate("e=>e.scrollWidth<=e.clientWidth")
                shot("link-mobile")
                loc("#openLinkJob").click()
                expect(loc("#stage")).to_contain_text("В очереди")
                worker = subprocess.Popen(
                    [sys.executable, "-m", "studio.worker", "--parent-pipe"],
                    cwd=ROOT,
                    env={**os.environ, "STUDIO_CONFIG": str(cfg)},
                    stdin=subprocess.PIPE,
                )
                expect(loc("#stage")).to_contain_text("Распознавание", timeout=60000)
                expect(loc("#editor")).to_be_visible(timeout=900000)
                assert requests.read_text().splitlines() == [AUDIO["url"]]
                if word := os.getenv("STUDIO_EXPECT_WORD"):
                    assert (
                        word.casefold()
                        in " ".join(
                            loc(".seg textarea").evaluate_all("els=>els.map(e=>e.value)")
                        ).casefold()
                    )
                loc("#play").click()
                expect(loc("#player")).to_have_js_property("paused", False)
                loc("#play").click()
                with page.expect_download() as dl:
                    loc("#export").click()
                assert dl.value.path().stat().st_size > 0
                assert not errors
                browser.close()
        finally:
            if worker:
                worker.stdin.close()
                worker.wait(timeout=40)
            server.should_exit = True
            thread.join(timeout=15)
            assert not thread.is_alive()
