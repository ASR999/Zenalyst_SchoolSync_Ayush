"""Every registry query the API makes, scoped to one school group.

Services never get a bare connection: they get a TenantStore bound to the school group that
RequestContextMiddleware resolved. Each query below filters by that group, or reaches its rows
through a dataset that does.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.db.facts import gather_facts
from app.rules.checks import TableFacts
from app.rules.design import Design, make_design


@dataclass(frozen=True)
class Dataset:
    id: int
    name: str


@dataclass(frozen=True)
class SuggestionRecord:
    id: UUID
    dataset: Dataset
    status: str
    design: Design
    result: dict[str, Any]


@dataclass(frozen=True)
class VersionRecord:
    id: int
    number: int
    design: Design
    change_type: str
    created_at: datetime

    def summary(self) -> dict[str, Any]:
        return {"version": self.number, "change_type": self.change_type, "created_at": self.created_at}


_VERSIONS = sql.SQL("""
    SELECT v.id, v.version, v.columns, v.change_type, v.created_at
    FROM registry.schema_versions v
    JOIN registry.datasets d ON d.id = v.dataset_id
    WHERE v.dataset_id = %s AND d.tenant_id = %s""")


def _design_json(design: Design) -> Jsonb:
    return Jsonb([c.to_dict() for c in design])


class TenantStore:
    def __init__(self, conn: psycopg.Connection, tenant: str):
        self.conn = conn
        self.tenant = tenant

    # ------------------------------------------------------------------ datasets

    def has_raw_rows(self, dataset: str) -> bool:
        """A dataset exists for a school group when it has at least one raw row."""
        row = self.conn.execute(
            "SELECT EXISTS (SELECT 1 FROM raw_records WHERE tenant_id = %s AND dataset = %s)",
            [self.tenant, dataset]).fetchone()
        return row[0]

    def find_dataset(self, name: str) -> Dataset | None:
        row = self.conn.execute("SELECT id FROM registry.datasets WHERE tenant_id = %s AND name = %s",
                                [self.tenant, name]).fetchone()
        return Dataset(row[0], name) if row else None

    def register_dataset(self, name: str) -> Dataset:
        self.conn.execute("INSERT INTO registry.datasets (tenant_id, name) VALUES (%s, %s) "
                          "ON CONFLICT (tenant_id, name) DO NOTHING", [self.tenant, name])
        dataset = self.find_dataset(name)
        assert dataset is not None
        return dataset

    def lock_dataset(self, dataset: Dataset) -> None:
        """Held until commit: serialises version numbering and switching for this dataset.

        FOR NO KEY UPDATE, not FOR UPDATE: inserting a suggestion or job takes a KEY SHARE lock on
        this row through its foreign key, and FOR UPDATE would conflict with that, so two requests
        that had each inserted one would deadlock waiting for each other.
        """
        self.conn.execute("SELECT 1 FROM registry.datasets WHERE id = %s AND tenant_id = %s FOR NO KEY UPDATE",
                          [dataset.id, self.tenant])

    def gather_facts(self, dataset: Dataset, design: Design, record_failures_for: UUID | None = None) -> TableFacts:
        return gather_facts(self.conn, self.tenant, dataset.name, design, record_failures_for)

    # ------------------------------------------------------------------ suggestions

    def create_suggestion(self, dataset: Dataset, submitted: list[dict], design: Design) -> UUID:
        row = self.conn.execute("""
            INSERT INTO registry.suggestions (tenant_id, dataset_id, submitted, columns, status, result)
            VALUES (%s, %s, %s, %s, 'needs_review', '{}')
            RETURNING id
        """, [self.tenant, dataset.id, Jsonb(submitted), _design_json(design)]).fetchone()
        return row[0]

    def get_suggestion(self, suggestion_id: UUID, *, for_update: bool = False) -> SuggestionRecord | None:
        query = sql.SQL("""
            SELECT s.id, s.dataset_id, d.name AS dataset, s.status, s.columns, s.result
            FROM registry.suggestions s
            JOIN registry.datasets d ON d.id = s.dataset_id AND d.tenant_id = s.tenant_id
            WHERE s.id = %s AND s.tenant_id = %s {lock}
        """).format(lock=sql.SQL("FOR UPDATE OF s" if for_update else ""))
        with self.conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(query, [suggestion_id, self.tenant]).fetchone()
        if row is None:
            return None
        return SuggestionRecord(row["id"], Dataset(row["dataset_id"], row["dataset"]), row["status"],
                                make_design(row["columns"]), row["result"])

    def save_suggestion(self, suggestion_id: UUID, *, status: str, design: Design, result: dict,
                        version_id: int | None, approved_by: str | None) -> None:
        self.conn.execute("""
            UPDATE registry.suggestions
            SET status = %s, columns = %s, result = %s, version_id = %s, approved_by = %s, updated_at = now()
            WHERE id = %s AND tenant_id = %s
        """, [status, _design_json(design), Jsonb(result), version_id, approved_by, suggestion_id, self.tenant])

    # ------------------------------------------------------------------ versions

    def latest_version(self, dataset: Dataset) -> VersionRecord | None:
        rows = self._versions(_VERSIONS + sql.SQL(" ORDER BY v.version DESC LIMIT 1"), [dataset.id, self.tenant])
        return rows[0] if rows else None

    def list_versions(self, dataset: Dataset) -> list[VersionRecord]:
        return self._versions(_VERSIONS + sql.SQL(" ORDER BY v.version"), [dataset.id, self.tenant])

    def get_version(self, dataset: Dataset, number: int) -> VersionRecord | None:
        rows = self._versions(_VERSIONS + sql.SQL(" AND v.version = %s"), [dataset.id, self.tenant, number])
        return rows[0] if rows else None

    def add_version(self, dataset: Dataset, design: Design, change_type: str, suggestion_id: UUID,
                    approved_by: str | None) -> VersionRecord:
        """Save the next version. The caller holds the dataset lock (lock_dataset)."""
        with self.conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute("""
                INSERT INTO registry.schema_versions
                       (dataset_id, version, columns, change_type, suggestion_id, approved_by)
                SELECT %(dataset)s, coalesce(max(version), 0) + 1, %(columns)s, %(change)s, %(suggestion)s, %(by)s
                FROM registry.schema_versions WHERE dataset_id = %(dataset)s
                RETURNING id, version, columns, change_type, created_at
            """, {"dataset": dataset.id, "columns": _design_json(design), "change": change_type,
                  "suggestion": suggestion_id, "by": approved_by}).fetchone()
        return self._version(row)

    def _versions(self, query: sql.Composable, params: list) -> list[VersionRecord]:
        with self.conn.cursor(row_factory=dict_row) as cur:
            return [self._version(r) for r in cur.execute(query, params).fetchall()]

    @staticmethod
    def _version(row: dict) -> VersionRecord:
        return VersionRecord(row["id"], row["version"], make_design(row["columns"]), row["change_type"],
                             row["created_at"])

    # ------------------------------------------------------------------ builds

    def current_build(self, version: VersionRecord) -> int | None:
        """The build readers of this version use: the last one that completed."""
        row = self.conn.execute("""
            SELECT b.id FROM registry.builds b
            JOIN registry.schema_versions v ON v.id = b.version_id
            JOIN registry.datasets d ON d.id = v.dataset_id
            WHERE b.version_id = %s AND b.status = 'current' AND d.tenant_id = %s
        """, [version.id, self.tenant]).fetchone()
        return row[0] if row else None

    def latest_built_version(self, dataset: Dataset) -> VersionRecord | None:
        """The highest version that has a completed build."""
        rows = self._versions(_VERSIONS + sql.SQL("""
            AND EXISTS (SELECT 1 FROM registry.builds b WHERE b.version_id = v.id AND b.status = 'current')
            ORDER BY v.version DESC LIMIT 1"""), [dataset.id, self.tenant])
        return rows[0] if rows else None

    def build_is_stale(self, dataset: Dataset, build_id: int) -> bool:
        """The raw rows changed since this build read them (a file arrived or was replaced)."""
        row = self.conn.execute("""
            SELECT (b.rows_received, b.raw_max_id) IS DISTINCT FROM
                   (SELECT (count(*)::int, max(r.id)) FROM raw_records r WHERE r.tenant_id = %s AND r.dataset = %s)
            FROM registry.builds b WHERE b.id = %s
        """, [self.tenant, dataset.name, build_id]).fetchone()
        return row[0]

    # ------------------------------------------------------------------ the active version

    def active_version(self, dataset: Dataset) -> VersionRecord | None:
        rows = self._versions(_VERSIONS + sql.SQL(" AND v.id = d.active_version_id"), [dataset.id, self.tenant])
        return rows[0] if rows else None

    def version_by_id(self, dataset: Dataset, version_id: int) -> VersionRecord | None:
        rows = self._versions(_VERSIONS + sql.SQL(" AND v.id = %s"), [dataset.id, self.tenant, version_id])
        return rows[0] if rows else None

    def previously_active(self, dataset: Dataset, version: VersionRecord) -> int | None:
        """The version that was active before `version` became active (its id), if any."""
        row = self.conn.execute("""
            SELECT a.previous_version_id FROM registry.activations a
            JOIN registry.datasets d ON d.id = a.dataset_id
            WHERE a.dataset_id = %s AND d.tenant_id = %s AND a.version_id = %s
            ORDER BY a.id DESC LIMIT 1
        """, [dataset.id, self.tenant, version.id]).fetchone()
        return row[0] if row else None

    def switch_active(self, dataset: Dataset, version: VersionRecord, previous: VersionRecord | None,
                      action: str) -> None:
        """Point readers at `version`. The caller holds the dataset lock; readers see the switch at commit."""
        self.conn.execute("UPDATE registry.datasets SET active_version_id = %s WHERE id = %s AND tenant_id = %s",
                          [version.id, dataset.id, self.tenant])
        self.conn.execute("""
            INSERT INTO registry.activations (dataset_id, version_id, previous_version_id, action)
            VALUES (%s, %s, %s, %s)
        """, [dataset.id, version.id, previous.id if previous else None, action])

    # ------------------------------------------------------------------ build jobs

    def create_job(self, dataset: Dataset, version: VersionRecord) -> UUID:
        row = self.conn.execute("""
            INSERT INTO registry.jobs (tenant_id, dataset_id, version_id, status)
            VALUES (%s, %s, %s, 'queued') RETURNING id
        """, [self.tenant, dataset.id, version.id]).fetchone()
        return row[0]

    def get_job(self, job_id: UUID) -> dict[str, Any] | None:
        with self.conn.cursor(row_factory=dict_row) as cur:
            return cur.execute("""
                SELECT j.id::text AS job_id, d.name AS dataset, v.version, j.status,
                       j.rows_received, j.rows_loaded, j.rows_rejected, j.error
                FROM registry.jobs j
                JOIN registry.datasets d ON d.id = j.dataset_id AND d.tenant_id = j.tenant_id
                JOIN registry.schema_versions v ON v.id = j.version_id
                WHERE j.id = %s AND j.tenant_id = %s
            """, [job_id, self.tenant]).fetchone()
