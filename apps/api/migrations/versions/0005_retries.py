"""Waiting steps, retries, final reasons, deadlines and the formats that a worker can read

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)
STATES = (
    "'pending', 'ready', 'running', {}'succeeded', 'failed', 'skipped', 'cancelled'",
    "'waiting', ",
)
OUTCOMES = ("'succeeded', 'failed', {}'lost', 'cancelled'", "'retry_scheduled', ")
CODES = (
    "'invalid_configuration', 'missing_input', 'invalid_input_type', 'input_too_large', "
    "'invalid_output', 'output_too_large', 'unsupported_node', {}'node_failed', 'timeout', "
    "'lease_lost', 'recovery_limit_exceeded', 'outcome_unknown', 'internal_error'",
    "'dependency_unavailable', 'rate_limited', 'service_failed', 'authentication_failed', ",
)
EVENTS = (
    "'run_created', 'run_started', 'run_recovered', 'run_cancelled', {}'step_started', "
    "'step_succeeded', 'step_failed', {}'step_lost'",
    "'run_expired', ",
    "'step_retry_scheduled', 'step_retry_due', ",
)
ERROR = (
    "(error_code IS NOT NULL) = coalesce(outcome IN ('failed', {}'lost'), false) "
    "AND (error_code IS NULL) = (error_message IS NULL)"
)
RUNNING = "state = 'running'"
READY = "state = 'ready'"
CLAIM = [sa.text("claimed_at NULLS FIRST"), "created_at", "id"]

# What the release before this one can't read. Without a workflow of format 2 there is none of the
# others, unless somebody added a type of node. Finished runs count too, because its API lists them.
OBSTACLES = {
    "drafts in format 2": "workflows WHERE draft ->> 'schema_version' = '2'",
    "published versions in format 2": "workflow_versions "
    "WHERE definition ->> 'schema_version' = '2'",
    "steps that wait for their next attempt": "steps WHERE state = 'waiting'",
    "attempts with a new outcome or code": "step_attempts WHERE outcome = 'retry_scheduled' "
    f"OR error_code IN ({CODES[1].rstrip(', ')})",
}


def upgrade() -> None:
    op.add_column(
        "steps", sa.Column("retries", sa.SmallInteger, server_default=sa.text("0"), nullable=False)
    )
    op.add_column("steps", sa.Column("retry_at", TIMESTAMP))
    _set_values("steps", "state", STATES[0].format(STATES[1]))
    op.create_check_constraint(
        op.f("ck_steps_retries"), "steps", "retries >= 0 AND retries <= attempt"
    )
    op.create_check_constraint(
        op.f("ck_steps_retry_at"), "steps", "(state = 'waiting') = (retry_at IS NOT NULL)"
    )
    op.create_index(
        "ix_steps_retry_at",
        "steps",
        ["retry_at", "run_id", "node_id"],
        postgresql_where=sa.text("state = 'waiting'"),
    )
    _set_index(
        "ix_steps_ready", "steps", ["dispatched_at"], f"{READY} AND dispatched_at IS NOT NULL"
    )

    op.add_column("step_attempts", sa.Column("final_reason", sa.Text))
    _set_values("step_attempts", "outcome", OUTCOMES[0].format(OUTCOMES[1]))
    _set_values("step_attempts", "error_code", CODES[0].format(CODES[1]))
    _set_check("step_attempts", "error", ERROR.format("'retry_scheduled', "))
    op.create_check_constraint(
        op.f("ck_step_attempts_final_reason"),
        "step_attempts",
        "final_reason IS NULL OR (final_reason IN ('permanent', 'outcome_unknown', "
        "'not_in_policy', 'retries_exhausted', 'time_exhausted', 'losses_exhausted', "
        "'run_already_failed') AND coalesce(outcome = 'failed', false))",
    )

    op.add_column(
        "runs", sa.Column("parked", sa.Boolean, server_default=sa.text("false"), nullable=False)
    )
    op.add_column("runs", sa.Column("deadline_at", TIMESTAMP))
    op.add_column("runs", sa.Column("error_code", sa.Text))
    op.create_check_constraint(op.f("ck_runs_parked"), "runs", "NOT parked OR state = 'running'")
    op.create_check_constraint(
        op.f("ck_runs_error_code"),
        "runs",
        "error_code IS NULL OR (error_code IN ('deadline_exceeded') AND state = 'failed')",
    )
    _set_index("ix_runs_claim", "runs", CLAIM, f"{RUNNING} AND NOT parked")
    op.create_index(
        "ix_runs_deadline",
        "runs",
        ["deadline_at"],
        postgresql_where=sa.text(f"{RUNNING} AND deadline_at IS NOT NULL"),
    )

    _set_values("run_events", "type", EVENTS[0].format(*EVENTS[1:]))
    op.add_column(
        "workers",
        sa.Column(
            "schema_versions",
            sa.ARRAY(sa.Integer),
            server_default=sa.text("'{1}'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Refuses if there is anything that the release before can't read. Final reasons go."""
    _refuse_new_data()
    op.drop_column("workers", "schema_versions")
    _set_values("run_events", "type", EVENTS[0].format("", ""))
    op.drop_index("ix_runs_deadline", "runs")
    _set_index("ix_runs_claim", "runs", CLAIM, RUNNING)
    for column in ("error_code", "deadline_at", "parked"):  # With their constraints.
        op.drop_column("runs", column)
    op.drop_column("step_attempts", "final_reason")
    _set_check("step_attempts", "error", ERROR.format(""))
    _set_values("step_attempts", "error_code", CODES[0].format(""))
    _set_values("step_attempts", "outcome", OUTCOMES[0].format(""))
    _set_index("ix_steps_ready", "steps", ["dispatched_at"], READY)
    op.drop_index("ix_steps_retry_at", "steps")
    for column in ("retry_at", "retries"):
        op.drop_column("steps", column)
    _set_values("steps", "state", STATES[0].format(""))


def _refuse_new_data() -> None:
    connection = op.get_bind()
    # Whoever writes at this moment comes first, and is counted.
    tables = "workflows, workflow_versions, runs, steps, step_attempts"
    connection.execute(sa.text(f"LOCK TABLE {tables} IN SHARE MODE"))
    found = {
        what: connection.scalar(sa.text(f"SELECT count(*) FROM {where}"))  # noqa: S608 - constants
        for what, where in OBSTACLES.items()
    }
    if any(found.values()):
        there_are = ", ".join(f"{number} {what}" for what, number in found.items() if number)
        raise CommandError(
            f"Migration 0005 can't be undone, because the release before it can't read what is "
            f"saved: {there_are}. Nothing was changed. The only way back is a backup from before "
            "the first use of format 2: docs/architecture/phase-2c-readiness.md#going-back"
        )


def _set_values(table: str, column: str, values: str) -> None:
    _set_check(table, column, f"{column} IN ({values})")


def _set_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table)
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)


def _set_index(name: str, table: str, columns: list[Any], condition: str) -> None:
    op.drop_index(name, table)
    op.create_index(name, table, columns, postgresql_where=sa.text(condition))
