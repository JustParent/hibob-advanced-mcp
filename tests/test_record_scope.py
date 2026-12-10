"""HIBOB_RECORD_SCOPE: every record a read tool returns carries its scope."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx
from mcp.server.fastmcp import FastMCP

from conftest import call_tool, hibob_position_search
from hibob_advanced_mcp.config import (
    ENV_RECORD_SCOPE,
    load_settings,
    record_scope_enabled,
)

POSITION_SEARCH = "/objects/position/search"
OPENING_SEARCH = "/positions/position-openings/search"
BUDGET_SEARCH = "/positions/position-budget/search"


def _position(
    position_id: int, department: str, manager: int | None, budget: int | None = None
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "/position/id": {"value": position_id, "humanReadable": str(position_id)},
        "/position/name": {
            "value": f"P-{position_id}",
            "humanReadable": f"P-{position_id}",
        },
        "/position/status": {"value": "filled", "humanReadable": "Filled"},
        "/position/department": {
            "value": f"dep-{department}",
            "humanReadable": department,
        },
    }
    if manager is not None:
        row["/position/managerPositionId"] = {"value": manager, "humanReadable": "x"}
    if position_id != 2:  # position 2 is vacant
        row["/position/filledBy"] = {
            "value": str(100 + position_id),
            "humanReadable": f"Person {position_id}",
        }
    if budget is not None:
        row["/position/budget"] = {"value": budget, "humanReadable": str(budget)}
    return row


# 1 (Exec) > 2 (Sales) > 3 (Data) > 4 (Data); 5 (Sales) also under 1.
COMPANY = [
    _position(1, "Exec", None),
    _position(2, "Sales", 1),
    _position(3, "Data", 2),
    _position(4, "Data", 3, budget=40),
    _position(5, "Sales", 1, budget=50),
]

SCOPE_4 = {
    "position_id": "4",
    "department": "Data",
    "department_id": "dep-Data",
    "manager_position_id": "3",
    "ancestor_position_ids": ["3", "2", "1"],
    "holder_employee_id": "104",
    "ancestor_holder_employee_ids": ["103", "101"],
}
SCOPE_5 = {
    "position_id": "5",
    "department": "Sales",
    "department_id": "dep-Sales",
    "manager_position_id": "1",
    "ancestor_position_ids": ["1"],
    "holder_employee_id": "105",
    "ancestor_holder_employee_ids": ["101"],
}


def _opening(opening_id: str, position_id: int) -> dict[str, Any]:
    return {
        "/positionOpening/id": {"value": opening_id},
        "/positionOpening/positionId": {"value": position_id},
        "/positionOpening/status": {"value": "vacant"},
    }


def _budget(budget_id: int) -> dict[str, Any]:
    return {
        "/positionBudget/id": {"value": budget_id},
        "/positionBudget/convertedTotalCostCurrencyValue": {
            "value": {"value": 1000, "currency": "EUR"}
        },
    }


@pytest.fixture
def scoped_server(server_factory) -> FastMCP:
    return server_factory(record_scope=True)


@pytest.fixture
def positions(mock_api: respx.MockRouter) -> respx.Route:
    return mock_api.post(POSITION_SEARCH).mock(
        side_effect=hibob_position_search(COMPANY)
    )


# ------------------------------------------------------------------ setting


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " True "])
def test_record_scope_truthy_values(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv(ENV_RECORD_SCOPE, value)
    assert record_scope_enabled() is True
    assert load_settings().record_scope is True


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off", "maybe"])
def test_record_scope_falsy_values(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(ENV_RECORD_SCOPE, value)
    assert record_scope_enabled() is False


def test_record_scope_is_off_when_unset() -> None:
    assert load_settings().record_scope is False


async def test_off_by_default_adds_nothing_and_costs_no_extra_call(
    mcp_server: FastMCP, positions: respx.Route
) -> None:
    result = json.loads(
        await call_tool(
            mcp_server, "hibob_search_positions", {"fields": ["/position/name"]}
        )
    )

    assert positions.call_count == 1
    assert all("scope" not in entry for entry in result["entries"])
    assert "/position/id" not in result["entries"][0]["values"]


# -------------------------------------------------------------- positions


async def test_search_positions_attaches_scope_even_when_id_was_not_asked_for(
    scoped_server: FastMCP, positions: respx.Route
) -> None:
    result = json.loads(
        await call_tool(
            scoped_server, "hibob_search_positions", {"fields": ["/position/name"]}
        )
    )

    by_id = {entry["values"]["/position/id"]: entry for entry in result["entries"]}
    assert by_id[4]["scope"] == SCOPE_4
    assert by_id[1]["scope"]["ancestor_position_ids"] == []
    # The search itself, then the scope scan.
    assert positions.call_count == 2
    first = json.loads(positions.calls[0].request.content)
    assert first["fields"] == ["/position/id", "/position/name"]


async def test_scope_scan_is_shared_between_calls(
    scoped_server: FastMCP, positions: respx.Route
) -> None:
    for _ in range(2):
        await call_tool(
            scoped_server, "hibob_search_positions", {"fields": ["/position/id"]}
        )

    assert positions.call_count == 3


async def test_positions_under_takes_scope_from_its_own_scan(
    scoped_server: FastMCP, positions: respx.Route
) -> None:
    result = json.loads(
        await call_tool(scoped_server, "hibob_get_positions_under", {"position": "2"})
    )

    assert positions.call_count == 1
    assert result["root"]["scope"]["position_id"] == "2"
    assert [p["id"] for p in result["positions"]] == ["3", "4"]
    assert result["positions"][1]["scope"] == SCOPE_4


# --------------------------------------------------------------- openings


async def test_search_openings_attaches_the_position_scope(
    scoped_server: FastMCP, mock_api: respx.MockRouter, positions: respx.Route
) -> None:
    openings = mock_api.post(OPENING_SEARCH).mock(
        return_value=httpx.Response(
            200, json={"values": [[_opening("o1", 4)], [_opening("o2", 999)]]}
        )
    )

    result = json.loads(
        await call_tool(
            scoped_server,
            "hibob_search_position_openings",
            {"fields": ["/positionOpening/id"]},
        )
    )

    sent = json.loads(openings.calls.last.request.content)
    assert sent["fields"] == ["/positionOpening/positionId", "/positionOpening/id"]
    assert result["entries"][0]["scope"] == SCOPE_4
    # An opening whose position is unknown says so rather than going unmarked.
    assert result["entries"][1]["scope"] is None


async def test_openings_for_positions_attaches_the_position_scope(
    scoped_server: FastMCP, mock_api: respx.MockRouter, positions: respx.Route
) -> None:
    mock_api.post(OPENING_SEARCH).mock(
        return_value=httpx.Response(
            200, json={"values": [[_opening("o1", 4)], [_opening("o2", 5)]]}
        )
    )

    result = json.loads(
        await call_tool(
            scoped_server, "hibob_get_openings_for_positions", {"position_ids": ["5"]}
        )
    )

    assert [entry["scope"] for entry in result["entries"]] == [SCOPE_5]


# ------------------------------------------------------- budgets and costs


async def test_budget_search_attaches_the_owning_position_scope(
    scoped_server: FastMCP, mock_api: respx.MockRouter, positions: respx.Route
) -> None:
    mock_api.post(BUDGET_SEARCH).mock(
        return_value=httpx.Response(
            200, json={"values": [[_budget(40)], [_budget(77)]]}
        )
    )

    result = json.loads(
        await call_tool(
            scoped_server,
            "hibob_search_position_budgets",
            # Scope needs the owner, so it is looked up even when not asked for.
            {"fields": ["/positionBudget/id"], "include_position": False},
        )
    )

    assert result["entries"][0]["position"]["id"] == "4"
    assert result["entries"][0]["scope"] == SCOPE_4
    # A budget no position references has no scope to give.
    assert result["entries"][1]["scope"] is None


async def test_position_costs_attaches_scope(
    scoped_server: FastMCP, mock_api: respx.MockRouter, positions: respx.Route
) -> None:
    mock_api.post(BUDGET_SEARCH).mock(
        return_value=httpx.Response(200, json={"values": [_budget(40)]})
    )

    result = json.loads(
        await call_tool(
            scoped_server, "hibob_get_position_costs", {"position_ids": ["4"]}
        )
    )

    assert [entry["scope"] for entry in result["entries"]] == [SCOPE_4]


# ---------------------------------------------------------------- failure


async def test_a_failed_scope_scan_returns_the_records_unscoped_and_says_so(
    scoped_server: FastMCP, mock_api: respx.MockRouter
) -> None:
    mock_api.post(OPENING_SEARCH).mock(
        return_value=httpx.Response(200, json={"values": [[_opening("o1", 4)]]})
    )
    mock_api.post(POSITION_SEARCH).mock(return_value=httpx.Response(403, json={}))

    result = json.loads(
        await call_tool(
            scoped_server,
            "hibob_search_position_openings",
            {"fields": ["/positionOpening/id"]},
        )
    )

    assert result["count"] == 1
    assert "scope" not in result["entries"][0]
    assert result["scope_error"]
