"""Every check, including the cases that fail, and each wrong AI suggestion in the seed data.

The facts below carry the numbers the database finds in the seed data for each suggestion.
"""
import json
from pathlib import Path

import pytest

from app.rules.checks import ColumnFacts, Count, RowRef, TableFacts, run_checks
from app.rules.decision import Decision, approval_blockers, decide
from app.rules.design import make_design

SUGGESTIONS = Path(__file__).resolve().parents[2] / "suggestions"


def suggestion(term, tenant, dataset):
    return make_design(json.loads((SUGGESTIONS / f"term_{term}" / f"{tenant}_{dataset}.json").read_text())["columns"])


def col(name, meaning, typ="text", empty=False, pid=False, **extra):
    return {"source_name": name, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid, **extra}


def rows(*numbers, file="f.csv"):
    return tuple(RowRef(file, n) for n in numbers)


def ok(non_empty):
    return ColumnFacts(present=True, non_empty=non_empty)


def facts(n_rows, id_complete=None, **columns):
    return TableFacts(rows=n_rows, columns=columns, id_complete=n_rows if id_complete is None else id_complete)


def get(results, check, column=None):
    (match,) = [r for r in results if r.check == check and r.column == column]
    return match


def failing(results):
    return {(r.check, r.column) for r in results if not r.passed}


# ------------------------------------------------------------------ rule 1: converting values

@pytest.mark.parametrize(("failed", "non_empty", "passed"), [
    (0, 1000, True),
    (1, 1000, True),    # exactly 1 in 1,000 passes
    (2, 1000, False),
    (1, 999, False),
    (125, 250000, True),
    (160, 20000, False),
])
def test_type_cast_limit_is_one_in_a_thousand(failed, non_empty, passed):
    design = make_design([col("Marks", "marks", "integer", empty=True)])
    result = get(run_checks(design, facts(non_empty, Marks=ColumnFacts(True, non_empty, cast_failed=Count(failed)))),
                 "type_cast", "Marks")
    assert result.passed is passed
    assert (result.checked, result.failed) == (non_empty, failed)
    assert result.failure_rate == pytest.approx(failed / non_empty)


def test_type_cast_is_not_reported_for_text():
    design = make_design([col("Name", "student_name")])
    assert ("type_cast", "Name") not in {(r.check, r.column) for r in run_checks(design, facts(5, Name=ok(5)))}


def test_type_cast_with_no_values_passes_with_a_zero_rate():
    design = make_design([col("Marks", "marks", "integer", empty=True)])
    result = get(run_checks(design, facts(3, Marks=ColumnFacts(True, 0))), "type_cast", "Marks")
    assert (result.passed, result.checked, result.failure_rate) == (True, 0, 0.0)


# ------------------------------------------------------------------ rule 2: leading zeros

def test_leading_zeros_fail_for_numbers():
    design = make_design([col("Roll_No", "student_id", "integer")])
    result = get(run_checks(design, facts(3, Roll_No=ColumnFacts(True, 3, leading_zero=Count(1, rows(2))))),
                 "leading_zeros", "Roll_No")
    assert not result.passed and result.failed == 1 and result.sample_rows == rows(2)


def test_leading_zeros_are_only_checked_for_numbers():
    design = make_design([col("Roll_No", "student_id", "text")])
    results = run_checks(design, facts(3, Roll_No=ok(3)))
    assert not [r for r in results if r.check == "leading_zeros"]


# ------------------------------------------------------------------ rule 3: dates

def test_dates_that_all_read_both_ways_are_ambiguous():
    design = make_design([col("D", "date", "date", format="DD/MM/YYYY")])
    result = get(run_checks(design, facts(4, D=ColumnFacts(True, 4, date_valid=4, date_ambiguous=Count(4)))),
                 "date_ambiguous", "D")
    assert not result.passed and (result.checked, result.failed) == (4, 4)


def test_one_date_that_reads_only_one_way_settles_the_order():
    design = make_design([col("D", "date", "date", format="DD/MM/YYYY")])
    result = get(run_checks(design, facts(4, D=ColumnFacts(True, 4, date_valid=4, date_ambiguous=Count(3)))),
                 "date_ambiguous", "D")
    assert result.passed and result.failed == 3


def test_no_valid_dates_is_not_ambiguous():
    design = make_design([col("D", "date", "date", format="DD/MM/YYYY", empty=True)])
    result = get(run_checks(design, facts(4, D=ColumnFacts(True, 0))), "date_ambiguous", "D")
    assert result.passed and result.checked == 0


@pytest.mark.parametrize("fmt", ["YYYY-MM-DD", "DD-Mon-YYYY"])
def test_formats_that_cannot_be_ambiguous_are_not_checked(fmt):
    design = make_design([col("D", "date", "date", format=fmt)])
    assert not [r for r in run_checks(design, facts(1, D=ok(1))) if r.check == "date_ambiguous"]


# ------------------------------------------------------------------ rule 4: empty values

def test_a_column_that_cannot_be_empty_must_have_no_empty_values():
    design = make_design([col("Score", "marks", "integer")])
    result = get(run_checks(design, facts(10, Score=ColumnFacts(True, 9, empty=Count(1, rows(7))))),
                 "not_empty", "Score")
    assert not result.passed and (result.checked, result.failed) == (10, 1)


def test_not_empty_is_only_checked_when_the_column_cannot_be_empty():
    design = make_design([col("Remarks", "remarks", empty=True)])
    assert not [r for r in run_checks(design, facts(2, Remarks=ok(1))) if r.check == "not_empty"]


# ------------------------------------------------------------------ rule 5: IDs

def test_a_table_needs_an_id():
    design = make_design([col("A", "student_id")])
    results = run_checks(design, facts(2, A=ok(2)))
    assert get(results, "id_present").passed is False
    assert not [r for r in results if r.check in ("id_unique", "id_not_empty")]


def test_id_must_be_unique_and_never_empty():
    design = make_design([col("A", "student_id", pid=True)])
    table = TableFacts(rows=10, columns={"A": ok(9)}, id_empty=Count(1, rows(4)), id_complete=9,
                       id_repeated=Count(2, rows(8, 9)))
    results = run_checks(design, table)
    assert (get(results, "id_not_empty").failed, get(results, "id_not_empty").checked) == (1, 10)
    unique = get(results, "id_unique")
    assert (unique.passed, unique.failed, unique.checked, unique.sample_rows) == (False, 2, 9, rows(8, 9))


# ------------------------------------------------------------------ rule 6: numbers and rows

def test_samples_are_the_first_ten_failing_rows_in_source_order():
    design = make_design([col("A", "student_id", pid=True)])
    sample = tuple(RowRef(f, n) for f in ("b.csv", "a.csv") for n in range(8, 0, -1))
    table = TableFacts(rows=50, columns={"A": ok(50)}, id_complete=50, id_repeated=Count(16, sample))
    result = get(run_checks(design, table), "id_unique")
    assert result.sample_rows == tuple(RowRef("a.csv", n) for n in range(1, 9)) + rows(1, 2, file="b.csv")


def test_checks_come_in_column_order_then_table_checks():
    design = make_design([col("B", "marks", "integer"), col("A", "student_id", pid=True)])
    order = [(r.check, r.column) for r in run_checks(design, facts(1, A=ok(1), B=ok(1)))]
    assert order == [("column_exists", "B"), ("type_cast", "B"), ("leading_zeros", "B"), ("not_empty", "B"),
                     ("column_exists", "A"), ("not_empty", "A"),
                     ("id_present", None), ("id_not_empty", None), ("id_unique", None)]


def test_a_missing_column_fails_column_exists():
    design = make_design([col("Ghost", "other", empty=True), col("A", "student_id", pid=True)])
    result = get(run_checks(design, facts(1, Ghost=ColumnFacts(False), A=ok(1))), "column_exists", "Ghost")
    assert (result.passed, result.checked, result.failed, result.failure_rate) == (False, 1, 1, 1.0)


# ------------------------------------------------------------------ decisions

def test_a_missing_column_rejects_the_suggestion():
    design = make_design([col("Ghost", "other", empty=True), col("A", "student_id", pid=True)])
    checks = run_checks(design, facts(1, Ghost=ColumnFacts(False), A=ok(1)))
    assert decide(checks, change_needs_person=False) is Decision.REJECTED


def test_all_passing_is_approved_unless_the_change_needs_a_person():
    design = make_design([col("A", "student_id", pid=True)])
    checks = run_checks(design, facts(1, A=ok(1)))
    assert decide(checks, change_needs_person=False) is Decision.APPROVED
    assert decide(checks, change_needs_person=True) is Decision.NEEDS_REVIEW


def test_a_person_can_accept_judgement_checks_but_not_data_checks():
    design = make_design([col("A", "student_id", "integer", pid=True)])
    table = TableFacts(rows=3, columns={"A": ColumnFacts(True, 3, leading_zero=Count(3))}, id_complete=3,
                       id_repeated=Count(1))
    blockers = approval_blockers(run_checks(design, table))
    assert [(b.check, b.column) for b in blockers] == [("id_unique", None)]


# ------------------------------------------------------------------ the wrong suggestions in the seed data

def test_green_valley_students_roll_number_typed_as_a_number():
    design = suggestion(1, "green_valley", "students")
    table = TableFacts(rows=2001, columns={
        "Roll_No": ColumnFacts(True, 2001, leading_zero=Count(2001, rows(1, 2, 3))),
        "Name": ok(2001), "Class": ok(2001), "Section": ok(2001),
        "Date_of_Birth": ColumnFacts(True, 2001, date_valid=2001, date_ambiguous=Count(801)),
        "Admission_Date": ColumnFacts(True, 2001, date_valid=2001, date_ambiguous=Count(1147)),
    }, id_complete=2001, id_repeated=Count(1, (RowRef("gv_students_2026.xlsx", 418),)))
    checks = run_checks(design, table)
    assert failing(checks) == {("leading_zeros", "Roll_No"), ("id_unique", None)}
    assert get(checks, "leading_zeros", "Roll_No").failed == 2001
    assert decide(checks, change_needs_person=False) is Decision.NEEDS_REVIEW


def test_green_valley_attendance_a_few_bad_dates_still_pass():
    design = suggestion(1, "green_valley", "attendance")
    table = facts(250000, Roll_No=ok(250000), Status=ok(250000),
                  Date=ColumnFacts(True, 250000, cast_failed=Count(125), date_valid=249875,
                                   date_ambiguous=Count(95946)))
    checks = run_checks(design, table)
    assert failing(checks) == set()
    assert decide(checks, change_needs_person=False) is Decision.APPROVED


def test_green_valley_exam_marks_absent_marks_and_a_repeating_id():
    design = suggestion(1, "green_valley", "exam_marks")
    table = TableFacts(rows=20000, columns={
        "Roll_No": ok(20000), "Subject": ok(20000), "Exam": ok(20000), "Max_Marks": ok(20000),
        "Marks": ColumnFacts(True, 20000, cast_failed=Count(160)),
    }, id_complete=20000, id_repeated=Count(18000))
    checks = run_checks(design, table)
    assert failing(checks) == {("type_cast", "Marks"), ("id_unique", None)}
    assert get(checks, "type_cast", "Marks").failure_rate == pytest.approx(0.008)


def test_sunrise_classes_standard_typed_as_a_number():
    design = suggestion(1, "sunrise", "classes")
    table = facts(14, **{"Std": ColumnFacts(True, 14, cast_failed=Count(2)), "Class Teacher": ok(14),
                         "Strength": ok(14)})
    assert failing(run_checks(design, table)) == {("type_cast", "Std")}


def test_sunrise_exam_marks_ambiguous_dates_and_blank_scores():
    design = suggestion(1, "sunrise", "exam_marks")
    table = facts(8640, **{"Admission No": ok(8640), "Subject": ok(8640), "Exam": ok(8640), "Remarks": ok(3697),
                           "Exam_Date": ColumnFacts(True, 8640, date_valid=8640, date_ambiguous=Count(8640)),
                           "Score": ColumnFacts(True, 8545, empty=Count(95))})
    checks = run_checks(design, table)
    assert failing(checks) == {("date_ambiguous", "Exam_Date"), ("not_empty", "Score")}
    assert get(checks, "not_empty", "Score").failed == 95


def test_sunrise_attendance_term_2_id_without_the_date_repeats():
    design = suggestion(2, "sunrise", "attendance")
    table = TableFacts(rows=90000, columns={
        "Admission No": ok(90000), "Present?": ok(90000),
        "Att_Date": ColumnFacts(True, 90000, date_valid=90000, date_ambiguous=Count(34560)),
    }, id_complete=90000, id_repeated=Count(89280))
    assert failing(run_checks(design, table)) == {("id_unique", None)}
