"""Workflows, published versions, and runs with their steps

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)
KEY = sa.Text(collation="C")


def upgrade() -> None:
    op.create_table(
        "workflows",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("draft", sa.JSON, nullable=False),
        sa.Column("name", sa.Text, sa.Computed("draft ->> 'name'", persisted=True), nullable=False),
        sa.Column("revision", sa.Integer, server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.func.now(), nullable=False),
        sa.Column("archived_at", TIMESTAMP),
        sa.PrimaryKeyConstraint("id", name="pk_workflows"),
        sa.CheckConstraint("draft ->> 'id' = id::text", name=op.f("ck_workflows_draft_id")),
        sa.CheckConstraint("revision >= 1", name=op.f("ck_workflows_revision")),
    )
    op.create_index("ix_workflows_created_at_id", "workflows", ["created_at", "id"])

    op.create_table(
        "workflow_versions",
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("definition", sa.JSON, nullable=False),
        sa.Column("published_at", TIMESTAMP, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("workflow_id", "version", name="pk_workflow_versions"),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.id"],
            name="fk_workflow_versions_workflow_id_workflows",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_workflow_versions_version")),
        sa.CheckConstraint(
            "definition ->> 'id' = workflow_id::text "
            "AND (definition ->> 'version')::integer = version",
            name=op.f("ck_workflow_versions_definition_identity"),
        ),
    )
    op.execute("""
        CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'published versions never change'
                USING ERRCODE = 'integrity_constraint_violation';
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER workflow_versions_never_change
        BEFORE UPDATE OR DELETE OR TRUNCATE ON workflow_versions
        FOR EACH STATEMENT EXECUTE FUNCTION refuse_change()
    """)

    op.create_table(
        "runs",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("workflow_version", sa.Integer, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("input", sa.JSON, nullable=False),
        sa.Column("idempotency_key", sa.Text, nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", TIMESTAMP),
        sa.Column("finished_at", TIMESTAMP),
        sa.PrimaryKeyConstraint("id", name="pk_runs"),
        sa.ForeignKeyConstraint(
            ["workflow_id", "workflow_version"],
            ["workflow_versions.workflow_id", "workflow_versions.version"],
            name="fk_runs_workflow_id_workflow_versions",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("workflow_id", "idempotency_key", name="uq_runs_workflow_id"),
        sa.CheckConstraint(
            "state IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')",
            name=op.f("ck_runs_state"),
        ),
        sa.CheckConstraint(
            "(state IN ('succeeded', 'failed', 'cancelled')) = (finished_at IS NOT NULL)",
            name=op.f("ck_runs_finished_at"),
        ),
    )
    op.create_index("ix_runs_created_at_id", "runs", ["created_at", "id"])
    op.create_index(
        "ix_runs_workflow_id_created_at_id", "runs", ["workflow_id", "created_at", "id"]
    )

    op.create_table(
        "steps",
        sa.Column("run_id", sa.Uuid, nullable=False),
        sa.Column("node_id", KEY, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("attempt", sa.Integer, server_default=sa.text("0"), nullable=False),
        sa.Column("dispatched_at", TIMESTAMP),
        sa.PrimaryKeyConstraint("run_id", "node_id", name="pk_steps"),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name="fk_steps_run_id_runs", ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "state IN ('pending', 'ready', 'running', 'succeeded', 'failed', 'skipped', "
            "'cancelled')",
            name=op.f("ck_steps_state"),
        ),
        sa.CheckConstraint("attempt >= 0", name=op.f("ck_steps_attempt")),
    )
    op.create_index(
        "ix_steps_ready", "steps", ["dispatched_at"], postgresql_where=sa.text("state = 'ready'")
    )

    op.create_table(
        "step_attempts",
        sa.Column("run_id", sa.Uuid, nullable=False),
        sa.Column("node_id", KEY, nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("outcome", sa.Text),
        sa.Column("started_at", TIMESTAMP, nullable=False),
        sa.Column("finished_at", TIMESTAMP),
        sa.PrimaryKeyConstraint("run_id", "node_id", "attempt", name="pk_step_attempts"),
        sa.ForeignKeyConstraint(
            ["run_id", "node_id"],
            ["steps.run_id", "steps.node_id"],
            name="fk_step_attempts_run_id_steps",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("attempt >= 1", name=op.f("ck_step_attempts_attempt")),
        sa.CheckConstraint(
            "outcome IN ('succeeded', 'failed', 'lost', 'cancelled')",
            name=op.f("ck_step_attempts_outcome"),
        ),
        sa.CheckConstraint(
            "(outcome IS NULL) = (finished_at IS NULL)", name=op.f("ck_step_attempts_finished_at")
        ),
    )
    op.create_index(
        "uq_step_attempts_open",
        "step_attempts",
        ["run_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("outcome IS NULL"),
    )

    op.create_table(
        "step_outputs",
        sa.Column("run_id", sa.Uuid, nullable=False),
        sa.Column("node_id", KEY, nullable=False),
        sa.Column("port", KEY, nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
        sa.PrimaryKeyConstraint("run_id", "node_id", "port", name="pk_step_outputs"),
        sa.ForeignKeyConstraint(
            ["run_id", "node_id"],
            ["steps.run_id", "steps.node_id"],
            name="fk_step_outputs_run_id_steps",
            ondelete="CASCADE",
        ),
    )

    op.create_table(
        "run_events",
        sa.Column("run_id", sa.Uuid, nullable=False),
        sa.Column("sequence", sa.Integer, nullable=False),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("node_id", KEY),
        sa.Column("attempt", sa.Integer),
        sa.Column("occurred_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("run_id", "sequence", name="pk_run_events"),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name="fk_run_events_run_id_runs", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "node_id"],
            ["steps.run_id", "steps.node_id"],
            name="fk_run_events_step",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("sequence >= 1", name=op.f("ck_run_events_sequence")),
        sa.CheckConstraint(
            "type IN ('run_created', 'run_started', 'run_cancelled', 'step_started', "
            "'step_succeeded', 'step_failed', 'step_lost')",
            name=op.f("ck_run_events_type"),
        ),
        sa.CheckConstraint(
            "(type LIKE 'step%') = (node_id IS NOT NULL) AND (node_id IS NULL) = (attempt IS NULL)",
            name=op.f("ck_run_events_step"),
        ),
    )


def downgrade() -> None:
    """Deletes every workflow and run."""
    for table in ("run_events", "step_outputs", "step_attempts", "steps", "runs"):
        op.drop_table(table)
    op.drop_table("workflow_versions")
    op.execute("DROP FUNCTION refuse_change")
    op.drop_table("workflows")
