import json
from pathlib import Path

import pytest

from app.rules.design import apply_changes, make_design
from app.rules.versions import ChangeType, compare

SUGGESTIONS = Path(__file__).resolve().parents[2] / "suggestions"


def col(name, meaning, typ="text", empty=False, pid=False, **extra):
    return {"source_name": name, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid, **extra}


def design(*cols):
    return make_design(cols)


def suggestion(term, tenant, dataset):
    return make_design(json.loads((SUGGESTIONS / f"term_{term}" / f"{tenant}_{dataset}.json").read_text())["columns"])


BASE = design(col("Code", "student_id", pid=True), col("Marks", "marks", "integer"))


def test_first_version():
    change = compare(None, BASE)
    assert change.change_type is ChangeType.FIRST_VERSION and not change.needs_person


def test_identical_design_is_no_change():
    reordered = design(col("Marks", "marks", "integer", confidence=0.1), col("Code", "student_id", pid=True))
    assert compare(BASE, reordered).change_type is None


def test_column_added():
    change = compare(BASE, BASE + design(col("House", "house", empty=True)))
    assert change.change_type is ChangeType.COLUMN_ADDED and not change.needs_person


def test_column_removed_that_could_be_empty_needs_no_person():
    before = BASE + design(col("House", "house", empty=True))
    change = compare(before, BASE)
    assert change.change_type is ChangeType.COLUMN_REMOVED and not change.needs_person


def test_removing_a_column_that_could_not_be_empty_needs_a_person():
    change = compare(BASE, design(col("Code", "student_id", pid=True)))
    assert change.change_type is ChangeType.COLUMN_REMOVED and change.needs_person
    assert "'Marks'" in change.reasons_for_review[0]


def test_column_renamed():
    after = design(col("Code", "student_id", pid=True), col("Score", "marks", "integer"))
    change = compare(BASE, after)
    assert change.change_type is ChangeType.COLUMN_RENAMED and not change.needs_person


def test_renaming_an_id_column_keeps_the_id():
    after = design(col("Roll", "student_id", pid=True), col("Marks", "marks", "integer"))
    change = compare(BASE, after)
    assert change.change_type is ChangeType.COLUMN_RENAMED and not change.needs_person


def test_rename_needs_the_same_meaning_and_type():
    after = design(col("Code", "student_id", pid=True), col("Score", "marks", "decimal"))
    assert compare(BASE, after).change_type is ChangeType.OTHER


def test_type_widened_integer_to_decimal():
    after = design(col("Code", "student_id", pid=True), col("Marks", "marks", "decimal"))
    change = compare(BASE, after)
    assert change.change_type is ChangeType.TYPE_WIDENED and not change.needs_person


@pytest.mark.parametrize(("before", "after"), [("decimal", "integer"), ("integer", "text"), ("text", "integer")])
def test_other_type_changes_are_other(before, after):
    a = design(col("Code", "student_id", pid=True), col("Marks", "marks", before))
    b = design(col("Code", "student_id", pid=True), col("Marks", "marks", after))
    change = compare(a, b)
    assert change.change_type is ChangeType.OTHER and change.needs_person


def test_widening_together_with_another_field_change_is_other():
    after = design(col("Code", "student_id", pid=True), col("Marks", "marks", "decimal", empty=True))
    assert compare(BASE, after).change_type is ChangeType.OTHER


@pytest.mark.parametrize("field_change", [
    {"can_be_empty": True}, {"empty_values": ["AB"]}, {"meaning": "max_marks"},
])
def test_any_other_field_change_is_other_and_needs_a_person(field_change):
    after = apply_changes(BASE, [{"source_name": "Marks", **field_change}])
    change = compare(BASE, after)
    assert change.change_type is ChangeType.OTHER and change.needs_person


def test_changing_the_id_needs_a_person_even_when_adding_a_column():
    after = BASE + design(col("Subject", "subject", pid=True))
    change = compare(BASE, after)
    assert change.change_type is ChangeType.COLUMN_ADDED and change.needs_person
    assert "changes the ID" in change.reasons_for_review[0]


def test_adding_and_removing_unrelated_columns_is_other():
    after = design(col("Code", "student_id", pid=True), col("House", "house", empty=True))
    assert compare(BASE, after).change_type is ChangeType.OTHER


# ------------------------------------------------------------------ term 2 in the seed data

GV_MARKS_V1 = apply_changes(suggestion(1, "green_valley", "exam_marks"), [
    {"source_name": "Marks", "empty_values": ["AB"]},
    {"source_name": "Subject", "part_of_id": True},
    {"source_name": "Exam", "part_of_id": True},
])
GV_STUDENTS_V1 = apply_changes(suggestion(1, "green_valley", "students"), [
    {"source_name": "Roll_No", "type": "text"}, {"source_name": "Section", "part_of_id": True},
])


def test_term_2_green_valley_marks_widen_to_decimal():
    change = compare(GV_MARKS_V1, suggestion(2, "green_valley", "exam_marks"))
    assert change.change_type is ChangeType.TYPE_WIDENED and not change.needs_person


def test_term_2_green_valley_students_add_house():
    change = compare(GV_STUDENTS_V1, suggestion(2, "green_valley", "students"))
    assert change.change_type is ChangeType.COLUMN_ADDED and not change.needs_person


def test_term_2_sunrise_students_drop_a_required_column():
    change = compare(suggestion(1, "sunrise", "students"), suggestion(2, "sunrise", "students"))
    assert change.change_type is ChangeType.COLUMN_REMOVED and change.needs_person


def test_term_2_sunrise_attendance_takes_the_date_out_of_the_id():
    change = compare(suggestion(1, "sunrise", "attendance"), suggestion(2, "sunrise", "attendance"))
    assert change.change_type is ChangeType.OTHER and change.needs_person
    assert any("changes the ID" in r for r in change.reasons_for_review)
