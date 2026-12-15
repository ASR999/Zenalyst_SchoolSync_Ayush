"""Reading a build's clean rows and rejected values, page by page.

Pages use keyset paging: each page starts after the last row of the previous one, using the
index the build created, so a late page costs the same as the first. PostgreSQL writes each row as
JSON, so numbers keep their exact value and dates come out as YYYY-MM-DD.
"""
from __future__ import annotations

from typing import Any

import psycopg
from psycopg import sql

from app.db.builds import clean_table
from app.rules.design import Design

RowPosition = tuple[str, int, int]               # source_file, source_row, raw id
RejectedPosition = tuple[str, int, str, int]     # source_file, source_row, column ('' when none), raw id


def clean_rows(conn: psycopg.Connection, build_id: int, design: Design, after: RowPosition | None,
               limit: int) -> list[tuple[RowPosition, str]]:
    """Up to `limit` rows after `after`, each as (position, row JSON text)."""
    fields = [sql.SQL("'source_file', source_file, 'source_row', source_row")]
    fields += [sql.SQL("{}, {}").format(sql.Literal(c.meaning), sql.Identifier(c.meaning)) for c in design]
    query = sql.SQL("""
        SELECT source_file, source_row, _raw_id, json_build_object({fields})::text
        FROM {table}
        WHERE (source_file, source_row, _raw_id) > (%s, %s, %s)
        ORDER BY source_file, source_row, _raw_id
        LIMIT %s
    """).format(fields=sql.SQL(", ").join(fields), table=clean_table(build_id))
    rows = conn.execute(query, [*(after or ("", -2**31, -1)), limit]).fetchall()
    return [((f, r, i), text) for f, r, i, text in rows]


def rejected_values(conn: psycopg.Connection, build_id: int, after: RejectedPosition | None,
                    limit: int) -> list[tuple[RejectedPosition, dict[str, Any]]]:
    """Up to `limit` rejected values after `after`, in source_file, source_row, column order."""
    rows = conn.execute("""
        SELECT source_file, source_row, coalesce(column_name, ''), raw_id, column_name, value, reason
        FROM registry.rejected_values
        WHERE build_id = %s AND (source_file, source_row, coalesce(column_name, ''), raw_id) > (%s, %s, %s, %s)
        ORDER BY source_file, source_row, coalesce(column_name, ''), raw_id
        LIMIT %s
    """, [build_id, *(after or ("", -2**31, "", -1)), limit]).fetchall()
    return [((f, r, key, i), {"source_file": f, "source_row": r, "column": c, "value": v, "reason": reason})
            for f, r, key, i, c, v, reason in rows]
