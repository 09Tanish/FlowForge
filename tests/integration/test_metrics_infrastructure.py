"""The optional Compose file with Prometheus, and that the usual start doesn't notice it."""

import json
import os
import re
import subprocess
from typing import Any

from conftest import ROOT

BASE = ("-f", "docker-compose.yml")
MONITORED = (*BASE, "-f", "docker-compose.monitoring.yml")
MEASURED = {"api", "orchestrator", "worker"}


def config(*files: str) -> dict[str, Any]:
    done = subprocess.run(
        ["docker", "compose", *files, "--env-file", ".env.example", "config", "--format", "json"],
        cwd=ROOT,
        # As if somebody had set it for a process outside of Docker.
        env={**os.environ, "METRICS_PORT": "9999"},
        capture_output=True,
        text=True,
        check=True,
    )
    found: dict[str, Any] = json.loads(done.stdout)
    return found


def test_the_usual_start_has_no_metrics() -> None:
    base = config(*BASE)
    assert set(base["services"]) == {"postgres", "redis", "migrate", "web", *MEASURED}
    assert "METRICS" not in json.dumps(base["services"])


def test_the_second_file_adds_only_the_port_and_prometheus() -> None:
    base, monitored = config(*BASE)["services"], config(*MONITORED)["services"]
    del monitored["prometheus"]
    for name in MEASURED:
        environment = monitored[name]["environment"]
        assert environment.pop("METRICS_PORT") == "9100"
        assert environment.pop("METRICS_HOST") == "0.0.0.0"  # noqa: S104 - in its container
        del monitored[name]["networks"]["monitoring"]
    assert monitored == base


def test_only_known_ports_are_published_and_only_on_this_machine() -> None:
    published = {
        (name, port["host_ip"], port["target"])
        for name, service in config(*MONITORED)["services"].items()
        for port in service.get("ports", [])
    }
    ports = {"api": 8000, "web": 3000, "postgres": 5432, "redis": 6379, "prometheus": 9090}
    assert published == {(name, "127.0.0.1", port) for name, port in ports.items()}


def test_prometheus_is_pinned_and_separated() -> None:
    prometheus = config(*MONITORED)["services"]["prometheus"]
    assert re.fullmatch(r"prom/prometheus:v\d+\.\d+\.\d+", prometheus["image"])
    assert prometheus["user"] == "nobody"
    assert set(prometheus["networks"]) == {"monitoring"}
    (settings,) = (mount for mount in prometheus["volumes"] if mount["type"] == "bind")
    assert settings["read_only"]
    assert not any("--web.enable" in option for option in prometheus["command"])


def test_no_container_fills_the_disk_with_its_log() -> None:
    limit = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}
    for name, service in config(*MONITORED)["services"].items():
        assert service["logging"] == limit, name


def test_prometheus_accepts_its_configuration_and_asks_the_right_port() -> None:
    folder = ROOT / "infrastructure" / "monitoring"
    image = config(*MONITORED)["services"]["prometheus"]["image"]
    promtool = ("--network", "none", "--entrypoint", "promtool", "-v", f"{folder}:/monitoring:ro")
    checked = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            *promtool,
            image,
            "check",
            "config",
            "/monitoring/prometheus.yml",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr
    text = (folder / "prometheus.yml").read_text()
    assert set(re.findall(r"names: \[(\w+)\]", text)) == MEASURED
    assert re.findall(r" port: (\d+)", text) == ["9100"] * len(MEASURED)
