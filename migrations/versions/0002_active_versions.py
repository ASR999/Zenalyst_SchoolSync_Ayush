"""Active versions: one stable place to read each dataset, switched without downtime.

- datasets.active_version_id: the version readers get when they do not ask for one. The foreign
  key includes the dataset, so it can only point at one of the dataset's own versions.
- activations: every switch, so a rollback knows which version was active before.
- builds.raw_max_id: with rows_received, a fingerprint of the raw rows a build read. If the raw
  rows have changed since, activation builds the version again so it covers the full history.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-15
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE registry.datasets
            ADD COLUMN active_version_id BIGINT,
            ADD FOREIGN KEY (id, active_version_id) REFERENCES registry.schema_versions (dataset_id, id)
    """)
    op.execute("""
        CREATE TABLE registry.activations (
            id                   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            dataset_id           BIGINT      NOT NULL REFERENCES registry.datasets (id),
            version_id           BIGINT      NOT NULL REFERENCES registry.schema_versions (id),
            previous_version_id  BIGINT      REFERENCES registry.schema_versions (id),
            action               TEXT        NOT NULL CHECK (action IN ('activate', 'rollback')),
            created_at           TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX activations_dataset_idx ON registry.activations (dataset_id, id)")
    op.execute("ALTER TABLE registry.builds ADD COLUMN raw_max_id BIGINT")


def downgrade() -> None:
    op.execute("ALTER TABLE registry.builds DROP COLUMN raw_max_id")
    op.execute("DROP TABLE registry.activations")
    op.execute("ALTER TABLE registry.datasets DROP COLUMN active_version_id")
