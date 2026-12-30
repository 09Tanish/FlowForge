"""Credentials and webhooks

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Timestamp = sa.DateTime(timezone=True)


def _now(name: str) -> sa.Column[datetime]:
    return sa.Column(name, Timestamp, server_default=sa.func.now(), nullable=False)


def _check(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def upgrade() -> None:
    op.create_table(
        "credentials",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("header", sa.Text),
        sa.Column("secret", sa.Text),
        sa.Column("allowed_hosts", sa.JSON, nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.Column("disabled_at", Timestamp),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credentials")),
        _check("credentials", "kind", "kind IN ('bearer', 'basic', 'api_key')"),
        _check("credentials", "header", "(kind = 'api_key') = (header IS NOT NULL)"),
        _check("credentials", "secret", "(disabled_at IS NULL) = (secret IS NOT NULL)"),
    )
    op.create_index("ix_credentials_created_at_id", "credentials", ["created_at", "id"])
    op.create_table(
        "webhooks",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("secret", sa.Text, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("max_body_bytes", sa.Integer, nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.Column("last_received_at", Timestamp),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhooks")),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.id"],
            name=op.f("fk_webhooks_workflow_id_workflows"),
            ondelete="RESTRICT",
        ),
        _check("webhooks", "max_body_bytes", "max_body_bytes BETWEEN 1 AND 1048576"),
    )
    op.create_index("ix_webhooks_created_at_id", "webhooks", ["created_at", "id"])
    op.create_index("ix_webhooks_workflow_id", "webhooks", ["workflow_id"])


def downgrade() -> None:
    """Refuses if there are credentials or webhooks, because they couldn't be made again."""
    connection = op.get_bind()
    # Whoever writes at this moment comes first, and is counted.
    connection.execute(sa.text("LOCK TABLE credentials, webhooks IN SHARE MODE"))
    count = "SELECT (SELECT count(*) FROM credentials) + (SELECT count(*) FROM webhooks)"
    if number := connection.scalar(sa.text(count)):
        raise CommandError(
            f"Migration 0009 can't be undone, because {number} credentials and webhooks would be "
            "lost. Nothing was changed. The release before it works with these tables as they are."
        )
    op.drop_table("webhooks")
    op.drop_table("credentials")
