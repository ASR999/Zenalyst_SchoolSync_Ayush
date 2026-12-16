"""Registry and build tables.

- `raw_records` is owned by seed/load_seed.py. It is created here too, with the loader's exact
  definition, so that `make migrate` works on an empty database before `make seed`.
- `registry` holds the service's own records: datasets, suggestions, versions, builds, jobs.
- `clean` holds one typed table per build, named by build id (clean.b_<id>), never by
  anything a school sent.

Revision ID: 0001
Revises:
Create Date: 2026-12-15
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

CHANGE_TYPES = "'first_version', 'column_added', 'column_removed', 'column_renamed', 'type_widened', 'other'"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS raw_records (
            id           BIGSERIAL PRIMARY KEY,
            tenant_id    TEXT        NOT NULL,
            dataset      TEXT        NOT NULL,
            source_file  TEXT        NOT NULL,
            source_row   INTEGER     NOT NULL,
            row_data     JSONB       NOT NULL,
            received_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS raw_records_tenant_dataset_idx
            ON raw_records (tenant_id, dataset, source_file, source_row);
    """)

    op.execute("CREATE SCHEMA registry")
    op.execute("CREATE SCHEMA clean")

    # A dataset gets a row the first time a suggestion is checked against its raw rows.
    # (tenant_id, id) is unique so that child tables can carry the tenant in their foreign key,
    # which makes it impossible to attach a record to another school group's dataset.
    op.execute("""
        CREATE TABLE registry.datasets (
            id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id   TEXT        NOT NULL,
            name        TEXT        NOT NULL,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, name),
            UNIQUE (tenant_id, id)
        )
    """)

    op.execute("""
        CREATE TABLE registry.suggestions (
            id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id    TEXT        NOT NULL,
            dataset_id   BIGINT      NOT NULL,
            submitted    JSONB       NOT NULL,  -- the columns exactly as the AI sent them
            columns      JSONB       NOT NULL,  -- the design as last checked (after a person's changes)
            status       TEXT        NOT NULL CHECK (status IN ('approved', 'needs_review', 'rejected')),
            result       JSONB       NOT NULL,  -- the latest check result, as the API returns it
            version_id   BIGINT,
            approved_by  TEXT,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, dataset_id) REFERENCES registry.datasets (tenant_id, id)
        )
    """)
    op.execute("CREATE INDEX suggestions_dataset_idx ON registry.suggestions (dataset_id)")

    # Every value that failed to convert when a suggestion was checked (rule 1: record every value
    # that failed, whether or not the column passed). Replaced each time the suggestion is checked.
    op.execute("""
        CREATE TABLE registry.check_failures (
            suggestion_id  UUID    NOT NULL REFERENCES registry.suggestions (id) ON DELETE CASCADE,
            column_name    TEXT    NOT NULL,
            source_file    TEXT    NOT NULL,
            source_row     INTEGER NOT NULL,
            value          TEXT
        )
    """)
    op.execute("CREATE INDEX check_failures_suggestion_idx ON registry.check_failures (suggestion_id)")

    op.execute(f"""
        CREATE TABLE registry.schema_versions (
            id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            dataset_id     BIGINT      NOT NULL REFERENCES registry.datasets (id),
            version        INTEGER     NOT NULL CHECK (version >= 1),
            columns        JSONB       NOT NULL,
            change_type    TEXT        NOT NULL CHECK (change_type IN ({CHANGE_TYPES})),
            suggestion_id  UUID        NOT NULL REFERENCES registry.suggestions (id),
            approved_by    TEXT,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (dataset_id, version),
            UNIQUE (dataset_id, id)
        )
    """)
    op.execute("""
        ALTER TABLE registry.suggestions
            ADD FOREIGN KEY (version_id) REFERENCES registry.schema_versions (id)
    """)

    # Versions can never be changed (rule 7). The service never tries to; this makes sure
    # nothing else can either.
    op.execute("""
        CREATE FUNCTION registry.refuse_version_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'saved versions cannot be changed or deleted'
                USING ERRCODE = 'restrict_violation';
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER schema_versions_are_immutable
            BEFORE UPDATE OR DELETE ON registry.schema_versions
            FOR EACH ROW EXECUTE FUNCTION registry.refuse_version_change()
    """)
    op.execute("""
        CREATE TRIGGER schema_versions_are_not_truncated
            BEFORE TRUNCATE ON registry.schema_versions
            FOR EACH STATEMENT EXECUTE FUNCTION registry.refuse_version_change()
    """)

    # One row per build of a version. The whole build runs in one transaction, so a 'building'
    # row is never visible to readers. 'current' marks the build readers use; at most one per
    # version. A replaced build becomes 'retired', and its table is dropped after a grace period.
    op.execute("""
        CREATE TABLE registry.builds (
            id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            version_id     BIGINT      NOT NULL REFERENCES registry.schema_versions (id),
            status         TEXT        NOT NULL CHECK (status IN ('building', 'current', 'retired', 'dropped')),
            rows_received  INTEGER,
            rows_loaded    INTEGER,
            rows_rejected  INTEGER,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            retired_at     TIMESTAMPTZ,
            -- Rule 11: every raw row is counted.
            CHECK (rows_received = rows_loaded + rows_rejected),
            CHECK (status <> 'current' OR rows_received IS NOT NULL)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX builds_one_current_per_version
            ON registry.builds (version_id) WHERE status = 'current'
    """)
    op.execute("CREATE INDEX builds_retired_idx ON registry.builds (retired_at) WHERE status = 'retired'")

    # Values that could not be loaded. column_name is null for duplicate_id.
    # COLLATE "C" gives the same order on every machine, whatever the database's locale.
    op.execute("""
        CREATE TABLE registry.rejected_values (
            build_id     BIGINT  NOT NULL REFERENCES registry.builds (id) ON DELETE CASCADE,
            raw_id       BIGINT  NOT NULL,
            source_file  TEXT    COLLATE "C" NOT NULL,
            source_row   INTEGER NOT NULL,
            column_name  TEXT    COLLATE "C",
            value        TEXT,
            reason       TEXT    NOT NULL CHECK (reason IN ('cannot_convert', 'empty_not_allowed', 'duplicate_id'))
        )
    """)
    # Serves paging in the documented order: source_file, source_row, column.
    op.execute("""
        CREATE INDEX rejected_values_page_idx ON registry.rejected_values
            (build_id, source_file, source_row, (coalesce(column_name, '')), raw_id)
    """)

    # The build queue. A worker inside the service claims queued jobs with
    # FOR UPDATE SKIP LOCKED, so several workers never take the same job.
    op.execute("""
        CREATE TABLE registry.jobs (
            id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id      TEXT        NOT NULL,
            dataset_id     BIGINT      NOT NULL,
            version_id     BIGINT      NOT NULL REFERENCES registry.schema_versions (id),
            status         TEXT        NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
            build_id       BIGINT      REFERENCES registry.builds (id),
            rows_received  INTEGER,
            rows_loaded    INTEGER,
            rows_rejected  INTEGER,
            error          TEXT,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            started_at     TIMESTAMPTZ,
            finished_at    TIMESTAMPTZ,
            FOREIGN KEY (tenant_id, dataset_id) REFERENCES registry.datasets (tenant_id, id)
        )
    """)
    op.execute("CREATE INDEX jobs_queued_idx ON registry.jobs (created_at) WHERE status = 'queued'")
    op.execute("CREATE INDEX jobs_running_idx ON registry.jobs (id) WHERE status = 'running'")


def downgrade() -> None:
    # raw_records belongs to the seed loader and holds the schools' data: never dropped here.
    op.execute("DROP SCHEMA clean CASCADE")
    op.execute("DROP SCHEMA registry CASCADE")
