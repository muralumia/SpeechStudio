import json
import time

import portalocker
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, event, text

from .config import ROOT, TERMINAL

NEXT_STAGE = {
    "validating": "extracting",
    "extracting": "transcribing",
    "transcribing": "postprocessing",
    "postprocessing": "completed",
}


class Store:
    def __init__(self, s):
        self.s = s
        self.root = s.data
        self.root.mkdir(exist_ok=True, parents=True, mode=0o700)
        self.files = self.root / "media"
        self.files.mkdir(exist_ok=True)
        self.engine = create_engine(
            URL.create("sqlite", database=str(self.root / "jobs.sqlite3")), connect_args={"timeout": 15}
        )

        # SQLite's built-in lower() is ASCII-only. Register on each pooled connection.
        @event.listens_for(self.engine, "connect")
        def casefold(connection, _record):
            connection.create_function("studio_fold", 1, str.casefold, deterministic=True)

        cfg = Config()
        cfg.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
        with self.lock("schema", 30), self.engine.begin() as cx:
            cx.exec_driver_sql("PRAGMA journal_mode=WAL")
            # sqlite3 legacy mode does not start a transaction for DDL by itself.
            cx.exec_driver_sql("BEGIN IMMEDIATE")
            cfg.attributes["connection"] = cx
            command.upgrade(cfg, "head")

    def lock(self, name, timeout=0):
        return portalocker.Lock(self.root / (name + ".lock"), mode="a", timeout=timeout)

    def one(self, query, **params):
        with self.engine.begin() as cx:
            row = cx.execute(text(query), params).mappings().first()
            return dict(row) if row else None

    def change(self, query, **params):
        with self.engine.begin() as cx:
            return cx.execute(text(query), params).rowcount

    def get(self, id):
        return self.one("SELECT * FROM jobs WHERE id=:id", id=id)

    def history(self, offset=0, limit=100, q="", group="all"):
        with self.engine.connect() as cx:
            return [
                dict(row)
                for row in cx.execute(
                    text(
                        """SELECT id,name,state,created,started,ended,duration,error,attempt,cancel
                           FROM jobs
                           WHERE (:q='' OR instr(studio_fold(name),:q)>0)
                             AND (:g='all'
                               OR (:g='done' AND state='completed')
                               OR (:g='active' AND state IN
                                   ('queued','validating','extracting','transcribing','postprocessing'))
                               OR (:g='other' AND state IN ('failed','interrupted','cancelled')))
                           ORDER BY created DESC,id LIMIT :n OFFSET :o"""
                    ),
                    {"n": limit, "o": offset, "q": q.strip().casefold(), "g": group},
                ).mappings()
            ]

    def claim(self):
        return self.one(
            """UPDATE jobs SET state='validating', started=:now, updated=:now
          WHERE id=(SELECT id FROM jobs WHERE state='queued' ORDER BY created,id LIMIT 1)
          AND state='queued' RETURNING *""",
            now=time.time(),
        )

    def stage(self, id, old, new, *, attempt, duration=None, result=None, error=None):
        if old not in NEXT_STAGE or new not in (NEXT_STAGE[old], "failed", "cancelled", "interrupted"):
            raise ValueError("illegal_transition")
        # Cancellation takes precedence at the same atomic commit as the transition.
        return self.one(
            """UPDATE jobs SET state=CASE WHEN cancel THEN 'cancelled' ELSE :new END,
            updated=:now, ended=CASE WHEN cancel OR :terminal THEN :now ELSE NULL END,
            error=CASE WHEN cancel THEN NULL ELSE :error END,
            duration=COALESCE(:duration,duration),eta_seconds=NULL,
            result=CASE WHEN cancel THEN NULL ELSE :result END
            WHERE id=:id AND state=:old AND attempt=:attempt RETURNING state""",
            id=id,
            old=old,
            attempt=attempt,
            new=new,
            now=time.time(),
            terminal=new in TERMINAL,
            error=error,
            duration=duration,
            result=json.dumps(result, ensure_ascii=False) if result is not None else None,
        )

    def cancel(self, id):
        return self.change(
            """UPDATE jobs SET cancel=1,
            ended=CASE WHEN state='queued' THEN :now ELSE ended END,
            state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
            updated=:now WHERE id=:id AND state IN ('queued','validating','extracting','transcribing','postprocessing')""",
            id=id,
            now=time.time(),
        )

    def retry(self, id):
        return self.change(
            """UPDATE jobs SET state='queued',cancel=0,error=NULL,result=NULL,started=NULL,ended=NULL,
            progress=NULL,eta_seconds=NULL,fallback_reason=NULL,duration=NULL,updated=:now,attempt=attempt+1 WHERE id=:id AND state IN ('cancelled','interrupted','failed')""",
            id=id,
            now=time.time(),
        )

    def recover(self):
        self.change(
            """UPDATE jobs SET state=CASE WHEN cancel THEN 'cancelled' ELSE 'interrupted' END,
            ended=:now,updated=:now WHERE state IN ('validating','extracting','transcribing','postprocessing')""",
            now=time.time(),
        )

    def path(self, id):
        return self.files / (id + ".src")

    def close(self):
        self.engine.dispose()
