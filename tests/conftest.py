"""Shared test fixtures.

Every test runs against a mocked HiBob API; nothing here touches the network.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
import pytest
import respx
from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent

from hibob_advanced_mcp import client as client_module
from hibob_advanced_mcp.cache import NamedListCache
from hibob_advanced_mcp.client import HiBobClient
from hibob_advanced_mcp.config import (
    ENV_API_HOST,
    ENV_HIDE_PEOPLE_DATA,
    ENV_READ_ONLY,
    ENV_RECORD_SCOPE,
    ENV_SERVICE_USER_ID,
    ENV_SERVICE_USER_TOKEN,
    load_settings,
)
from hibob_advanced_mcp.employees import register_employee_tools
from hibob_advanced_mcp.reports import register_reports_tools
from hibob_advanced_mcp.tasks import register_tasks_tools
from hibob_advanced_mcp.timeoff import register_timeoff_tools
from hibob_advanced_mcp.workforce_planning import register_workforce_planning_tools

API_BASE = "https://api.hibob.com/v1"
TEST_USER_ID = "svc-user-1"
TEST_TOKEN = "svc-token-1"
# The day the time off tools take as today.
TODAY = date(2026, 10, 13)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch):
    """Give every test a known environment and a fresh client singleton."""
    monkeypatch.setenv(ENV_SERVICE_USER_ID, TEST_USER_ID)
    monkeypatch.setenv(ENV_SERVICE_USER_TOKEN, TEST_TOKEN)
    monkeypatch.delenv(ENV_API_HOST, raising=False)
    monkeypatch.delenv(ENV_READ_ONLY, raising=False)
    monkeypatch.delenv(ENV_HIDE_PEOPLE_DATA, raising=False)
    monkeypatch.delenv(ENV_RECORD_SCOPE, raising=False)
    client_module.reset_client()
    yield
    client_module.reset_client()


@pytest.fixture
def mock_api():
    """Route all HiBob calls to a respx mock."""
    with respx.mock(base_url=API_BASE, assert_all_called=False) as router:
        yield router


@pytest.fixture
def recorded_sleeps() -> list[float]:
    return []


@pytest.fixture
def client(recorded_sleeps: list[float]) -> HiBobClient:
    """A client whose retry backoff is recorded instead of actually slept."""

    async def fake_sleep(delay: float) -> None:
        recorded_sleeps.append(delay)

    return HiBobClient(load_settings(), sleep=fake_sleep)


@pytest.fixture
def server_factory(client: HiBobClient, recorded_sleeps: list[float]):
    """Build a server whose tools talk to the test client."""

    async def fake_sleep(delay: float) -> None:
        recorded_sleeps.append(delay)

    def build(
        read_only: bool = False,
        list_cache: NamedListCache | None = None,
        hide_people_data: bool = False,
        record_scope: bool = False,
    ) -> FastMCP:
        mcp = FastMCP("hibob_advanced_mcp_test")
        register_workforce_planning_tools(
            mcp,
            read_only=read_only,
            client_factory=lambda: client,
            list_cache=list_cache,
            record_scope=record_scope,
        )
        register_tasks_tools(mcp, read_only=read_only, client_factory=lambda: client)
        register_employee_tools(
            mcp,
            read_only=read_only,
            hide_people_data=hide_people_data,
            client_factory=lambda: client,
            list_cache=list_cache,
            sleep=fake_sleep,
        )
        register_timeoff_tools(
            mcp,
            read_only=read_only,
            hide_people_data=hide_people_data,
            client_factory=lambda: client,
            list_cache=list_cache,
            today=lambda: TODAY,
        )
        register_reports_tools(mcp, client_factory=lambda: client)
        return mcp

    return build


@pytest.fixture
def mcp_server(server_factory) -> FastMCP:
    return server_factory()


def hibob_position_search(
    rows: list[dict[str, Any]],
) -> Callable[[httpx.Request], httpx.Response]:
    """Answer a position search as HiBob does: with only the fields asked for,
    and without "/position/filledBy" unless "/position/actualStartDate" was
    asked for too, which is how HiBob leaves some filled positions' holder
    out."""

    def respond(request: httpx.Request) -> httpx.Response:
        fields = set(json.loads(request.content)["fields"])
        if "/position/actualStartDate" not in fields:
            fields.discard("/position/filledBy")
        return httpx.Response(
            200, json=[{k: v for k, v in row.items() if k in fields} for row in rows]
        )

    return respond


async def call_tool(mcp: FastMCP, name: str, arguments: dict | None = None) -> str:
    """Invoke a tool and return its text result.

    Newer SDK versions return ``(content, structured)``; older ones return the
    content sequence alone.
    """
    result = await mcp.call_tool(name, arguments or {})
    content = result[0] if isinstance(result, tuple) else result
    return "".join(block.text for block in content if isinstance(block, TextContent))
