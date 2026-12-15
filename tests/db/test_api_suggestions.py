"""POST /suggestions, GET /suggestions/{id} and POST /suggestions/{id}/approve."""
import threading

import pytest

from tests.db.helpers import col


def by_check(result, check, column=None):
    (match,) = [c for c in result["checks"] if c["check"] == check and c["column"] == column]
    return match


def test_a_clean_suggestion_is_approved_as_version_1(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Code": "A", "Marks": "1"}, {"Code": "B", "Marks": "2"}])
    res = gv.suggest(ds, [col("Code", "student_id", pid=True), col("Marks", "marks", "integer")])
    assert (res["decision"], res["version"], res["change_type"], res["dataset"]) == ("approved", 1, "first_version", ds)
    assert gv.get(f"/suggestions/{res['suggestion_id']}").json() == res


def test_the_same_design_twice_is_one_version(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Code": "A"}])
    first = gv.suggest(ds, [col("Code", "student_id", pid=True)])
    again = gv.suggest(ds, [col("Code", "student_id", pid=True, confidence=0.1)])
    assert first["version"] == again["version"] == 1
    assert again["change_type"] is None


def test_simultaneous_suggestions_make_one_version_without_deadlock(gv, add_dataset):
    # Enough rows that the checks take a moment, so the submissions overlap.
    ds = add_dataset("green_valley", [{"Code": f"S{i}"} for i in range(20000)])
    gv.suggest(ds, [col("Code", "student_id", pid=True), col("Ghost", "other")])  # registers the dataset
    results, errors = [], []

    def submit():
        try:
            results.append(gv.suggest(ds, [col("Code", "student_id", pid=True)]))
        except AssertionError as e:
            errors.append(str(e))

    threads = [threading.Thread(target=submit) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(results) == 8 and {r["version"] for r in results} == {1}


def test_a_missing_column_is_rejected_with_201(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Code": "A"}])
    res = gv.suggest(ds, [col("Code", "student_id", pid=True), col("Ghost", "other", empty=True)])
    assert res["decision"] == "rejected" and res["version"] is None
    assert not by_check(res, "column_exists", "Ghost")["passed"]


def test_leading_zeros_need_a_person_who_can_accept_them(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Roll": "0001"}, {"Roll": "0002"}])
    res = gv.suggest(ds, [col("Roll", "student_id", "integer", pid=True)])
    assert res["decision"] == "needs_review" and res["version"] is None
    done = gv.approve(res["suggestion_id"])
    assert (done["decision"], done["version"]) == ("approved", 1)
    detail = gv.get(f"/suggestions/{res['suggestion_id']}").json()
    assert detail["decision"] == "approved"


def test_approval_without_a_body(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Roll": "0001"}])
    res = gv.suggest(ds, [col("Roll", "student_id", "integer", pid=True)])
    r = gv.http.post(f"/v1/tenants/green_valley/suggestions/{res['suggestion_id']}/approve", headers=gv.headers)
    assert r.status_code == 200 and r.json()["decision"] == "approved"


def test_approval_with_changes_is_checked_again_and_saved(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Roll": "0001", "Sec": "A"}, {"Roll": "0001", "Sec": "B"}])
    res = gv.suggest(ds, [col("Roll", "student_id", "integer", pid=True), col("Sec", "section")])
    assert {(c["check"], c["column"]) for c in res["checks"] if not c["passed"]} == {
        ("leading_zeros", "Roll"), ("id_unique", None)}
    done = gv.approve(res["suggestion_id"], [{"source_name": "Roll", "type": "text"},
                                             {"source_name": "Sec", "part_of_id": True}])
    assert done["decision"] == "approved" and done["version"] == 1
    assert all(c["passed"] for c in done["checks"])


def test_approval_is_refused_while_data_checks_fail_and_nothing_is_saved(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Roll": "1"}, {"Roll": "1"}])
    res = gv.suggest(ds, [col("Roll", "student_id", "integer", pid=True)])
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"columns": [{"source_name": "Roll", "type": "text"}]})
    assert r.status_code == 409 and r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["type"].endswith("data_checks_failed") and "id_unique" in body["detail"]
    assert body["result"]["decision"] == "needs_review"
    assert not by_check(body["result"], "id_unique")["passed"]
    assert gv.get(f"/datasets/{ds}/versions").json()["versions"] == []
    assert gv.get(f"/suggestions/{res['suggestion_id']}").json() == res


def test_approving_twice_is_409(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Code": "A"}])
    res = gv.suggest(ds, [col("Code", "student_id", pid=True)])
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {})
    assert r.status_code == 409 and r.json()["type"].endswith("already_approved")


def test_a_change_that_needs_a_person(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Code": "A", "Name": "x"}])
    gv.suggest(ds, [col("Code", "student_id", pid=True), col("Name", "student_name")])
    res = gv.suggest(ds, [col("Code", "student_id", pid=True)])
    assert (res["decision"], res["change_type"], res["version"]) == ("needs_review", "column_removed", None)
    done = gv.approve(res["suggestion_id"])
    assert (done["decision"], done["change_type"], done["version"]) == ("approved", "column_removed", 2)


@pytest.mark.parametrize(("body", "words"), [
    ({"dataset": "x", "columns": [col("A", "student_id", "number")]}, "type"),
    ({"dataset": "x", "columns": [col("A", "roll_number")]}, "meaning"),
    ({"dataset": "x", "columns": [col("A", "date", "date")]}, "needs a format"),
    ({"dataset": "x", "columns": [col("A", "date", "date", format="DD.MM.YYYY")]}, "needs a format"),
    ({"dataset": "x", "columns": [col("A", "student_id"), col("A", "subject")]}, "same source column"),
    ({"dataset": "x", "columns": [col("A", "subject"), col("B", "subject")]}, "meaning"),
    ({"dataset": "x", "columns": [col("A", "student_id", pid="yes")]}, "part_of_id"),
    ({"dataset": "x", "columns": []}, "columns"),
    ({"dataset": "Bad-Name", "columns": [col("A", "student_id")]}, "dataset"),
    ({"dataset": "x; DROP TABLE raw_records", "columns": [col("A", "student_id")]}, "dataset"),
    ({"columns": [col("A", "student_id")]}, "dataset"),
    ({"dataset": "x", "columns": [col("", "student_id")]}, "source_name"),
    ({"dataset": "x", "columns": [col("A\u0000", "student_id")]}, "NUL"),
    ({"dataset": "x", "tenant_id": "sunrise", "columns": [col("A", "student_id")]}, "tenant_id"),
])
def test_invalid_suggestions_are_422(gv, body, words):
    r = gv.post("/suggestions", body)
    assert r.status_code == 422, r.text
    assert r.headers["content-type"].startswith("application/problem+json")
    assert words in r.json()["detail"]


def test_no_raw_rows_is_404(gv):
    r = gv.post("/suggestions", {"dataset": "never_loaded", "columns": [col("A", "student_id")]})
    assert r.status_code == 404 and r.json()["type"].endswith("not_found")


def test_another_groups_rows_do_not_count(gv, add_dataset):
    ds = add_dataset("sunrise", [{"A": "1"}])
    assert gv.post("/suggestions", {"dataset": ds, "columns": [col("A", "student_id")]}).status_code == 404


def test_another_groups_suggestion_is_404(gv, sr, add_dataset):
    ds = add_dataset("sunrise", [{"A": "1"}])
    res = sr.suggest(ds, [col("A", "student_id", pid=True)])
    assert gv.get(f"/suggestions/{res['suggestion_id']}").status_code == 404
    assert gv.post(f"/suggestions/{res['suggestion_id']}/approve", {}).status_code == 404


@pytest.mark.parametrize("suggestion_id", ["not-a-uuid", "00000000-0000-0000-0000-000000000000"])
def test_unknown_suggestion_is_404(gv, suggestion_id):
    assert gv.get(f"/suggestions/{suggestion_id}").status_code == 404


def test_changing_a_column_the_suggestion_does_not_have_is_422(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Roll": "01"}])
    res = gv.suggest(ds, [col("Roll", "student_id", "integer", pid=True)])
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"columns": [{"source_name": "Nope", "type": "text"}]})
    assert r.status_code == 422 and "Nope" in r.json()["detail"]
