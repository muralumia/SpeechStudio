"""Bounded, session-only compatibility copy for non-native playback."""

import asyncio
import shutil
import threading
import uuid

from contextlib import contextmanager

from fastapi import HTTPException
from fastapi.responses import FileResponse

from .adapters import Failure, media_options, run_tool
from .downloads import session_cache
from .service import room


class Previews:
    def __init__(self, db):
        self.db = db
        self.root = session_cache(db.s, "preview-cache")
        self.lock = threading.Lock()
        self.ready = None
        self.folder = None
        self.abort = threading.Event()
        self.active = None

    @contextmanager
    def scan_folder(self):
        folder = self.root / ("session-" + uuid.uuid4().hex)
        folder.mkdir(mode=0o700)
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def has_picture(self, job):
        # A WebM received from an audio-only import needs no conversion.
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, "preview_busy")
        try:
            with self.scan_folder() as folder:
                args = [
                    "ffprobe",
                    *media_options(job["name"]),
                    "-select_streams",
                    "V:0",
                    "-show_entries",
                    "stream=index",
                    "-of",
                    "csv=p=0",
                    self.db.path(job["id"]),
                ]
                code, data, *_ = run_tool(args, folder, lambda: None, 45)
                return {"picture": not code and bool(data.strip())}
        except (Failure, OSError) as exc:
            raise HTTPException(422, "preview_failed") from exc
        finally:
            self.lock.release()

    def discard(self, id=None):
        if id is None or id == self.active:
            self.abort.set()
        if id is not None and id not in (self.ready, self.active):
            return
        with self.lock:
            if id is None or id == self.ready:
                if self.folder:
                    shutil.rmtree(self.folder, ignore_errors=True)
                self.ready = self.folder = None

    async def prepare(self, job, request):
        cancel = threading.Event()
        task = asyncio.create_task(asyncio.to_thread(self.convert, job, cancel))
        try:
            while not task.done():
                await asyncio.wait([task], timeout=0.3)
                if await request.is_disconnected():
                    cancel.set()
            return await task
        finally:
            cancel.set()

    def convert(self, job, cancel):
        id, s = job["id"], self.db.s
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, "preview_busy")

        def check():
            if cancel.is_set():
                raise Failure("preview_cancelled")
            if not room(s, 4 * 1048576):
                raise Failure("disk_reserve")
            if output.exists() and output.stat().st_size > limit:
                raise Failure("preview_size")

        try:
            if self.ready == id:
                return {"ready": True}
            self.abort = cancel
            self.active = id
            self.ready = None
            if self.folder:
                shutil.rmtree(self.folder)
            self.folder = self.root / ("session-" + uuid.uuid4().hex)
            self.folder.mkdir(mode=0o700)
            output = self.folder / "preview.webm"
            limit = s.upload_mib * 1048576
            check()
            # Upper-case V excludes album art. Match the original audio track chosen for Whisper.
            argv = [
                "ffmpeg",
                "-nostdin",
                "-xerror",
                *media_options(job["name"]),
                "-threads",
                "2",
                "-i",
                self.db.path(id),
                "-map",
                "0:V:0?",
                "-map",
                f"0:a:{job['track']}",
                "-sn",
                "-dn",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-vf",
                "scale=w='min(1280,iw)':h='min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                "-c:v",
                "libvpx",
                "-deadline",
                "realtime",
                "-cpu-used",
                "6",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-b:v",
                "800k",
                "-c:a",
                "libopus",
                "-ac",
                "2",
                "-b:a",
                "80k",
                "-t",
                str(s.max_seconds + 1),
                "-fs",
                str(limit + 1),
                output,
            ]
            code, *_ = run_tool(argv, self.folder, check, s.timeout_seconds)
            check()
            if code or not output.is_file() or not self.db.get(id):
                raise Failure("preview_failed")
            self.ready = id
            return {"ready": True}
        except (OSError, Failure) as exc:
            detail = str(exc) if isinstance(exc, Failure) else "preview_failed"
            raise HTTPException(422, detail) from exc
        finally:
            self.active = None
            if not self.ready and self.folder:
                shutil.rmtree(self.folder, ignore_errors=True)
                self.folder = None
            self.lock.release()

    def file(self, id):
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, "preview_busy")
        try:
            if self.ready != id or not self.folder:
                raise HTTPException(404, "preview_missing")
            path = self.folder / "preview.webm"
        finally:
            self.lock.release()
        return FileResponse(
            path,
            media_type="video/webm",
            headers={"Content-Security-Policy": "sandbox; default-src 'none'"},
        )
