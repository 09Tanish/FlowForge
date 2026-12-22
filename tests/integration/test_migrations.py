import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import ROOT, Stack
from sqlalchemy import text

import flowforge_shared.tables  # noqa: F401 - registers the tables
from flowforge_api.config import ApiSettings
from flowforge_shared.database import Base, create_engine

API = ROOT / "apps" / "api"
DATABASE = "migration_test"

SLOW_MIGRATION = """
import sqlalchemy as sa
from alembic import op

revision = "9999"
down_revision = "0002"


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
        env={**stack.environment, "POSTGRES_DB": DATABASE},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def alembic(stack: Stack, *args: str) -> str:
    process = start_alembic(stack, *args)
    output, _ = process.communicate(timeout=60)
    assert process.returncode == 0, output
    return output


def copy_migrations(target: Path, extra: str) -> Path:
    shutil.copy(API / "alembic.ini", target)
    shutil.copytree(API / "migrations", target / "migrations")
    (target / "migrations" / "versions" / "9999_example.py").write_text(extra)
    return target


def test_compose_migrated_the_database(stack: Stack) -> None:
    assert stack.query("SELECT version_num FROM alembic_version") == "0002"


@pytest.fixture
def empty_database(stack: Stack) -> Iterator[None]:
    stack.query("CREATE DATABASE migration_test")
    yield
    stack.query("DROP DATABASE migration_test WITH (FORCE)")


@pytest.mark.usefixtures("empty_database")
def test_migrations_run_up_and_down_and_match_the_models(stack: Stack) -> None:
    alembic(stack, "upgrade", "head")
    assert "0002 (head)" in alembic(stack, "current")
    alembic(stack, "check")
    alembic(stack, "downgrade", "base")
    assert "0002" not in alembic(stack, "current")
    left = "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace"
    assert stack.query(f"{left} AND relname NOT LIKE 'alembic%'", DATABASE) == "0"
    assert (
        stack.query("SELECT count(*) FROM pg_proc WHERE proname = 'refuse_change'", DATABASE) == "0"
    )
    alembic(stack, "upgrade", "head")
    assert "0002 (head)" in alembic(stack, "current")


@pytest.mark.usefixtures("empty_database")
def test_upgrading_the_baseline_keeps_existing_data(stack: Stack) -> None:
    alembic(stack, "upgrade", "0001")
    stack.query("CREATE TABLE kept AS SELECT 42 AS answer", DATABASE)
    alembic(stack, "upgrade", "head")
    assert stack.query("SELECT answer FROM kept", DATABASE) == "42"
    # Upgrading again, as every start of the stack does, keeps workflows.
    workflow = """{"id": "00000000-0000-0000-0000-000000000001", "name": "Kept"}"""
    stack.query(
        f"INSERT INTO workflows (id, draft) SELECT ('{workflow}'::json ->> 'id')::uuid, '{workflow}'",  # noqa: E501
        DATABASE,
    )
    alembic(stack, "upgrade", "head")
    assert stack.query("SELECT name FROM workflows", DATABASE) == "Kept"


CONSTRAINTS = """
    SELECT conrelid::regclass, conname, pg_get_constraintdef(oid) FROM pg_constraint
    WHERE connamespace = 'public'::regnamespace AND conrelid::regclass::text <> 'alembic_version'
    ORDER BY 1, 2
"""
INDEXES = """
    SELECT indexdef FROM pg_indexes
    WHERE schemaname = 'public' AND tablename <> 'alembic_version' ORDER BY indexname
"""
COLUMNS = """
    SELECT table_name, column_name, data_type, is_nullable, column_default, collation_name,
        generation_expression
    FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name <> 'alembic_version' ORDER BY 1, 2
"""


@pytest.mark.usefixtures("empty_database")
async def test_migrations_and_models_describe_the_same_schema(
    stack: Stack, settings: ApiSettings
) -> None:
    """Alembic's own check ignores constraints and conditions of indexes."""
    alembic(stack, "upgrade", "head")
    engine = create_engine(settings.model_copy(update={"postgres_db": DATABASE}))
    try:
        async with engine.connect() as connection:

            async def describe() -> list[list[tuple[object, ...]]]:
                return [
                    [tuple(map(str, row)) for row in await connection.execute(text(sql))]
                    for sql in (CONSTRAINTS, INDEXES, COLUMNS)
                ]

            migrated = await describe()
            await connection.execute(text("DROP SCHEMA public CASCADE"))
            await connection.execute(text("CREATE SCHEMA public"))
            await connection.run_sync(Base.metadata.create_all)
            created = await describe()
            await connection.rollback()
    finally:
        await engine.dispose()
    assert migrated == created
    assert all(migrated)


FAILING_MIGRATION = SLOW_MIGRATION.replace("SELECT pg_sleep(1)", "SELECT 1 / 0")


@pytest.mark.usefixtures("empty_database")
def test_a_failing_migration_leaves_nothing_behind(stack: Stack, tmp_path: Path) -> None:
    alembic(stack, "upgrade", "head")
    folder = copy_migrations(tmp_path, FAILING_MIGRATION)
    process = start_alembic(stack, "upgrade", "9999", folder=folder)
    process.communicate(timeout=60)
    assert process.returncode != 0
    assert "0002 (head)" in alembic(stack, "current")
    assert stack.query("SELECT to_regclass('example') IS NULL", DATABASE) == "t"


@pytest.mark.usefixtures("empty_database")
def test_simultaneous_upgrades_wait_for_each_other(stack: Stack, tmp_path: Path) -> None:
    copy_migrations(tmp_path, SLOW_MIGRATION)
    upgrades = [start_alembic(stack, "upgrade", "9999", folder=tmp_path) for _ in range(3)]
    outputs = [upgrade.communicate(timeout=60)[0] for upgrade in upgrades]
    assert [upgrade.returncode for upgrade in upgrades] == [0, 0, 0], "\n".join(outputs)
    # Exactly one of them did the work.
    assert sum("Running upgrade 0002 -> 9999" in output for output in outputs) == 1
