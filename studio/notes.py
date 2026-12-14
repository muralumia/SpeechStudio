"""Notes are separate from the transcript and refer to its saved revision."""

import time

from fastapi import HTTPException

from .adapters import Failure


def request_notes(db, id, revision, model):
    accepted = db.one(
        """INSERT INTO notes(id,state,requested,revision,model)
      SELECT id,'queued',:now,revision,:model FROM jobs
      WHERE id=:id AND revision=:rev AND state='completed'
      ON CONFLICT(id) DO UPDATE SET state='queued',requested=:now,revision=:rev,model=:model,
        cancel=0,error=NULL,done=0,total=0
      WHERE notes.state NOT IN ('queued','generating') RETURNING id""",
        now=time.time(),
        id=id,
        rev=revision,
        model=model,
    )
    if not accepted:
        raise HTTPException(409, "notes_conflict")


def cancel_notes(db, id):
    if not db.change(
        """UPDATE notes SET cancel=1,
        state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END
        WHERE id=:id AND state IN ('queued','generating')""",
        id=id,
    ):
        raise HTTPException(409, "notes_conflict")


def waiting(db):
    return db.one("SELECT id FROM notes WHERE state='queued' LIMIT 1")


def claim(db):
    return db.one("""UPDATE notes SET state='generating'
       WHERE id=(SELECT id FROM notes WHERE state='queued' ORDER BY requested,id LIMIT 1)
       AND state='queued' RETURNING id,revision,model""")


def recover(db):
    db.change("""UPDATE notes SET state=CASE WHEN cancel=1 THEN 'cancelled' ELSE 'interrupted' END
        WHERE state='generating'""")


def finish(db, id, state, error=None, markdown=None):
    if state == "completed":
        if not markdown:
            raise Failure("notes_empty")
        if db.change(
            """UPDATE notes SET state='completed',markdown=:md,saved_revision=revision,
           saved_model=model,saved_at=:now,done=total WHERE id=:id AND state='generating'
           AND cancel=0 AND EXISTS(SELECT 1 FROM jobs j WHERE j.id=notes.id
           AND j.revision=notes.revision AND j.state='completed')""",
            id=id,
            md=markdown,
            now=time.time(),
        ):
            return
        state, error = "failed", "notes_changed"
    db.change(
        """UPDATE notes SET state=CASE WHEN cancel=1 THEN 'cancelled' ELSE :state END,
       error=CASE WHEN cancel=1 THEN NULL ELSE :error END
       WHERE id=:id AND state='generating'""",
        id=id,
        state=state,
        error=error,
    )
