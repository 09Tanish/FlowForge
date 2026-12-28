"""Says whether the scheduler worked lately: python -m flowforge_scheduler.healthcheck"""

import os
import sys
import time
from pathlib import Path

MAX_AGE_SECONDS = 30
HEALTH_FILE = "scheduler"


def is_healthy(directory: Path) -> bool:
    try:
        return time.time() - (directory / HEALTH_FILE).stat().st_mtime < MAX_AGE_SECONDS
    except FileNotFoundError:
        return False


if __name__ == "__main__":
    sys.exit(not is_healthy(Path(os.environ["SCHEDULER_HEALTH_DIRECTORY"])))
