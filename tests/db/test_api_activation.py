"""The bonus: activate and roll back versions while readers keep reading."""
import threading

from tests.db.helpers import col

TERM_1 = [("term1.csv", i, {"Roll": f"{i % 100:04d}", "Exam": f"E{i // 100}", "Marks": str(40 + i % 50)})
          for i in range(1, 401)]
TERM_2 = [("term2.csv", i, {"Roll": f"{i % 100:04d}", "Exam": f"F{i // 100}", "Marks": f"{40 + i % 50}.5"})
          for i in range(1, 201)]
MARKS = [col("Roll", "student_id", pid=True), col("Exam", "exam", pid=True)]


def marks_dataset(gv, add_dataset):
    """Version 1 (integer marks) built and active over term 1, then term 2 arrives with half marks,
    and version 2 (decimal marks) is saved."""
    ds = add_dataset("green_valley", TERM_1)
    v1 = gv.suggest(ds, [*MARKS, col("Marks", "marks", "integer")])
    assert v1["version"] == 1, v1
    gv.build(ds, 1)
    assert gv.post(f"/datasets/{ds}/versions/1/activate").json() == {"dataset": ds, "active_version": 1}
    add_dataset("green_valley", TERM_2, name=ds)
    v2 = gv.suggest(ds, [*MARKS, col("Marks", "marks", "decimal")])
    assert (v2["version"], v2["change_type"]) == (2, "type_widened"), v2
    return ds


def test_activating_a_widened_version_switches_readers(gv, add_dataset):
    ds = marks_dataset(gv, add_dataset)
    before = gv.get(f"/datasets/{ds}/rows", params={"limit": 1000}).json()
    assert (before["version"], len(before["rows"])) == (1, 400)

    r = gv.post(f"/datasets/{ds}/versions/2/activate")
    assert r.status_code == 200 and r.json() == {"dataset": ds, "active_version": 2}
    after = gv.get(f"/datasets/{ds}/rows", params={"limit": 1000}).json()
    assert (after["version"], len(after["rows"])) == (2, 600)  # built over the full history
    assert after["rows"][-1]["marks"] == 40.5  # term2.csv row 200

    assert gv.post(f"/datasets/{ds}/versions/2/rollback").json() == {"dataset": ds, "active_version": 1}
    assert gv.get(f"/datasets/{ds}/rows", params={"limit": 1000}).json()["version"] == 1


def test_reading_a_version_explicitly_ignores_the_active_one(gv, add_dataset):
    ds = marks_dataset(gv, add_dataset)
    gv.post(f"/datasets/{ds}/versions/2/activate")
    assert gv.get(f"/datasets/{ds}/rows", params={"version": 1}).json()["version"] == 1


def test_activation_is_refused_if_rows_would_be_lost(gv, add_dataset, save_version):
    ds = marks_dataset(gv, add_dataset)
    # Marks above 80 now count as empty, and marks may not be empty: those rows would be rejected.
    save_version("green_valley", ds, [*MARKS, col("Marks", "marks", "integer",
                                                   empty_values=[str(m) for m in range(81, 90)])])
    r = gv.post(f"/datasets/{ds}/versions/3/activate")
    assert r.status_code == 409 and r.json()["type"].endswith("activation_refused")
    assert "would be rejected" in r.json()["detail"]
    assert gv.get(f"/datasets/{ds}/rows").json()["version"] == 1  # readers unaffected


def test_activation_is_refused_if_totals_would_change(gv, add_dataset, save_version):
    ds = marks_dataset(gv, add_dataset)
    save_version("green_valley", ds, [*MARKS, col("Marks", "marks", "integer", empty=True, empty_values=["45"])])
    r = gv.post(f"/datasets/{ds}/versions/3/activate")
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert "total of marks would change" in detail and "students' marks totals would change" in detail


def test_activating_the_active_version_is_a_no_op(gv, add_dataset):
    ds = marks_dataset(gv, add_dataset)
    assert gv.post(f"/datasets/{ds}/versions/1/activate").json() == {"dataset": ds, "active_version": 1}


def test_rollback_needs_the_active_version_and_an_earlier_one(gv, add_dataset):
    ds = marks_dataset(gv, add_dataset)
    r = gv.post(f"/datasets/{ds}/versions/2/rollback")
    assert r.status_code == 409 and r.json()["type"].endswith("not_active")
    r = gv.post(f"/datasets/{ds}/versions/1/rollback")
    assert r.status_code == 409 and r.json()["type"].endswith("nothing_to_roll_back_to")


def test_missing_or_foreign_versions_are_404(gv, sr, add_dataset):
    ds = marks_dataset(gv, add_dataset)
    assert gv.post(f"/datasets/{ds}/versions/9/activate").status_code == 404
    assert gv.post(f"/datasets/{ds}/versions/9/rollback").status_code == 404
    assert sr.post(f"/datasets/{ds}/versions/2/activate").status_code == 404
    assert sr.post(f"/datasets/{ds}/versions/1/rollback").status_code == 404


def test_reads_never_fail_or_mix_versions_during_activation_and_rollback(gv, add_dataset):
    ds = marks_dataset(gv, add_dataset)
    answers, failures, stop = [], [], threading.Event()

    def read():
        while not stop.is_set():
            r = gv.get(f"/datasets/{ds}/rows", params={"limit": 1000})
            if r.status_code != 200:
                failures.append(r.text)
                continue
            body = r.json()
            files = {row["source_file"] for row in body["rows"]}
            half_marks = any(row["marks"] != int(row["marks"]) for row in body["rows"])
            answers.append((body["version"], len(body["rows"]), frozenset(files), half_marks))

    readers = [threading.Thread(target=read) for _ in range(4)]
    for t in readers:
        t.start()
    for _ in range(2):
        assert gv.post(f"/datasets/{ds}/versions/2/activate").status_code == 200
        assert gv.post(f"/datasets/{ds}/versions/2/rollback").status_code == 200
    stop.set()
    for t in readers:
        t.join()

    assert not failures
    assert {a[0] for a in answers} == {1, 2}
    for version, n, files, half_marks in answers:
        if version == 1:  # entirely version 1: term 1 rows only, whole marks
            assert (n, files, half_marks) == (400, {"term1.csv"}, False)
        else:             # entirely version 2: the full history
            assert (n, files, half_marks) == (600, {"term1.csv", "term2.csv"}, True)
