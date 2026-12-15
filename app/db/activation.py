"""Compare a candidate build with the active one, for the activation rule. Rows match by source position."""
from __future__ import annotations

import psycopg
from psycopg import sql

from app.db.builds import clean_table
from app.rules.activation import ActivationFacts, StudentTotals, Total
from app.rules.checks import SAMPLE_LIMIT, RowRef
from app.rules.design import NUMERIC_TYPES, Design


def compare_builds(conn: psycopg.Connection, active_build: int, active_design: Design,
                   candidate_build: int, candidate_design: Design) -> ActivationFacts:
    old, new = clean_table(active_build), clean_table(candidate_build)
    same_row = sql.SQL("n.source_file = o.source_file AND n.source_row = o.source_row")

    lost = sql.SQL("FROM {old} o WHERE NOT EXISTS (SELECT 1 FROM {new} n WHERE {same_row})").format(
        old=old, new=new, same_row=same_row)
    lost_rows = conn.execute(sql.SQL("SELECT count(*) {}").format(lost)).fetchone()[0]
    lost_sample = conn.execute(sql.SQL("SELECT o.source_file, o.source_row {} ORDER BY 1, 2 LIMIT {}").format(
        lost, sql.Literal(SAMPLE_LIMIT))).fetchall() if lost_rows else []

    numeric = _numeric_meanings(active_design) & _numeric_meanings(candidate_design)
    both = sql.SQL("FROM {old} o JOIN {new} n ON {same_row}").format(old=old, new=new, same_row=same_row)
    totals: list[Total] = []
    student_totals: list[StudentTotals] = []
    for meaning in sorted(numeric):
        m = sql.Identifier(meaning)
        before, after = conn.execute(sql.SQL("SELECT sum(o.{m}), sum(n.{m}) {both}").format(m=m, both=both)).fetchone()
        totals.append(Total(meaning, before, after))
        if _has_student(active_design) and _has_student(candidate_design):
            changed, sample = conn.execute(sql.SQL("""
                SELECT count(*), (array_agg(student ORDER BY student))[1:{limit}]
                FROM (SELECT o.student_id::text AS student, sum(o.{m}) AS before, sum(n.{m}) AS after
                      {both} GROUP BY o.student_id) per_student
                WHERE before IS DISTINCT FROM after
            """).format(m=m, both=both, limit=sql.Literal(SAMPLE_LIMIT))).fetchone()
            student_totals.append(StudentTotals(meaning, changed, tuple(sample or ())))

    return ActivationFacts(lost_rows, tuple(RowRef(f, r) for f, r in lost_sample), tuple(totals),
                           tuple(student_totals))


def _numeric_meanings(design: Design) -> set[str]:
    return {c.meaning for c in design if c.type in NUMERIC_TYPES}


def _has_student(design: Design) -> bool:
    return any(c.meaning == "student_id" for c in design)
