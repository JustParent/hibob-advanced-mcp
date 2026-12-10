"""Record scope: each position's place in the organisation, from one scan."""

from __future__ import annotations

from typing import Any

from hibob_advanced_mcp.scope import (
    attach_scope_by_position,
    attach_scope_by_value,
    attach_scope_to_shaped,
    build_scope_index,
    scope_for,
)


def _row(
    position_id: int, department: str, manager: int | None = None
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "/position/id": {"value": position_id, "humanReadable": str(position_id)},
        "/position/department": {
            "value": f"dep-{department}",
            "humanReadable": department,
        },
    }
    if manager is not None:
        row["/position/managerPositionId"] = {"value": manager, "humanReadable": "x"}
    if position_id != 2:  # position 2 is vacant
        row["/position/filledBy"] = {"value": str(100 + position_id)}
    return row


ROWS = [
    _row(1, "Exec"),
    _row(2, "Sales", manager=1),
    _row(3, "Data", manager=2),
    _row(4, "Data", manager=3),
    _row(5, "Sales", manager=1),
]
INDEX = build_scope_index(ROWS)


def test_ancestors_run_from_the_direct_manager_to_the_top() -> None:
    assert INDEX["4"] == {
        "position_id": "4",
        "department": "Data",
        "department_id": "dep-Data",
        "manager_position_id": "3",
        "ancestor_position_ids": ["3", "2", "1"],
        "holder_employee_id": "104",
        # Position 2 is vacant, so it adds no one and the chain goes on.
        "ancestor_holder_employee_ids": ["103", "101"],
    }


def test_a_vacant_position_has_no_holder() -> None:
    assert INDEX["2"]["holder_employee_id"] is None
    assert INDEX["3"]["ancestor_holder_employee_ids"] == ["101"]


def test_a_position_with_no_manager_has_no_ancestors() -> None:
    assert INDEX["1"]["manager_position_id"] is None
    assert INDEX["1"]["ancestor_position_ids"] == []


def test_a_position_is_never_its_own_ancestor() -> None:
    for position_id, scope in INDEX.items():
        assert position_id not in scope["ancestor_position_ids"]


def test_a_cycle_in_the_reporting_data_ends_the_chain() -> None:
    index = build_scope_index([_row(1, "A", manager=2), _row(2, "A", manager=1)])
    assert index["1"]["ancestor_position_ids"] == ["2"]
    assert index["2"]["ancestor_position_ids"] == ["1"]


def test_a_manager_hibob_did_not_return_is_still_named() -> None:
    """The chain stops there: nothing is known above a missing position."""
    index = build_scope_index([_row(7, "A", manager=99)])
    assert index["7"]["ancestor_position_ids"] == ["99"]


def test_department_falls_back_to_the_raw_value_without_a_label() -> None:
    index = build_scope_index(
        [{"/position/id": {"value": 8}, "/position/department": {"value": 42}}]
    )
    assert index["8"]["department"] == "42"
    assert index["8"]["department_id"] == "42"


def test_rows_without_an_id_are_skipped() -> None:
    assert build_scope_index([{"/position/department": {"value": 1}}, "junk"]) == {}  # type: ignore[list-item]


def test_scope_for_matches_ints_and_strings_and_reports_unknown_as_none() -> None:
    assert scope_for(INDEX, 4) == INDEX["4"]
    assert scope_for(INDEX, "4") == INDEX["4"]
    assert scope_for(INDEX, 999) is None
    assert scope_for(INDEX, None) is None


def test_attach_by_value_reads_the_named_field() -> None:
    entries: list[dict[str, Any]] = [
        {"values": {"/positionOpening/id": "o1", "/positionOpening/positionId": 4}},
        {"values": {"/positionOpening/id": "o2", "/positionOpening/positionId": 999}},
        {"values": {"/positionOpening/id": "o3"}},
    ]
    attached = attach_scope_by_value(entries, INDEX, "/positionOpening/positionId")
    assert attached[0]["scope"] == INDEX["4"]
    assert attached[1]["scope"] is None
    assert attached[2]["scope"] is None
    assert "scope" not in entries[0]


def test_attach_by_position_reads_the_budget_owner() -> None:
    entries: list[dict[str, Any]] = [
        {"values": {}, "position": {"id": "3", "name": "P-3"}},
        {"values": {}, "position": None},
        {"values": {}},
    ]
    attached = attach_scope_by_position(entries, INDEX)
    assert attached[0]["scope"] == INDEX["3"]
    assert attached[1]["scope"] is None
    assert attached[2]["scope"] is None


def test_attach_to_shaped_reads_the_plain_id() -> None:
    attached = attach_scope_to_shaped([{"id": "5", "name": "P-5"}, {"id": None}], INDEX)
    assert attached[0]["scope"] == INDEX["5"]
    assert attached[1]["scope"] is None
