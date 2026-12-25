"""Reviews of failed runs, and indexes for the list of failures

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FAILED = sa.text("outcome = 'failed'")


def upgrade() -> None:
    op.create_table(
        "run_reviews",
        sa.Column("run_id", sa.Uuid, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("note", sa.Text, nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_run_reviews")),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name=op.f("fk_run_reviews_run_id_runs"), ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "status IN ('investigating', 'resolved', 'ignored')", name=op.f("ck_run_reviews_status")
        ),
        sa.CheckConstraint("char_length(note) <= 2000", name=op.f("ck_run_reviews_note")),
    )
    op.create_index(
        "ix_runs_failed",
        "runs",
        ["finished_at", "id"],
        postgresql_where=sa.text("state = 'failed'"),
    )
    op.create_index(
        "ix_step_attempts_failed", "step_attempts", ["run_id", "node_id"], postgresql_where=FAILED
    )
    op.create_index(
        "ix_step_attempts_failed_code",
        "step_attempts",
        ["error_code", "run_id"],
        postgresql_where=FAILED,
    )
    # Otherwise PostgreSQL believes that a code says nothing about the reason. Then it expects few
    # failures with both, and collects all of them instead of stopping after the first page.
    op.execute(
        "CREATE STATISTICS st_step_attempts_failure (mcv) "
        "ON outcome, error_code, final_reason FROM step_attempts"
    )


def downgrade() -> None:
    """Refuses if there are reviews, because nobody could write them again."""
    connection = op.get_bind()
    # Whoever writes at this moment comes first, and is counted.
    connection.execute(sa.text("LOCK TABLE run_reviews IN SHARE MODE"))
    if number := connection.scalar(sa.text("SELECT count(*) FROM run_reviews")):
        raise CommandError(
            f"Migration 0006 can't be undone, because {number} reviews of failed runs would be "
            "lost. Nothing was changed. The release before it works with these tables as they are: "
            "docs/architecture/phase-2c-readiness.md#going-back"
        )
    op.execute("DROP STATISTICS st_step_attempts_failure")
    op.drop_index("ix_step_attempts_failed_code", "step_attempts")
    op.drop_index("ix_step_attempts_failed", "step_attempts")
    op.drop_index("ix_runs_failed", "runs")
    op.drop_table("run_reviews")
