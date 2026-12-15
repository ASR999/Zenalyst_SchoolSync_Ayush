"""Request bodies, as fixed by openapi.yaml.

Types are strict: "true" is not a boolean and "5" is not a number. Rules that span several fields
(a date needs a format, meanings are unique) live in app.rules.design, because they must also hold
after a person's changes are merged in.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, StrictBool, StrictFloat, StrictInt, StrictStr

from app.rules.design import COLUMN_TYPES, MEANINGS

Meaning = Literal[MEANINGS]  # type: ignore[valid-type]
ColumnType = Literal[COLUMN_TYPES]  # type: ignore[valid-type]
DATASET_PATTERN = r"^[a-z][a-z0-9_]{0,62}$"


def _no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain a NUL character")
    return value


# Text from a client. PostgreSQL text cannot hold NUL, so it is refused here with a clear 422.
Text = Annotated[StrictStr, AfterValidator(_no_nul)]


class ColumnIn(BaseModel):
    source_name: Text = Field(min_length=1, max_length=200)
    meaning: Meaning
    type: ColumnType
    format: Text | None = None
    can_be_empty: StrictBool
    part_of_id: StrictBool
    empty_values: list[Text] = Field(default_factory=list)
    confidence: StrictFloat | StrictInt | None = Field(default=None, ge=0, le=1)


class SuggestionIn(BaseModel):
    tenant_id: Text | None = None
    dataset: StrictStr = Field(pattern=DATASET_PATTERN)
    columns: list[ColumnIn] = Field(min_length=1)


class ColumnChange(BaseModel):
    """A person's change to one column. Only the fields given change."""

    source_name: Text
    meaning: Meaning | None = None
    type: ColumnType | None = None
    format: Text | None = None
    can_be_empty: StrictBool | None = None
    part_of_id: StrictBool | None = None
    empty_values: list[Text] | None = None


class ApprovalIn(BaseModel):
    approved_by: Text | None = None
    columns: list[ColumnChange] = Field(default_factory=list)


class BuildIn(BaseModel):
    version: StrictInt


class JoinSide(BaseModel):
    dataset: Text
    column: Meaning
    version: StrictInt | None = None


class JoinIn(BaseModel):
    left: JoinSide
    right: JoinSide
