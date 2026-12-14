from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE notes (
        id TEXT PRIMARY KEY NOT NULL, state TEXT NOT NULL, requested REAL NOT NULL,
        revision INTEGER NOT NULL, model TEXT NOT NULL, cancel INTEGER DEFAULT 0 NOT NULL,
        done INTEGER DEFAULT 0 NOT NULL, total INTEGER DEFAULT 0 NOT NULL,
        error TEXT, markdown TEXT, saved_revision INTEGER, saved_model TEXT, saved_at REAL
    )""")
    op.execute("""CREATE TRIGGER delete_notes AFTER DELETE ON jobs BEGIN
        DELETE FROM notes WHERE id=OLD.id;
    END""")


def downgrade():
    op.execute("DROP TRIGGER delete_notes")
    op.execute("DROP TABLE notes")
