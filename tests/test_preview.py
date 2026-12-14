import subprocess
import threading

import pytest
from helpers import TestAdapter, upload
from studio.worker import process


def movie(tmp_path, ext):
    path = tmp_path / ("sample." + ext)
    codec = {"avi": "mpeg4", "mkv": "ffv1", "mp4": "mpeg4", "webm": "libvpx"}[ext]
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=8",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=1",
            "-shortest",
            "-c:v",
            codec,
            str(path),
        ],
        check=True,
    )
    return path.read_bytes()


@pytest.mark.parametrize("ext", ["mkv", "avi", "mp4", "webm"])
def test_compatibility_preview(client, tmp_path, ext):
    c, db = client
    source = movie(tmp_path, ext)
    id = upload(c, source, "sample." + ext).json()["id"]
    job = f"/api/v1/jobs/{id}"
    url = job + "/preview"
    assert c.post(url).status_code == 409
    process(db, db.claim(), threading.Event(), TestAdapter())
    assert c.post(job + "/picture").json() == {"picture": True}
    before = db.get(id)
    assert c.post(url, headers={"X-Studio-Token": "bad"}).status_code == 403
    assert c.get(url).status_code == 404
    assert c.post(url).is_success
    assert c.get(url, headers={"Range": "bytes=0-15"}).status_code == 206
    data = c.get(url).content
    assert b"V_VP8" in data and b"A_OPUS" in data
    assert db.get(id) == before and c.get(job + "/media").content == source
    assert c.delete(job).is_success and c.get(url).status_code == 404
    assert not list((db.root / "preview-cache").iterdir())


def test_audio_only_webm(client, tmp_path):
    c, db = client
    path = tmp_path / "voice.webm"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=1",
            "-c:a",
            "libopus",
            str(path),
        ],
        check=True,
    )
    id = upload(c, path.read_bytes(), "voice.webm").json()["id"]
    process(db, db.claim(), threading.Event(), TestAdapter())
    assert c.post(f"/api/v1/jobs/{id}/picture").json() == {"picture": False}
    assert not list((db.root / "preview-cache").iterdir())
