"""Shows where the time goes when several workers work on one large run.

    uv run python tests/benchmarks/profiling.py [STEPS] [WORKERS...]

With a release from before Phase 2B, each of them is a complete engine.

docs/benchmarks/phase-2b.md explains the results.
"""

import asyncio
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "integration")]

import load  # noqa: E402
from conftest import ENVIRONMENT, PROJECT, Stack  # noqa: E402
from engine import shape  # noqa: E402
from engines import Runs  # noqa: E402

from flowforge_engine.config import EngineSettings  # noqa: E402


def postgres_cpu() -> float:
    """CPU seconds of the PostgreSQL container, with version 2 or 1 of the control groups."""
    read = "cd /sys/fs/cgroup; cat cpu.stat 2>/dev/null || cat cpuacct/cpuacct.usage"
    query = ["docker", "exec", f"{PROJECT}-postgres-1", "sh", "-c", read]
    text = subprocess.run(query, capture_output=True, text=True, check=True).stdout
    if "usage_usec" in text:
        return int(text.split("usage_usec ")[1].split()[0]) / 1e6
    return int(text) / 1e9


async def profile(runs: Runs, steps: int, number: int) -> None:
    run_id = await runs.submit(shape("fan-out", steps))
    with tempfile.TemporaryDirectory() as directory:
        roles = ["worker"] * number
        if "engine_role" in EngineSettings.model_fields:
            roles.append("orchestrator")
        files = {Path(directory) / str(i): role for i, role in enumerate(roles)}
        cpu, begun = postgres_cpu(), time.perf_counter()
        processes = [
            await asyncio.create_subprocess_exec(
                sys.executable,
                str(HERE / "profiled_engine.py"),
                env=os.environ
                | {"LOG_LEVEL": "ERROR", "PROFILE_FILE": str(file), "ENGINE_ROLE": role},
            )
            for file, role in files.items()
        ]
        await load.ended(runs, [run_id])
        cpu, took = postgres_cpu() - cpu, time.perf_counter() - begun
        for process in processes:
            process.terminate()
            await process.wait()
        results = [json.loads(file.read_text()) for file in files]
    ((active,),) = await runs.rows(
        "SELECT extract(epoch FROM finished_at - started_at) FROM runs WHERE id = :id",
        id=UUID(run_id),
    )
    times: defaultdict[str, list[float]] = defaultdict(list)
    statements: Counter[str] = Counter()
    for result in results:
        statements.update(result["statements"])
        for name, values in result["times"].items():
            times[name] += values
    print(
        f"\n### {number} workers, {steps} steps: {steps / float(active):.0f} steps per second\n\n"
        f"CPU of the engines {sum(r['cpu'] for r in results) / took:.0%}, of PostgreSQL "
        f"{cpu / took:.0%} of a core. {statements['all'] / steps:.1f} statements per step.\n\n"
        "| What | Times per step | Median ms | p95 | p99 | Together, ms per step |\n"
        "| --- | --- | --- | --- | --- | --- |"
    )
    for name, values in sorted(times.items()):
        cuts = statistics.quantiles(values, n=100) if len(values) > 1 else values * 99
        print(
            f"| {name} | {len(values) / steps:.2f} | {cuts[49] * 1000:.1f} | "
            f"{cuts[94] * 1000:.1f} | {cuts[98] * 1000:.1f} | {sum(values) / steps * 1000:.1f} |"
        )
    sys.stdout.flush()


async def scenario(runs: Runs) -> None:
    steps, *numbers = map(int, sys.argv[1:] or ["1000", "1", "2", "4"])
    for number in numbers:
        await profile(runs, steps, number)


if __name__ == "__main__":
    os.environ.update(ENVIRONMENT)
    load.SCENARIOS["profile"] = scenario
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        stack.compose("stop", "api")
        asyncio.run(load.run(["profile"]))
    finally:
        stack.compose("down", "--volumes")
