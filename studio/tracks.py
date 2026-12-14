"""Store translated text only. Cue times always come from the saved source revision."""

import time
import tempfile
import logging
import json
from pathlib import Path

from fastapi import HTTPException

from . import translate
from .service import room
from .adapters import Failure, Cancelled, Interrupted


def request(db, id, revision, model, target):
    accepted = db.one(
        """INSERT INTO tracks(id,state,requested,revision,model,target)
      SELECT id,'queued',:now,revision,:model,:target FROM jobs
      WHERE id=:id AND revision=:rev AND state='completed'
      ON CONFLICT(id) DO UPDATE SET state='queued',requested=:now,revision=:rev,model=:model,target=:target,
        cancel=0,error=NULL,done=0,total=0
      WHERE tracks.state NOT IN ('queued','generating') RETURNING id""",
        now=time.time(),
        id=id,
        rev=revision,
        model=model,
        target=target,
    )
    if not accepted:
        raise HTTPException(409, "tracks_conflict")


def cancel(db, id):
    if not db.change(
        """UPDATE tracks SET cancel=1,
        state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END
        WHERE id=:id AND state IN ('queued','generating')""",
        id=id,
    ):
        raise HTTPException(409, "tracks_conflict")


def waiting(db):
    return db.one("SELECT id FROM tracks WHERE state='queued' LIMIT 1")


def claim(db):
    return db.one("""UPDATE tracks SET state='generating'
       WHERE id=(SELECT id FROM tracks WHERE state='queued' ORDER BY requested,id LIMIT 1)
       AND state='queued' RETURNING id,revision,model,target""")


def recover(db):
    db.change("""UPDATE tracks SET state=CASE WHEN cancel=1 THEN 'cancelled' ELSE 'interrupted' END
        WHERE state='generating'""")


def finish(db, id, state, error=None, lines=None):
    if state == "completed":
        if not lines:
            raise Failure("tracks_empty")
        if db.change(
            """UPDATE tracks SET state='completed',lines=:body,saved_revision=revision,
           saved_model=model,saved_target=target,saved_at=:now,done=total WHERE id=:id AND state='generating'
           AND cancel=0 AND EXISTS(SELECT 1 FROM jobs j WHERE j.id=tracks.id
           AND j.revision=tracks.revision AND j.state='completed')""",
            id=id,
            body=lines,
            now=time.time(),
        ):
            return
        state, error = "failed", "tracks_changed"
    db.change(
        """UPDATE tracks SET state=CASE WHEN cancel=1 THEN 'cancelled' ELSE :state END,
       error=CASE WHEN cancel=1 THEN NULL ELSE :error END
       WHERE id=:id AND state='generating'""",
        id=id,
        state=state,
        error=error,
    )


def generate(db, item, stop):
    id = item["id"]
    s = db.s
    deadline = time.monotonic() + s.timeout_seconds
    logger = logging.getLogger("studio.worker")

    def check():
        if stop.is_set():
            raise Interrupted()
        state = db.one(
            """SELECT n.cancel,j.revision FROM tracks n JOIN jobs j ON j.id=n.id
            WHERE n.id=:id AND n.state='generating'""",
            id=id,
        )
        if not state or state["cancel"]:
            raise Cancelled()
        if state["revision"] != item["revision"]:
            raise Failure("tracks_changed")
        if time.monotonic() > deadline:
            raise Failure("timeout")
        if not room(s):
            raise Failure("disk_reserve")

    error = None
    lines = None
    try:
        check()
        source = db.get(id)
        if not source or source["revision"] != item["revision"]:
            raise Failure("tracks_changed")
        segments = json.loads(source["result"])["segments"]
        groups = list(translate.batches(segments))
        if not groups:
            raise Failure("tracks_empty")
        if len(groups) > 1024:
            raise Failure("tracks_limit")
        work = db.root / "work"
        work.mkdir(exist_ok=True)
        result = [""] * len(segments)
        with tempfile.TemporaryDirectory(prefix=id + "-", dir=work) as tmp:
            for n, group in enumerate(groups):
                check()
                db.change(
                    "UPDATE tracks SET done=:n,total=:total WHERE id=:id", id=id, n=n, total=len(groups)
                )
                values = translate.translate(
                    s,
                    item["model"],
                    item["target"],
                    group,
                    Path(tmp),
                    check,
                    deadline - time.monotonic(),
                )
                for (i, _), value in zip(group, values, strict=True):
                    result[i] = (result[i] + " " + value).strip()
        check()
        lines = json.dumps(result, ensure_ascii=False)
        state = "completed"
    except Cancelled:
        state = "cancelled"
    except Interrupted:
        state = "interrupted"
    except Exception as exc:
        state = "failed"
        error = str(exc) if isinstance(exc, Failure) else "notes_engine"
    finish(db, id, state, error, lines)
    logger.info(
        json.dumps(
            {
                "time": time.time(),
                "job_id": id,
                "stage": "tracks",
                "seconds": round(time.monotonic() - deadline + s.timeout_seconds, 2),
            }
        )
    )
