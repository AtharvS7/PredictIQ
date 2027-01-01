"""Public, expiry-aware estimate sharing with an explicit privacy-safe DTO."""
import json
from typing import Any, Optional
from uuid import UUID

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from app.core.database import get_db
from app.core.rate_limit import limiter
from app.core.security import CurrentUser, get_current_user, require_role
from app.models.estimate import EstimateInputs, EstimateOutputs

router = APIRouter()


class SharedEstimate(BaseModel):
    project_name: str
    fx: dict | None = None
    version: int
    created_at: str
    inputs: EstimateInputs
    outputs: EstimateOutputs


class SharedPassword(BaseModel):
    password: str = Field(max_length=72)

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, value):
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must not exceed 72 UTF-8 bytes")
        return value


async def read_shared(token: str, password: Optional[str]) -> SharedEstimate:
    if len(token) != 43 or not all(char.isascii() and (char.isalnum() or char in "-_") for char in token):
        raise HTTPException(status_code=404, detail="Share link is unavailable")
    pool = await get_db()
    row = await pool.fetchrow(
        """SELECT s.id AS share_id, s.password_hash, e.project_name, e.version,
                  e.created_at, e.inputs_json, e.outputs_json
           FROM share_links s JOIN estimates e ON e.id=s.estimate_id
           WHERE s.token=$1 AND s.expires_at > NOW() AND e.status='complete'""", token,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Share link is unavailable")
    if row["password_hash"]:
        valid = False
        if password:
            try:
                valid = await run_in_threadpool(bcrypt.checkpw, password.encode(), row["password_hash"].encode())
            except ValueError:
                valid = False
        if not valid:
            raise HTTPException(status_code=401, detail="A valid share password is required")
    # Recheck expiry/deletion while recording a successful view.
    updated = await pool.fetchval(
        """UPDATE share_links s SET view_count=s.view_count+1
           FROM estimates e WHERE s.id=$1 AND e.id=s.estimate_id
             AND s.expires_at > NOW() AND e.status='complete' RETURNING s.id""", row["share_id"],
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Share link is unavailable")
    inputs = row["inputs_json"]
    outputs = row["outputs_json"]
    if isinstance(outputs, str):
        outputs = json.loads(outputs)
    saved_fx = (outputs.get("snapshot") or {}).get("fx")
    public_fx = {k: saved_fx[k] for k in ("currency", "rate", "source", "is_fresh", "fetched_at",
                                          "last_fetch_date") if k in saved_fx} if saved_fx else None
    return SharedEstimate(project_name=row["project_name"], version=row["version"], created_at=str(row["created_at"]),
        fx=public_fx,
        inputs=EstimateInputs.model_validate(json.loads(inputs) if isinstance(inputs, str) else inputs),
        outputs=EstimateOutputs.model_validate(outputs))


# Never expose private history, calibration or a future internal field by default.
PUBLIC_FIELDS: dict[str, Any] = {
    "fx": True,
    "project_name": True,
    "version": True,
    "created_at": True,
    "inputs": {
        "project_type", "tech_stack", "team_size", "duration_months", "complexity", "methodology",
        "hourly_rate_usd", "feature_count", "integration_count", "volatility_score", "team_experience",
        "size_fp", "size_source", "size_uncertainty",
    },
    "outputs": {
        "effort_min_hours", "effort_likely_hours", "effort_max_hours",
        "cost_min_usd", "cost_likely_usd", "cost_max_usd", "timeline_min_weeks",
        "timeline_likely_weeks", "timeline_max_weeks", "confidence_pct", "risk_score",
        "risk_level", "top_risks", "model_explanation", "benchmark_comparison",
        "data_quality_tier", "ood_flags", "nominal_interval_coverage", "capacity", "size",
    },
}


@router.get("/shared/{token}", response_model=SharedEstimate, response_model_include=PUBLIC_FIELDS)
@limiter.limit("30/minute")
async def get_shared(token: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return await read_shared(token, None)


@router.post("/shared/{token}", response_model=SharedEstimate, response_model_include=PUBLIC_FIELDS)
@limiter.limit("10/minute")
async def unlock_shared(token: str, payload: SharedPassword, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return await read_shared(token, payload.password)


@router.get("/estimates/{estimate_id}/shares")
async def list_shares(estimate_id: UUID, user: CurrentUser = Depends(get_current_user)):
    pool = await get_db()
    rows = await pool.fetch(
        """SELECT s.id, s.created_at, s.expires_at, s.view_count,
                  s.password_hash IS NOT NULL AS password_protected, s.expires_at > NOW() AS active
           FROM share_links s JOIN estimates e ON e.id=s.estimate_id
           WHERE e.id=$1 AND e.user_id=$2 AND e.status='complete'
           ORDER BY s.created_at DESC, s.id DESC""",
        estimate_id, user.id,
    )
    return [dict(row) for row in rows]


@router.delete("/estimates/{estimate_id}/shares/{share_id}", status_code=204)
async def revoke_share(estimate_id: UUID, share_id: UUID, user: CurrentUser = Depends(require_role("editor"))):
    pool = await get_db()
    result = await pool.execute(
        """DELETE FROM share_links s USING estimates e
           WHERE e.id=$1 AND e.user_id=$2 AND s.id=$3 AND s.estimate_id=e.id""",
        estimate_id, user.id, share_id,
    )
    if result == "DELETE 0":
        raise HTTPException(404, "Share link not found")
