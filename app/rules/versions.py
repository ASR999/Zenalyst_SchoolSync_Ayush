"""What changed between the latest saved version and a new design, and whether a person must approve it.

Columns are matched by source_name. Column order and the AI's confidence are not part of a design.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from app.rules.design import Column, Design


class ChangeType(StrEnum):
    FIRST_VERSION = "first_version"
    COLUMN_ADDED = "column_added"
    COLUMN_REMOVED = "column_removed"
    COLUMN_RENAMED = "column_renamed"
    TYPE_WIDENED = "type_widened"
    OTHER = "other"


@dataclass(frozen=True)
class Change:
    change_type: ChangeType | None  # None when the design is identical to the latest version
    reasons_for_review: tuple[str, ...] = ()

    @property
    def needs_person(self) -> bool:
        return bool(self.reasons_for_review)


def compare(previous: Design | None, new: Design) -> Change:
    if previous is None:
        return Change(ChangeType.FIRST_VERSION)

    old = {c.source_name: c for c in previous}
    cur = {c.source_name: c for c in new}
    added = [name for name in cur if name not in old]
    removed = [name for name in old if name not in cur]
    changed = [name for name in cur if name in old and cur[name] != old[name]]
    if not (added or removed or changed):
        return Change(None)

    change_type = _classify(old, cur, added, removed, changed)
    return Change(change_type, tuple(_reasons_for_review(change_type, old, cur, added, removed)))


def _classify(old: dict[str, Column], cur: dict[str, Column],
              added: list[str], removed: list[str], changed: list[str]) -> ChangeType:
    if changed:
        if not (added or removed) and all(_only_widened(old[n], cur[n]) for n in changed):
            return ChangeType.TYPE_WIDENED
        return ChangeType.OTHER
    if added and not removed:
        return ChangeType.COLUMN_ADDED
    if removed and not added:
        return ChangeType.COLUMN_REMOVED
    if len(added) == 1 and len(removed) == 1:
        a, r = cur[added[0]], old[removed[0]]
        if (a.meaning, a.type) == (r.meaning, r.type):
            return ChangeType.COLUMN_RENAMED
    return ChangeType.OTHER


def _only_widened(before: Column, after: Column) -> bool:
    """The only change is integer to decimal: every whole number is still a valid decimal."""
    return before.type == "integer" and after.type == "decimal" and replace(before, type="decimal") == after


def _reasons_for_review(change_type: ChangeType, old: dict[str, Column], cur: dict[str, Column],
                        added: list[str], removed: list[str]) -> list[str]:
    reasons = []
    if change_type is ChangeType.OTHER:
        reasons.append("the change is more than adding, removing or renaming a column, or widening a type")

    renamed = {removed[0]: added[0]} if change_type is ChangeType.COLUMN_RENAMED else {}
    for name in removed:
        if name not in renamed and not old[name].can_be_empty:
            reasons.append(f"it removes {name!r}, a column that could not be empty")

    old_id = {renamed.get(name, name) for name, c in old.items() if c.part_of_id}
    new_id = {name for name, c in cur.items() if c.part_of_id}
    if old_id != new_id:
        reasons.append(f"it changes the ID from {sorted(old_id)} to {sorted(new_id)}")
    return reasons
