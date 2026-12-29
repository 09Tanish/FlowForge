"""The endurance test compares what is open by role: breakdowns change who is active."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "tests" / "reliability"))

from endurance import more_open  # noqa: E402

STANDBY = {"threads": 1, "files": 7}
ACTIVE = {"threads": 2, "files": 12}
WORKER = {"threads": 2, "files": 14}
BEFORE = {"orchestrator-a": ACTIVE, "orchestrator-b": STANDBY, "worker-0": WORKER}


def test_another_active_orchestrator_is_no_growth() -> None:
    changed = {"orchestrator-a": STANDBY, "orchestrator-b": ACTIVE, "worker-0": WORKER}
    assert more_open(BEFORE, changed) == []


@pytest.mark.parametrize(
    ("place", "now", "what"),
    [
        ("orchestrator-b", {"threads": 1, "files": 8}, "standby orchestrator has more files"),
        ("orchestrator-b", {"threads": 2, "files": 12}, "standby orchestrator has more threads"),
        ("orchestrator-a", {"threads": 3, "files": 12}, "active orchestrator has more threads"),
        ("worker-0", {"threads": 2, "files": 15}, "worker-0 has more files"),
    ],
)
def test_real_growth_is_found(place: str, now: dict[str, int], what: str) -> None:
    assert any(what in line for line in more_open(BEFORE, {**BEFORE, place: now}))


@pytest.mark.parametrize("name", ["30min", "2h", "8h"])
def test_nothing_grew_in_the_recorded_tests(name: str) -> None:
    rows: list[dict[str, Any]] = [
        json.loads(line)
        for line in (ROOT / f"docs/benchmarks/phase-2d5-{name}.jsonl").read_text().splitlines()
    ]
    (idle,) = [row["idle"] for row in rows if row["kind"] == "begin"]
    (end,) = [row["at_the_end"] for row in rows if row["kind"] == "verdict"]
    assert more_open(idle["processes"], end["processes"]) == []
