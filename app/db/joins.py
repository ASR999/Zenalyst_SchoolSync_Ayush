"""Counts for a join check, from two clean tables in one statement (one consistent snapshot)."""
from __future__ import annotations

import psycopg
from psycopg import sql

from app.db.builds import clean_table
from app.rules.joins import JoinFacts


def join_facts(conn: psycopg.Connection, left_build: int, left_meaning: str, left_is_text: bool,
               right_build: int, right_meaning: str) -> JoinFacts:
    """Columns are named by meaning (a fixed list). Empty values (NULL) never match."""
    # Matching only needs equality; for text, byte comparison ("C") decides it fastest.
    collate = sql.SQL(' COLLATE "C"') if left_is_text else sql.SQL("")
    query = sql.SQL("""
        WITH l AS (SELECT {lcol}{collate} AS k FROM {ltable}),
             r AS (SELECT {rcol}{collate} AS k FROM {rtable}),
             right_counts AS (SELECT k, count(*) AS n FROM r WHERE k IS NOT NULL GROUP BY k)
        SELECT (SELECT count(*) FROM l),
               (SELECT count(*) FROM r),
               (SELECT count(k) = count(DISTINCT k) FROM l),
               (SELECT count(k) = count(DISTINCT k) FROM r),
               (SELECT count(k) FROM l),
               (SELECT count(*) FROM l JOIN right_counts USING (k)),
               (SELECT count(*) FROM l JOIN right_counts USING (k) WHERE right_counts.n > 1)
    """).format(lcol=sql.Identifier(left_meaning), rcol=sql.Identifier(right_meaning), collate=collate,
                ltable=clean_table(left_build), rtable=clean_table(right_build))
    return JoinFacts(*conn.execute(query).fetchone())
