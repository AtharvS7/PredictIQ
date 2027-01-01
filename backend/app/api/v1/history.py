"""Confirmed historical records, calibration preview and private portfolio metrics."""
import hashlib
import json
from dataclasses import asdict
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.core.database import get_db
from app.core.security import CurrentUser, get_current_user, require_role
from app.schemas.bulk_import import BulkProjectItem
from app.services.history import HISTORY_LIMIT, calibration_history, membership
from app.services.ml_service import ml_service, require_prediction_mode

router = APIRouter()
Editor = Annotated[CurrentUser, Depends(require_role("editor"))]
Reader = Annotated[CurrentUser, Depends(get_current_user)]


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: UUID
    workspace_id: UUID | None = None
    workspace_consent: StrictBool = Field(
        False, description="Allow members to use aggregate calibration from these records."
    )
    confirmed_completed: StrictBool
    consent_for_training: StrictBool
    projects: list[BulkProjectItem] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def completed_once(self):
        if not self.confirmed_completed or not self.consent_for_training:
            raise ValueError("Confirm completed work and calibration consent before importing")
        if self.workspace_consent != (self.workspace_id is not None):
            raise ValueError("Workspace imports require explicit consent for aggregate team use")
        if len({p.project_key() for p in self.projects}) != len(self.projects):
            raise ValueError("Duplicate project name and completion date")
        return self


@router.post("/estimates/bulk-import/confirm")
async def confirm_import(body: Confirmation, user: Editor):
    pool = await get_db()
    # Preserve idempotency of personal imports created before workspace consent was added.
    exclude = set() if body.workspace_id else {"workspace_consent"}
    fingerprint = hashlib.sha256(body.model_dump_json(exclude=exclude).encode()).hexdigest()
    payload = json.dumps([
        {"key": p.project_key(), "data": {**p.model_dump(mode="json"), "workspace_consent": body.workspace_consent},
         "source_position": i}
        for i, p in enumerate(body.projects, start=1)
    ])
    async with pool.acquire() as conn, conn.transaction():
        if body.workspace_id:
            await membership(conn, body.workspace_id, user.id, write=True)
        claimed = await conn.execute(
            """INSERT INTO history_batches(owner_id,idempotency_key,fingerprint,inserted)
               VALUES ($1,$2,$3,0) ON CONFLICT DO NOTHING""",
            user.id, body.idempotency_key, fingerprint,
        )
        if claimed == "INSERT 0 0":
            prior = await conn.fetchrow(
                """SELECT fingerprint, inserted FROM history_batches
                   WHERE owner_id=$1 AND idempotency_key=$2""", user.id, body.idempotency_key,
            )
            if prior["fingerprint"] != fingerprint:
                raise HTTPException(409, "Idempotency key already used for another request")
            return {"inserted": prior["inserted"], "replayed": True}

        inserted = await conn.fetchval(
            """WITH imported AS (
                 INSERT INTO completed_projects(owner_id, workspace_id, project_key, project,
                                                consent_for_training, source_position)
                 SELECT $1, $2, p.key, p.data, TRUE, p.source_position
                 FROM jsonb_to_recordset($3::jsonb) AS p(key text, data jsonb, source_position smallint)
                 ORDER BY p.key ON CONFLICT DO NOTHING RETURNING id
               ) SELECT count(*) FROM imported""", user.id, body.workspace_id, payload,
        )
        if inserted != len(body.projects):
            raise HTTPException(409, "Project already imported. No records were written.")
        await conn.execute(
            """UPDATE history_batches SET inserted=$3 WHERE owner_id=$1 AND idempotency_key=$2""",
            user.id, body.idempotency_key, inserted,
        )
    return {"inserted": inserted, "replayed": False}


@router.get("/history")
async def list_history(user: Reader, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    """Only contributors can see their raw data, even after loss of workspace access."""
    pool = await get_db()
    rows = await pool.fetch(
        """SELECT id, workspace_id, project-'workspace_consent' AS project, created_at, consent_for_training,
                  (consent_for_training AND project @> '{"workspace_consent":true}') AS workspace_consent,
                  consent_updated_at
           FROM completed_projects WHERE owner_id=$1
           ORDER BY created_at DESC, source_position DESC NULLS LAST, id DESC LIMIT $2 OFFSET $3""",
        user.id, limit, offset,
    )
    return [dict(row, project=json.loads(row["project"])) for row in rows]


@router.delete("/history/{project_id}/consent", status_code=204)
async def withdraw_consent(project_id: UUID, user: Reader):
    pool = await get_db()
    status = await pool.execute(
        """UPDATE completed_projects SET consent_for_training=FALSE, consent_updated_at=NOW()
           WHERE id=$1 AND owner_id=$2""", project_id, user.id,
    )
    if status == "UPDATE 0":
        raise HTTPException(404, "Record not found")


@router.delete("/history/{project_id}", status_code=204)
async def delete_project(project_id: UUID, user: Editor):
    pool = await get_db()
    status = await pool.execute("DELETE FROM completed_projects WHERE id=$1 AND owner_id=$2",
                                project_id, user.id)
    if status == "DELETE 0":
        raise HTTPException(404, "Record not found")


@router.get("/history/calibration")
async def preview(user: Reader, workspace_id: UUID | None = None):
    """Other members' data is pooled only if more than one other contributor participates."""
    require_prediction_mode()
    rows = await calibration_history(await get_db(), user.id, workspace_id)
    projects = [(r["functional_size_delivered"], r["actual_effort_hours"]) for r in rows]
    calibration = ml_service.calibration_service().calibrate(projects)
    return {"evaluation": "in_sample", "history_limit": HISTORY_LIMIT, **asdict(calibration)}


@router.get("/dashboard")
async def dashboard(user: Reader, timezone: str = Query("UTC", min_length=1, max_length=100, pattern=r"^[^\x00]+$")):
    """All completed estimates, including versions. Last submission per estimate wins."""
    pool = await get_db()
    if not await pool.fetchval("SELECT EXISTS(SELECT FROM pg_timezone_names WHERE name=$1)", timezone):
        raise HTTPException(422, "Unknown time zone")
    summary = await pool.fetchrow(
        """WITH portfolio AS (
              SELECT e.id, e.created_at, e.cost_likely_usd, e.effort_likely_hours, e.risk_score,
                     e.outputs_json #>> '{capacity,fits_central}' AS fits,
                     CASE WHEN jsonb_typeof(e.outputs_json->'effort_min_hours')='number'
                          THEN (e.outputs_json->>'effort_min_hours')::float8 END AS low,
                     CASE WHEN jsonb_typeof(e.outputs_json->'effort_max_hours')='number'
                          THEN (e.outputs_json->>'effort_max_hours')::float8 END AS high,
                     a.actual_effort_hours AS actual, a.actual_cost_usd AS actual_cost
              FROM estimates e LEFT JOIN current_actuals a ON a.estimate_id=e.id
              WHERE e.user_id=$1 AND e.status='complete'
           )
           SELECT count(*) AS total_estimates,
                  count(*) FILTER (WHERE created_at >= date_trunc('month', NOW(), $2)) AS this_month,
                  COALESCE(sum(cost_likely_usd::numeric),0)::float8 AS total_cost_usd,
                  COALESCE(sum(effort_likely_hours),0) AS total_hours,
                  count(*) FILTER (WHERE risk_score >= 45) AS high_risk,
                  count(*) FILTER (WHERE fits='false') AS capacity_alerts,
                  count(*) FILTER (WHERE actual IS NULL) AS pending_actuals,
                  count(actual) AS outcomes,
                  count(*) FILTER (WHERE actual IS NOT NULL AND effort_likely_hours IS NOT NULL) AS error_samples,
                  percentile_cont(0.5) WITHIN GROUP (
                      ORDER BY 100 * abs(effort_likely_hours-actual)/actual
                  ) AS effort_mdape_pct,
                  count(*) FILTER (WHERE actual IS NOT NULL AND low <= high) AS coverage_samples,
                  100 * avg((actual BETWEEN low AND high)::int) FILTER (
                      WHERE actual IS NOT NULL AND low <= high
                  ) AS observed_coverage_pct,
                  count(*) FILTER (WHERE actual_cost IS NOT NULL AND cost_likely_usd IS NOT NULL) AS cost_samples,
                  avg(abs(cost_likely_usd-actual_cost)) AS cost_mae_usd
           FROM portfolio""",
        user.id, timezone,
    )
    return dict(summary, timezone=timezone)
