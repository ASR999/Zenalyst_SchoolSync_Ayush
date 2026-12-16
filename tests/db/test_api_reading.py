"""GET /datasets/{dataset}/rows and /rejected: typed values, paging and which version is read."""
import pytest

from tests.db.helpers import col


def all_pages(client, path, key, **params):
    out, cursor = [], None
    while True:
        query = {**params, **({"cursor": cursor} if cursor else {})}
        body = client.get(path, params=query).json()
        out.extend(body[key])
        cursor = body["next_cursor"]
        if not cursor:
            return out


def test_rows_are_typed_and_named_by_meaning(gv, add_dataset, save_version):
    ds = add_dataset("green_valley", [
        {"Roll": " 0001 ", "Marks": "78.50", "Day": "15/06/2026", "Here": "yes", "Note": "AB"},
        {"Roll": "0002", "Marks": "99999999999999999999.5", "Day": "16/06/2026", "Here": "0", "Note": ""},
    ])
    save_version("green_valley", ds, [
        col("Roll", "student_id", pid=True), col("Marks", "marks", "decimal"),
        col("Day", "date", "date", format="DD/MM/YYYY"), col("Here", "attendance_status", "boolean"),
        col("Note", "remarks", empty=True, empty_values=["AB"])])
    gv.build(ds, 1)
    r = gv.get(f"/datasets/{ds}/rows", params={"version": 1})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    assert '"marks" : 78.50' in r.text or '"marks": 78.50' in r.text  # the exact stored value
    body = r.json()
    assert (body["dataset"], body["version"], body["next_cursor"]) == (ds, 1, None)
    assert body["rows"][0] == {"source_file": "test.csv", "source_row": 1, "student_id": "0001", "marks": 78.5,
                               "date": "2026-06-15", "attendance_status": True, "remarks": None}
    assert list(body["rows"][0]) == ["source_file", "source_row", "student_id", "marks", "date",
                                     "attendance_status", "remarks"]
    assert body["rows"][1]["marks"] == 99999999999999999999.5 and body["rows"][1]["attendance_status"] is False


def test_rows_page_in_source_order(gv, add_dataset):
    rows = [("b.csv", n, {"Id": f"b{n}"}) for n in (2, 1)] + [("a.csv", n, {"Id": f"a{n}"}) for n in (10, 9, 2)]
    ds = add_dataset("green_valley", rows)
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    gv.build(ds, 1)
    first = gv.get(f"/datasets/{ds}/rows", params={"version": 1, "limit": 2}).json()
    assert [r["student_id"] for r in first["rows"]] == ["a2", "a9"] and first["next_cursor"]
    walked = all_pages(gv, f"/datasets/{ds}/rows", "rows", version=1, limit=2)
    assert [(r["source_file"], r["source_row"]) for r in walked] == [
        ("a.csv", 2), ("a.csv", 9), ("a.csv", 10), ("b.csv", 1), ("b.csv", 2)]


def test_without_a_version_rows_come_from_the_highest_built_version(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "A", "M": "1"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    gv.suggest(ds, [col("Id", "student_id", pid=True), col("M", "marks", "integer")])
    gv.build(ds, 1)
    assert gv.get(f"/datasets/{ds}/rows").json()["version"] == 1   # version 2 is not built yet
    gv.build(ds, 2)
    body = gv.get(f"/datasets/{ds}/rows").json()
    assert body["version"] == 2 and body["rows"][0]["marks"] == 1


def test_versions_are_read_side_by_side(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "A", "M": "1"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True), col("M", "marks", "integer")])
    gv.suggest(ds, [col("Id", "student_id", pid=True), col("M", "marks", "decimal")])
    gv.build(ds, 1)
    gv.build(ds, 2)
    gv.build(ds, 2)
    v1 = gv.get(f"/datasets/{ds}/rows", params={"version": 1}).json()
    v2 = gv.get(f"/datasets/{ds}/rows", params={"version": 2}).json()
    assert (v1["version"], len(v1["rows"]), v2["version"], len(v2["rows"])) == (1, 1, 2, 1)


def test_a_cursor_stays_on_its_version(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Id": f"S{i}", "M": str(i)} for i in range(5)])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    gv.build(ds, 1)
    cursor = gv.get(f"/datasets/{ds}/rows", params={"limit": 2}).json()["next_cursor"]
    gv.suggest(ds, [col("Id", "student_id", pid=True), col("M", "marks", "integer")])
    gv.build(ds, 2)
    page = gv.get(f"/datasets/{ds}/rows", params={"limit": 2, "cursor": cursor}).json()
    assert page["version"] == 1 and "marks" not in page["rows"][0]
    r = gv.get(f"/datasets/{ds}/rows", params={"version": 2, "cursor": cursor})
    assert r.status_code == 422 and "version 1" in r.json()["detail"]


def test_not_built_is_409(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    for params in ({"version": 1}, {}):
        r = gv.get(f"/datasets/{ds}/rows", params=params)
        assert r.status_code == 409 and r.json()["type"].endswith("not_built"), r.text
    r = gv.get(f"/datasets/{ds}/rejected", params={"version": 1})
    assert r.status_code == 409 and r.json()["type"].endswith("not_built")


@pytest.mark.parametrize("params", [
    {"limit": 0}, {"limit": 1001}, {"limit": "x"}, {"version": "one"},
    {"cursor": "garbage"}, {"cursor": "eyJ2IjogMSwgInAiOiBbMSwgMiwgM119"},  # {"v": 1, "p": [1, 2, 3]}
])
def test_bad_paging_parameters_are_422(gv, add_dataset, params):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    gv.build(ds, 1)
    r = gv.get(f"/datasets/{ds}/rows", params=params)
    assert r.status_code == 422 and r.headers["content-type"].startswith("application/problem+json")


def test_rows_of_missing_things_are_404(gv, sr, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    gv.suggest(ds, [col("Id", "student_id", pid=True)])
    gv.build(ds, 1)
    assert gv.get("/datasets/nothing_here/rows").status_code == 404
    assert gv.get(f"/datasets/{ds}/rows", params={"version": 7}).status_code == 404
    assert sr.get(f"/datasets/{ds}/rows").status_code == 404
    assert sr.get(f"/datasets/{ds}/rejected", params={"version": 1}).status_code == 404


def test_rejected_values_page_in_order(gv, add_dataset, save_version):
    ds = add_dataset("green_valley", [
        ("b.csv", 1, {"Id": "A", "M": "x", "N": "y"}),
        ("a.csv", 5, {"Id": "B", "M": "1", "N": "2"}),
        ("a.csv", 6, {"Id": "B", "M": "3", "N": "4"}),
        ("a.csv", 7, {"Id": "", "M": "z", "N": "5"}),
    ])
    save_version("green_valley", ds, [col("Id", "student_id", pid=True), col("M", "marks", "integer"),
                                      col("N", "max_marks", "integer")])
    gv.build(ds, 1)
    items = all_pages(gv, f"/datasets/{ds}/rejected", "items", version=1, limit=2)
    assert [(i["source_file"], i["source_row"], i["column"], i["value"], i["reason"]) for i in items] == [
        ("a.csv", 6, None, None, "duplicate_id"),
        ("a.csv", 7, "Id", "", "empty_not_allowed"),
        ("a.csv", 7, "M", "z", "cannot_convert"),
        ("b.csv", 1, "M", "x", "cannot_convert"),
        ("b.csv", 1, "N", "y", "cannot_convert"),
    ]


def test_rejected_needs_a_version(gv, add_dataset):
    ds = add_dataset("green_valley", [{"Id": "A"}])
    assert gv.get(f"/datasets/{ds}/rejected").status_code == 422
