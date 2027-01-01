"""Idempotent estimates and immutable commercial revisions."""
from alembic import op

revision = "009_planning"
down_revision = "008_history"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE estimates ADD COLUMN request_id UUID, ADD UNIQUE(user_id, request_id)")
    op.execute("""
        CREATE TABLE proposals (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id TEXT NOT NULL,
            reference TEXT NOT NULL,
            version INTEGER NOT NULL CHECK (version > 0),
            snapshot JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            approved_at TIMESTAMPTZ,
            approved_by TEXT,
            UNIQUE (user_id, reference, version)
        )
    """)


def downgrade():
    op.execute("DROP TABLE proposals")
    op.execute("ALTER TABLE estimates DROP COLUMN request_id")
