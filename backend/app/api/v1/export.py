"""
PredictIQ API — Export Endpoints
PDF and JSON export for estimates with multi-currency support.
"""
import io
import json
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.core.database import get_db
from app.core.security import CurrentUser, get_current_user
from app.services.currency_service import currency_service
from app.services.export_service import generate_pdf_report

router = APIRouter()
logger = structlog.get_logger()


@router.get("/estimates/{estimate_id}/export/pdf")
async def export_pdf(
    estimate_id: UUID,
    currency: str | None = Query(None, description="Target currency code (e.g., USD, INR, EUR)"),
    user: CurrentUser = Depends(get_current_user),
):
    """Generate and stream a branded PDF report in the selected currency."""
    try:
        pool = await get_db()
        row = await pool.fetchrow(
            """SELECT * FROM estimates WHERE id = $1 AND user_id = $2 AND status != 'deleted'""",
            estimate_id, user.id,
        )

        if not row:
            raise HTTPException(status_code=404, detail="Estimate not found")

        inputs_json = row.get("inputs_json") or {}
        outputs_json = row.get("outputs_json") or {}
        if isinstance(inputs_json, str):
            inputs_json = json.loads(inputs_json)
        if isinstance(outputs_json, str):
            outputs_json = json.loads(outputs_json)

        estimate = {
            "project_name": row["project_name"],
            "model_version": row.get("model_version"),
            "inputs": inputs_json,
            "outputs": outputs_json,
        }

        saved_fx = (outputs_json.get("snapshot") or {}).get("fx", {})
        currency_code = (currency or saved_fx.get("currency", "USD")).upper().strip()
        fx = saved_fx if saved_fx.get("currency") == currency_code else await currency_service.snapshot(currency_code)
        exchange_rate = fx["rate"]
        estimate["fx"] = fx

        pdf_bytes = await run_in_threadpool(
            generate_pdf_report,
            estimate,
            currency_code=currency_code,
            exchange_rate=exchange_rate,
        )

        safe_id = str(estimate_id)[:8]
        filename = f"PredictIQ_Estimate_{safe_id}_{currency_code}.pdf"
        return StreamingResponse(
            io.BytesIO(pdf_bytes),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("pdf_export_error", error_type=type(e).__name__)
        raise HTTPException(status_code=500, detail="PDF export failed")


@router.get("/estimates/{estimate_id}/export/json")
async def export_json(
    estimate_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Export estimate as JSON."""
    try:
        pool = await get_db()
        row = await pool.fetchrow(
            """SELECT * FROM estimates WHERE id = $1 AND user_id = $2 AND status != 'deleted'""",
            estimate_id, user.id,
        )

        if not row:
            raise HTTPException(status_code=404, detail="Estimate not found")

        # Convert asyncpg Record to JSON-safe dict (Q6 — safe comprehension, no mutation during iteration)
        result_dict = {
            key: value.isoformat() if hasattr(value, "isoformat") else value
            for key, value in dict(row).items()
            if not isinstance(value, bytes)  # Exclude binary data from JSON export
        }

        for key in ("inputs_json", "outputs_json"):
            if isinstance(result_dict.get(key), str):
                result_dict[key] = json.loads(result_dict[key])
        outputs = result_dict.get("outputs_json")
        if isinstance(outputs, dict):
            # Preserve null historical outputs and avoid modifying decoded rows.
            result_dict["outputs_json"] = {k: v for k, v in outputs.items() if k != "request_digest"}
        return JSONResponse(content=jsonable_encoder(result_dict), headers={"Cache-Control": "no-store"})
    except HTTPException:
        raise
    except Exception as e:
        logger.error("json_export_error", error_type=type(e).__name__)
        raise HTTPException(status_code=500, detail="JSON export failed")
