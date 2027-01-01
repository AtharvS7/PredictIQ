"""
PredictIQ API — Health Check
Exposes model status, training metrics, DB connectivity, and Firebase status.
"""
import asyncio
import time

import structlog
from fastapi import APIRouter, Response

from app.core.config import settings
from app.core.database import get_db
from app.services.ml_service import ml_service

router = APIRouter()
logger = structlog.get_logger()

# Track application start time for uptime reporting
_start_time = time.monotonic()
READINESS_TIMEOUT_SECONDS = 5.0


@router.get("/health")
@router.get("/ready")
async def health_check(response: Response):
    """
    Comprehensive health check — verifies DB, ML model, and reports uptime.
    Used by load balancers, Docker HEALTHCHECK, and monitoring tools (D2).
    """
    prediction_enabled = settings.RELEASE_MODE == "prediction"
    model_info = ml_service.get_model_info() if prediction_enabled else {
        "model_loaded": False, "model_mode": "disabled", "model_version": None,
    }

    # DB connectivity check
    db_status = "unknown"
    try:
        # Include pool acquisition in the deadline: a saturated pool must not
        # leave health probes queued indefinitely during an outage.
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            pool = await get_db()
            result = await pool.fetchval("SELECT 1")
            # Connectivity alone cannot prove authorization's required schema.
            await pool.execute('SELECT role_managed, role_sync_pending, role_sync_after FROM profiles LIMIT 0')
            # The planner remains available in both release modes.
            await pool.execute('SELECT id, user_id, inputs_json, created_at FROM budgets LIMIT 0')
            await pool.execute('SELECT e.request_id, p.approved_at FROM estimates e, proposals p LIMIT 0')
            await pool.execute(
                """SELECT a.delivery, a.consent_updated_at, p.project, p.source_position, m.accepted_at
                   FROM current_actuals a, completed_projects p, workspace_members m LIMIT 0"""
            )
        db_status = "connected" if result == 1 else "error"
    except Exception as e:
        db_status = f"error: {type(e).__name__}"
        logger.warning("health_check_db_fail", error_type=type(e).__name__)

    # Firebase status (check if SDK initialized)
    firebase_status = "unknown"
    try:
        import firebase_admin
        app = firebase_admin.get_app()
        firebase_status = "initialized" if app else "not_initialized"
    except Exception:
        firebase_status = "not_initialized"

    # Overall status: healthy only if all critical services are up
    is_ml_ready = prediction_enabled and ml_service.is_ready()
    all_healthy = (
        db_status == "connected"
        and (settings.RELEASE_MODE == "manual_budget" or is_ml_ready)
        and firebase_status == "initialized"
    )

    uptime_seconds = int(time.monotonic() - _start_time)
    response.status_code = 200 if all_healthy else 503

    return {
        "status": "healthy" if all_healthy else "degraded",
        "release_mode": settings.RELEASE_MODE,
        "capabilities": {
            "manual_budget": db_status == "connected" and firebase_status == "initialized",
            "automatic_prediction": db_status == "connected" and is_ml_ready and firebase_status == "initialized",
        },
        "version": settings.APP_VERSION,
        "uptime_seconds": uptime_seconds,
        "services": {
            "database": db_status,
            "ml_model": "ready" if is_ml_ready else "not_loaded",
            "firebase": firebase_status,
        },
        **model_info,
    }


@router.get("/live")
async def liveness():
    """Process liveness independent of external dependency readiness."""
    return {"status": "alive"}
