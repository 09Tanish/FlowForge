import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import ROOT, Stack

API = ROOT / "apps" / "api"

SLOW_MIGRATION = """
import sqlalchemy as sa
from alembic import op

revision = "9999"
down_revision = "0001"


def upgrade() -> None:
    op.create_table("example", sa.Column("id", sa.Integer, primary_key=True))
    op.execute("SELECT pg_sleep(1)")  # Long enough for the other upgrade to arrive.


def downgrade() -> None:
    op.drop_table("example")
"""


def start_alembic(stack: Stack, *args: str, folder: Path = API) -> subprocess.Popen[str]:
    return subprocess.Popen(
        ["alembic", *args],
        cwd=folder,
        env={**stack.environment, "POSTGRES_DB": "migration_test"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def alembic(stack: Stack, *args: str) -> str:
    process = start_alembic(stack, *args)
    output, _ = process.communicate(timeout=60)
    assert process.returncode == 0, output
    return output


def query(stack: Stack, sql: str) -> str:
    psql = ("exec", "-T", "postgres", "psql", "-U", "flowforge", "-tAc")
    return stack.compose(*psql, sql).strip()


def test_compose_migrated_the_database(stack: Stack) -> None:
    assert query(stack, "SELECT version_num FROM alembic_version") == "0001"


@pytest.fixture
def empty_database(stack: Stack) -> Iterator[None]:
    query(stack, "CREATE DATABASE migration_test")
    yield
    query(stack, "DROP DATABASE migration_test WITH (FORCE)")


@pytest.mark.usefixtures("empty_database")
def test_migrations_run_up_and_down_and_match_the_models(stack: Stack) -> None:
    alembic(stack, "upgrade", "head")
    assert "0001 (head)" in alembic(stack, "current")
    alembic(stack, "check")
    alembic(stack, "downgrade", "base")
    assert "0001" not in alembic(stack, "current")
    alembic(stack, "upgrade", "head")
    assert "0001 (head)" in alembic(stack, "current")


@pytest.mark.usefixtures("empty_database")
def test_simultaneous_upgrades_wait_for_each_other(stack: Stack, tmp_path: Path) -> None:
    shutil.copy(API / "alembic.ini", tmp_path)
    shutil.copytree(API / "migrations", tmp_path / "migrations")
    (tmp_path / "migrations" / "versions" / "9999_slow.py").write_text(SLOW_MIGRATION)
    upgrades = [start_alembic(stack, "upgrade", "9999", folder=tmp_path) for _ in range(3)]
    outputs = [upgrade.communicate(timeout=60)[0] for upgrade in upgrades]
    assert [upgrade.returncode for upgrade in upgrades] == [0, 0, 0], "\n".join(outputs)
    # Exactly one of them did the work.
    assert sum("Running upgrade 0001 -> 9999" in output for output in outputs) == 1
