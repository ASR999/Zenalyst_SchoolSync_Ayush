"""A table design: its columns, normalised and validated.

The API layer checks field types; the rules here cover what depends on several fields at once,
and they run again after a person's changes are merged in.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.rules.values import DATE_FORMATS, WHITESPACE

MEANINGS = (
    "student_id", "student_name", "class", "section", "date_of_birth", "admission_date", "house",
    "class_teacher", "room", "class_strength", "date", "attendance_status", "subject", "exam",
    "exam_date", "marks", "max_marks", "remarks", "other",
)
COLUMN_TYPES = ("text", "integer", "decimal", "date", "boolean")
NUMERIC_TYPES = frozenset({"integer", "decimal"})
OVERRIDABLE_FIELDS = ("meaning", "type", "format", "can_be_empty", "part_of_id", "empty_values")


class DesignError(ValueError):
    """The design is invalid. The message says what to change."""


@dataclass(frozen=True)
class Column:
    source_name: str
    meaning: str
    type: str
    can_be_empty: bool
    part_of_id: bool
    format: str | None = None
    empty_values: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "source_name": self.source_name,
            "meaning": self.meaning,
            "type": self.type,
            "can_be_empty": self.can_be_empty,
            "part_of_id": self.part_of_id,
            "empty_values": list(self.empty_values),
        }
        if self.format is not None:
            out["format"] = self.format
        return out


Design = tuple[Column, ...]


def make_design(columns: Iterable[Mapping[str, Any]]) -> Design:
    """Normalise and validate a list of column dicts.

    `confidence` and any other extra field is dropped: it is the AI's opinion, not part of the design.
    """
    design = tuple(_make_column(c) for c in columns)
    if not design:
        raise DesignError("A design needs at least one column.")
    _require_unique(design, "source_name", "Two columns read the same source column {!r}.")
    _require_unique(design, "meaning", "Two columns have the meaning {!r}; each meaning can be used once.")
    return design


def apply_changes(design: Design, changes: Iterable[Mapping[str, Any]]) -> Design:
    """Merge a person's column changes into a design, by source_name. Only the fields given change."""
    by_name = {c.source_name: c.to_dict() for c in design}
    for change in changes:
        name = change.get("source_name")
        if name not in by_name:
            raise DesignError(f"There is no column {name!r} in this suggestion; changes can only edit its columns.")
        by_name[name].update({k: v for k, v in change.items() if k in OVERRIDABLE_FIELDS})
    return make_design(by_name[c.source_name] for c in design)


def id_columns(design: Design) -> Design:
    return tuple(c for c in design if c.part_of_id)


def same_design(a: Design, b: Design) -> bool:
    """Equal designs, ignoring column order."""
    return {c.source_name: c for c in a} == {c.source_name: c for c in b}


def _make_column(raw: Mapping[str, Any]) -> Column:
    name = raw["source_name"]
    _require_text(name, "A column's source_name")
    if raw["meaning"] not in MEANINGS:
        raise DesignError(f"Column {name!r}: meaning {raw['meaning']!r} is not one of {', '.join(MEANINGS)}.")
    if raw["type"] not in COLUMN_TYPES:
        raise DesignError(f"Column {name!r}: type {raw['type']!r} is not one of {', '.join(COLUMN_TYPES)}.")

    for flag in ("can_be_empty", "part_of_id"):
        if not isinstance(raw[flag], bool):
            raise DesignError(f"Column {name!r}: {flag} must be true or false.")

    fmt = raw.get("format")
    if raw["type"] == "date":
        if fmt not in DATE_FORMATS:
            raise DesignError(
                f"Column {name!r} is a date, so it needs a format: one of {', '.join(DATE_FORMATS)}."
            )
    else:
        fmt = None  # a format only means something for dates

    empty_values = []
    for value in raw.get("empty_values") or ():
        _require_text(value, f"Column {name!r}: an empty value")
        value = value.strip(WHITESPACE)
        if value and value not in empty_values:
            empty_values.append(value)

    return Column(
        source_name=name,
        meaning=raw["meaning"],
        type=raw["type"],
        can_be_empty=raw["can_be_empty"],
        part_of_id=raw["part_of_id"],
        format=fmt,
        empty_values=tuple(sorted(empty_values)),
    )


def _require_text(value: Any, what: str) -> None:
    if not isinstance(value, str):
        raise DesignError(f"{what} must be text.")
    if "\x00" in value:
        raise DesignError(f"{what} contains a NUL character, which no raw row can contain.")


def _require_unique(design: Design, field: str, message: str) -> None:
    seen: set[str] = set()
    for column in design:
        value = getattr(column, field)
        if value in seen:
            raise DesignError(message.format(value))
        seen.add(value)
