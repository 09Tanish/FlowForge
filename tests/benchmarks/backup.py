"""How long a backup and its restoration take: docs/benchmarks/phase-2d5.md

BENCHMARK_RUNS=100000 uv run python tests/benchmarks/backup.py
"""

import asyncio
import json
import os
import runpy
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration")]

from conftest import ENVIRONMENT, PROJECT, SLOT, Stack  # noqa: E402
from engines import Runs, chain, copy_run, running  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from flowforge_api.config import ApiSettings  # noqa: E402
from flowforge_api.main import create_app  # noqa: E402
from flowforge_engine.config import EngineSettings  # noqa: E402

RUNS = int(os.environ.get("BENCHMARK_RUNS", "100000"))
script = SimpleNamespace(**runpy.run_path(str(ROOT / "infrastructure" / "backup" / "backup.py")))


async def fill() -> None:
    app = create_app(ApiSettings())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as http,
    ):
        runs = Runs(http, app.state.engine)
        run_id = await runs.submit(chain(10), {"text": "x" * 200})
        async with running(EngineSettings()):
            assert await runs.finish(run_id) == "succeeded"
        for _ in range(RUNS // 10_000):
            await copy_run(runs, run_id, 10_000)


def timed(what: str, action: object, *given: object) -> object:
    began = time.monotonic()
    result = action(*given)  # type: ignore[operator]
    print(f"{what}: {time.monotonic() - began:.1f} s", flush=True)
    return result


if __name__ == "__main__":
    os.environ.update(ENVIRONMENT | {"LOG_LEVEL": "ERROR"})
    source = Stack()
    other = Stack(f"{PROJECT}-restored", POSTGRES_PORT=str(15600 + SLOT))
    for stack in (source, other):
        stack.compose("down", "--volumes")
    try:
        source.compose("up", "--build", "--wait", "api")
        source.compose("stop", "api")
        other.compose("up", "--wait", "postgres")
        asyncio.run(fill())
        print("database:", source.query("SELECT pg_size_pretty(pg_database_size('flowforge'))"))
        with tempfile.TemporaryDirectory() as folder:
            database = script.Database(PROJECT, ".env.example")
            saved = timed("backup with checksums", script.backup, database, Path(folder))
            assert isinstance(saved, Path)
            about = json.loads((saved / "about.json").read_text())
            rows = {name: table["rows"] for name, table in about["tables"].items()}
            size = about["size_bytes"] / 2**20
            print(f"of it pg_dump: {about['dump_seconds']} s, file {size:.1f} MiB, rows {rows}")
            timed("verify", script.verify, database, saved)
            target = script.Database(other.project, ".env.example")
            timed("restore with comparison", script.restore, target, saved)
    finally:
        for stack in (source, other):
            stack.compose("down", "--volumes")
