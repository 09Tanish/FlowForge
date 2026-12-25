"""Says whether the parts of this role worked lately: python -m flowforge_engine.healthcheck"""

import os
import sys
import time
from pathlib import Path

MAX_AGE_SECONDS = 30
PARTS = {"orchestrator": ("orchestrator", "recovery", "dispatcher"), "worker": ("worker",)}


def is_healthy(directory: Path, role: str = "all") -> bool:
    parts = PARTS.get(role, (*PARTS["orchestrator"], *PARTS["worker"]))
    files = [directory / name for name in parts]
    try:
        return all(time.time() - file.stat().st_mtime < MAX_AGE_SECONDS for file in files)
    except FileNotFoundError:
        return False


if __name__ == "__main__":
    directory = Path(os.environ["ENGINE_HEALTH_DIRECTORY"])
    sys.exit(not is_healthy(directory, os.environ.get("ENGINE_ROLE", "all")))
