"""Whether two clean tables can be joined safely, decided from counts over the data (never from names)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SAFE_MATCH_RATE = 0.95


@dataclass(frozen=True)
class JoinFacts:
    left_rows: int
    right_rows: int
    left_unique: bool       # no non-empty value repeats on the left
    right_unique: bool
    left_with_value: int    # left rows with a non-empty value (empty values never match)
    left_matched: int       # ...that match at least one right row
    left_multi_matched: int  # ...that match more than one right row


def judge(facts: JoinFacts) -> dict[str, Any]:
    match_rate = facts.left_matched / facts.left_with_value if facts.left_with_value else 0.0
    # Rule 16: a left row that meets several right rows is counted once per match, so totals and
    # averages over the join are wrong. That is never safe, whatever the match rate.
    double_counts = facts.left_multi_matched > 0
    return {
        "left_rows": facts.left_rows,
        "right_rows": facts.right_rows,
        "left_unique": facts.left_unique,
        "right_unique": facts.right_unique,
        "match_rate": match_rate,
        "kind": _kind(facts.left_unique, facts.right_unique),
        "double_counts": double_counts,
        "decision": "safe" if not double_counts and match_rate >= SAFE_MATCH_RATE else "unsafe",
    }


def _kind(left_unique: bool, right_unique: bool) -> str:
    if left_unique:
        return "one_to_one" if right_unique else "one_to_many"
    return "many_to_one" if right_unique else "many_to_many"
