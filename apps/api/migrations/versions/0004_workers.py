"""The registry of the worker processes, and since when a step has been ready

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("steps", sa.Column("ready_at", TIMESTAMP))
    op.create_table(
        "workers",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("version", sa.Text, nullable=False),
        sa.Column("node_types", sa.ARRAY(sa.Text), nullable=False),
        sa.Column("capacity", sa.Integer, nullable=False),
        sa.Column("busy", sa.Integer, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("ended", sa.Text),
        sa.Column("counts", sa.JSON, nullable=False),
        sa.Column("started_at", TIMESTAMP, nullable=False),
        sa.Column("heartbeat_at", TIMESTAMP, nullable=False),
        sa.Column("expires_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_workers"),
        sa.CheckConstraint(
            "state IN ('starting', 'healthy', 'draining', 'offline')", name="ck_workers_state"
        ),
        sa.CheckConstraint("ended IN ('stopped', 'silent')", name="ck_workers_ended"),
        sa.CheckConstraint("(state = 'offline') = (ended IS NOT NULL)", name="ck_workers_offline"),
        sa.CheckConstraint("capacity >= 1 AND busy >= 0", name="ck_workers_capacity"),
    )
    op.create_index(
        "ix_step_attempts_lost",
        "step_attempts",
        ["finished_at"],
        postgresql_where=sa.text("outcome = 'lost'"),
    )


def downgrade() -> None:
    op.drop_index("ix_step_attempts_lost", "step_attempts")
    op.drop_table("workers")
    op.drop_column("steps", "ready_at")
