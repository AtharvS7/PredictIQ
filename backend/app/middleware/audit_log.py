"""Request IDs, response protections and structured, route-only audit logs."""
import time
from uuid import uuid4

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = structlog.get_logger("audit")

_SKIP_PATHS = frozenset({"/health", "/api/v1/health", "/docs", "/openapi.json", "/redoc", "/favicon.ico"})


class AuditLogMiddleware:
    """Observe streaming HTTP responses without buffering or spawning extra tasks."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        await self.dispatch(scope, receive, send)

    async def dispatch(self, scope: Scope, receive: Receive, send: Send) -> None:
        started = time.perf_counter()
        state = scope.setdefault("state", {})
        request_id = state["request_id"] = str(uuid4())
        status = 500

        async def respond(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Frame-Options"] = "DENY"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                headers["X-XSS-Protection"] = "1; mode=block"
                if scope["path"].startswith("/api/v1/shared/") or "authorization" in Headers(scope=scope):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, respond)
        finally:
            if scope["path"] not in _SKIP_PATHS:
                logger.info(
                    "api_request",
                    method=scope["method"],
                    path=getattr(scope.get("route"), "path", "unmatched"),
                    status=status,
                    duration_ms=round((time.perf_counter() - started) * 1000, 1),
                    user=state.get("user_id", "anonymous"),
                    request_id=request_id,
                )
