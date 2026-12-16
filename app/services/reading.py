"""Pages of clean rows and rejected values.

A cursor is the position of the last row returned plus the version it came from, encoded as an
opaque token. Following a cursor stays on that version, so a reader walking a table page by page
never mixes versions even if the version readers see changes part way through.
"""
from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from app.db import reading
from app.db.store import TenantStore
from app.errors import invalid
from app.services.datasets import readable_build

ROW_POSITION = (str, int, int)            # source_file, source_row, raw id
REJECTED_POSITION = (str, int, str, int)  # source_file, source_row, column ('' if none), raw id


def rows_page(store: TenantStore, dataset: str, version: int | None, limit: int, cursor: str | None) -> str:
    """The page as JSON text: row values are written by PostgreSQL, exactly as stored."""
    after = None
    if cursor is not None:
        version, after = _decode(cursor, version, ROW_POSITION)
    saved, build_id = readable_build(store, dataset, version)
    rows = reading.clean_rows(store.conn, build_id, saved.design, after, limit + 1)
    next_cursor = _encode(saved.number, rows[limit - 1][0]) if len(rows) > limit else None
    return (f'{{"dataset": {json.dumps(dataset)}, "version": {saved.number}, '
            f'"rows": [{", ".join(text for _, text in rows[:limit])}], "next_cursor": {json.dumps(next_cursor)}}}')


def rejected_page(store: TenantStore, dataset: str, version: int, limit: int, cursor: str | None) -> dict[str, Any]:
    after = None
    if cursor is not None:
        version, after = _decode(cursor, version, REJECTED_POSITION)
    saved, build_id = readable_build(store, dataset, version)
    items = reading.rejected_values(store.conn, build_id, after, limit + 1)
    next_cursor = _encode(saved.number, items[limit - 1][0]) if len(items) > limit else None
    return {"dataset": dataset, "version": saved.number, "items": [item for _, item in items[:limit]],
            "next_cursor": next_cursor}


def _encode(version: int, position: tuple) -> str:
    return base64.urlsafe_b64encode(json.dumps({"v": version, "p": list(position)}).encode()).decode().rstrip("=")


def _decode(cursor: str, version: int | None, shape: tuple[type, ...]) -> tuple[int, tuple]:
    """The cursor's version and position. 422 if it is malformed or was made for another version."""
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        cursor_version, position = data["v"], tuple(data["p"])
        valid = _is(cursor_version, int) and len(position) == len(shape) and all(map(_is, position, shape))
    except (ValueError, KeyError, TypeError, binascii.Error):
        valid = False
    if not valid:
        raise invalid("The cursor is not one this service gave out. Start again without a cursor.")
    if version is not None and version != cursor_version:
        raise invalid(f"The cursor belongs to version {cursor_version}, not version {version}. "
                      "Leave out version, or start again without a cursor.")
    return cursor_version, position


def _is(value: Any, kind: type) -> bool:
    if isinstance(value, str) and "\x00" in value:
        return False
    return isinstance(value, kind) and not isinstance(value, bool)
