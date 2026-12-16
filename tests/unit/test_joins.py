import pytest

from app.rules.joins import JoinFacts, judge


def facts(**overrides):
    base = {"left_rows": 100, "right_rows": 10, "left_unique": False, "right_unique": True,
            "left_with_value": 100, "left_matched": 100, "left_multi_matched": 0}
    return JoinFacts(**{**base, **overrides})


def test_marks_to_a_clean_student_list_is_safe():
    verdict = judge(facts())
    assert verdict["kind"] == "many_to_one" and verdict["match_rate"] == 1.0
    assert (verdict["double_counts"], verdict["decision"]) == (False, "safe")


def test_a_student_listed_twice_double_counts_and_is_never_safe():
    verdict = judge(facts(right_unique=False, left_multi_matched=10))
    assert (verdict["kind"], verdict["double_counts"], verdict["decision"]) == ("many_to_many", True, "unsafe")


def test_repeats_on_the_right_that_nothing_matches_do_not_double_count():
    verdict = judge(facts(right_unique=False, left_multi_matched=0))
    assert verdict["double_counts"] is False and verdict["decision"] == "safe"


@pytest.mark.parametrize(("matched", "decision"), [(95, "safe"), (94, "unsafe"), (0, "unsafe")])
def test_at_least_95_percent_of_left_rows_must_match(matched, decision):
    assert judge(facts(left_matched=matched))["decision"] == decision


def test_match_rate_counts_only_left_rows_with_a_value():
    verdict = judge(facts(left_rows=100, left_with_value=50, left_matched=50))
    assert verdict["match_rate"] == 1.0


def test_no_left_values_means_nothing_matches():
    verdict = judge(facts(left_with_value=0, left_matched=0))
    assert (verdict["match_rate"], verdict["decision"]) == (0.0, "unsafe")


@pytest.mark.parametrize(("left", "right", "kind"), [
    (True, True, "one_to_one"), (False, True, "many_to_one"),
    (True, False, "one_to_many"), (False, False, "many_to_many"),
])
def test_kind_comes_from_the_two_uniqueness_flags(left, right, kind):
    assert judge(facts(left_unique=left, right_unique=right))["kind"] == kind
