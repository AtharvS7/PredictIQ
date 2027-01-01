"""
PredictIQ Backend — FastAPI Application Entry Point
"""
import asyncio
from contextlib import asynccontextmanager, suppress

import structlog
from app.api.v1.actuals import router as actuals_router
from app.api.v1.admin import router as admin_router
from app.api.v1.auth import router as auth_router
from app.api.v1.budgets import router as budgets_router
from app.api.v1.currencies import router as currencies_router
from app.api.v1.documents import router as documents_router
from app.api.v1.estimates import router as estimates_router
from app.api.v1.export import router as export_router
from app.api.v1.health import router as health_router
from app.api.v1.history import router as history_router
from app.api.v1.profile import router as profile_router
from app.api.v1.shared import router as shared_router
from app.api.v1.workspaces import router as workspaces_router

# Load environment variables
from app.core.config import settings
from app.core.database import close_db_pool, init_db_pool
from app.core.rate_limit import limiter
from app.core.security import init_firebase
from app.middleware.audit_log import AuditLogMiddleware
from app.middleware.body_limit import BodyLimitMiddleware
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

# Configure structured logging
structlog.configure(
    processors=[
        structlog.stdlib.add_log_level,
        structlog.dev.ConsoleRenderer(),
    ],
    wrapper_class=structlog.stdlib.BoundLogger,
    context_class=dict,
    logger_factory=structlog.PrintLoggerFactory(),
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown events."""
    # Startup
    logger.info("starting_PredictIQ", env=settings.APP_ENV, version=settings.APP_VERSION)

    # Initialize Firebase Admin SDK
    init_firebase()

    # Initialize database connection pool
    await init_db_pool()
    from app.services.role_sync import reconcile_roles
    role_worker = asyncio.create_task(reconcile_roles())

    try:
        # Manual planning remains independent of model artifacts and benchmark data.
        if settings.RELEASE_MODE == "prediction":
            from app.services.benchmark import load_benchmark_data
            from app.services.ml_service import ml_service

            model_info = ml_service.get_model_info()
            load_benchmark_data()
        else:
            model_info = {"model_loaded": False, "model_mode": "disabled"}
        is_ready = model_info["model_loaded"]
        logger.info("ml_model_status", ready=is_ready, mode=model_info.get("model_mode"))

        # Startup diagnostics checklist
        logger.info("startup_checklist",
            model_loaded=is_ready,
            model_mode=model_info.get("model_mode", "unknown"),
            training_samples=model_info.get("training_samples", 0),
            cors_origins=settings.cors_origins,
            app_env=settings.APP_ENV,
        )

        yield
    finally:
        role_worker.cancel()
        with suppress(asyncio.CancelledError):
            await role_worker
        await close_db_pool()
        logger.info("shutting_down_PredictIQ")
app = FastAPI(
    title="PredictIQ API",
    description="Software engineering effort and cost estimation using empirical calibration",
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

# Rate limiting — prevents API abuse
app.add_middleware(SlowAPIMiddleware)
app.state.limiter = limiter
def handle_rate_limit(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, RateLimitExceeded):
        raise exc
    return _rate_limit_exceeded_handler(request, exc)


app.add_exception_handler(RateLimitExceeded, handle_rate_limit)

# CORS middleware — restrict to needed methods and headers only (S7)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization", "Content-Type", "Accept",
        "X-Request-ID", "X-Requested-With",
    ],
    expose_headers=["X-Request-ID"],
)

app.add_middleware(BodyLimitMiddleware)

# Emit standard headers and a privacy-safe audit event in one ASGI layer.
app.add_middleware(AuditLogMiddleware)


# Register API routers
app.include_router(health_router, prefix="/api/v1", tags=["Health"])
app.include_router(history_router, prefix="/api/v1", tags=["History and outcomes"])
app.include_router(workspaces_router, prefix="/api/v1", tags=["Workspaces"])
app.include_router(actuals_router, prefix="/api/v1", tags=["Actuals"])
app.include_router(budgets_router, prefix="/api/v1", tags=["Manual budgets"])
app.include_router(documents_router, prefix="/api/v1", tags=["Documents"])
app.include_router(estimates_router, prefix="/api/v1", tags=["Estimates"])
app.include_router(export_router, prefix="/api/v1", tags=["Export"])
app.include_router(currencies_router, prefix="/api/v1", tags=["Currencies"])
app.include_router(profile_router, prefix="/api/v1", tags=["Profile"])
app.include_router(auth_router, prefix="/api/v1", tags=["Auth"])
app.include_router(admin_router, prefix="/api/v1", tags=["Admin"])
app.include_router(shared_router, prefix="/api/v1", tags=["Shared estimates"])


@app.get("/")
async def root():
    """Root endpoint — API info."""
    return {
        "name": "PredictIQ API",
        "version": settings.APP_VERSION,
        "docs": "/docs",
        "health": "/api/v1/health",
    }

