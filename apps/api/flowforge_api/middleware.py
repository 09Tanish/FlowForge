"""Request identifiers, access logging and the last-resort error handler."""

import logging
import re
import time
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from flowforge_api.errors import error_response
from flowforge_shared import metrics
from flowforge_shared.logging import request_id_var
from flowforge_shared.metric_catalogue import OTHER

REQUEST_ID_HEADER = "X-Request-ID"
NOTHING_ALLOWED = "default-src 'none'; frame-ancestors 'none'"
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

logger = logging.getLogger("flowforge_api.access")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._run_lifespan(scope, receive, send)
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # A caller's id is kept for tracing across services, but only if it is safe to log.
        supplied = Headers(scope=scope).get(REQUEST_ID_HEADER, "")
        request_id = supplied if _SAFE_REQUEST_ID.fullmatch(supplied) else str(uuid4())
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status: int | None = None
        outcome = 500  # Only for the metrics: whatever isn't answered to its end is a failure.
        state = scope["app"].state
        state.requests_in_progress += 1

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                if scope["path"].startswith("/api/"):  # Not the pages for developers.
                    headers["Cache-Control"] = "no-store"
                    headers["Content-Security-Policy"] = NOTHING_ALLOWED
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
            outcome = status or 500
        except Exception as error:
            if isinstance(error, ClientDisconnect):
                outcome = 499  # Nobody waits for the answer any more. That isn't our failure.
            logger.exception("Unhandled error")
            if status is not None:
                raise  # The response has begun, so the server has to drop the connection.
            response = error_response(500, "Something went wrong on the server.")
            await response(scope, receive, send_with_id)
        finally:
            state.requests_in_progress -= 1
            state.large_requests -= scope.get("state", {}).get("is_large", False)
            seconds = time.perf_counter() - started
            _measure(scope, outcome, seconds)
            logger.info(
                "Request handled",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "duration_ms": round(seconds * 1000, 2),
                },
            )
            request_id_var.reset(token)

    async def _run_lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_without_trace(message: Message) -> None:
            # Starlette puts a formatted stack trace in "message", which the server would log.
            await send({"type": message["type"]})

        try:
            await self.app(scope, receive, send_without_trace)
        except Exception:
            logger.exception("Startup or shutdown failed")
            raise


def _measure(scope: Scope, status: int, seconds: float) -> None:
    if not metrics.is_on():
        return
    # The router leaves the route here. A path with a method that it doesn't have is unknown too.
    route = scope.get("route")
    known = scope["method"] in (getattr(route, "methods", None) or ())
    metrics.observe(
        "flowforge_http_request_seconds",
        seconds,
        route=getattr(route, "path_format", OTHER) if known else OTHER,
        method=scope["method"],
        # 3xx, which only corrects a slash at the end, is a success. A final status is never 1xx.
        status="5xx" if status >= 500 else "4xx" if status >= 400 else "2xx",  # noqa: PLR2004
    )
