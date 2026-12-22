"""Leases, failures and claiming for the engine

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)
EVENTS = (
    "'run_created', 'run_started', {}'run_cancelled', 'step_started', 'step_succeeded', "
    "'step_failed', 'step_lost'"
)


def upgrade() -> None:
    name = sa.Computed("definition ->> 'name'", persisted=True)
    op.add_column("workflow_versions", sa.Column("name", sa.Text, name, nullable=False))

    op.add_column("runs", sa.Column("claimed_at", TIMESTAMP))
    op.create_index("ix_runs_state_created_at_id", "runs", ["state", "created_at", "id"])
    op.create_index(
        "ix_runs_claim",
        "runs",
        [sa.text("claimed_at NULLS FIRST"), "created_at", "id"],
        postgresql_where=sa.text("state = 'running'"),
    )
    op.create_index(
        "ix_steps_claim",
        "steps",
        ["run_id", "node_id"],
        postgresql_where=sa.text("state = 'ready'"),
    )

    op.add_column("step_attempts", sa.Column("lease_owner", sa.Uuid))
    op.add_column("step_attempts", sa.Column("lease_expires_at", TIMESTAMP))
    op.add_column("step_attempts", sa.Column("error_code", sa.Text))
    op.add_column("step_attempts", sa.Column("error_message", sa.Text))
    op.add_column("step_attempts", sa.Column("error_reference", sa.Uuid))
    # No release could write attempts, but a developer may have some. Their leases are over.
    op.execute("""
        UPDATE step_attempts SET
            lease_owner = '00000000-0000-0000-0000-000000000000',
            lease_expires_at = started_at,
            error_code = CASE outcome WHEN 'failed' THEN 'internal_error'
                WHEN 'lost' THEN 'lease_lost' END,
            error_message = CASE WHEN outcome IN ('failed', 'lost')
                THEN 'The reason was not recorded.' END
    """)
    op.alter_column("step_attempts", "lease_owner", nullable=False)
    op.alter_column("step_attempts", "lease_expires_at", nullable=False)
    op.create_check_constraint(
        op.f("ck_step_attempts_error_code"),
        "step_attempts",
        "error_code IN ('invalid_configuration', 'missing_input', 'invalid_input_type', "
        "'input_too_large', 'invalid_output', 'output_too_large', 'unsupported_node', "
        "'node_failed', 'timeout', 'lease_lost', 'recovery_limit_exceeded', 'outcome_unknown', "
        "'internal_error')",
    )
    op.create_check_constraint(
        op.f("ck_step_attempts_error"),
        "step_attempts",
        "(error_code IS NOT NULL) = coalesce(outcome IN ('failed', 'lost'), false) "
        "AND (error_code IS NULL) = (error_message IS NULL)",
    )
    op.create_index(
        "ix_step_attempts_lease",
        "step_attempts",
        ["lease_expires_at"],
        postgresql_where=sa.text("outcome IS NULL"),
    )

    _set_event_types(EVENTS.format("'run_recovered', "))


def downgrade() -> None:
    """Keeps workflows, runs and results. Leases, reasons of failures and recovery events go."""
    op.execute("DELETE FROM run_events WHERE type = 'run_recovered'")
    _set_event_types(EVENTS.format(""))
    op.drop_index("ix_step_attempts_lease", "step_attempts")
    op.drop_constraint(op.f("ck_step_attempts_error"), "step_attempts")
    op.drop_constraint(op.f("ck_step_attempts_error_code"), "step_attempts")
    for column in (
        "error_reference",
        "error_message",
        "error_code",
        "lease_expires_at",
        "lease_owner",
    ):
        op.drop_column("step_attempts", column)
    op.drop_index("ix_steps_claim", "steps")
    op.drop_index("ix_runs_claim", "runs")
    op.drop_index("ix_runs_state_created_at_id", "runs")
    op.drop_column("runs", "claimed_at")
    op.drop_column("workflow_versions", "name")


def _set_event_types(values: str) -> None:
    op.drop_constraint(op.f("ck_run_events_type"), "run_events")
    op.create_check_constraint(op.f("ck_run_events_type"), "run_events", f"type IN ({values})")
