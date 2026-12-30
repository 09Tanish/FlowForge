"""Schedules, and the occurrences that were handled

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Timestamp = sa.DateTime(timezone=True)


def _now(name: str) -> sa.Column[datetime]:
    return sa.Column(name, Timestamp, server_default=sa.func.now(), nullable=False)


def _check(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def upgrade() -> None:
    op.create_table(
        "schedules",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("workflow_version", sa.Integer, nullable=False),
        sa.Column("cron", sa.Text),
        sa.Column("interval_seconds", sa.Integer),
        sa.Column("anchor_at", Timestamp, nullable=False),
        sa.Column("time_zone", sa.Text, nullable=False),
        sa.Column("input", sa.JSON, nullable=False),
        sa.Column("missed", sa.Text, nullable=False),
        sa.Column("overlap", sa.Text, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("paused_reason", sa.Text),
        sa.Column("next_at", Timestamp),
        sa.Column("revision", sa.Integer, server_default=sa.text("1"), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.Column("deleted_at", Timestamp),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_schedules")),
        sa.ForeignKeyConstraint(
            ["workflow_id", "workflow_version"],
            ["workflow_versions.workflow_id", "workflow_versions.version"],
            name=op.f("fk_schedules_workflow_id_workflow_versions"),
            ondelete="RESTRICT",
        ),
        _check("schedules", "cadence", "(cron IS NULL) <> (interval_seconds IS NULL)"),
        _check("schedules", "interval_seconds", "interval_seconds >= 60"),
        _check("schedules", "missed", "missed IN ('skip', 'latest')"),
        _check("schedules", "overlap", "overlap IN ('allow', 'skip')"),
        _check(
            "schedules",
            "paused_reason",
            "paused_reason IN ('by_person', 'workflow_archived', 'invalid_version')",
        ),
        _check("schedules", "enabled", "enabled = (paused_reason IS NULL)"),
        _check("schedules", "next_at", "enabled = (next_at IS NOT NULL)"),
        _check("schedules", "deleted", "deleted_at IS NULL OR NOT enabled"),
        _check("schedules", "revision", "revision >= 1"),
    )
    op.create_index(
        "ix_schedules_due", "schedules", ["next_at"], postgresql_where=sa.text("enabled")
    )
    op.create_index("ix_schedules_created_at_id", "schedules", ["created_at", "id"])
    op.create_index(
        "ix_schedules_workflow_id_created_at_id", "schedules", ["workflow_id", "created_at", "id"]
    )
    op.create_table(
        "schedule_occurrences",
        sa.Column("schedule_id", sa.Uuid, nullable=False),
        sa.Column("due_at", Timestamp, nullable=False),
        sa.Column("outcome", sa.Text, nullable=False),
        sa.Column("run_id", sa.Uuid),
        sa.Column("reason", sa.Text),
        sa.Column("missed", sa.Integer, server_default=sa.text("0"), nullable=False),
        sa.Column("missed_at_least", sa.Boolean, server_default=sa.text("false"), nullable=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint("schedule_id", "due_at", name=op.f("pk_schedule_occurrences")),
        sa.ForeignKeyConstraint(
            ["schedule_id"],
            ["schedules.id"],
            name=op.f("fk_schedule_occurrences_schedule_id_schedules"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runs.id"],
            name=op.f("fk_schedule_occurrences_run_id_runs"),
            ondelete="CASCADE",
        ),
        _check(
            "schedule_occurrences",
            "outcome",
            "outcome IN ('run_created', 'skipped_missed', 'skipped_overlap', 'refused', "
            "'workflow_archived')",
        ),
        _check(
            "schedule_occurrences", "run_id", "(outcome = 'run_created') = (run_id IS NOT NULL)"
        ),
        _check(
            "schedule_occurrences",
            "reason",
            "(outcome = 'refused') = (reason IS NOT NULL) AND reason IN "
            "('retries_not_enabled', 'workers_outdated', 'version_not_runnable', 'key_taken')",
        ),
        _check("schedule_occurrences", "missed", "missed >= 0"),
    )
    op.create_index(
        "uq_schedule_occurrences_run_id",
        "schedule_occurrences",
        ["run_id"],
        unique=True,
        postgresql_where=sa.text("run_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Refuses if there are schedules, also deleted ones, because their history would be lost."""
    connection = op.get_bind()
    # Whoever writes at this moment comes first, and is counted.
    connection.execute(sa.text("LOCK TABLE schedules IN SHARE MODE"))
    if number := connection.scalar(sa.text("SELECT count(*) FROM schedules")):
        raise CommandError(
            f"Migration 0008 can't be undone, because {number} schedules and their history would "
            "be lost. Nothing was changed. The release before it works with these tables as they "
            "are: docs/architecture/scheduling.md#migration-and-going-back"
        )
    op.drop_table("schedule_occurrences")
    op.drop_table("schedules")
