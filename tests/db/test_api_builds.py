"""POST /datasets/{dataset}/builds and GET /jobs/{id}: building clean tables in the background."""
import threading
from decimal import Decimal

import psycopg
import pytest

from app.db import builds, jobs
from tests.db.helpers import col


def current_build(database_url, ds, version=1):
    with psycopg.connect(database_url) as conn:
        return conn.execute("""
            SELECT b.id FROM registry.builds b
            JOIN registry.schema_versions v ON v.id = b.version_id
            JOIN registry.datasets d ON d.id = v.dataset_id
            WHERE d.name = %s AND v.version = %s AND b.status = 'current'
        """, [ds, version]).fetchone()[0]


def clean_rows(database_url, build_id):
    with psycopg.connect(database_url) as conn:
        cur = conn.execute(f"SELECT * FROM clean.b_{int(build_id)} ORDER BY source_file, source_row")  # noqa: S608
        names = [d.name for d in cur.description]
        return [dict(zip(names, r, strict=True)) for r in cur]


def rejected(database_url, build_id):
    with psycopg.connect(database_url) as conn:
        return conn.execute("SELECT source_file, source_row, column_name, value, reason FROM registry.rejected_values "
                            "WHERE build_id = %s ORDER BY source_file, source_row, column_name", [build_id]).fetchall()


def test_a_build_loads_typed_rows_and_counts_every_row(gv, add_dataset, save_version, database_url):
    ds = add_dataset("green_valley", [
        {"Roll": "0001", "Marks": " 78 ", "Day": "15/06/2026", "Here": "Y"},
        {"Roll": "0002", "Marks": "AB", "Day": "16/06/2026", "Here": "N"},
        {"Roll": "0003", "Marks": "x", "Day": "17/06/2026", "Here": "Y"},
        {"Roll": "0004", "Marks": "50", "Day": "2026-06-18", "Here": "Y"},
    ])
    version = save_version("green_valley", ds, [
        col("Roll", "student_id", pid=True), col("Marks", "marks", "integer", empty=True, empty_values=["AB"]),
        col("Day", "date", "date", format="DD/MM/YYYY"), col("Here", "attendance_status", "boolean")])
    job = gv.build(ds, version)
    assert (job["dataset"], job["version"], job["error"]) == (ds, 1, None)
    assert (job["rows_received"], job["rows_loaded"], job["rows_rejected"]) == (4, 2, 2)

    build_id = current_build(database_url, ds)
    rows = clean_rows(database_url, build_id)
    assert [(r["student_id"], r["marks"], str(r["date"]), r["attendance_status"]) for r in rows] == [
        ("0001", Decimal(78), "2026-06-15", True), ("0002", None, "2026-06-16", False)]
    assert rejected(database_url, build_id) == [
        ("test.csv", 3, "Marks", "x", "cannot_convert"),
        ("test.csv", 4, "Day", "2026-06-18", "cannot_convert"),
    ]


def test_empty_values_that_are_not_allowed_are_rejected(gv, add_dataset, save_version, database_url):
    ds = add_dataset("green_valley", [{"Id": "A", "Name": "x"}, {"Id": "", "Name": "y"}, {"Id": "C"}])
    version = save_version("green_valley", ds, [col("Id", "student_id", empty=True, pid=True),
                                                col("Name", "student_name")])
    job = gv.build(ds, version)
    assert (job["rows_received"], job["rows_loaded"], job["rows_rejected"]) == (3, 1, 2)
    # An ID column may never be empty, even when marked can_be_empty.
    assert rejected(database_url, current_build(database_url, ds)) == [
        ("test.csv", 2, "Id", "", "empty_not_allowed"),
        ("test.csv", 3, "Name", None, "empty_not_allowed"),
    ]


def test_every_failing_value_of_a_row_is_recorded(gv, add_dataset, save_version, database_url):
    ds = add_dataset("green_valley", [{"Id": "A", "M": "1"}, {"Id": " ", "M": "bad"}])
    version = save_version("green_valley", ds, [col("Id", "student_id", pid=True), col("M", "marks", "integer")])
    job = gv.build(ds, version)
    assert (job["rows_loaded"], job["rows_rejected"]) == (1, 1)
    assert rejected(database_url, current_build(database_url, ds)) == [
        ("test.csv", 2, "Id", " ", "empty_not_allowed"), ("test.csv", 2, "M", "bad", "cannot_convert")]


def test_repeated_ids_keep_the_lowest_source_position(gv, add_dataset, save_version, database_url):
    ds = add_dataset("green_valley", [
        ("b.csv", 1, {"Id": "7", "N": "first in b"}),
        ("a.csv", 2, {"Id": "07", "N": "same integer as 7"}),
        ("a.csv", 1, {"Id": "x", "N": "cannot convert, so it cannot claim an ID"}),
        ("a.csv", 3, {"Id": "8", "N": "unique"}),
    ])
    save_version("green_valley", ds, [col("Id", "student_id", "integer", pid=True), col("N", "remarks")])
    job = gv.build(ds, 1)
    assert (job["rows_received"], job["rows_loaded"], job["rows_rejected"]) == (4, 2, 2)
    build_id = current_build(database_url, ds)
    assert [(r["source_file"], r["source_row"]) for r in clean_rows(database_url, build_id)] == [
        ("a.csv", 2), ("a.csv", 3)]
    assert rejected(database_url, build_id) == [
        ("a.csv", 1, "Id", "x", "cannot_convert"), ("b.csv", 1, None, None, "duplicate_id")]


def test_building_twice_replaces_the_build(gv, add_dataset, database_url):
    ds = add_dataset("green_valley", [{"Id": f"S{i}", "M": "x" if i == 3 else str(i)} for i in range(1, 1001)])
    v = gv.suggest(ds, [col("Id", "student_id", pid=True), col("M", "marks", "integer", empty=True)])
    assert v["decision"] == "approved"
    first, second = gv.build(ds, 1), gv.build(ds, 1)
    assert (second["rows_received"], second["rows_loaded"], second["rows_rejected"]) == (1000, 999, 1)
    assert first["rows_loaded"] == second["rows_loaded"]
    build_id = current_build(database_url, ds)
    assert len(clean_rows(database_url, build_id)) == 999 and len(rejected(database_url, build_id)) == 1
    with psycopg.connect(database_url) as conn:
        statuses = conn.execute("""
            SELECT b.status FROM registry.builds b JOIN registry.schema_versions v ON v.id = b.version_id
            JOIN registry.datasets d ON d.id = v.dataset_id WHERE d.name = %s ORDER BY b.id""", [ds]).fetchall()
    assert [s for (s,) in statuses][-1] == "current"
    assert sum(1 for (s,) in statuses if s == "current") == 1


def test_simultaneous_builds_of_one_version_leave_one_current_build(gv, add_dataset, database_url):
    ds = add_dataset("green_valley", [{"Id": f"S{i}"} for i in range(200)])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    job_ids = [gv.start_build(ds, 1) for _ in range(3)]
    finished = [gv.wait(j) for j in job_ids]
    assert all(j["status"] == "succeeded" and j["rows_loaded"] == 200 for j in finished)
    assert len(clean_rows(database_url, current_build(database_url, ds))) == 200


def test_columns_absent_from_every_row_still_build_as_empty(gv, add_dataset, save_version, database_url):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    version = save_version("green_valley", ds, [col("Id", "student_id", pid=True),
                                                col("Ghost", "remarks", empty=True)])
    job = gv.build(ds, version)
    assert (job["rows_loaded"], job["rows_rejected"]) == (1, 0)
    assert clean_rows(database_url, current_build(database_url, ds))[0]["remarks"] is None


def test_hostile_column_names_build_safely(gv, add_dataset, database_url):
    name = 'Marks"); DROP TABLE raw_records; --'
    ds = add_dataset("green_valley", [{"Id": "A", name: "5"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True), col(name, "marks", "integer")])
    job = gv.build(ds, 1)
    assert job["rows_loaded"] == 1
    assert clean_rows(database_url, current_build(database_url, ds))[0]["marks"] == 5
    with psycopg.connect(database_url) as conn:
        assert conn.execute("SELECT to_regclass('raw_records')").fetchone()[0] is not None


def test_build_errors(gv, sr, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    assert gv.post(f"/datasets/{ds}/builds", {"version": 2}).status_code == 404
    assert gv.post("/datasets/nothing_here/builds", {"version": 1}).status_code == 404
    assert gv.post(f"/datasets/{ds}/builds", {"version": "1"}).status_code == 422
    assert gv.post(f"/datasets/{ds}/builds", {}).status_code == 422
    assert sr.post(f"/datasets/{ds}/builds", {"version": 1}).status_code == 404


def test_another_groups_job_is_404(gv, sr, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    job_id = gv.start_build(ds, 1)
    gv.wait(job_id)
    assert sr.get(f"/jobs/{job_id}").status_code == 404
    for unknown in ("nope", "00000000-0000-0000-0000-000000000000"):
        assert gv.get(f"/jobs/{unknown}").status_code == 404


def test_an_abandoned_running_job_is_requeued(gv, add_dataset, database_url):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    with psycopg.connect(database_url, autocommit=True) as conn:
        job_id = conn.execute("""
            INSERT INTO registry.jobs (tenant_id, dataset_id, version_id, status, started_at)
            SELECT d.tenant_id, d.id, v.id, 'running', now() FROM registry.datasets d
            JOIN registry.schema_versions v ON v.dataset_id = d.id WHERE d.name = %s RETURNING id
        """, [ds]).fetchone()[0]
        # Nobody holds its lock, as if its worker had died.
        assert jobs.requeue_orphans(conn) >= 1
    job = gv.wait(str(job_id))
    assert job["status"] == "succeeded" and job["rows_loaded"] == 1


def test_a_running_job_with_a_live_worker_is_left_alone(add_dataset, save_version, database_url):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    save_version("green_valley", ds, [col("Id", "student_id", pid=True)])
    with psycopg.connect(database_url, autocommit=True) as worker, \
         psycopg.connect(database_url, autocommit=True) as sweeper:
        job_id = worker.execute("""
            INSERT INTO registry.jobs (tenant_id, dataset_id, version_id, status, started_at)
            SELECT d.tenant_id, d.id, v.id, 'running', now() FROM registry.datasets d
            JOIN registry.schema_versions v ON v.dataset_id = d.id WHERE d.name = %s RETURNING id
        """, [ds]).fetchone()[0]
        worker.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", [str(job_id)])  # as claim_next does
        jobs.requeue_orphans(sweeper)
        assert sweeper.execute("SELECT status FROM registry.jobs WHERE id = %s", [job_id]).fetchone()[0] == "running"
        jobs.finish(worker, job_id, error="test done")


def test_retired_builds_are_dropped_after_the_grace_period(gv, add_dataset, database_url):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    gv.build(ds, 1)
    old = current_build(database_url, ds)
    gv.build(ds, 1)
    with psycopg.connect(database_url, autocommit=True) as conn:
        builds.drop_retired_builds(conn, grace_seconds=0)
        assert conn.execute("SELECT to_regclass(%s)", [f"clean.b_{old}"]).fetchone()[0] is None
        assert conn.execute("SELECT status FROM registry.builds WHERE id = %s", [old]).fetchone()[0] == "dropped"
        assert conn.execute("SELECT to_regclass(%s)", [f"clean.b_{current_build(database_url, ds)}"]).fetchone()[0]


@pytest.mark.parametrize("readers", [3])
def test_readers_never_see_a_half_built_table(gv, add_dataset, database_url, readers):
    ds = add_dataset("green_valley", [{"Id": f"S{i}"} for i in range(5000)])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    gv.build(ds, 1)
    seen, stop = [], threading.Event()

    def read():
        with psycopg.connect(database_url, autocommit=True) as conn:
            while not stop.is_set():
                build_id = conn.execute("""
                    SELECT b.id FROM registry.builds b JOIN registry.schema_versions v ON v.id = b.version_id
                    JOIN registry.datasets d ON d.id = v.dataset_id
                    WHERE d.name = %s AND b.status = 'current'""", [ds]).fetchone()[0]
                seen.append(conn.execute(f"SELECT count(*) FROM clean.b_{int(build_id)}").fetchone()[0])  # noqa: S608

    threads = [threading.Thread(target=read) for _ in range(readers)]
    for t in threads:
        t.start()
    for _ in range(3):
        gv.build(ds, 1)
    stop.set()
    for t in threads:
        t.join()
    assert seen and set(seen) == {5000}
