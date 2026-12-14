"""Session-scoped YouTube import, followed by a normal durable transcription job."""

import hashlib
import shutil
import threading
import time
import uuid

import portalocker
from fastapi import HTTPException

from . import downloads
from .adapters import Cancelled, Failure, probe, run_tool
from .service import model_digest, register, room


def audio_file(s, folder, check):
    """Copy just the selected audio stream. Never give a network URL to FFmpeg."""
    webm = (folder / "track0.webm").is_file()
    source = folder / ("track0.webm" if webm else "track0.mp4")
    size = source.stat().st_size
    if not 0 < size <= s.upload_mib << 20:
        raise Failure("upload_limit")
    if not room(s, size + 65536):
        raise Failure("disk_reserve")
    output = folder / ("audio.webm" if webm else "audio.m4a")
    code, *_ = run_tool(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "matroska" if webm else "mov",
            "-i",
            source,
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-c:a",
            "copy",
            "-fflags",
            "+bitexact",
            output,
        ],
        folder,
        check,
        min(300, s.timeout_seconds),
    )
    if code:
        raise Failure("ffmpeg_unavailable" if code == 126 else "youtube_audio")
    if not 0 < output.stat().st_size <= s.upload_mib << 20:
        raise Failure("upload_limit")
    probe(s, {"name": output.name, "track": 0}, output, folder, check)
    return output


class LinkImports:
    def __init__(self, db):
        self.db = db
        self.s = db.s
        self.root = downloads.session_cache(self.s, "youtube-audio")
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        self.item = {"state": "idle"}

    def status(self):
        with self.lock:
            snapshot = self.item.copy()
        if snapshot.get("job_id"):
            job = self.db.one("SELECT state,cancel,error FROM jobs WHERE id=:id", id=snapshot["job_id"])
            if not job:
                return {"state": "idle"}
            snapshot.update(state=job["state"], error=job["error"], cancel=bool(job["cancel"]))
        return snapshot

    def start(self, url, lang):
        video = downloads.youtube_id(url)
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise HTTPException(409, "link_busy")
            if not self.s.model.is_file() or not shutil.which(self.s.whisper):
                raise HTTPException(503, "engine_or_model_missing")
            if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
                raise HTTPException(503, "video_tools")
            if not room(self.s):
                raise HTTPException(507, "disk_reserve")
            self.stop.clear()
            self.item = dict(id=uuid.uuid4().hex, state="checking", video=video, lang=lang)
            self.thread = threading.Thread(
                target=self.run, args=(self.item["id"], video, lang), name="youtube-audio"
            )
            self.thread.start()
            return self.item.copy()

    def cancel(self, id):
        with self.lock:
            if self.item.get("id") != id:
                raise HTTPException(404, "link_missing")
            # Never cancel an earlier task just because its bytes were reused.
            if self.item.get("job_id"):
                if self.item["duplicate"] or not self.db.cancel(self.item["job_id"]):
                    raise HTTPException(409, "state_conflict")
            elif self.item["state"] in ("failed", "cancelled"):
                raise HTTPException(409, "state_conflict")
            else:
                self.stop.set()
                self.item["state"] = "cancelling"
        return self.status()

    def run(self, id, video, lang):
        s = self.s
        folder = self.root / ("session-" + id)
        deadline = time.monotonic() + min(s.timeout_seconds, 3600)

        def check():
            if self.stop.is_set():
                raise Cancelled()
            if time.monotonic() > deadline:
                raise Failure("timeout")
            if not room(s):
                raise Failure("disk_reserve")

        def stage(state):
            with self.lock:
                check()
                self.item["state"] = state

        error = None
        try:
            folder.mkdir(mode=0o700)
            check()
            downloads.receive(folder, video, 360, s, check, stage, audio_only=True)
            stage("preparing_audio")
            audio = audio_file(s, folder, check)
            stage("registering")
            with audio.open("rb") as fh:
                sha = hashlib.file_digest(fh, "sha256").hexdigest()
            check()
            model = model_digest(s.model)
            if model == "missing":
                raise Failure("engine_or_model_missing")
            # Local uploads and housekeeping use the same lock. Wait without
            # holding the cancellation lock or blocking normal API requests.
            while True:
                check()
                try:
                    with self.db.lock("upload"), self.lock:
                        check()
                        result = register(
                            self.db,
                            audio,
                            uuid.uuid4().hex,
                            f"YouTube-{video}{audio.suffix}",
                            lang,
                            0,
                            audio.stat().st_size,
                            sha,
                            model,
                        )
                        self.item.update(
                            job_id=result["id"],
                            duplicate=result["duplicate"],
                            audio_only=not (folder / "muxed").exists(),
                            state="queued",
                        )
                        return
                except portalocker.exceptions.LockException:
                    self.stop.wait(0.15)
        except Cancelled:
            pass
        except Failure as exc:
            error = str(exc)
        except HTTPException as exc:
            error = exc.detail
        except OSError:
            error = "video_io"
        except Exception:
            error = "youtube_failed"
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        with self.lock:
            self.item.update(state="cancelled" if self.stop.is_set() else "failed", error=error)

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()
