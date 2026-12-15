"""GET /datasets/{dataset}/versions and /versions/{n}, and that saved versions never change."""
import psycopg
import pytest

from tests.db.helpers import col


def test_versions_list_oldest_first_with_what_changed(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Code": f"S{i}", "Marks": str(i), "House": "Red"} for i in range(1, 6)])
    gv.suggest(ds, [col("Code", "student_id", pid=True), col("Marks", "marks", "integer")])
    gv.suggest(ds, [col("Code", "student_id", pid=True), col("Marks", "marks", "integer"),
                    col("House", "house", empty=True)])
    gv.suggest(ds, [col("Code", "student_id", pid=True), col("Marks", "marks", "decimal"),
                    col("House", "house", empty=True)])
    body = gv.get(f"/datasets/{ds}/versions").json()
    assert body["dataset"] == ds
    assert [(v["version"], v["change_type"]) for v in body["versions"]] == [
        (1, "first_version"), (2, "column_added"), (3, "type_widened")]
    assert all(v["created_at"] for v in body["versions"])


def test_one_version_in_full(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Code": "A", "Marks": "AB", "Day": "2026-02-01"}])
    gv.suggest(ds, [col("Code", "student_id", pid=True),
                    col("Marks", "marks", "integer", empty=True, empty_values=["AB"]),
                    col("Day", "date", "date", format="YYYY-MM-DD", empty=True)])
    detail = gv.get(f"/datasets/{ds}/versions/1").json()
    assert (detail["dataset"], detail["version"], detail["change_type"]) == (ds, 1, "first_version")
    marks = next(c for c in detail["columns"] if c["source_name"] == "Marks")
    assert marks == {"source_name": "Marks", "meaning": "marks", "type": "integer", "can_be_empty": True,
                     "part_of_id": False, "empty_values": ["AB"]}
    day = next(c for c in detail["columns"] if c["source_name"] == "Day")
    assert day["format"] == "YYYY-MM-DD"


def test_a_dataset_with_rows_but_no_versions_has_an_empty_list(gv, add_dataset):
    ds = add_dataset("green_valley", [{"A": "1"}])
    assert gv.get(f"/datasets/{ds}/versions").json() == {"dataset": ds, "versions": []}


@pytest.mark.parametrize("version", ["2", "0", "-1", "99999999999"])
def test_a_version_that_does_not_exist_is_404(gv, add_dataset, version):
    ds = add_dataset("green_valley", [{"A": "1"}])
    gv.suggest(ds, [col("A", "student_id", pid=True)])
    r = gv.get(f"/datasets/{ds}/versions/{version}")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/problem+json")


def test_a_dataset_without_rows_is_404(gv):
    assert gv.get("/datasets/nothing_here/versions").status_code == 404
    assert gv.get("/datasets/nothing_here/versions/1").status_code == 404


def test_another_groups_versions_are_404(gv, sr, add_dataset):
    ds = add_dataset("sunrise", [{"A": "1"}])
    sr.suggest(ds, [col("A", "student_id", pid=True)])
    assert gv.get(f"/datasets/{ds}/versions").status_code == 404
    assert gv.get(f"/datasets/{ds}/versions/1").status_code == 404


def test_the_same_dataset_name_in_two_groups_is_two_datasets(gv, sr, add_dataset):
    ds = add_dataset("sunrise", [{"A": "1"}])
    add_dataset("green_valley", [{"A": "1", "B": "2"}], name=ds)
    sr.suggest(ds, [col("A", "student_id", pid=True)])
    res = gv.suggest(ds, [col("A", "student_id", pid=True), col("B", "other")])
    assert res["version"] == 1 and res["change_type"] == "first_version"
    assert len(sr.get(f"/datasets/{ds}/versions").json()["versions"]) == 1


def test_saved_versions_cannot_be_changed_even_directly(database_url, gv, add_dataset):
    ds = add_dataset("green_valley", [{"A": "1"}])
    gv.suggest(ds, [col("A", "student_id", pid=True)])
    with psycopg.connect(database_url) as conn:
        for statement in ("UPDATE registry.schema_versions SET change_type = 'other'",
                          "DELETE FROM registry.schema_versions",
                          "TRUNCATE registry.schema_versions CASCADE"):
            with pytest.raises(psycopg.errors.RestrictViolation):
                conn.execute(statement)
            conn.rollback()
