"""Recovery runs: links between runs, and steps whose result belongs to another run

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = (
    "'pending', 'ready', 'running', 'waiting', 'succeeded', 'failed', {}'skipped', 'cancelled'",
    "'reused', ",
)


def upgrade() -> None:
    op.add_column("runs", sa.Column("recovers_run_id", sa.Uuid))
    op.add_column("runs", sa.Column("origin_run_id", sa.Uuid))
    op.alter_column("runs", "idempotency_key", nullable=True)
    for column in ("recovers_run_id", "origin_run_id"):
        op.create_foreign_key(op.f(f"fk_runs_{column}_runs"), "runs", "runs", [column], ["id"])
    op.create_check_constraint(
        op.f("ck_runs_recovery"),
        "runs",
        "(recovers_run_id IS NULL) = (origin_run_id IS NULL) "
        "AND (recovers_run_id IS NULL) = (idempotency_key IS NOT NULL)",
    )
    op.create_index(
        "uq_runs_recovers_run_id",
        "runs",
        ["recovers_run_id"],
        unique=True,
        postgresql_where=sa.text("recovers_run_id IS NOT NULL"),
    )
    op.create_index(
        "ix_runs_origin",
        "runs",
        ["origin_run_id", "created_at", "id"],
        postgresql_where=sa.text("origin_run_id IS NOT NULL"),
    )
    # Every link leads to a run that had already ended, and never changes. So there is no circle.
    op.execute("""
        CREATE FUNCTION check_recovery_links() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' OR NOT EXISTS (
                SELECT FROM runs WHERE id = NEW.recovers_run_id
                    AND state IN ('failed', 'cancelled')
                    AND workflow_id = NEW.workflow_id AND workflow_version = NEW.workflow_version
                    AND coalesce(origin_run_id, id) = NEW.origin_run_id
            ) THEN
                RAISE EXCEPTION 'violates "recovery_links": a recovery run continues a run of the '
                    'same version that failed or was cancelled, and its links never change'
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER recovery_links_are_right BEFORE INSERT ON runs FOR EACH ROW
        WHEN (NEW.recovers_run_id IS NOT NULL) EXECUTE FUNCTION check_recovery_links()
    """)
    op.execute("""
        CREATE TRIGGER recovery_links_never_change
        BEFORE UPDATE OF recovers_run_id, origin_run_id ON runs
        FOR EACH ROW EXECUTE FUNCTION check_recovery_links()
    """)
    # An engine from before this migration knows reused steps, but not where their results are. It
    # would skip everything after them and call that a success. Those that know it say so.
    op.execute("""
        CREATE FUNCTION refuse_old_engine() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF current_setting('flowforge.recovery', true) IS DISTINCT FROM 'on' THEN
                RAISE EXCEPTION 'this release can''t execute recovery runs'
                    USING ERRCODE = 'feature_not_supported';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER recovery_runs_need_a_new_engine
        BEFORE UPDATE OF state, claimed_at ON runs FOR EACH ROW
        WHEN (OLD.recovers_run_id IS NOT NULL AND NEW.state IN ('running', 'succeeded'))
        EXECUTE FUNCTION refuse_old_engine()
    """)

    op.add_column("steps", sa.Column("reused_from_run_id", sa.Uuid))
    _set_states(STATES[0].format(STATES[1]))
    op.create_check_constraint(
        op.f("ck_steps_reused_from_run_id"),
        "steps",
        "(state = 'reused') = (reused_from_run_id IS NOT NULL)",
    )
    # Without CASCADE, so that a result can't disappear while another run needs it.
    op.create_foreign_key(
        "fk_steps_reused_from",
        "steps",
        "steps",
        ["reused_from_run_id", "node_id"],
        ["run_id", "node_id"],
    )
    # Only for that check, when somebody deletes the run that has the result.
    op.create_index(
        "ix_steps_reused_from",
        "steps",
        ["reused_from_run_id", "node_id"],
        postgresql_where=sa.text("reused_from_run_id IS NOT NULL"),
    )

    op.add_column(
        "workers",
        sa.Column("recovers_runs", sa.Boolean, server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    """Refuses if there are recovery runs, because the release before can't read them."""
    connection = op.get_bind()
    # Whoever writes at this moment comes first, and is counted.
    connection.execute(sa.text("LOCK TABLE runs, steps IN SHARE MODE"))
    recovery_runs = "SELECT count(*) FROM runs WHERE recovers_run_id IS NOT NULL"
    if number := connection.scalar(sa.text(recovery_runs)):
        raise CommandError(
            f"Migration 0007 can't be undone, because the release before it can't read what is "
            f"saved: {number} recovery runs. Nothing was changed. The only way back is a backup "
            "from before the first one: docs/architecture/phase-2c-readiness.md#going-back"
        )
    op.drop_column("workers", "recovers_runs")
    op.drop_constraint(op.f("ck_steps_reused_from_run_id"), "steps")
    op.drop_column("steps", "reused_from_run_id")  # With its index and foreign key.
    _set_states(STATES[0].format(""))
    for trigger in (
        "recovery_runs_need_a_new_engine",
        "recovery_links_never_change",
        "recovery_links_are_right",
    ):
        op.execute(f"DROP TRIGGER {trigger} ON runs")
    op.execute("DROP FUNCTION refuse_old_engine")
    op.execute("DROP FUNCTION check_recovery_links")
    op.drop_constraint(op.f("ck_runs_recovery"), "runs")
    for column in ("origin_run_id", "recovers_run_id"):
        op.drop_column("runs", column)
    op.alter_column("runs", "idempotency_key", nullable=False)


def _set_states(values: str) -> None:
    op.drop_constraint(op.f("ck_steps_state"), "steps")
    op.create_check_constraint(op.f("ck_steps_state"), "steps", f"state IN ({values})")
