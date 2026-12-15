import pytest

from app.rules.design import DesignError, apply_changes, make_design, same_design


def col(name, meaning, typ="text", empty=False, pid=False, **extra):
    return {"source_name": name, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid, **extra}


def test_confidence_is_not_part_of_the_design():
    a = make_design([col("Roll_No", "student_id", confidence=0.9)])
    b = make_design([col("Roll_No", "student_id", confidence=0.2)])
    assert a == b


def test_column_order_does_not_change_the_design():
    a = make_design([col("A", "student_id"), col("B", "subject")])
    b = make_design([col("B", "subject"), col("A", "student_id")])
    assert same_design(a, b)


def test_empty_values_are_trimmed_deduplicated_and_sorted():
    (c,) = make_design([col("Marks", "marks", "integer", empty_values=[" AB ", "AB", "", "-"])])
    assert c.empty_values == ("-", "AB")


def test_a_format_is_kept_only_for_dates():
    (c,) = make_design([col("Std", "class", "text", format="DD/MM/YYYY")])
    assert c.format is None


@pytest.mark.parametrize("fmt", [None, "", "dd/mm/yyyy", "YYYY/MM/DD"])
def test_a_date_needs_a_known_format(fmt):
    with pytest.raises(DesignError, match="needs a format"):
        make_design([col("D", "date", "date", format=fmt)])


def test_two_columns_cannot_read_the_same_source_column():
    with pytest.raises(DesignError, match="same source column"):
        make_design([col("A", "student_id"), col("A", "subject")])


def test_two_columns_cannot_share_a_meaning():
    with pytest.raises(DesignError, match="meaning 'subject'"):
        make_design([col("A", "subject"), col("B", "subject")])


@pytest.mark.parametrize(("field", "value"), [("meaning", "roll_number"), ("type", "number")])
def test_unknown_meaning_or_type(field, value):
    with pytest.raises(DesignError):
        make_design([{**col("A", "student_id"), field: value}])


def test_flags_must_be_booleans():
    with pytest.raises(DesignError, match="part_of_id"):
        make_design([col("A", "student_id", pid="yes")])


@pytest.mark.parametrize("name", ["Roll\x00No"])
def test_nul_characters_are_refused(name):
    with pytest.raises(DesignError, match="NUL"):
        make_design([col(name, "student_id")])


def test_hostile_names_are_just_names():
    (c,) = make_design([col('marks"; DROP TABLE raw_records; --', "marks")])
    assert c.source_name == 'marks"; DROP TABLE raw_records; --'


def test_changes_merge_by_source_name_and_only_touch_given_fields():
    design = make_design([col("Roll_No", "student_id", "integer", pid=True), col("Section", "section")])
    changed = apply_changes(design, [{"source_name": "Roll_No", "type": "text"},
                                     {"source_name": "Section", "part_of_id": True}])
    roll, section = changed
    assert (roll.type, roll.part_of_id, roll.meaning) == ("text", True, "student_id")
    assert (section.part_of_id, section.type) == (True, "text")


def test_changes_cannot_add_columns():
    design = make_design([col("A", "student_id")])
    with pytest.raises(DesignError, match="no column 'B'"):
        apply_changes(design, [{"source_name": "B", "type": "text"}])


def test_changes_are_validated_again():
    design = make_design([col("A", "student_id")])
    with pytest.raises(DesignError, match="needs a format"):
        apply_changes(design, [{"source_name": "A", "type": "date"}])


def test_changing_a_date_to_text_drops_its_format():
    design = make_design([col("D", "date", "date", format="DD/MM/YYYY")])
    (c,) = apply_changes(design, [{"source_name": "D", "type": "text"}])
    assert c.format is None
