"""No external requests. Only YouTube metadata and CDN responses are substituted."""

import io
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest
import uvicorn
from playwright.sync_api import sync_playwright, expect
from yt_dlp import YoutubeDL
from yt_dlp.networking import Response

from studio import downloads, youtube
from studio.adapters import Failure
from studio.api import create_app
from studio.config import Settings

ID = "abcdEFGH-12"
PATH = "/api/v1/video"
LINK = "https://youtu.be/" + ID + "?si=unused"
BODY = {"url": LINK, "permitted": True}
VIDEO = {
    "url": "https://test.googlevideo.com/video",
    "ext": "mp4",
    "protocol": "https",
    "vcodec": "avc1.42001E",
    "acodec": "none",
    "height": 360,
}
AUDIO = dict(
    VIDEO, url="https://test.googlevideo.com/audio", ext="m4a", vcodec="none", acodec="mp4a.40.2"
)
INFO = {
    "id": ID,
    "availability": "public",
    "extractor_key": "Youtube",
    "live_status": "not_live",
    "duration": 1,
    "formats": [VIDEO, AUDIO],
}


def test_links_and_limits(client):
    c, _ = client
    assert downloads.youtube_id(LINK) == ID
    assert downloads.youtube_id("https://www.youtube.com/watch?v=" + ID + "&t=8") == ID
    for link in [
        LINK + "&list=abc",
        "https://example.org/test",
        "https://youtube.com/playlist?list=x",
        "http://youtu.be/" + ID,
        "https://youtube.com/watch?v=" + ID + "&v=" + ID,
        "https://youtu.be/abc",
    ]:
        assert c.post(PATH, json=dict(BODY, url=link)).status_code == 422
    for key in ["command", "cookies", "proxy", "format"]:
        assert c.post(PATH, json={**BODY, key: "no"}).status_code == 422
    assert c.post(PATH, json=dict(BODY, permitted=False)).status_code == 422
    assert c.post(PATH, json=dict(BODY, height=2160)).status_code == 422
    assert c.post(PATH, json=BODY, headers={"X-Studio-Token": "no"}).status_code == 403
    assert c.post(PATH, json=BODY, headers={"Origin": "https://example.org"}).status_code == 403
    assert c.post(PATH, json=dict(BODY, url="x" * 4100)).status_code == 413
    assert c.get(PATH).json() == {"state": "idle"}
    assert c.get(PATH + "/missing/file").status_code == 404
    with patch.object(downloads, "room", return_value=False):
        assert c.post(PATH, json=BODY).status_code == 507


def test_selection_and_tools():
    opts = youtube.options(1000000)
    assert opts["allowed_extractors"] == ["youtube"] and opts["noplaylist"]
    assert (
        not opts["remote_components"]
        and not opts.get("cookiefile")
        and not opts.get("cookiesfrombrowser")
    )
    assert Path(opts["js_runtimes"]["deno"]["path"]).is_file()

    def select(**changes):
        return youtube.select(dict(INFO, **changes), ID, 10, 1024, 720)

    assert select() == [VIDEO, AUDIO]
    muxed = dict(VIDEO, acodec="mp4a.40.2")
    assert select(formats=[muxed]) == [muxed]
    for changes in [
        dict(availability="private"),
        dict(availability="unlisted"),
        dict(_type="playlist"),
        dict(live_status="is_live"),
        dict(age_limit=18),
        dict(id="other"),
        dict(duration=11),
        dict(formats=[dict(muxed, filesize=2048)]),
        dict(formats=[dict(muxed, url="https://example.com/video")]),
        dict(formats=[dict(muxed, has_drm=True)]),
        dict(formats=[dict(muxed, protocol="m3u8")]),
    ]:
        with pytest.raises(youtube.Rejected):
            select(**changes)
    assert youtube.classify("HTTP Error 403") == 3
    assert youtube.classify("Connection timed out") == 2


def wait(c, state):
    for _ in range(100):
        job = c.get(PATH).json()
        if job["state"] == state:
            return job
        time.sleep(0.05)
    pytest.fail(str(job))


def test_cancel_error_retry(client, monkeypatch):
    c, db = client

    def slow(folder, video, height, s, check, stage):
        stage("downloading")
        (folder / "track0.mp4.part").write_bytes(b"partial")
        while True:
            check()
            time.sleep(0.02)

    monkeypatch.setattr(downloads, "receive", slow)
    r = c.post(PATH, json=BODY)
    assert r.status_code == 202
    job = wait(c, "downloading")
    url = PATH + "/" + job["id"]
    assert c.post(PATH, json=BODY).status_code == 409
    assert c.get(url + "/file").status_code == 409
    assert c.delete(url).status_code == 409
    assert c.post(url + "/cancel").status_code == 200
    wait(c, "cancelled")
    assert not list((db.root / "youtube-cache").iterdir())

    def fail(*args):
        raise Failure("youtube_network")

    monkeypatch.setattr(downloads, "receive", fail)
    assert c.post(PATH, json=BODY).status_code == 202
    assert wait(c, "failed")["error"] == "youtube_network"
    assert c.get("/api/v1/jobs").json() == []


@pytest.fixture
def tracks(tmp_path, monkeypatch):
    video = tmp_path / "picture.mp4"
    audio = tmp_path / "audio.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:size=160x90:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac", str(audio)],
        check=True,
    )
    payload = {VIDEO["url"]: video.read_bytes(), AUDIO["url"]: audio.read_bytes()}

    def info(self, url, **kwargs):
        assert url == "https://www.youtube.com/watch?v=" + ID
        assert kwargs == dict(download=False, ie_key="Youtube")
        return INFO

    def respond(self, request):
        data = payload[request.url]
        return Response(io.BytesIO(data), request.url, {"Content-Length": str(len(data))})

    def receive(folder, video, height, s, check, stage):
        stage("downloading")
        youtube.download(video, s.max_seconds, s.upload_mib << 20, s.reserve_mib << 20, height, folder)

    monkeypatch.setattr(YoutubeDL, "extract_info", info)
    monkeypatch.setattr(YoutubeDL, "urlopen", respond)
    monkeypatch.setattr(downloads, "receive", receive)


def test_receive_and_clear(client, tracks):
    c, db = client
    id = c.post(PATH, json=BODY).json()["id"]
    url = PATH + "/" + id
    wait(c, "completed")
    assert c.post(url + "/cancel").status_code == 409
    assert c.post(PATH, json=BODY).status_code == 409
    response = c.get(url + "/file")
    assert response.content[4:8] == b"ftyp"
    assert "attachment" in response.headers["content-disposition"]
    assert c.delete(url).json() == {"state": "idle"}
    assert c.get(url + "/file").status_code == 404
    assert not list((db.root / "youtube-cache").iterdir())
    assert c.get("/api/v1/jobs").json() == []


def test_download_browser(tmp_path, tracks):
    chromium = os.getenv("STUDIO_CHROMIUM")
    if not chromium:
        pytest.skip("Set STUDIO_CHROMIUM")
    s = Settings(data=tmp_path / "data", reserve_mib=1, model=tmp_path / "missing", whisper="missing")
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        app = create_app(s, port)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=chromium)
                page = browser.new_page()
                page.route(
                    "**/*",
                    lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort(),
                )
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base)
                loc = page.locator
                loc("#videos").click()
                loc("#videoLink").fill("https://example.org/other")
                loc("#permitted").check()
                loc("#startVideo").click()
                expect(loc("#videoHelp")).to_contain_text("без плейлиста")
                loc("#videoLink").fill(LINK)
                expect(loc("#permitted")).not_to_be_checked()
                loc("#permitted").check()
                shots = os.getenv("STUDIO_TEST_SHOTS")
                if shots:
                    page.screenshot(path=str(Path(shots) / "video.png"))
                loc("#startVideo").click()
                expect(loc("#videoForm")).to_be_hidden()
                page.reload()
                loc("#videos").click()
                expect(loc("#saveVideo")).to_be_visible(timeout=15000)
                expect(loc("#savedMovie")).to_be_visible()
                expect(loc("#savedMovie")).to_have_js_property("videoWidth", 160)
                with page.expect_download() as get:
                    loc("#saveVideo").click()
                assert get.value.suggested_filename == "YouTube-" + ID + ".mp4"
                assert get.value.path().read_bytes()[4:8] == b"ftyp"
                page.set_viewport_size({"width": 320, "height": 640})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                assert loc("#videoDialog").evaluate("e=>e.scrollWidth<=e.clientWidth")
                if shots:
                    page.screenshot(path=str(Path(shots) / "ready.png"))
                loc("#clearVideo").click()
                loc("#accept").click()
                expect(loc("#videoForm")).to_be_visible()
                assert not errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=12)
            assert not thread.is_alive()
    assert not list((s.data / "youtube-cache").iterdir())


def test_offline_helper_stop(tmp_path, monkeypatch):
    """Use a pipe-only child in place of the network helper. No external traffic."""
    root = tmp_path / "test-module"
    (root / "studio").mkdir(parents=True)
    (root / "studio/youtube.py").write_text(
        "from pathlib import Path\nimport sys\nPath('receiving').touch()\nsys.stdin.buffer.read(1)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(downloads, "ROOT", root)
    data = tmp_path / "storage"
    data.mkdir()
    old = data / "youtube-cache" / ("session-" + "0" * 32)
    old.mkdir(parents=True)
    unrelated = old.parent / "keep"
    unrelated.mkdir()
    manager = downloads.Downloads(Settings(data=data, reserve_mib=1))
    assert not old.exists() and unrelated.exists()
    try:
        manager.start(LINK, 360)
        for _ in range(120):
            if manager.status()["state"] == "downloading":
                break
            time.sleep(0.03)
        assert manager.status()["state"] == "downloading"
    finally:
        manager.close()
    assert manager.status()["state"] == "cancelled"
    assert list(manager.root.iterdir()) == [unrelated]


def test_incomplete_media(tmp_path):
    s = Settings(data=tmp_path, reserve_mib=1)
    (tmp_path / "track0.mp4").write_bytes(b"incomplete")
    with pytest.raises(Failure, match="video_merge"):
        downloads.assemble(tmp_path, s, lambda: None, lambda stage: None)
