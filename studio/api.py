import json
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import psutil
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from . import notes, lesson, tracks
from .adapters import Failure
from .config import ROOT, Language, settings
from .downloads import Downloads
from .export import MIME, export
from .link_import import LinkImports
from .preview import Previews
from .service import ingest, remove_finished
from .store import Store


class VideoRequest(BaseModel, extra="forbid"):
    url: str = Field(min_length=1, max_length=512)
    height: Literal[360, 720] = 720
    permitted: Literal[True]


class LinkRequest(BaseModel, extra="forbid"):
    url: str = Field(min_length=1, max_length=512)
    lang: Language = "auto"
    permitted: Literal[True]


class NoteEdit(BaseModel, extra="forbid"):
    saved_at: float = Field(gt=0, allow_inf_nan=False)
    markdown: str = Field(min_length=1, max_length=1000000)


class Edit(BaseModel):
    revision: int = Field(ge=0)
    texts: list[Annotated[str, StringConstraints(max_length=16000)]] = Field(max_length=24000)


def create_app(s=None, port=8765, expected_worker=None):
    s = s or settings()
    token = secrets.token_urlsafe(32)

    @asynccontextmanager
    async def lifespan(app):
        app.state.db = Store(s)
        try:
            app.state.previews = Previews(app.state.db)
            app.state.downloads = Downloads(s)
            app.state.links = LinkImports(app.state.db)
            try:
                yield
            finally:
                app.state.previews.discard()
                app.state.links.close()
                app.state.downloads.close()
        finally:
            app.state.db.close()

    app = FastAPI(
        title="Расшифровка",
        version="1.7.1",
        openapi_url="/api/v1/openapi.json",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    def db():
        return app.state.db

    def row(id):
        if not re.fullmatch("[a-f0-9]{32}", id):
            raise HTTPException(404, "job_missing")
        job = db().get(id)
        if not job:
            raise HTTPException(404, "job_missing")
        return job

    def status():
        try:
            beat = json.loads((s.data / "worker.json").read_text("utf-8"))
            alive = 0 <= time.time() - beat["time"] < 8 and beat.get("instance") == expected_worker
        except (OSError, ValueError, KeyError):
            alive = False
        return dict(
            worker=alive,
            whisper=bool(shutil.which(s.whisper)),
            model=s.model.is_file(),
            ffmpeg=bool(shutil.which("ffmpeg")),
            ffprobe=bool(shutil.which("ffprobe")),
        )

    @app.middleware("http")
    async def local_only(request, call_next):
        if not request.client or request.client.host not in ("127.0.0.1", "::1"):
            return Response(status_code=403)
        host = request.headers.get("host", "")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return Response(status_code=403)
        origin = request.headers.get("origin")
        if (origin and origin != "http://" + host) or request.headers.get(
            "sec-fetch-site"
        ) == "cross-site":
            return Response(status_code=403)
        if request.method not in ("GET", "HEAD"):
            if not secrets.compare_digest(
                request.headers.get("x-studio-token", "").encode(), token.encode()
            ):
                return Response(status_code=403)
            if request.method == "POST" and request.url.path.rstrip("/") in {
                "/api/v1/video",
                "/api/v1/youtube",
            }:
                length = request.headers.get("content-length", "")
                if (
                    not length.isdecimal()
                    or int(length) > 4096
                    or "transfer-encoding" in request.headers
                ):
                    return Response(status_code=413)
                if request.headers.get("content-type", "").split(";")[0] != "application/json":
                    return Response(status_code=415)
            if request.method == "PUT":
                raw = request.headers.get("content-length", "")
                if not raw.isdecimal() or int(raw) > 2_097_152 or "transfer-encoding" in request.headers:
                    return Response(status_code=413)
        response = await call_next(request)
        existing_csp = response.headers.get("Content-Security-Policy")
        response.headers.update(
            {
                "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "Cross-Origin-Resource-Policy": "same-origin",
            }
        )
        if existing_csp:
            response.headers["Content-Security-Policy"] = existing_csp
        return response

    @app.get("/api/v1/session")
    def session():
        return {"token": token}

    @app.get("/api/v1/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/v1/ready")
    def ready():
        checks = status()
        return JSONResponse(
            checks, status_code=200 if all(checks.values()) else 503, headers={"X-SpeechStudio": "local"}
        )

    @app.get("/api/v1/system")
    def system():
        return {
            **status(),
            "version": app.version,
            "backend": s.backend,
            "gpu": s.gpu,
            "model_name": s.model.name,
            "threads": s.threads,
            "parallel": s.parallel,
            "cpu_fallback": s.cpu_fallback,
            "upload_mib": s.upload_mib,
            "retention_days": s.retention_days,
            "free_gib": round(shutil.disk_usage(s.data).free / 2**30, 1),
            "ram_available_gib": round(psutil.virtual_memory().available / 2**30, 1),
        }

    @app.get("/api/v1/youtube")
    def link_status():
        return app.state.links.status()

    @app.post("/api/v1/youtube", status_code=202)
    def import_youtube(body: LinkRequest):
        return app.state.links.start(body.url, body.lang)

    @app.post("/api/v1/youtube/{id}/cancel")
    def cancel_link(id: str):
        return app.state.links.cancel(id)

    @app.get("/api/v1/video")
    def video_status():
        return app.state.downloads.status()

    @app.post("/api/v1/video", status_code=202)
    def download_video(body: VideoRequest):
        return app.state.downloads.start(body.url, body.height)

    @app.post("/api/v1/video/{id}/cancel")
    def cancel_video(id: str):
        return app.state.downloads.remove(id, cancel=True)

    @app.delete("/api/v1/video/{id}")
    def clear_video(id: str):
        return app.state.downloads.remove(id)

    @app.get("/api/v1/video/{id}/file", response_class=FileResponse)
    def video_file(id: str):
        return app.state.downloads.file(id)

    @app.get("/api/v1/jobs")
    def jobs(
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=200),
        q: str = Query("", max_length=200),
        group: Literal["all", "active", "done", "other"] = "all",
    ):
        return db().history(offset, limit, q, group)

    @app.post(
        "/api/v1/jobs",
        status_code=202,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            }
        },
    )
    async def upload(
        request: Request,
        name: str = Query(max_length=200),
        lang: Language = "auto",
        track: int = Query(0, ge=0, le=63),
    ):
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "binary_required")
        return await ingest(db(), request, name, lang, track)

    @app.get("/api/v1/jobs/{id}")
    def detail(id: str):
        job = row(id)
        job.pop("fingerprint")
        job["result"] = json.loads(job["result"]) if job["result"] else None
        return job

    @app.delete("/api/v1/jobs/{id}")
    def delete(id: str):
        row(id)
        remove_finished(db(), id)
        app.state.previews.discard(id)
        return {"deleted": True}

    @app.post("/api/v1/jobs/{id}/cancel")
    def cancel(id: str):
        row(id)
        if not db().cancel(id):
            raise HTTPException(409, "state_conflict")
        return {"accepted": True}

    @app.post("/api/v1/jobs/{id}/retry")
    def retry(id: str):
        row(id)
        if not db().retry(id):
            raise HTTPException(409, "state_conflict")
        return {"queued": True}

    @app.put("/api/v1/jobs/{id}/transcript")
    def edit(id: str, body: Edit):
        job = row(id)
        if job["state"] != "completed":
            raise HTTPException(409, "state_conflict")
        result = json.loads(job["result"])
        if len(body.texts) != len(result["segments"]) or any(
            re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", v) for v in body.texts
        ):
            raise HTTPException(422, "invalid_text")
        for seg, v in zip(result["segments"], body.texts, strict=True):
            seg["text"] = v
        if not db().change(
            "UPDATE jobs SET result=:r,revision=revision+1,updated=:now WHERE id=:id AND revision=:rev AND state='completed'",
            id=id,
            r=json.dumps(result, ensure_ascii=False),
            now=time.time(),
            rev=body.revision,
        ):
            raise HTTPException(409, "edit_conflict")
        return {"revision": body.revision + 1}

    @app.get("/api/v1/jobs/{id}/export/{fmt}")
    def download(id: str, fmt: Literal["txt", "md", "srt", "vtt", "json", "docx"], times: bool = True):
        job = row(id)
        if job["state"] != "completed":
            raise HTTPException(409, "state_conflict")
        return Response(
            export(json.loads(job["result"]), fmt, times),
            media_type=MIME[fmt],
            headers={"Content-Disposition": f'attachment; filename="transcript-{id[:8]}.{fmt}"'},
        )

    def track_data(id):
        job = row(id)
        info = db().one("SELECT * FROM tracks WHERE id=:id", id=id) or {"state": "idle"}
        info["stale"] = bool(info.get("lines") and info.get("saved_revision") != job["revision"])
        info["lines"] = json.loads(info["lines"]) if info.get("lines") and not info["stale"] else None
        return job, info

    @app.get("/api/v1/jobs/{id}/track")
    def get_track(id: str):
        _, info = track_data(id)
        info["default"] = s.note_default
        info["available"] = [
            key for key, path in s.note_models.items() if path.is_file() and shutil.which(s.llama)
        ]
        return info

    @app.post("/api/v1/jobs/{id}/track", status_code=202)
    def start_track(
        id: str,
        target: Literal["en", "ru"],
        revision: int = Query(ge=0),
        model: Literal["4B", "9B"] | None = None,
    ):
        row(id)
        size = model or s.note_default
        try:
            lesson.paths(s, size)
        except Failure as exc:
            raise HTTPException(503, "notes_missing") from exc
        tracks.request(db(), id, revision, size, target)
        return {"accepted": True}

    @app.post("/api/v1/jobs/{id}/track/cancel")
    def cancel_track(id: str):
        row(id)
        tracks.cancel(db(), id)
        return {"accepted": True}

    @app.get("/api/v1/jobs/{id}/track/{fmt}")
    def export_track(id: str, fmt: Literal["srt", "vtt"], revision: int = Query(ge=0)):
        job, info = track_data(id)
        if not info["lines"] or info["saved_revision"] != revision:
            raise HTTPException(409, "tracks_changed")
        result = json.loads(job["result"])
        for seg, line in zip(result["segments"], info["lines"], strict=True):
            seg["text"] = line
        name = f"subtitles-{id[:8]}-{info['saved_target']}.{fmt}"
        return Response(
            export(result, fmt, True),
            media_type=MIME[fmt],
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/api/v1/jobs/{id}/notes")
    def note_status(id: str):
        job = row(id)
        info = db().one("SELECT * FROM notes WHERE id=:id", id=id) or {"state": "idle"}
        info["stale"] = bool(info.get("markdown") and info.get("saved_revision") != job["revision"])
        info["default"] = s.note_default
        info["available"] = [
            key for key, path in s.note_models.items() if path.is_file() and shutil.which(s.llama)
        ]
        info["backend"] = s.backend
        return info

    @app.post("/api/v1/jobs/{id}/notes", status_code=202)
    def start_note(id: str, revision: int = Query(ge=0), model: Literal["4B", "9B"] | None = None):
        job = row(id)
        if job["state"] != "completed" or job["revision"] != revision:
            raise HTTPException(409, "notes_conflict")
        size = model or s.note_default
        try:
            lesson.paths(s, size)
        except Failure as exc:
            raise HTTPException(503, "notes_missing") from exc
        notes.request_notes(db(), id, revision, size)
        return {"accepted": True}

    @app.post("/api/v1/jobs/{id}/notes/cancel")
    def cancel_note(id: str):
        row(id)
        notes.cancel_notes(db(), id)
        return {"accepted": True}

    @app.put("/api/v1/jobs/{id}/notes")
    def edit_note(id: str, body: NoteEdit):
        row(id)
        if not body.markdown.strip() or re.search(
            r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", body.markdown
        ):
            raise HTTPException(422, "invalid_text")
        if not db().change(
            """UPDATE notes SET markdown=:md,saved_at=:now WHERE id=:id
            AND saved_at=:was AND state NOT IN ('queued','generating')""",
            id=id,
            md=body.markdown,
            now=time.time(),
            was=body.saved_at,
        ):
            raise HTTPException(409, "notes_conflict")
        return {"saved": True}

    @app.get("/api/v1/jobs/{id}/notes.md")
    def download_note(id: str):
        row(id)
        result = db().one("SELECT markdown,saved_revision FROM notes WHERE id=:id", id=id)
        if not result or not result["markdown"]:
            raise HTTPException(404, "notes_empty")
        filename = f"notes-{id[:8]}-r{result['saved_revision']}.md"
        return Response(
            result["markdown"],
            media_type=MIME["md"],
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.post("/api/v1/jobs/{id}/picture")
    def has_picture(id: str):
        job = row(id)
        if job["state"] != "completed":
            raise HTTPException(409, "state_conflict")
        return app.state.previews.has_picture(job)

    @app.post("/api/v1/jobs/{id}/preview")
    async def prepare_preview(id: str, request: Request):
        job = row(id)
        if job["state"] != "completed":
            raise HTTPException(409, "state_conflict")
        return await app.state.previews.prepare(job, request)

    @app.get("/api/v1/jobs/{id}/preview")
    def preview(id: str):
        row(id)
        return app.state.previews.file(id)

    @app.get("/api/v1/jobs/{id}/media")
    def media(id: str):
        job = row(id)
        if job["state"] != "completed":
            raise HTTPException(409, "state_conflict")
        ext = job["name"].rsplit(".", 1)[1].lower()
        types = {
            "mp4": "video/mp4",
            "mov": "video/quicktime",
            "webm": "video/webm",
            "mp3": "audio/mpeg",
            "wav": "audio/wav",
            "flac": "audio/flac",
            "ogg": "audio/ogg",
            "m4a": "audio/mp4",
            "avi": "video/x-msvideo",
            "mkv": "video/x-matroska",
        }
        return FileResponse(
            db().path(id),
            media_type=types[ext],
            headers={"Content-Security-Policy": "sandbox; default-src 'none'"},
        )

    app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="web")
    return app
