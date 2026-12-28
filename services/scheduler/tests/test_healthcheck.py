import os
from pathlib import Path

from flowforge_scheduler.healthcheck import HEALTH_FILE, is_healthy


def test_healthy_only_while_the_scheduler_works(tmp_path: Path) -> None:
    assert not is_healthy(tmp_path)
    (tmp_path / HEALTH_FILE).touch()
    assert is_healthy(tmp_path)
    os.utime(tmp_path / HEALTH_FILE, (0, 0))
    assert not is_healthy(tmp_path)
