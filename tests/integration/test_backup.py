"""The script for backups, with a restoration into another server while work was going on."""

import asyncio
import json
import runpy
import shutil
import subprocess
from collections.abc import AsyncIterator, Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import ENVIRONMENT, PROJECT, ROOT, SLOT, Stack
from engines import Runs, chain, node, workflow
from helpers import key, published
from httpx import ASGITransport, AsyncClient
from nodes import TYPES, Outside, call
from processes import Cluster
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app
from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.contracts import NodeRegistry

script = SimpleNamespace(**runpy.run_path(str(ROOT / "infrastructure" / "backup" / "backup.py")))
# The nodes of the tests, as a release that has them would know them.
known = map(BUILTIN_TYPES.latest, BUILTIN_TYPES.names)
script.in_progress.__globals__["BUILTIN_TYPES"] = NodeRegistry([*known, *TYPES])
BUSY = "service_failed"
PORT = 15600 + SLOT
WAITING = workflow(
    call("before", kind="charge"),
    call("call", BUSY, max_retries=2, initial_delay_seconds=25, jitter="none"),
    edges=["start before", "before call"],
)
RUNNING = workflow(call("charge", "hang", kind="charge"), edges=["start charge"])
NOT_BEGUN = workflow(
    call("slow", seconds=6),
    call("charge", kind="charge"),
    node("after"),
    edges=["start slow", "slow charge", "charge after"],
)


@pytest.fixture
def other_server() -> Iterator[Stack]:
    """PostgreSQL only, without any data."""
    other = Stack(f"{PROJECT}-restored", POSTGRES_PORT=str(PORT))
    other.compose("down", "--volumes")
    try:
        other.compose("up", "--wait", "postgres")
        yield other
    finally:
        other.compose("down", "--volumes")


@pytest.fixture
async def restored(settings: ApiSettings, other_server: Stack) -> AsyncIterator[Runs]:
    """The API with the other server."""
    assert other_server
    app = create_app(settings.model_copy(update={"postgres_port": PORT}))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as http,
    ):
        yield Runs(http, app.state.engine)


def schema(database: SimpleNamespace) -> list[str]:
    dumped = database.run("pg_dump", "--schema-only --no-owner")
    # pg_dump writes another random word into each of its files.
    return [line for line in dumped.splitlines() if "restrict " not in line]


def refused(*command: str) -> str:
    """The script as a person uses it. Return what it says about its failure."""
    done = subprocess.run(
        ["python", "infrastructure/backup/backup.py", *command, "--env-file", ".env.example"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1, done.stdout
    assert "Traceback" not in done.stderr
    return done.stderr


@pytest.mark.usefixtures("retries_enabled")
async def test_a_backup_during_work_is_restored_in_another_server(  # noqa: PLR0913, PLR0915, PLR0917 - one story
    runs: Runs,
    cluster: Cluster,
    outside: Outside,
    other_server: Stack,
    restored: Runs,
    tmp_path: Path,
) -> None:
    source = script.Database(PROJECT, ".env.example", "engine_test")
    target = script.Database(other_server.project, ".env.example")
    assert ENVIRONMENT["POSTGRES_DB"] == "flowforge"
    processes = [await cluster.orchestrator(), *await cluster.workers(2)]
    small = await published(runs.api, chain(5))
    waiting, running, not_begun = [
        await runs.submit(body) for body in (WAITING, RUNNING, NOT_BEGUN)
    ]
    first_key = key()
    path = f"/workflows/{small}/runs"
    first = (await runs.api.post(path, json={}, headers=first_key)).json()["id"]
    await runs.finish(first)
    await runs.wait_for_step(waiting, "call", "waiting")
    await runs.wait_for_step(running, "charge", "running")
    await runs.wait_for_step(not_begun, "slow", "running")

    async def go_on() -> None:
        while True:
            await runs.api.post(path, json={}, headers=key())
            await asyncio.sleep(0.05)

    work = asyncio.create_task(go_on())
    await asyncio.sleep(0.5)
    folder = await asyncio.to_thread(script.backup, source, tmp_path / "backups")
    work.cancel()
    found = {
        (step["run_id"], step["node"], step["state"])
        for step in await asyncio.to_thread(script.in_progress, source)
    }
    await runs.wait_for_step(not_begun, "charge", "succeeded")
    await asyncio.gather(*(process.kill() for process in processes))
    assert found == {(running, "charge", "running"), (not_begun, "charge", "pending")}
    assert outside.of(not_begun, "charge") == 1

    # Only its owner may read it, and it says what it contains.
    assert folder.stat().st_mode & 0o777 == 0o700
    assert (folder / "database.dump").stat().st_mode & 0o777 == 0o600
    about = json.loads((folder / "about.json").read_text())
    assert about["tables"]["runs"]["rows"] >= 5

    await asyncio.to_thread(script.restore, target, folder)
    assert await asyncio.to_thread(schema, target) == await asyncio.to_thread(schema, source)
    # Not over data, not even its own.
    message = await asyncio.to_thread(
        refused, "restore", str(folder), "--project", other_server.project
    )
    assert "isn't empty" in message

    with pytest.raises(DBAPIError, match="published version"):
        async with restored.database.begin() as connection:
            await connection.execute(text("UPDATE workflow_versions SET definition = '{}'"))
    again = await restored.api.post(path, json={}, headers=first_key)
    assert (again.status_code, again.json()["id"]) == (200, first)
    steps = {
        s["node_id"]: s for s in (await restored.api.get(f"/runs/{waiting}/steps")).json()["items"]
    }
    assert steps["call"]["state"] == "waiting"
    due = datetime.fromisoformat(steps["call"]["retry_at"])

    there = {"POSTGRES_PORT": str(PORT), "POSTGRES_DB": "flowforge", "ENGINE_STREAM": "restored"}
    members = [
        await cluster.orchestrator("other-orchestrator", **there),
        await cluster.worker("other-worker", **there),
    ]
    assert await restored.finish(waiting, 60) == "succeeded"
    assert await restored.finish(running) == "failed"
    lost = await restored.step(running, "charge")
    assert "outcome_unknown" in json.dumps(lost)
    assert await restored.finish(not_begun) == "succeeded"
    assert outside.of(waiting, "before") == 1, "it ended before the backup"
    assert outside.of(running, "charge") == 1, "it must not be repeated"
    # FlowForge can't know what happened after the backup: docs/architecture/backup-restoration.md
    assert outside.of(not_begun, "charge") == 2
    ((began,),) = await restored.rows(
        "SELECT max(started_at) FROM step_attempts WHERE run_id = CAST(:id AS uuid) "
        "AND node_id = 'call'",
        id=waiting,
    )
    assert began >= due
    new = (await restored.api.post(path, json={}, headers=key())).json()["id"]
    assert await restored.finish(new) == "succeeded"
    everything = await restored.rows("SELECT CAST(id AS text) FROM runs")
    for (run_id,) in everything:
        await restored.finish(run_id)
    await asyncio.gather(*(member.kill() for member in members))


def test_a_damaged_backup_is_noticed(stack: Stack, tmp_path: Path) -> None:
    assert stack
    folder = script.backup(script.Database(PROJECT, ".env.example"), tmp_path)
    about = json.loads((folder / "about.json").read_text())

    def says(name: str, content: bytes) -> str:
        copy = tmp_path / "copy"
        shutil.copytree(folder, copy)
        (copy / name).write_bytes(content)
        message = refused("verify", str(copy), "--project", PROJECT)
        shutil.rmtree(copy)
        return message

    good = (folder / "database.dump").read_bytes()
    middle = len(good) // 2
    flipped = good[:middle] + bytes([good[middle] ^ 1]) + good[middle + 1 :]
    assert "is damaged" in says("database.dump", flipped)
    assert "is damaged" in says("database.dump", good[:-100])
    assert "isn't a complete backup" in says("about.json", b"")
    # Somebody has made the checksum fit, but PostgreSQL can't read it.
    unreadable = tmp_path / "unreadable"
    shutil.copytree(folder, unreadable)
    (unreadable / "database.dump").write_bytes(b"nothing")
    checksum = script.checksum_of(unreadable / "database.dump")
    (unreadable / "about.json").write_text(json.dumps(about | {"sha256": checksum}))
    assert "can't read it" in refused("verify", str(unreadable), "--project", PROJECT)
