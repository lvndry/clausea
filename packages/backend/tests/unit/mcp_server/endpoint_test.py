from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from src.mcp_server.endpoint import McpEndpointMiddleware, run_mcp_server


def _app(rate_limit: str = "100/minute") -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        async with run_mcp_server(app):
            yield

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(McpEndpointMiddleware, rate_limit=rate_limit)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "healthy"}

    return app


def _list_tools(client: TestClient, path: str = "/mcp", client_ip: str = "203.0.113.1") -> Any:
    response: Response = client.post(
        path,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={
            "Accept": "application/json, text/event-stream",
            "X-Forwarded-For": client_ip,
        },
    )
    return response


def test_lists_tools_with_and_without_a_trailing_slash() -> None:
    with TestClient(_app()) as client:
        for path in ("/mcp", "/mcp/"):
            response = _list_tools(client, path)
            assert response.status_code == 200
            assert len(response.json()["result"]["tools"]) == 3


def test_rate_limit_applies_per_client_and_only_to_mcp() -> None:
    with TestClient(_app(rate_limit="2/minute")) as client:
        assert [_list_tools(client).status_code for _ in range(3)] == [200, 200, 429]
        assert _list_tools(client, client_ip="203.0.113.2").status_code == 200
        assert client.get("/health").status_code == 200


def test_server_can_restart_in_the_same_process() -> None:
    app = _app()
    for _ in range(2):
        with TestClient(app) as client:
            assert _list_tools(client).status_code == 200


def test_answers_503_when_the_server_is_not_running() -> None:
    assert _list_tools(TestClient(_app())).status_code == 503
