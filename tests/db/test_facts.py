"""Facts gathered from raw rows, fed through the rules: the full check path on a real database."""
from app.db.facts import gather_facts
from app.rules.checks import RowRef, run_checks
from app.rules.design import make_design

TENANT = "green_valley"


def col(name, meaning, typ="text", empty=False, pid=False, **extra):
    return {"source_name": name, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid, **extra}


def check(conn, dataset, *columns):
    design = make_design(columns)
    with conn.transaction():
        return {(r.check, r.column): r for r in run_checks(design, gather_facts(conn, TENANT, dataset, design))}


def test_counts_and_first_failing_rows(conn, add_dataset):
    rows = [{"Roll": f"{i:04d}", "Marks": "AB" if i % 4 == 0 else str(i)} for i in range(1, 41)]
    ds = add_dataset(TENANT, rows)
    results = check(conn, ds, col("Roll", "student_id", pid=True), col("Marks", "marks", "integer"))
    cast = results[("type_cast", "Marks")]
    assert (cast.passed, cast.checked, cast.failed) == (False, 40, 10)
    assert cast.sample_rows == tuple(RowRef("test.csv", n) for n in range(4, 41, 4))
    assert results[("id_unique", None)].passed


def test_leading_zeros_are_found_although_the_values_convert(conn, add_dataset):
    ds = add_dataset(TENANT, [{"Roll": "000123"}, {"Roll": "124"}, {"Roll": "0"}])
    results = check(conn, ds, col("Roll", "student_id", "integer", pid=True))
    assert results[("type_cast", "Roll")].passed
    zeros = results[("leading_zeros", "Roll")]
    assert (zeros.passed, zeros.failed, zeros.sample_rows) == (False, 1, (RowRef("test.csv", 1),))


def test_empty_means_missing_blank_or_an_empty_value(conn, add_dataset):
    ds = add_dataset(TENANT, [{"S": "1"}, {"S": "  "}, {"S": "AB"}, {}, {"S": None}, {"S": "2"}])
    results = check(conn, ds, col("S", "marks", "integer", empty_values=["AB"]), col("Other", "other", empty=True))
    not_empty = results[("not_empty", "S")]
    assert (not_empty.checked, not_empty.failed) == (6, 4)
    assert results[("type_cast", "S")].checked == 2
    assert not results[("column_exists", "Other")].passed


def test_date_checks(conn, add_dataset):
    dates = ["05/06/2026", "06/07/2026", "31/02/2026", "2026-06-15", "11/11/2026"]
    ds = add_dataset(TENANT, [{"D": d} for d in dates])
    results = check(conn, ds, col("D", "date", "date", format="DD/MM/YYYY"))
    assert (results[("type_cast", "D")].failed, results[("type_cast", "D")].checked) == (2, 5)
    ambiguous = results[("date_ambiguous", "D")]
    assert (ambiguous.passed, ambiguous.checked, ambiguous.failed) == (False, 3, 3)


def test_one_unambiguous_date_settles_the_order(conn, add_dataset):
    ds = add_dataset(TENANT, [{"D": "05/06/2026"}, {"D": "25/06/2026"}])
    results = check(conn, ds, col("D", "date", "date", format="DD/MM/YYYY"))
    assert results[("date_ambiguous", "D")].passed and results[("date_ambiguous", "D")].failed == 1


def test_repeated_id_keeps_the_lowest_source_position(conn, add_dataset):
    rows = [("b.csv", 1, {"Id": "X"}), ("a.csv", 2, {"Id": "X"}), ("a.csv", 1, {"Id": " X "}),
            ("B.csv", 5, {"Id": "Y"}), ("a.csv", 3, {"Id": "Y"}), ("a.csv", 4, {"Id": ""})]
    ds = add_dataset(TENANT, rows)
    results = check(conn, ds, col("Id", "student_id", pid=True))
    unique = results[("id_unique", None)]
    # Byte order: "B.csv" < "a.csv" < "b.csv". X first appears at a.csv:1, Y at B.csv:5.
    assert unique.sample_rows == (RowRef("a.csv", 2), RowRef("a.csv", 3), RowRef("b.csv", 1))
    assert (unique.checked, unique.failed) == (5, 3)
    assert results[("id_not_empty", None)].sample_rows == (RowRef("a.csv", 4),)


def test_id_is_unique_across_several_columns(conn, add_dataset):
    ds = add_dataset(TENANT, [{"R": "1", "S": "A"}, {"R": "1", "S": "B"}, {"R": "1", "S": "A"}])
    results = check(conn, ds, col("R", "student_id", pid=True), col("S", "section", pid=True))
    assert results[("id_unique", None)].sample_rows == (RowRef("test.csv", 3),)


def test_only_this_tenants_rows_are_read(conn, add_dataset):
    ds = add_dataset(TENANT, [{"A": "1"}])
    add_dataset("sunrise", [{"A": "x"}, {"A": "y"}], name=ds)
    results = check(conn, ds, col("A", "other", "integer"))
    assert results[("type_cast", "A")].checked == 1 and results[("type_cast", "A")].passed


def test_hostile_column_names_are_only_keys(conn, add_dataset):
    name = 'marks"; DROP TABLE raw_records; --'
    ds = add_dataset(TENANT, [{name: "1"}, {name: "x"}])
    results = check(conn, ds, col(name, "marks", "integer"))
    assert results[("type_cast", name)].failed == 1
    assert conn.execute("SELECT to_regclass('raw_records')").fetchone()[0] is not None


def test_failed_values_are_recorded(conn, add_dataset):
    ds = add_dataset(TENANT, [{"M": "1"}, {"M": "AB"}, {"M": "x"}])
    design = make_design([col("M", "marks", "integer")])
    with conn.transaction():
        conn.execute("INSERT INTO registry.datasets (tenant_id, name) VALUES (%s, %s)", [TENANT, ds])
        sid = conn.execute("""
            INSERT INTO registry.suggestions (tenant_id, dataset_id, submitted, columns, status, result)
            SELECT %s, id, '[]', '[]', 'needs_review', '{}' FROM registry.datasets WHERE tenant_id = %s AND name = %s
            RETURNING id""", [TENANT, TENANT, ds]).fetchone()[0]
        gather_facts(conn, TENANT, ds, design, record_failures_for=sid)
        recorded = conn.execute("SELECT source_row, value FROM registry.check_failures WHERE suggestion_id = %s "
                                "ORDER BY source_row", [sid]).fetchall()
    assert recorded == [(2, "AB"), (3, "x")]
