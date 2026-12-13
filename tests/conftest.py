import subprocess

import pytest
from fastapi.testclient import TestClient

from studio.api import create_app
from studio.config import Settings

BASE = "http://127.0.0.1:8765"


@pytest.fixture
def media(tmp_path):
    path = tmp_path / "sample.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=480:duration=0.3",
            "-ar",
            "44100",
            str(path),
        ],
        check=True,
    )
    return path.read_bytes()


@pytest.fixture
def client(tmp_path):
    s = Settings(data=tmp_path / "data", model=tmp_path / "test.bin", reserve_mib=1, upload_mib=1)
    app = create_app(s)
    with TestClient(app, base_url=BASE, client=("127.0.0.1", 50001)) as c:
        c.headers["X-Studio-Token"] = c.get("/api/v1/session").json()["token"]
        yield c, app.state.db
