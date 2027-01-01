"""Authorisation and common deterministic selection for preview and inference."""
from uuid import UUID

from fastapi import HTTPException

HISTORY_LIMIT = 20


async def membership(conn, workspace_id: UUID, user_id: str, *, write=False, manage=False):
    member = await conn.fetchrow(
        """SELECT m.role, w.owner_id FROM workspace_members m
           JOIN workspaces w ON w.id=m.workspace_id
           WHERE workspace_id=$1 AND user_id=$2 AND accepted_at IS NOT NULL
           FOR SHARE OF m""",
        workspace_id, user_id,
    )
    if not member:
        raise HTTPException(404, "Workspace not found")
    if (write and member["role"] == "viewer") or (manage and member["role"] != "admin"):
        raise HTTPException(403, "Insufficient workspace role")
    return member


async def calibration_history(pool, user_id: str, workspace_id: UUID | None = None, *, incoming: int = 0):
    """Reserve slots for proposed rows before deciding if the team pool can be used.

    Exclude a sole other contributor, even when the caller also supplied records.
    This prevents directly reporting one colleague's calibration as the team fit.
    Aggregate statistics are not a formal anonymization guarantee.
    """
    limit = max(0, HISTORY_LIMIT - incoming)
    if workspace_id is None:
        return await pool.fetch(
            """SELECT functional_size_delivered, actual_effort_hours FROM (
                 SELECT a.functional_size_delivered, a.actual_effort_hours, a.created_at, a.id,
                        NULL::smallint AS source_position
                 FROM current_actuals a JOIN estimates e ON e.id=a.estimate_id
                 WHERE e.user_id=$1 AND e.status='complete' AND a.created_by_user_id=$1
                   AND a.consent_for_training AND a.functional_size_delivered > 0
                   AND a.functional_size_delivered <= 100000 AND a.actual_effort_hours > 0
                   AND a.actual_effort_hours <= 1000000
                 UNION ALL
                 SELECT (project->>'size_fp')::float8, (project->>'actual_hours')::float8, created_at, id,
                        source_position
                 FROM completed_projects
                 WHERE workspace_id IS NULL AND owner_id=$1 AND consent_for_training
               ) h ORDER BY created_at DESC, source_position DESC NULLS LAST, id DESC LIMIT $2""",
            user_id, limit,
        )

    async with pool.acquire() as conn, conn.transaction():
        await membership(conn, workspace_id, user_id, write=incoming > 0)
        return await conn.fetch(
            """WITH candidates AS (
                 SELECT owner_id, project, created_at, source_position, id FROM completed_projects
                 WHERE workspace_id=$1 AND consent_for_training
                   AND (owner_id=$2 OR project @> '{"workspace_consent":true}')
                 ORDER BY created_at DESC, source_position DESC NULLS LAST, id DESC LIMIT $3
               ), eligible AS (
                 SELECT count(DISTINCT owner_id) > 1 AS pooled FROM candidates WHERE owner_id<>$2
               )
               SELECT (project->>'size_fp')::float8 AS functional_size_delivered,
                      (project->>'actual_hours')::float8 AS actual_effort_hours
               FROM candidates, eligible
               WHERE pooled OR owner_id=$2
               ORDER BY created_at DESC, source_position DESC NULLS LAST, id DESC""",
            workspace_id, user_id, limit,
        )
