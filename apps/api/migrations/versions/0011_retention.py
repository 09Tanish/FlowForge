"""Finding old runs, and runs whose data somebody removed

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("emptied_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        op.f("ck_runs_emptied_at"), "runs", "emptied_at IS NULL OR finished_at IS NOT NULL"
    )
    op.create_index(
        "ix_runs_finished_at",
        "runs",
        ["finished_at", "id"],
        postgresql_where=sa.text("finished_at IS NOT NULL"),
    )


def downgrade() -> None:
    # Whoever is just emptying a run is waited for.
    op.execute("LOCK TABLE runs IN ACCESS EXCLUSIVE MODE")
    emptied = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM runs WHERE emptied_at IS NOT NULL")
    )
    if emptied:
        raise CommandError(
            f"Migration 0011 can't be undone, because the data of {emptied} runs was removed, and "
            "nobody could tell any more that their empty inputs and outputs aren't the real ones."
        )
    op.drop_index("ix_runs_finished_at", "runs")
    op.drop_constraint(op.f("ck_runs_emptied_at"), "runs")
    op.drop_column("runs", "emptied_at")
