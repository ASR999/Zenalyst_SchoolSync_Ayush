"""Whether a version may replace the active one: it must not lose rows or change totals.

Totals that must not change: the sum of every integer or decimal column present in both versions
(same meaning), over the rows both versions loaded; and, when both have a student_id, each
student's sum too. Widening marks from integer to decimal passes: every whole number is still the
same decimal.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.rules.checks import RowRef


@dataclass(frozen=True)
class Total:
    column: str  # meaning
    active: Decimal | None
    candidate: Decimal | None


@dataclass(frozen=True)
class StudentTotals:
    column: str             # meaning
    students_changed: int   # students whose sum differs between the versions
    sample: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActivationFacts:
    lost_rows: int                       # rows the active version loads that the candidate does not
    lost_sample: tuple[RowRef, ...]
    totals: tuple[Total, ...]
    student_totals: tuple[StudentTotals, ...] = ()


def refusals(facts: ActivationFacts) -> list[str]:
    """Why the candidate may not become active. Empty when it may."""
    reasons = []
    if facts.lost_rows:
        rows = ", ".join(f"{r.source_file}:{r.source_row}" for r in facts.lost_sample)
        reasons.append(f"{facts.lost_rows} rows the active version loads would be rejected (first: {rows})")
    for total in facts.totals:
        if total.active != total.candidate:
            reasons.append(f"the total of {total.column} would change from {total.active} to {total.candidate}")
    for student in facts.student_totals:
        if student.students_changed:
            reasons.append(f"{student.students_changed} students' {student.column} totals would change "
                           f"(first: {', '.join(student.sample)})")
    return reasons
