"""Says whether all loops did some work lately: python -m flowforge_engine.healthcheck"""

import os
import sys
import time
from pathlib import Path

MAX_AGE_SECONDS = 30


def is_healthy(directory: Path) -> bool:
    files = [directory / name for name in ("orchestrator", "dispatcher", "worker")]
    try:
        return all(time.time() - file.stat().st_mtime < MAX_AGE_SECONDS for file in files)
    except FileNotFoundError:
        return False


if __name__ == "__main__":
    sys.exit(not is_healthy(Path(os.environ["ENGINE_HEALTH_DIRECTORY"])))
