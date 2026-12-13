from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE jobs (
        id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
        lang TEXT NOT NULL, track INTEGER NOT NULL, bytes INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('queued','validating','extracting','transcribing','postprocessing','completed','failed','cancelled','interrupted')),
        created REAL NOT NULL, updated REAL NOT NULL, started REAL, ended REAL,
        duration REAL, cancel INTEGER NOT NULL DEFAULT 0, attempt INTEGER NOT NULL DEFAULT 1,
        error TEXT, result TEXT, revision INTEGER NOT NULL DEFAULT 0)""")
    op.execute("CREATE INDEX jobs_queue ON jobs(state,created,id)")


def downgrade():
    op.drop_table("jobs")
