"""Preserve original import order and bound the index width of Unicode identities."""
from alembic import op

revision = "010_history_order"
down_revision = "009_planning"
branch_labels = None
depends_on = None


def upgrade():
    # Legacy rows lack source positions and retain their previous UUID tie-break.
    op.execute("""ALTER TABLE completed_projects ADD COLUMN source_position SMALLINT
                  CHECK (source_position BETWEEN 1 AND 1000)""")
    # Canonical keys remain unchanged for existing batches. pgcrypto is installed by 001.
    op.execute("DROP INDEX personal_project")
    op.execute("DROP INDEX workspace_project")
    op.execute("""CREATE UNIQUE INDEX personal_project
                  ON completed_projects(owner_id, digest(project_key, 'sha256'))
                  WHERE workspace_id IS NULL""")
    op.execute("""CREATE UNIQUE INDEX workspace_project
                  ON completed_projects(workspace_id, digest(project_key, 'sha256'))
                  WHERE workspace_id IS NOT NULL""")


def downgrade():
    op.execute("DROP INDEX personal_project")
    op.execute("DROP INDEX workspace_project")
    op.execute("""CREATE UNIQUE INDEX personal_project ON completed_projects(owner_id, project_key)
                  WHERE workspace_id IS NULL""")
    op.execute("""CREATE UNIQUE INDEX workspace_project ON completed_projects(workspace_id, project_key)
                  WHERE workspace_id IS NOT NULL""")
    op.execute("ALTER TABLE completed_projects DROP COLUMN source_position")
