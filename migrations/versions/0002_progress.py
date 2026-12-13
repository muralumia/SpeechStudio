from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("jobs", sa.Column("progress", sa.Integer(), nullable=True))
    op.add_column("jobs", sa.Column("eta_seconds", sa.Integer(), nullable=True))
    op.add_column("jobs", sa.Column("fallback_reason", sa.Text(), nullable=True))


def downgrade():
    for key in ("fallback_reason", "eta_seconds", "progress"):
        op.drop_column("jobs", key)
