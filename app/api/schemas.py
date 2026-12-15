"""Request bodies, as fixed by openapi.yaml.

Types are strict: "true" is not a boolean and "5" is not a number. Rules that span several fields
(a date needs a format, meanings are unique) live in app.rules.design, because they must also hold
after a person's changes are merged in.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt, StrictStr

from app.rules.design import COLUMN_TYPES, MEANINGS

Meaning = Literal[MEANINGS]  # type: ignore[valid-type]
ColumnType = Literal[COLUMN_TYPES]  # type: ignore[valid-type]
DATASET_PATTERN = r"^[a-z][a-z0-9_]{0,62}$"


class ColumnIn(BaseModel):
    source_name: StrictStr = Field(min_length=1, max_length=200)
    meaning: Meaning
    type: ColumnType
    format: StrictStr | None = None
    can_be_empty: StrictBool
    part_of_id: StrictBool
    empty_values: list[StrictStr] = Field(default_factory=list)
    confidence: StrictFloat | StrictInt | None = Field(default=None, ge=0, le=1)


class SuggestionIn(BaseModel):
    tenant_id: StrictStr | None = None
    dataset: StrictStr = Field(pattern=DATASET_PATTERN)
    columns: list[ColumnIn] = Field(min_length=1)


class ColumnChange(BaseModel):
    """A person's change to one column. Only the fields given change."""

    source_name: StrictStr
    meaning: Meaning | None = None
    type: ColumnType | None = None
    format: StrictStr | None = None
    can_be_empty: StrictBool | None = None
    part_of_id: StrictBool | None = None
    empty_values: list[StrictStr] | None = None


class ApprovalIn(BaseModel):
    approved_by: StrictStr | None = None
    columns: list[ColumnChange] = Field(default_factory=list)


class BuildIn(BaseModel):
    version: StrictInt


class JoinSide(BaseModel):
    dataset: StrictStr
    column: Meaning
    version: StrictInt | None = None


class JoinIn(BaseModel):
    left: JoinSide
    right: JoinSide
