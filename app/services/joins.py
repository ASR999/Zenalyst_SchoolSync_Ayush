"""Whether two clean tables can be joined safely on a column each."""
from __future__ import annotations

from typing import Any

from app.db.joins import join_facts
from app.db.store import TenantStore, VersionRecord
from app.errors import invalid
from app.rules.design import Column
from app.rules.joins import judge
from app.services.datasets import completed_build, version_to_read


def check_join(store: TenantStore, left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Each side is {dataset, column (a meaning), version (optional)}."""
    left_version = version_to_read(store, left["dataset"], left.get("version"))
    right_version = version_to_read(store, right["dataset"], right.get("version"))
    left_column = _column(left_version, left, "left")
    right_column = _column(right_version, right, "right")
    if left_column.type != right_column.type:
        raise invalid(f"The columns have different types ({left_column.type} on the left, {right_column.type} on the "
                      "right), so their values cannot be compared. Pick columns of the same type.")
    facts = join_facts(store.conn,
                       completed_build(store, left["dataset"], left_version), left_column.meaning,
                       left_column.type == "text",
                       completed_build(store, right["dataset"], right_version), right_column.meaning)
    return judge(facts)


def _column(version: VersionRecord, side: dict[str, Any], name: str) -> Column:
    for column in version.design:
        if column.meaning == side["column"]:
            return column
    raise invalid(f"The {name} side: version {version.number} of {side['dataset']!r} has no column with "
                  f"meaning {side['column']!r}. Its meanings are {', '.join(c.meaning for c in version.design)}.")
