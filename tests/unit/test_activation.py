from decimal import Decimal

from app.rules.activation import ActivationFacts, StudentTotals, Total, refusals
from app.rules.checks import RowRef


def facts(**overrides):
    base = {"lost_rows": 0, "lost_sample": (), "totals": (Total("marks", Decimal(780), Decimal("780.0")),),
            "student_totals": (StudentTotals("marks", 0),)}
    return ActivationFacts(**{**base, **overrides})


def test_widening_marks_keeps_every_total():
    assert refusals(facts()) == []


def test_losing_rows_is_refused():
    (reason,) = refusals(facts(lost_rows=2, lost_sample=(RowRef("a.csv", 1), RowRef("a.csv", 9))))
    assert reason.startswith("2 rows") and "a.csv:1, a.csv:9" in reason


def test_a_changed_total_is_refused():
    (reason,) = refusals(facts(totals=(Total("marks", Decimal(780), Decimal(700)),)))
    assert "from 780 to 700" in reason


def test_a_total_that_appears_or_disappears_is_a_change():
    assert refusals(facts(totals=(Total("marks", None, Decimal(5)),)))


def test_a_changed_student_total_is_refused_even_if_the_grand_total_holds():
    (reason,) = refusals(facts(student_totals=(StudentTotals("marks", 2, ("000123", "000124")),)))
    assert "2 students" in reason and "000123" in reason
