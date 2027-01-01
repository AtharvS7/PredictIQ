"""Separate opted-in completed work from private estimates and workspace roles."""
from alembic import op

revision = "008_history"
down_revision = "007_estimate_actuals"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE workspaces (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name TEXT NOT NULL,
            owner_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("""
        CREATE TABLE workspace_members (
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin','editor','viewer')),
            invited_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            accepted_at TIMESTAMPTZ,
            PRIMARY KEY (workspace_id, user_id)
        )
    """)
    op.execute("CREATE INDEX workspace_members_user ON workspace_members(user_id)")
    op.execute("""
        CREATE TABLE workspace_events (
            id BIGSERIAL PRIMARY KEY,
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            actor_id TEXT NOT NULL,
            subject_id TEXT NOT NULL,
            action TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("""
        CREATE TABLE history_batches (
            owner_id TEXT NOT NULL,
            idempotency_key UUID NOT NULL,
            fingerprint TEXT NOT NULL,
            inserted INTEGER NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (owner_id, idempotency_key)
        )
    """)
    op.execute("""
        CREATE TABLE completed_projects (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            project_key TEXT NOT NULL,
            project JSONB NOT NULL CHECK (jsonb_typeof(project) = 'object'),
            consent_for_training BOOLEAN NOT NULL DEFAULT FALSE,
            consent_updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("""CREATE UNIQUE INDEX personal_project ON completed_projects(owner_id, project_key)
                  WHERE workspace_id IS NULL""")
    op.execute("""CREATE UNIQUE INDEX workspace_project ON completed_projects(workspace_id, project_key)
                  WHERE workspace_id IS NOT NULL""")
    op.execute("ALTER TABLE estimate_actuals ADD COLUMN delivery JSONB")
    op.execute("ALTER TABLE estimate_actuals ADD COLUMN consent_updated_at TIMESTAMPTZ")
    op.execute("""CREATE INDEX latest_actual ON estimate_actuals
                  (estimate_id, created_at DESC, id DESC)""")
    op.execute("""CREATE VIEW current_actuals AS
                  SELECT DISTINCT ON (estimate_id) * FROM estimate_actuals
                  ORDER BY estimate_id, created_at DESC, id DESC""")
    op.execute("CREATE INDEX shares_by_estimate ON share_links(estimate_id, created_at DESC)")


def downgrade():
    op.execute("DROP INDEX shares_by_estimate")
    op.execute("DROP VIEW current_actuals")
    op.execute("DROP INDEX latest_actual")
    op.execute("ALTER TABLE estimate_actuals DROP COLUMN consent_updated_at")
    op.execute("ALTER TABLE estimate_actuals DROP COLUMN delivery")
    op.execute("DROP TABLE completed_projects")
    op.execute("DROP TABLE history_batches")
    op.execute("DROP TABLE workspace_events")
    op.execute("DROP TABLE workspace_members")
    op.execute("DROP TABLE workspaces")
