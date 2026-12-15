"""POST /joins/check against real clean tables."""
import pytest

from tests.db.helpers import col


def join(client, left, right):
    def side(s):
        return {"dataset": s[0], "column": s[1], **({"version": s[2]} if len(s) > 2 else {})}
    return client.post("/joins/check", {"left": side(left), "right": side(right)})


@pytest.fixture
def school(gv, add_dataset):
    """Marks for three students; a student list with one student listed twice."""
    marks = add_dataset("green_valley", [{"Roll": r, "Sub": s, "M": "50"}
                                         for r in ("001", "002", "003") for s in ("Maths", "English")])
    students = add_dataset("green_valley", [{"Roll": "001", "Sec": "A"}, {"Roll": "002", "Sec": "A"},
                                            {"Roll": "003", "Sec": "A"}, {"Roll": "003", "Sec": "C"}])
    gv.suggest(marks, [col("Roll", "student_id", pid=True), col("Sub", "subject", pid=True),
                       col("M", "marks", "integer")])
    gv.suggest(students, [col("Roll", "student_id", pid=True), col("Sec", "section", pid=True)])
    gv.build(marks, 1)
    gv.build(students, 1)
    return marks, students


def test_a_student_listed_twice_would_double_count(gv, school):
    marks, students = school
    body = join(gv, (marks, "student_id"), (students, "student_id")).json()
    assert body == {"left_rows": 6, "right_rows": 4, "left_unique": False, "right_unique": False,
                    "match_rate": 1.0, "kind": "many_to_many", "double_counts": True, "decision": "unsafe"}


def test_a_clean_student_list_is_safe(gv, add_dataset, school):
    marks, _ = school
    students = add_dataset("green_valley", [{"Roll": r} for r in ("001", "002", "003", "004")])
    gv.suggest(students, [col("Roll", "student_id", pid=True)])
    gv.build(students, 1)
    body = join(gv, (marks, "student_id"), (students, "student_id", 1)).json()
    assert (body["kind"], body["match_rate"], body["double_counts"], body["decision"]) == (
        "many_to_one", 1.0, False, "safe")
    reverse = join(gv, (students, "student_id"), (marks, "student_id")).json()
    assert (reverse["kind"], reverse["match_rate"], reverse["double_counts"]) == ("one_to_many", 0.75, True)


def test_unmatched_and_empty_values(gv, add_dataset, save_version):
    left = add_dataset("green_valley", [{"K": k} for k in ("a", "b", "c", "d", "")] + [{}])
    right = add_dataset("green_valley", [{"K": "a"}, {"K": "b"}, {"K": "c"}])
    save_version("green_valley", left, [col("K", "student_id", empty=True)])  # no ID: needs no approval here
    gv.suggest(right, [col("K", "student_id", pid=True)])
    gv.build(left, 1)
    gv.build(right, 1)
    body = join(gv, (left, "student_id"), (right, "student_id")).json()
    # 4 left rows have a value, 3 of them match: 0.75. Empty values do not count as repeats.
    assert (body["left_rows"], body["match_rate"], body["left_unique"], body["decision"]) == (6, 0.75, True, "unsafe")


def test_decided_from_data_not_names(gv, add_dataset):
    left = add_dataset("green_valley", [{"X": "1"}, {"X": "2"}])
    right = add_dataset("green_valley", [{"Y": "1"}, {"Y": "2"}])
    gv.suggest(left, [col("X", "class", pid=True)])
    gv.suggest(right, [col("Y", "room", pid=True)])
    gv.build(left, 1)
    gv.build(right, 1)
    body = join(gv, (left, "class"), (right, "room")).json()
    assert (body["kind"], body["decision"]) == ("one_to_one", "safe")


def test_columns_must_exist_and_share_a_type(gv, add_dataset):
    left = add_dataset("green_valley", [{"K": "1"}])
    gv.suggest(left, [col("K", "student_id", pid=True)])
    right = add_dataset("green_valley", [{"K": "1"}])
    gv.suggest(right, [col("K", "marks", "integer", pid=True)])
    gv.build(left, 1)
    gv.build(right, 1)
    r = join(gv, (left, "subject"), (right, "marks"))
    assert r.status_code == 422 and "subject" in r.json()["detail"]
    r = join(gv, (left, "student_id"), (right, "marks"))
    assert r.status_code == 422 and "different types" in r.json()["detail"]
    assert join(gv, (left, "not_a_meaning"), (right, "marks")).status_code == 422


def test_unbuilt_sides_are_409_and_missing_ones_404(gv, sr, add_dataset):
    built = add_dataset("green_valley", [{"K": "1"}])
    gv.suggest(built, [col("K", "student_id", pid=True)])
    gv.build(built, 1)
    unbuilt = add_dataset("green_valley", [{"K": "1"}])
    gv.suggest(unbuilt, [col("K", "student_id", pid=True)])
    r = join(gv, (built, "student_id"), (unbuilt, "student_id"))
    assert r.status_code == 409 and r.json()["type"].endswith("not_built")
    assert join(gv, (built, "student_id"), (unbuilt, "student_id", 1)).status_code == 409
    assert join(gv, (built, "student_id"), ("nothing_here", "student_id")).status_code == 404
    assert join(gv, (built, "student_id"), (built, "student_id", 9)).status_code == 404
    assert join(sr, (built, "student_id"), (built, "student_id")).status_code == 404
