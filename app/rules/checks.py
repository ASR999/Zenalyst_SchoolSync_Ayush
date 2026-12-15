"""Turn facts about the raw rows into the checks a suggestion is judged on.

The database layer gathers the facts (counts and the first failing rows) in one pass over the
data. Nothing here touches the database, so every rule can be tested with hand-made facts.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from app.rules.design import NUMERIC_TYPES, Column, Design, id_columns
from app.rules.values import DATE_FORMATS

# Rule 1: a column passes if no more than 1 in 1,000 of its non-empty values fail to convert.
CAST_FAILURE_LIMIT = 0.001
SAMPLE_LIMIT = 10


@dataclass(frozen=True, order=True)
class RowRef:
    source_file: str
    source_row: int

    def to_dict(self) -> dict[str, str | int]:
        return {"source_file": self.source_file, "source_row": self.source_row}


@dataclass(frozen=True)
class Count:
    """How many rows have a property, and the first few of them in source order."""

    n: int = 0
    sample: tuple[RowRef, ...] = ()


@dataclass(frozen=True)
class ColumnFacts:
    present: bool             # the source column appears in at least one raw row
    non_empty: int = 0        # values that are not empty
    empty: Count = Count()
    cast_failed: Count = Count()     # non-empty values that do not convert to the column's type
    leading_zero: Count = Count()    # non-empty values with a leading zero followed by a digit
    date_valid: int = 0              # values that convert with the column's date format
    date_ambiguous: Count = Count()  # ...and would also convert with day and month swapped


@dataclass(frozen=True)
class TableFacts:
    rows: int
    columns: Mapping[str, ColumnFacts]  # by source_name
    id_empty: Count = Count()           # rows where any ID column is empty
    id_complete: int = 0                # rows where every ID column has a value
    id_repeated: Count = Count()        # of those, rows whose ID repeats an earlier row's


@dataclass(frozen=True)
class CheckResult:
    check: str
    column: str | None
    passed: bool
    checked: int
    failed: int
    sample_rows: tuple[RowRef, ...] = field(default=())

    @property
    def failure_rate(self) -> float:
        return self.failed / self.checked if self.checked else 0.0

    def to_dict(self) -> dict:
        return {
            "check": self.check,
            "column": self.column,
            "passed": self.passed,
            "checked": self.checked,
            "failed": self.failed,
            "failure_rate": self.failure_rate,
            "sample_rows": [r.to_dict() for r in self.sample_rows],
        }


def run_checks(design: Design, facts: TableFacts) -> list[CheckResult]:
    """Every check, in suggestion column order, then the table checks."""
    results: list[CheckResult] = []
    for column in design:
        results.extend(_column_checks(column, facts.columns[column.source_name], facts.rows))
    results.extend(_id_checks(design, facts))
    return results


def _column_checks(column: Column, facts: ColumnFacts, rows: int) -> list[CheckResult]:
    name = column.source_name
    out = [CheckResult("column_exists", name, facts.present, checked=1, failed=0 if facts.present else 1)]

    if column.type != "text":
        rate = facts.cast_failed.n / facts.non_empty if facts.non_empty else 0.0
        out.append(_result("type_cast", name, facts.non_empty, facts.cast_failed, passed=rate <= CAST_FAILURE_LIMIT))

    if column.type in NUMERIC_TYPES:
        # Rule 2: 000123 converts to a number without error, but loses its zeros.
        out.append(_result("leading_zeros", name, facts.non_empty, facts.leading_zero,
                           passed=facts.leading_zero.n == 0))

    if column.type == "date" and DATE_FORMATS[column.format].may_be_ambiguous:
        # Rule 3: only when every value reads both ways is there nothing to show which order is right.
        everything_ambiguous = facts.date_valid > 0 and facts.date_ambiguous.n == facts.date_valid
        out.append(_result("date_ambiguous", name, facts.date_valid, facts.date_ambiguous,
                           passed=not everything_ambiguous))

    if not column.can_be_empty:
        out.append(_result("not_empty", name, rows, facts.empty, passed=facts.empty.n == 0))
    return out


def _id_checks(design: Design, facts: TableFacts) -> list[CheckResult]:
    has_id = bool(id_columns(design))
    out = [CheckResult("id_present", None, has_id, checked=1, failed=0 if has_id else 1)]
    if has_id:
        out.append(_result("id_not_empty", None, facts.rows, facts.id_empty, passed=facts.id_empty.n == 0))
        out.append(_result("id_unique", None, facts.id_complete, facts.id_repeated, passed=facts.id_repeated.n == 0))
    return out


def _result(check: str, column: str | None, checked: int, failed: Count, *, passed: bool) -> CheckResult:
    return CheckResult(check, column, passed, checked, failed.n, tuple(sorted(failed.sample))[:SAMPLE_LIMIT])
