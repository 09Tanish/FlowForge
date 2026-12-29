import asyncio
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import ROOT, Stack
from processes import eventually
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
down_revision = "0011"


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
    assert stack.query("SELECT version_num FROM alembic_version") == "0011"


@pytest.fixture
def empty_database(stack: Stack) -> Iterator[None]:
    stack.query("CREATE DATABASE migration_test")
    yield
    stack.query("DROP DATABASE migration_test WITH (FORCE)")


@pytest.mark.usefixtures("empty_database")
def test_migrations_run_up_and_down_and_match_the_models(stack: Stack) -> None:
    alembic(stack, "upgrade", "head")
    assert "0011 (head)" in alembic(stack, "current")
    alembic(stack, "check")
    alembic(stack, "downgrade", "base")
    assert "(head)" not in alembic(stack, "current")  # Its log also has numbers.
    left = "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace"
    assert stack.query(f"{left} AND relname NOT LIKE 'alembic%'", DATABASE) == "0"
    functions = "SELECT count(*) FROM pg_proc WHERE pronamespace = 'public'::regnamespace"
    assert stack.query(functions, DATABASE) == "0"
    alembic(stack, "upgrade", "head")
    assert "0011 (head)" in alembic(stack, "current")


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


OLD_ATTEMPTS = """
    INSERT INTO workflows (id, draft) VALUES (gen_random_uuid(), '{"name": "Old"}');
    INSERT INTO workflow_versions
        SELECT id, 1, json_build_object('id', id, 'version', 1, 'name', 'Old') FROM workflows;
    INSERT INTO runs (id, workflow_id, workflow_version, state, input, idempotency_key, started_at)
        SELECT gen_random_uuid(), id, 1, 'running', '{}', 'key', now() FROM workflows;
    INSERT INTO steps SELECT id, node, 'running', 1
        FROM runs, unnest(ARRAY['open', 'failed', 'lost', 'done']) node;
    INSERT INTO step_attempts SELECT run_id, node_id, 1,
        CASE node_id WHEN 'open' THEN NULL WHEN 'done' THEN 'succeeded' ELSE node_id END, now(),
        CASE node_id WHEN 'open' THEN NULL ELSE now() END FROM steps;
"""


@pytest.mark.usefixtures("empty_database")
def test_attempts_from_before_leases_are_kept_both_ways(stack: Stack) -> None:
    alembic(stack, "upgrade", "0002")
    stack.query(OLD_ATTEMPTS, DATABASE)
    old = "SELECT string_agg(a::text, ' ' ORDER BY node_id) FROM step_attempts a"
    before = stack.query(old, DATABASE)
    alembic(stack, "upgrade", "head")
    described = """
        SELECT string_agg(node_id || ' ' || coalesce(error_code, '-') || ' ' ||
            (lease_expires_at <= now()), ', ' ORDER BY node_id) FROM step_attempts
    """
    assert stack.query(described, DATABASE) == (
        "done - true, failed internal_error true, lost lease_lost true, open - true"
    )
    assert stack.query("SELECT name FROM workflow_versions", DATABASE) == "Old"
    stack.query(
        "INSERT INTO run_events SELECT id, 1, 'run_recovered', NULL, NULL, now() FROM runs",
        DATABASE,
    )
    alembic(stack, "downgrade", "0002")
    assert stack.query(old, DATABASE) == before


WAITS = """
    SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'
"""
NEW_DATA = {
    "1 drafts in format 2": 'UPDATE workflows SET draft = \'{"name": "Old", "schema_version": 2}\'',
    "1 published versions in format 2": """
        INSERT INTO workflow_versions SELECT id, 2,
            json_build_object('id', id, 'version', 2, 'name', 'Old', 'schema_version', 2)
        FROM workflows
    """,
    "1 steps that wait for their next attempt": """
        UPDATE steps SET state = 'waiting', retry_at = now() WHERE node_id = 'done'
    """,
    "2 attempts with a new outcome or code": """
        UPDATE step_attempts SET outcome = 'retry_scheduled', error_code = 'internal_error',
            error_message = 'No.' WHERE node_id = 'done';
        UPDATE step_attempts SET error_code = 'service_failed' WHERE node_id = 'failed'
    """,
}


@pytest.mark.usefixtures("empty_database")
@pytest.mark.parametrize("what", NEW_DATA)
def test_undoing_the_retries_is_refused_if_something_would_be_lost(stack: Stack, what: str) -> None:
    """T-23: it says why, and nothing at all has changed, not even a part of the tables."""
    alembic(stack, "upgrade", "0002")
    stack.query(OLD_ATTEMPTS, DATABASE)
    alembic(stack, "upgrade", "head")
    stack.query(NEW_DATA[what], DATABASE)
    tables = "workflows workflow_versions runs steps step_attempts run_events".split()  # noqa: SIM905
    contents = " || ".join(
        f"(SELECT coalesce(string_agg(t::text, ' ' ORDER BY t::text), '') FROM {name} t)"  # noqa: S608
        for name in tables
    )
    before = stack.query(f"SELECT {contents}", DATABASE)
    process = start_alembic(stack, "downgrade", "0004")
    output, _ = process.communicate(timeout=60)
    assert process.returncode != 0
    assert "can't be undone" in output
    assert what in output
    assert "Nothing was changed" in output
    assert "0011 (head)" in alembic(stack, "current")
    assert stack.query(f"SELECT {contents}", DATABASE) == before
    alembic(stack, "check")


@pytest.mark.usefixtures("empty_database")
async def test_undoing_the_retries_waits_for_those_who_save(
    stack: Stack, settings: ApiSettings
) -> None:
    """Somebody has written format 2, but not committed it yet, so that nobody else can see it."""
    alembic(stack, "upgrade", "0002")
    stack.query(OLD_ATTEMPTS, DATABASE)
    alembic(stack, "upgrade", "head")
    what = "1 drafts in format 2"

    def waits() -> bool:
        return stack.query(WAITS, DATABASE) == "1"

    engine = create_engine(settings.model_copy(update={"postgres_db": DATABASE}))
    try:
        async with engine.begin() as connection:
            await connection.execute(text(NEW_DATA[what]))
            process = start_alembic(stack, "downgrade", "0004")
            await eventually(lambda: process.poll() is not None or waits())
    finally:
        await engine.dispose()
    output, _ = await asyncio.to_thread(process.communicate, timeout=60)
    assert process.returncode != 0
    assert what in output


@pytest.mark.usefixtures("empty_database")
async def test_undoing_the_reviews_waits_and_is_refused(
    stack: Stack, settings: ApiSettings
) -> None:
    """Somebody has written one, but not committed it yet. Without any, it can be undone."""
    alembic(stack, "upgrade", "0002")
    stack.query(OLD_ATTEMPTS, DATABASE)
    alembic(stack, "upgrade", "head")
    engine = create_engine(settings.model_copy(update={"postgres_db": DATABASE}))
    try:
        async with engine.begin() as connection:
            review = "INSERT INTO run_reviews SELECT id, 'resolved', 'Kept.' FROM runs"
            await connection.execute(text(review))
            process = start_alembic(stack, "downgrade", "0005")
            await eventually(
                lambda: process.poll() is not None or stack.query(WAITS, DATABASE) == "1"
            )
    finally:
        await engine.dispose()
    output, _ = await asyncio.to_thread(process.communicate, timeout=60)
    assert process.returncode != 0
    assert "can't be undone, because 1 reviews of failed runs would be lost" in output
    assert "Nothing was changed" in output
    assert "0011 (head)" in alembic(stack, "current")
    assert stack.query("SELECT note FROM run_reviews", DATABASE) == "Kept."
    alembic(stack, "check")
    stack.query("DELETE FROM run_reviews", DATABASE)
    alembic(stack, "downgrade", "0005")
    assert "0005\n" in alembic(stack, "current")
    alembic(stack, "upgrade", "head")


def contents(stack: Stack) -> str:
    """Every row of every table. A new column of a later migration changes it."""
    names = (
        "workflows workflow_versions runs steps step_attempts step_outputs run_events run_reviews"
    )
    rows = (
        f"(SELECT coalesce(string_agg(t::text, ' ' ORDER BY t::text), '') FROM {name} t)"  # noqa: S608
        for name in names.split()
    )
    return stack.query(f"SELECT {' || '.join(rows)}", DATABASE)


ENDED = """
    UPDATE steps SET state = 'succeeded' WHERE node_id = 'done';
    UPDATE steps SET state = 'failed' WHERE node_id <> 'done';
    UPDATE runs SET state = 'failed', finished_at = now();
    INSERT INTO step_outputs SELECT id, 'done', 'main', '{"kept": true}' FROM runs;
    INSERT INTO run_events SELECT id, 1, 'run_created', NULL, NULL, now() FROM runs;
    INSERT INTO run_reviews SELECT id, 'resolved', 'Kept.' FROM runs;
"""
RECOVERY_RUN = """
    INSERT INTO runs (id, workflow_id, workflow_version, state, input, recovers_run_id,
        origin_run_id)
    SELECT gen_random_uuid(), workflow_id, workflow_version, 'pending', input, id, id FROM runs
"""


@pytest.mark.usefixtures("empty_database")
def test_recovery_changes_nothing_that_was_saved_before(stack: Stack) -> None:
    """Migration 0007, and back as long as nobody has continued a run."""
    alembic(stack, "upgrade", "0002")
    stack.query(OLD_ATTEMPTS, DATABASE)
    alembic(stack, "upgrade", "0006")
    stack.query(ENDED, DATABASE)
    before = contents(stack)
    alembic(stack, "upgrade", "0007")
    links = "SELECT count(*) FROM runs WHERE num_nonnulls(recovers_run_id, origin_run_id) > 0"
    assert stack.query(links, DATABASE) == "0"
    assert stack.query("SELECT count(reused_from_run_id) FROM steps", DATABASE) == "0"
    alembic(stack, "downgrade", "0006")
    assert contents(stack) == before
    alembic(stack, "upgrade", "head")
    # What was there before can be continued.
    stack.query(RECOVERY_RUN, DATABASE)
    assert stack.query(links, DATABASE) == "1"


@pytest.mark.usefixtures("empty_database")
async def test_undoing_the_recovery_runs_waits_and_is_refused(
    stack: Stack, settings: ApiSettings
) -> None:
    """Somebody has created one, but not committed it yet. No migration ever deletes it."""
    alembic(stack, "upgrade", "0002")
    stack.query(OLD_ATTEMPTS, DATABASE)
    alembic(stack, "upgrade", "head")
    stack.query(ENDED, DATABASE)
    engine = create_engine(settings.model_copy(update={"postgres_db": DATABASE}))
    try:
        async with engine.begin() as connection:
            await connection.execute(text(RECOVERY_RUN))
            process = start_alembic(stack, "downgrade", "0006")
            await eventually(
                lambda: process.poll() is not None or stack.query(WAITS, DATABASE) == "1"
            )
    finally:
        await engine.dispose()
    output, _ = await asyncio.to_thread(process.communicate, timeout=60)
    before = contents(stack)
    assert process.returncode != 0
    for target in ("0006", "0004", "base"):
        process = start_alembic(stack, "downgrade", target)
        again, _ = await asyncio.to_thread(process.communicate, timeout=60)
        assert process.returncode != 0
        for said in (output, again):
            assert "Migration 0007 can't be undone" in said
            assert "1 recovery runs. Nothing was changed" in said
    assert "0011 (head)" in alembic(stack, "current")
    assert contents(stack) == before
    alembic(stack, "check")


@pytest.mark.usefixtures("empty_database")
def test_only_final_reasons_and_deadlines_are_lost_by_going_back(stack: Stack) -> None:
    """The switch was never open, or nothing of format 2 is left."""
    alembic(stack, "upgrade", "0002")
    stack.query(OLD_ATTEMPTS, DATABASE)
    alembic(stack, "upgrade", "0004")
    names = "workflows workflow_versions runs steps step_attempts run_events workers".split()  # noqa: SIM905
    contents = " || ".join(
        f"(SELECT coalesce(string_agg(t::text, ' ' ORDER BY t::text), '') FROM {name} t)"  # noqa: S608
        for name in names
    )
    before = stack.query(f"SELECT {contents}", DATABASE)
    alembic(stack, "upgrade", "head")
    stack.query(
        "UPDATE step_attempts SET final_reason = 'permanent' WHERE outcome = 'failed'", DATABASE
    )
    alembic(stack, "downgrade", "0004")
    assert stack.query(f"SELECT {contents}", DATABASE) == before
    alembic(stack, "upgrade", "head")
    kept = "SELECT count(*) FILTER (WHERE final_reason IS NULL) = count(*) FROM step_attempts"
    assert stack.query(kept, DATABASE) == "t"
    assert stack.query("SELECT DISTINCT retries || parked::text FROM steps, runs", DATABASE) == (
        "0false"
    )


# By name: the models create the tables in another order than the migrations.
CONSTRAINTS = """
    SELECT conrelid::regclass, conname, pg_get_constraintdef(oid) FROM pg_constraint
    WHERE connamespace = 'public'::regnamespace AND conrelid::regclass::text <> 'alembic_version'
    ORDER BY conrelid::regclass::text, 2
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


SCHEDULE = """
    INSERT INTO schedules (id, workflow_id, workflow_version, interval_seconds, anchor_at,
        time_zone, input, missed, overlap, enabled, paused_reason)
    SELECT gen_random_uuid(), workflow_id, version, 60, now(), 'UTC', '{}', 'skip', 'allow',
        false, 'by_person' FROM workflow_versions LIMIT 1
"""


@pytest.mark.usefixtures("empty_database")
def test_undoing_the_schedules_is_refused_while_there_are_any(stack: Stack) -> None:
    alembic(stack, "upgrade", "0002")
    stack.query(OLD_ATTEMPTS, DATABASE)
    alembic(stack, "upgrade", "0007")
    before = contents(stack)
    alembic(stack, "upgrade", "0008")
    assert contents(stack) == before
    stack.query(SCHEDULE, DATABASE)
    process = start_alembic(stack, "downgrade", "0007")
    output, _ = process.communicate(timeout=60)
    assert process.returncode != 0
    assert "Migration 0008 can't be undone, because 1 schedules" in output
    assert "0008\n" in alembic(stack, "current")
    stack.query("DELETE FROM schedules", DATABASE)
    alembic(stack, "downgrade", "0007")
    assert "0007\n" in alembic(stack, "current")
    assert contents(stack) == before
    alembic(stack, "upgrade", "head")


@pytest.mark.usefixtures("empty_database")
def test_undoing_the_connectors_is_refused_while_there_are_any(stack: Stack) -> None:
    alembic(stack, "upgrade", "head")
    stack.query(
        "INSERT INTO credentials (id, name, kind, secret, allowed_hosts) "
        "VALUES (gen_random_uuid(), 'x', 'bearer', 'sealed', '[]')",
        DATABASE,
    )
    process = start_alembic(stack, "downgrade", "0008")
    output, _ = process.communicate(timeout=60)
    assert process.returncode != 0
    assert "Migration 0009 can't be undone, because 1 credentials and webhooks" in output
    assert "0011 (head)" in alembic(stack, "current")
    stack.query("DELETE FROM credentials", DATABASE)
    alembic(stack, "downgrade", "0008")
    assert "0008\n" in alembic(stack, "current")
    alembic(stack, "upgrade", "head")


@pytest.mark.usefixtures("empty_database")
def test_undoing_the_users_is_refused_while_there_are_any(stack: Stack) -> None:
    alembic(stack, "upgrade", "head")
    stack.query(
        "INSERT INTO users (id, name, password_hash, must_change_password, role) "
        "VALUES (gen_random_uuid(), 'somebody', 'x', true, 'admin')",
        DATABASE,
    )
    process = start_alembic(stack, "downgrade", "0008")
    output, _ = process.communicate(timeout=60)
    assert process.returncode != 0
    assert "Migration 0010 can't be undone, because 1 users" in output
    assert "0011 (head)" in alembic(stack, "current")


@pytest.mark.usefixtures("empty_database")
def test_undoing_the_retention_is_refused_if_data_was_removed(stack: Stack) -> None:
    alembic(stack, "upgrade", "head")
    stack.query(
        """
        WITH made AS (
            INSERT INTO workflows (id, draft)
            SELECT id, json_build_object('id', id, 'name', 'x') FROM gen_random_uuid() id
            RETURNING id
        ), version AS (
            INSERT INTO workflow_versions (workflow_id, version, definition)
            SELECT id, 1, json_build_object('id', id, 'name', 'x', 'version', 1) FROM made
            RETURNING workflow_id
        )
        INSERT INTO runs (id, workflow_id, workflow_version, state, input, idempotency_key,
            finished_at, emptied_at)
        SELECT gen_random_uuid(), workflow_id, 1, 'succeeded', '{}', 'k', now(), now() FROM version
        """,
        DATABASE,
    )
    process = start_alembic(stack, "downgrade", "0010")
    output, _ = process.communicate(timeout=60)
    assert process.returncode != 0
    assert "Migration 0011 can't be undone, because the data of 1 runs was removed" in output
    assert "0011 (head)" in alembic(stack, "current")
    stack.query("UPDATE runs SET emptied_at = NULL", DATABASE)
    alembic(stack, "downgrade", "0010")
    alembic(stack, "upgrade", "head")


FAILING_MIGRATION = SLOW_MIGRATION.replace("SELECT pg_sleep(1)", "SELECT 1 / 0")


@pytest.mark.usefixtures("empty_database")
def test_a_failing_migration_leaves_nothing_behind(stack: Stack, tmp_path: Path) -> None:
    alembic(stack, "upgrade", "head")
    folder = copy_migrations(tmp_path, FAILING_MIGRATION)
    process = start_alembic(stack, "upgrade", "9999", folder=folder)
    process.communicate(timeout=60)
    assert process.returncode != 0
    assert "0011 (head)" in alembic(stack, "current")
    assert stack.query("SELECT to_regclass('example') IS NULL", DATABASE) == "t"


@pytest.mark.usefixtures("empty_database")
def test_simultaneous_upgrades_wait_for_each_other(stack: Stack, tmp_path: Path) -> None:
    copy_migrations(tmp_path, SLOW_MIGRATION)
    upgrades = [start_alembic(stack, "upgrade", "9999", folder=tmp_path) for _ in range(3)]
    outputs = [upgrade.communicate(timeout=60)[0] for upgrade in upgrades]
    assert [upgrade.returncode for upgrade in upgrades] == [0, 0, 0], "\n".join(outputs)
    # Exactly one of them did the work.
    assert sum("Running upgrade 0011 -> 9999" in output for output in outputs) == 1
