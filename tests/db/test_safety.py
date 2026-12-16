"""Names from client data can do no harm, and one school group never sees another's data.

Both are tested through every endpoint, end to end, on a real database.
"""
import base64
import json
from urllib.parse import quote

import psycopg
import pytest

from tests.db.helpers import KEYS, col

HOSTILE_NAMES = [
    "marks; DROP TABLE raw_records",
    'Marks"); DROP TABLE raw_records; --',
    "Marks'); DELETE FROM registry.schema_versions; --",
    "%s %(tenant)s {} $1 ?",
    "back\\slash \"quote\" 'single'",
    "Ünïcödé 名前 🙂",
    "x" * 200,
    "  padded  ",
    "row_data",
    "source_file",
]


def database_state(database_url):
    with psycopg.connect(database_url) as conn:
        return conn.execute("""
            SELECT (SELECT count(*) FROM raw_records),
                   (SELECT count(*) FROM registry.schema_versions),
                   (SELECT count(*) FROM pg_tables WHERE schemaname IN ('public', 'registry'))
        """).fetchone()


@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_hostile_column_names_go_through_every_stage_harmlessly(gv, add_dataset, database_url, name):
    ds = add_dataset("green_valley", [{"Id": "A", name: "5"}, {"Id": "B", name: "x"}] +
                     [{"Id": f"C{i}", name: str(i)} for i in range(998)])
    before = database_state(database_url)

    res = gv.suggest(ds, [col("Id", "student_id", pid=True), col(name, "marks", "integer", empty_values=[name])])
    assert res["decision"] == "approved", res
    cast = next(c for c in res["checks"] if c["check"] == "type_cast")
    assert (cast["column"], cast["failed"]) == (name, 1)
    detail = gv.get(f"/datasets/{ds}/versions/1").json()
    assert detail["columns"][1]["source_name"] == name

    job = gv.build(ds, 1)
    assert (job["rows_loaded"], job["rows_rejected"]) == (999, 1)
    assert gv.get(f"/datasets/{ds}/rows", params={"limit": 1}).json()["rows"][0]["marks"] == 5
    (item,) = gv.get(f"/datasets/{ds}/rejected", params={"version": 1}).json()["items"]
    assert (item["column"], item["value"]) == (name, "x")
    assert gv.post("/joins/check", {"left": {"dataset": ds, "column": "marks"},
                                    "right": {"dataset": ds, "column": "marks"}}).status_code == 200

    raw_rows, versions, tables = database_state(database_url)
    assert (raw_rows, tables) == (before[0], before[2]) and versions == before[1] + 1


@pytest.mark.parametrize("dataset", ["x; DROP TABLE raw_records", "../../etc", "a' OR '1'='1", "%00", "zz\x00"])
def test_hostile_dataset_names_in_the_path_are_just_missing(gv, database_url, dataset):
    before = database_state(database_url)
    path = quote(dataset, safe="")
    for method, url, body in [("get", f"/datasets/{path}/versions", None),
                              ("get", f"/datasets/{path}/versions/1", None),
                              ("get", f"/datasets/{path}/rows", None),
                              ("get", f"/datasets/{path}/rejected?version=1", None),
                              ("post", f"/datasets/{path}/builds", {"version": 1})]:
        r = getattr(gv, method)(url, **({"json": body} if body else {}))
        assert r.status_code == 404, (url, r.status_code, r.text)
    assert database_state(database_url) == before


def test_a_dataset_name_must_be_a_plain_identifier(gv):
    r = gv.post("/suggestions", {"dataset": "students; DROP TABLE raw_records", "columns": [col("A", "student_id")]})
    assert r.status_code == 422


@pytest.fixture
def sunrise_world(sr, add_dataset):
    """A Sunrise dataset with a version, a build, a suggestion and a job."""
    ds = add_dataset("sunrise", [{"Id": "A", "M": "1"}, {"Id": "B", "M": "x"}])
    res = sr.suggest(ds, [col("Id", "student_id", pid=True), col("M", "marks", "integer", empty=True)])
    if res["decision"] != "approved":
        res = sr.approve(res["suggestion_id"], [{"source_name": "M", "type": "text"}])
    job_id = sr.start_build(ds, 1)
    sr.wait(job_id)
    return {"dataset": ds, "suggestion": res["suggestion_id"], "job": job_id}


def endpoints(world):
    ds, sid, job = world["dataset"], world["suggestion"], world["job"]
    column = {"dataset": ds, "column": "student_id"}
    return [
        ("post", "/suggestions", {"dataset": ds, "columns": [col("Id", "student_id", pid=True)]}),
        ("get", f"/suggestions/{sid}", None),
        ("post", f"/suggestions/{sid}/approve", {}),
        ("get", f"/datasets/{ds}/versions", None),
        ("get", f"/datasets/{ds}/versions/1", None),
        ("post", f"/datasets/{ds}/builds", {"version": 1}),
        ("get", f"/jobs/{job}", None),
        ("get", f"/datasets/{ds}/rows", None),
        ("get", f"/datasets/{ds}/rejected?version=1", None),
        ("post", "/joins/check", {"left": column, "right": column}),
    ]


def test_another_groups_key_gets_the_same_404_everywhere(app_client, sunrise_world):
    """Green Valley's key on Sunrise's paths: 404, and the very body any missing resource gets."""
    headers = {"X-Api-Key": KEYS["green_valley"]}
    missing = app_client.get("/v1/tenants/green_valley/jobs/00000000-0000-0000-0000-000000000000",
                             headers=headers).json()
    for method, path, body in endpoints(sunrise_world):
        r = getattr(app_client, method)(f"/v1/tenants/sunrise{path}", headers=headers,
                                        **({"json": body} if body is not None else {}))
        assert r.status_code == 404, (path, r.status_code)
        assert r.json() == missing, path


def test_own_path_with_another_groups_ids_finds_nothing(gv, sunrise_world):
    """Green Valley asking on its own path for Sunrise's suggestion, job, dataset: 404 for each."""
    for method, path, body in endpoints(sunrise_world):
        r = getattr(gv, method)(path, **({"json": body} if body is not None else {}))
        assert r.status_code == 404, (path, r.status_code, r.text)


@pytest.mark.parametrize("key", [None, "", "gv_live_7f3a9c51e2 ", "sr_live_2b81d4a6f0x", "' OR 1=1 --"])
def test_a_missing_or_unknown_key_is_401_everywhere(app_client, sunrise_world, key):
    headers = {} if key is None else {"X-Api-Key": key}
    for method, path, body in endpoints(sunrise_world):
        r = getattr(app_client, method)(f"/v1/tenants/sunrise{path}", headers=headers,
                                        **({"json": body} if body is not None else {}))
        assert r.status_code == 401, (path, r.status_code)
        assert r.headers["content-type"].startswith("application/problem+json")


def test_errors_never_carry_internals(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    responses = [
        gv.get(f"/datasets/{ds}/rows"),                                   # 409
        gv.get(f"/datasets/{ds}/rows", params={"cursor": "%%%"}),         # 422
        gv.post("/suggestions", {"dataset": ds, "columns": "nope"}),      # 422
        gv.get("/no/such/path"),                                          # 404
    ]
    for r in responses:
        assert r.headers["content-type"].startswith("application/problem+json")
        assert not any(word in r.text for word in ("Traceback", "psycopg", "SELECT", "registry.", 'File "'))


def test_nul_characters_from_clients_are_refused_not_crashed_on(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "01"}])
    res = gv.suggest(ds, [col("Id", "student_id", "integer", pid=True)])
    nul_cursor = base64.urlsafe_b64encode(json.dumps({"v": 1, "p": ["a\x00", 1, 1]}).encode()).decode()
    responses = [
        gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"approved_by": "me\x00"}),
        gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"columns": [{"source_name": "Id\x00"}]}),
        gv.post("/suggestions", {"dataset": ds, "columns": [col("Id", "student_id", empty_values=["\x00"])]}),
        gv.post("/joins/check", {"left": {"dataset": "a\x00", "column": "student_id"},
                                 "right": {"dataset": ds, "column": "student_id"}}),
        gv.get(f"/datasets/{ds}/rows", params={"cursor": nul_cursor}),
    ]
    assert [r.status_code for r in responses] == [422] * len(responses), [r.text for r in responses]
