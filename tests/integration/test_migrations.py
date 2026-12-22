import subprocess

from conftest import ROOT, Stack


def alembic(stack: Stack, *args: str) -> str:
    result = subprocess.run(
        ["alembic", *args],
        cwd=ROOT / "apps" / "api",
        env={**stack.environment, "POSTGRES_DB": "migration_test"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def query(stack: Stack, sql: str) -> str:
    psql = ("exec", "-T", "postgres", "psql", "-U", "flowforge", "-tAc")
    return stack.compose(*psql, sql).strip()


def test_compose_migrated_the_database(stack: Stack) -> None:
    assert query(stack, "SELECT version_num FROM alembic_version") == "0001"


def test_migrations_run_up_and_down_and_match_the_models(stack: Stack) -> None:
    query(stack, "CREATE DATABASE migration_test")
    try:
        alembic(stack, "upgrade", "head")
        assert "0001 (head)" in alembic(stack, "current")
        alembic(stack, "check")
        alembic(stack, "downgrade", "base")
        assert "0001" not in alembic(stack, "current")
        alembic(stack, "upgrade", "head")
        assert "0001 (head)" in alembic(stack, "current")
    finally:
        query(stack, "DROP DATABASE migration_test WITH (FORCE)")
