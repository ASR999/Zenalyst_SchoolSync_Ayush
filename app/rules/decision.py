"""The decision on a suggestion, and what a person's approval may and may not override."""
from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from app.rules.checks import CheckResult


class Decision(StrEnum):
    APPROVED = "approved"
    NEEDS_REVIEW = "needs_review"
    REJECTED = "rejected"


# Facts about the data. A person cannot approve them away: a repeated ID is repeated whoever looks.
DATA_CHECKS = frozenset({"column_exists", "type_cast", "not_empty", "id_present", "id_not_empty", "id_unique"})
# Questions the data cannot answer. A person's approval answers them.
JUDGEMENT_CHECKS = frozenset({"leading_zeros", "date_ambiguous"})


def decide(checks: Iterable[CheckResult], change_needs_person: bool) -> Decision:
    checks = list(checks)
    if any(c.check == "column_exists" and not c.passed for c in checks):
        return Decision.REJECTED
    if change_needs_person or any(not c.passed for c in checks):
        return Decision.NEEDS_REVIEW
    return Decision.APPROVED


def approval_blockers(checks: Iterable[CheckResult]) -> list[CheckResult]:
    """Failing data checks: while any remain, a person's approval is refused."""
    return [c for c in checks if c.check in DATA_CHECKS and not c.passed]
