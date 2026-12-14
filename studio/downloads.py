"""One temporary video per service session. No access to transcription jobs."""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import psutil
from fastapi import HTTPException
from fastapi.responses import FileResponse

from .adapters import Cancelled, Failure, run_tool
from .config import ROOT
from .service import room
from .youtube import ERRORS

ACTIVE = {"checking", "downloading", "merging", "verifying", "cancelling"}


def youtube_id(url):
    def reject():
        raise HTTPException(422, "youtube_link")

    if not re.fullmatch(r"[!-~]{1,512}", url) or "\\" in url:
        reject()
    try:
        parsed = urlsplit(url)
        params = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=10)
    except ValueError:
        reject()
    host = parsed.netloc.lower()
    if (
        parsed.scheme != "https"
        or parsed.fragment
        or set(params) - {"v", "si", "t", "start", "feature"}
        or any(len(v) != 1 for v in params.values())
    ):
        reject()
    if host == "youtu.be" and "v" not in params:
        video = parsed.path[1:]
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com"} and parsed.path == "/watch":
        video = params.get("v", [""])[0]
    else:
        reject()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", video):
        reject()
    return video


def receive(folder, video, height, s, check, stage, *, audio_only=False):
    cap = s.upload_mib << 20
    args = [
        sys.executable,
        "-I",
        str(ROOT / "studio/youtube.py"),
        video,
        str(s.max_seconds),
        str(cap),
        str(s.reserve_mib << 20),
        str(height),
    ]
    if audio_only:
        args.append("audio")
    env = {**os.environ, "DENO_NO_UPDATE_CHECK": "1", "DENO_DIR": str(folder / "deno")}
    proc = subprocess.Popen(
        args,
        cwd=folder,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    receiving = False
    try:
        while proc.poll() is None:
            check()
            if not receiving and (folder / "receiving").exists():
                stage(
                    "downloading_muxed" if audio_only and (folder / "muxed").exists() else "downloading"
                )
                receiving = True
            # The native downloader renames .part to .mp4 while we poll.
            with contextlib.suppress(FileNotFoundError):
                if sum(p.stat().st_size for p in folder.glob("track*")) > cap:
                    raise Failure("upload_limit")
            time.sleep(0.15)
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(psutil.Error):
                for child in psutil.Process(proc.pid).children(recursive=True):
                    with contextlib.suppress(psutil.Error):
                        child.kill()
            proc.kill()
            proc.wait()
    if proc.returncode:
        raise Failure(ERRORS.get(proc.returncode, "youtube_failed"))


def assemble(folder, s, check, stage):
    tracks = [folder / "track0.mp4", folder / "track1.mp4"]
    separate = tracks[1].is_file()
    size = sum(f.stat().st_size for f in tracks if f.is_file())
    if not size or size > s.upload_mib << 20:
        raise Failure("upload_limit")
    output = folder / "video.mp4"
    if not room(s, size + 1048576):
        raise Failure("disk_reserve")
    stage("merging")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror"]
    for track in tracks[: 1 + int(separate)]:
        cmd.extend(["-protocol_whitelist", "file", "-format_whitelist", "mov", "-i", track])
    cmd.extend(
        [
            "-map",
            "0:v:0",
            "-map",
            f"{int(separate)}:a:0",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-c",
            "copy",
            output,
        ]
    )
    code, *_ = run_tool(cmd, folder, check, min(s.timeout_seconds, 300))
    if code:
        raise Failure("video_tools" if code == 126 else "video_merge")
    stage("verifying")
    check()
    if output.stat().st_size > s.upload_mib << 20:
        raise Failure("upload_limit")
    code, raw, *_ = run_tool(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "mov",
            "-show_entries",
            "stream=codec_type,codec_name,duration:format=duration",
            "-of",
            "json",
            output,
        ],
        folder,
        check,
        30,
    )
    if code:
        raise Failure("video_tools" if code == 126 else "video_merge")
    info = json.loads(raw)
    if {(x["codec_type"], x["codec_name"]) for x in info["streams"]} != {
        ("video", "h264"),
        ("audio", "aac"),
    }:
        raise Failure("video_merge")
    if not 0 < float(info["format"]["duration"]) <= s.max_seconds + 0.5:
        raise Failure("duration_limit")
    return output


class DownloadFile(FileResponse):
    def __init__(self, manager, path):
        self.manager = manager
        super().__init__(
            path,
            media_type="video/mp4",
            filename=f"YouTube-{manager.job['video']}.mp4",
            headers={"Content-Security-Policy": "sandbox; default-src 'none'"},
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with self.manager.lock:
                self.manager.readers -= 1


def session_cache(s, name):
    root = s.data / name
    if root.is_symlink() or root.is_junction():
        raise RuntimeError("unsafe video cache")
    root.mkdir(exist_ok=True, mode=0o700)
    for entry in root.iterdir():
        if (
            re.fullmatch(r"session-[0-9a-f]{32}", entry.name)
            and not entry.is_symlink()
            and not entry.is_junction()
            and entry.is_dir()
        ):
            shutil.rmtree(entry, ignore_errors=True)

    return root


class Downloads:
    def __init__(self, s):
        self.s = s
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.job = {}
        self.thread = None
        self.readers = 0
        self.root = session_cache(s, "youtube-cache")

    def status(self):
        with self.lock:
            return self.job.copy() or {"state": "idle"}

    def start(self, url, height):
        video = youtube_id(url)
        with self.lock:
            if self.job.get("state") in ACTIVE | {"completed"}:
                raise HTTPException(409, "video_busy")
            if not room(self.s):
                raise HTTPException(507, "disk_reserve")
            id = uuid.uuid4().hex
            self.job = dict(id=id, video=video, height=height, state="checking")
            self.cancel.clear()
            self.thread = threading.Thread(target=self.run, args=(id, video, height), name="video")
            self.thread.start()
            return self.job.copy()

    def run(self, id, video, height):
        deadline = time.monotonic() + min(3600, self.s.timeout_seconds)
        folder = self.root / ("session-" + id)

        def check():
            if self.cancel.is_set():
                raise Cancelled()
            if time.monotonic() > deadline:
                raise Failure("timeout")
            if not room(self.s):
                raise Failure("disk_reserve")

        def stage(value):
            with self.lock:
                check()
                self.job["state"] = value

        error = None
        try:
            folder.mkdir(mode=0o700)
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                work = Path(tmp)
                check()
                receive(work, video, height, self.s, check, stage)
                check()
                output = assemble(work, self.s, check, stage)
                output.rename(folder / "video.mp4")
            stage("completed")
            return
        except Cancelled:
            pass
        except Failure as exc:
            error = str(exc)
        except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
            error = "video_io"
        except Exception:
            error = "youtube_failed"
        shutil.rmtree(folder, ignore_errors=True)
        with self.lock:
            self.job.update(state="cancelled" if self.cancel.is_set() else "failed", error=error)

    def ready_path(self, id):
        if self.job.get("id") != id:
            raise HTTPException(404, "video_missing")
        if self.job["state"] != "completed":
            raise HTTPException(409, "video_busy")
        return self.root / ("session-" + id) / "video.mp4"

    def file(self, id):
        with self.lock:
            if self.readers >= 2:
                raise HTTPException(409, "video_busy")
            response = DownloadFile(self, self.ready_path(id))
            self.readers += 1
            return response

    def remove(self, id, *, cancel=False):
        with self.lock:
            if self.job.get("id") != id:
                raise HTTPException(404, "video_missing")
            if cancel != (self.job["state"] in ACTIVE):
                raise HTTPException(409, "video_busy")
            if cancel:
                self.cancel.set()
                self.job["state"] = "cancelling"
            else:
                if self.readers:
                    raise HTTPException(409, "video_busy")
                if self.job["state"] == "completed":
                    shutil.rmtree(self.ready_path(id).parent)
                self.job = {}
            return self.job.copy() or {"state": "idle"}

    def close(self):
        self.cancel.set()
        if self.thread:
            self.thread.join()
        if self.job.get("state") == "completed":
            shutil.rmtree(self.ready_path(self.job["id"]).parent, ignore_errors=True)
