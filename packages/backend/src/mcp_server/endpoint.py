"""Serves the MCP server over Streamable HTTP at /mcp inside the API process."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from limits import parse
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from src.core.config import config
from src.core.tier_deps import get_client_ip
from src.mcp_server.server import mcp_server

MCP_PATH = "/mcp"


@asynccontextmanager
async def run_mcp_server(app: FastAPI) -> AsyncGenerator[None]:
    """Accept MCP requests on *app* for the duration of the context."""
    app.state.mcp_app = mcp_server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        host="0.0.0.0",  # noqa: S104  # nosec B104
    )
    try:
        async with mcp_server.session_manager.run():
            yield
    finally:
        app.state.mcp_app = None


class McpEndpointMiddleware:
    """Answers /mcp directly, with its own per-client rate limit.

    The endpoint is public: it only returns analysis that is already public on product pages.
    It sits in front of the API middleware because SlowAPI does not limit mounted ASGI apps.
    """

    def __init__(self, app: ASGIApp, rate_limit: str | None = None) -> None:
        self.app = app
        self.rate_limit = parse(rate_limit or config.api.mcp_rate_limit)
        self.rate_limiter = FixedWindowRateLimiter(MemoryStorage())

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].rstrip("/") != MCP_PATH:
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        mcp_app = getattr(request.app.state, "mcp_app", None)
        if mcp_app is None:
            response = JSONResponse({"detail": "MCP server is not running."}, status_code=503)
            await response(scope, receive, send)
            return
        if not self.rate_limiter.hit(self.rate_limit, get_client_ip(request)):
            response = JSONResponse(
                {"detail": "Too many requests. Please try again later."}, status_code=429
            )
            await response(scope, receive, send)
            return
        await mcp_app({**scope, "path": MCP_PATH}, receive, send)
