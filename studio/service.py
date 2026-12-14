import asyncio
import contextlib
import hashlib
import json
import os
import re
import shutil
import time
import uuid

import portalocker
from fastapi import HTTPException
from sqlalchemy import text

from .config import FORMATS


def model_digest(path):
    # Size and timestamps alone can survive replacement by another model.
    if not path.is_file():
        return "missing"
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def room(s, extra=0):
    return shutil.disk_usage(s.data).free >= s.reserve_mib * 1048576 + extra


async def ingest(db, request, name, lang, track):
    s = db.s
    if (
        not re.fullmatch(r"[^/\\:\x00-\x1f\x7f]{1,200}", name)
        or name.rsplit(".", 1)[-1].lower() not in FORMATS
        or "." not in name
    ):
        raise HTTPException(422, "invalid_name_or_extension")
    cap = s.upload_mib * 1048576
    length = request.headers.get("content-length")
    if length and (not length.isdecimal() or int(length) > cap):
        raise HTTPException(413, "upload_limit")
    id = uuid.uuid4().hex
    part = db.files / (id + ".part")
    final = db.path(id)
    ready = False
    try:
        with db.lock("upload"):
            try:
                sha = hashlib.sha256()
                size = 0
                async with asyncio.timeout(600):
                    with part.open("xb") as stream:
                        async for chunk in request.stream():
                            size += len(chunk)
                            if size > cap:
                                raise HTTPException(413, "upload_limit")
                            if not room(s, len(chunk)):
                                raise HTTPException(507, "disk_reserve")
                            stream.write(chunk)
                            sha.update(chunk)
                        stream.flush()
                        os.fsync(stream.fileno())
                if not size:
                    raise HTTPException(422, "empty_file")
                try:
                    model_sha = await asyncio.to_thread(model_digest, s.model)
                except OSError as exc:
                    raise HTTPException(503, "engine_or_model_missing") from exc
                result = register(db, part, id, name, lang, track, size, sha.hexdigest(), model_sha)
                ready = True
                return result
            finally:
                part.unlink(missing_ok=True)
                if not ready:
                    final.unlink(missing_ok=True)
    except portalocker.exceptions.LockException as exc:
        raise HTTPException(429, "upload_busy") from exc
    except TimeoutError as exc:
        raise HTTPException(408, "upload_timeout") from exc


def register(db, part, id, name, lang, track, size, digest, model_sha):
    """Caller holds the upload lock. Move a complete local source into the existing queue."""
    s = db.s
    final = db.path(id)
    identity = [
        digest,
        lang,
        track,
        FORMATS[name.rsplit(".", 1)[1].lower()],
        str(s.model),
        s.backend,
        s.gpu,
        s.cpu_fallback,
    ]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    fingerprint = f"v2:{model_sha}:{key}"
    existing = db.one("SELECT id FROM jobs WHERE fingerprint=:fp", fp=fingerprint)
    if existing:
        return {"id": existing["id"], "duplicate": True}
    if db.one("SELECT count(*) AS n FROM jobs")["n"] >= s.max_jobs:
        raise HTTPException(429, "history_limit")
    part.replace(final)
    try:
        with db.engine.begin() as cx:
            cx.execute(
                text("""INSERT INTO jobs(id,fingerprint,name,lang,track,bytes,state,created,updated)
                VALUES(:id,:fp,:name,:lang,:track,:size,'queued',:now,:now)"""),
                dict(
                    id=id,
                    fp=fingerprint,
                    name=name,
                    lang=lang,
                    track=track,
                    size=size,
                    now=time.time(),
                ),
            )
    except BaseException:
        final.unlink(missing_ok=True)
        raise
    return {"id": id, "duplicate": False}


def remove_finished(db, id):
    try:
        with db.lock("upload"):
            count = db.change(
                "DELETE FROM jobs WHERE id=:id AND state IN ('completed','failed','cancelled','interrupted')",
                id=id,
            )
            if not count:
                raise HTTPException(409, "state_conflict")
            # A Windows player may hold the original open until its stream closes.
            with contextlib.suppress(PermissionError):
                db.path(id).unlink(missing_ok=True)
    except portalocker.exceptions.LockException as exc:
        raise HTTPException(429, "upload_busy") from exc


def housekeeping(db):
    # The upload lock covers the filesystem rename and insertion in SQLite.
    try:
        with db.lock("upload"):
            cutoff = time.time() - 86400 * db.s.retention_days
            db.change(
                """DELETE FROM jobs WHERE ended<:cut
                   AND NOT EXISTS(SELECT 1 FROM notes WHERE notes.id=jobs.id AND (notes.state IN ('queued','generating') OR notes.saved_at>=:cut))
                   AND NOT EXISTS(SELECT 1 FROM tracks WHERE tracks.id=jobs.id AND (tracks.state IN ('queued','generating') OR tracks.saved_at>=:cut))
                   AND (revision=0 OR updated<:cut)
                   AND state IN ('completed','failed','cancelled','interrupted')""",
                cut=cutoff,
            )
            for path in db.files.iterdir():
                if re.fullmatch(r"[0-9a-f]{32}\.part", path.name) or (
                    re.fullmatch(r"[0-9a-f]{32}\.src", path.name)
                    and not db.one("SELECT id FROM jobs WHERE id=:id", id=path.stem)
                ):
                    with contextlib.suppress(PermissionError):
                        path.unlink(missing_ok=True)
    except portalocker.exceptions.LockException:
        pass
