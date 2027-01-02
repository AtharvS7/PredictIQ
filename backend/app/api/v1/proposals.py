"""Private, append-only proposal revisions and internal approval."""
import json
from decimal import Decimal, InvalidOperation
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.database import get_db
from app.core.security import CurrentUser, get_current_user, require_role
from app.models.budget import BudgetRequest
from app.services.pricing import Proposal, budget_prices, price

router = APIRouter()


def present(row):
    return dict(row, snapshot=json.loads(row["snapshot"]))


def _estimate_object(raw) -> dict:
    # Early schemas allowed NULL even on completed estimates.
    value = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(value, dict) or not value:
        raise HTTPException(409, "Refresh this legacy estimate to restore its planning data")
    return value


def _cost(outputs: dict, label: str) -> Decimal:
    try:
        cost = Decimal(str(outputs[f"cost_{label}_usd"]))
        if cost.is_finite() and cost >= 0:
            return cost
    except (KeyError, InvalidOperation):
        pass
    raise HTTPException(409, "Refresh this legacy estimate to review its costs")


async def build_snapshot(conn, body: Proposal, owner: str):
    snapshot = {
        "pricing_version": "USD-v1", "planning_only": True,
        "proposal": body.model_dump(mode="json"),
    }
    if body.budget_id:
        raw = await conn.fetchval("SELECT inputs_json FROM budgets WHERE user_id=$1 AND id=$2",
                                  owner, body.budget_id)
        if not raw:
            raise HTTPException(404, "Budget not found")
        budget = BudgetRequest.model_validate_json(raw)
        snapshot["source"] = budget.model_dump(mode="json")
        snapshot["prices"] = budget_prices(budget, body.terms, body.milestones)
    else:
        row = await conn.fetchrow(
            """SELECT project_name, version, model_version, inputs_json, outputs_json FROM estimates
               WHERE user_id=$1 AND id=$2 AND status='complete'""", owner, body.estimate_id,
        )
        if not row:
            raise HTTPException(404, "Estimate not found")
        outputs = _estimate_object(row["outputs_json"])
        if not outputs.get("capacity") or outputs.get("risk_level") is None:
            raise HTTPException(409, "Refresh this legacy estimate to review its capacity")
        snapshot["source"] = {
            "project_name": row["project_name"], "version": row["version"],
            "model_version": row["model_version"], "capacity": outputs["capacity"],
            "risk": outputs["risk_level"], "size": outputs.get("size"),
            "hourly_rate_usd": _estimate_object(row["inputs_json"]).get("hourly_rate_usd"),
        }
        snapshot["prices"] = {
            key: price(_cost(outputs, label), body.terms, body.milestones)
            for key, label in (("low", "min"), ("likely", "likely"), ("high", "max"))
        }
    return snapshot


@router.post("/proposals", status_code=201)
async def create_proposal(body: Proposal, user: CurrentUser = Depends(require_role("editor"))):
    pool = await get_db()
    async with pool.acquire() as conn, conn.transaction():
        snapshot = await build_snapshot(conn, body, user.id)
        row = await conn.fetchrow(
            """INSERT INTO proposals(user_id,reference,version,snapshot)
               SELECT $1,$2,$3::int+1,$4::jsonb WHERE $3::int=(
                   SELECT coalesce(max(version),0) FROM proposals WHERE user_id=$1 AND reference=$2)
               ON CONFLICT DO NOTHING RETURNING *""",
            user.id, body.reference, body.previous_version, json.dumps(snapshot),
        )
        if not row:
            raise HTTPException(409, "Reload the latest proposal revision")
        return present(row)


@router.get("/proposals")
async def proposals(reference: str | None = None, limit: int = Query(20, ge=1, le=100),
                    offset: int = Query(0, ge=0), user: CurrentUser = Depends(get_current_user)):
    pool = await get_db()
    rows = await pool.fetch(
        """SELECT * FROM proposals WHERE user_id=$1 AND ($2::text IS NULL OR reference=$2)
           ORDER BY created_at DESC, id DESC LIMIT $3 OFFSET $4""", user.id, reference, limit, offset,
    )
    return [present(row) for row in rows]


@router.post("/proposals/{proposal_id}/approve")
async def approve(proposal_id: UUID, user: CurrentUser = Depends(require_role("editor"))):
    """Record owner sign-off without sending an offer or implying client acceptance."""
    pool = await get_db()
    row = await pool.fetchrow(
        """UPDATE proposals p SET approved_at=now(), approved_by=$1
           WHERE user_id=$1 AND id=$2 AND approved_at IS NULL
             AND (snapshot->'proposal'->>'valid_until')::date >= (now() AT TIME ZONE 'UTC')::date
             AND NOT EXISTS (SELECT 1 FROM proposals n WHERE n.user_id=p.user_id
                             AND n.reference=p.reference AND n.version>p.version)
           RETURNING *""", user.id, proposal_id,
    )
    if not row:
        raise HTTPException(404, "No current draft available for approval")
    return present(row)


class Comparison(BaseModel):
    estimate_ids: list[UUID] = Field(min_length=2, max_length=6)


@router.post("/scenarios/compare")
async def compare(body: Comparison, user: CurrentUser = Depends(get_current_user)):
    pool = await get_db()
    rows = await pool.fetch(
        """SELECT id,project_name,inputs_json,outputs_json,model_version FROM estimates
           WHERE user_id=$1 AND id=ANY($2::uuid[]) AND status='complete'
           ORDER BY array_position($2::uuid[],id)""", user.id, body.estimate_ids,
    )
    if len(rows) != len(body.estimate_ids):
        raise HTTPException(404, "Choose distinct available estimates")
    return [{"id": row["id"], "name": row["project_name"], "model_version": row["model_version"],
             "inputs": _estimate_object(row["inputs_json"]),
             "outputs": {k: v for k, v in _estimate_object(row["outputs_json"]).items() if k != "request_digest"}}
            for row in rows]
