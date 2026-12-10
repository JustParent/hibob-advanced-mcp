"""Record scope: where each record sits in the organisation.

A caller that restricts what a person may see (for example a result filter
that keeps only the positions reporting to them, or only those in their
department) has to decide record by record. HiBob's records do not carry what
that decision needs: a position names only its direct manager's position, an
opening names only its position, and a budget names nothing at all.

These pure functions turn one scan of every position into an index, and
attach the same ``scope`` object to every record whichever tool returned it:

    {"position_id": "4", "department": "Data", "department_id": "1",
     "manager_position_id": "2", "ancestor_position_ids": ["2", "1"],
     "holder_employee_id": "77", "ancestor_holder_employee_ids": ["52", "9"]}

``ancestor_holder_employee_ids`` is the same chain as employee IDs, so a caller
that knows only who is asking (their HiBob employee ID) can test "does this
report to me?" without first finding their position. A vacant position in the
chain has no holder and is skipped; the chain continues above it.

``ancestor_position_ids`` runs from the direct manager's position up to the
top. A record whose position is unknown gets ``None``, which is a real state
and is reported rather than left off, so a filter can refuse it.
"""

from __future__ import annotations

from typing import Any

from .envelopes import normalize_id
from .hierarchy import POSITION_FILLED_BY_FIELD

POSITION_ID_FIELD = "/position/id"
POSITION_DEPARTMENT_FIELD = "/position/department"
POSITION_MANAGER_FIELD = "/position/managerPositionId"

# What the scope scan requests, and no more: it can run on every read.
SCOPE_FIELDS: tuple[str, ...] = (
    POSITION_ID_FIELD,
    POSITION_DEPARTMENT_FIELD,
    POSITION_MANAGER_FIELD,
    POSITION_FILLED_BY_FIELD,
)

SCOPE_KEY = "scope"

ScopeIndex = dict[str, dict[str, Any]]


def _cell(row: dict[str, Any], field: str) -> tuple[Any, Any]:
    """A search cell's raw value and label."""
    cell = row.get(field)
    if isinstance(cell, dict) and ("value" in cell or "humanReadable" in cell):
        return cell.get("value"), cell.get("humanReadable")
    return cell, None


def _id_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = normalize_id(value)
    return text or None


def build_scope_index(position_rows: list[dict[str, Any]]) -> ScopeIndex:
    """Map each position's ID to its scope, from raw position search rows.

    A position already visited is not walked again, so a cycle in the
    reporting data ends the chain rather than looping.
    """
    managers: dict[str, str | None] = {}
    departments: dict[str, tuple[str | None, str | None]] = {}
    holders: dict[str, str | None] = {}
    for row in position_rows:
        if not isinstance(row, dict):
            continue
        position_id = _id_or_none(_cell(row, POSITION_ID_FIELD)[0])
        if position_id is None:
            continue
        managers[position_id] = _id_or_none(_cell(row, POSITION_MANAGER_FIELD)[0])
        holders[position_id] = _id_or_none(_cell(row, POSITION_FILLED_BY_FIELD)[0])
        raw, label = _cell(row, POSITION_DEPARTMENT_FIELD)
        department_id = _id_or_none(raw)
        departments[position_id] = (
            str(label) if label is not None else department_id,
            department_id,
        )

    index: ScopeIndex = {}
    for position_id, manager_id in managers.items():
        ancestors: list[str] = []
        seen = {position_id}
        current = manager_id
        while current is not None and current not in seen:
            ancestors.append(current)
            seen.add(current)
            current = managers.get(current)
        ancestor_holders = [
            holders[a] for a in ancestors if holders.get(a) is not None
        ]
        department, department_id = departments[position_id]
        index[position_id] = {
            "position_id": position_id,
            "department": department,
            "department_id": department_id,
            "manager_position_id": manager_id,
            "ancestor_position_ids": ancestors,
            "holder_employee_id": holders[position_id],
            "ancestor_holder_employee_ids": ancestor_holders,
        }
    return index


def scope_for(index: ScopeIndex, position_id: Any) -> dict[str, Any] | None:
    """The scope of one position, or ``None`` when the position is unknown."""
    key = _id_or_none(position_id)
    return None if key is None else index.get(key)


def attach_scope_by_value(
    entries: list[dict[str, Any]], index: ScopeIndex, position_id_field: str
) -> list[dict[str, Any]]:
    """Add ``scope`` to flattened search entries, reading the position ID
    from ``position_id_field`` in each entry's ``values``."""
    attached: list[dict[str, Any]] = []
    for entry in entries:
        values = entry.get("values")
        position_id = (
            values.get(position_id_field) if isinstance(values, dict) else None
        )
        attached.append({**entry, SCOPE_KEY: scope_for(index, position_id)})
    return attached


def attach_scope_by_position(
    entries: list[dict[str, Any]], index: ScopeIndex
) -> list[dict[str, Any]]:
    """Add ``scope`` to budget entries, reading the position ID from the
    ``position`` object the budget search attaches to each one."""
    attached: list[dict[str, Any]] = []
    for entry in entries:
        position = entry.get("position")
        position_id = position.get("id") if isinstance(position, dict) else None
        attached.append({**entry, SCOPE_KEY: scope_for(index, position_id)})
    return attached


def attach_scope_to_shaped(
    positions: list[dict[str, Any]], index: ScopeIndex
) -> list[dict[str, Any]]:
    """Add ``scope`` to reporting-tree positions, which carry a plain ``id``."""
    return [
        {**position, SCOPE_KEY: scope_for(index, position.get("id"))}
        for position in positions
    ]
