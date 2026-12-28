"""The optional Compose file with Prometheus, and that the usual start doesn't notice it."""

import json
import os
import re
import runpy
import subprocess
from pathlib import Path
from typing import Any

from conftest import ROOT

from flowforge_shared.metric_catalogue import CATALOGUE, LIBRARY

BASE = ("-f", "docker-compose.yml")
MONITORED = (*BASE, "-f", "docker-compose.monitoring.yml")
MONITORING = ROOT / "infrastructure" / "monitoring"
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
    del monitored["prometheus"], monitored["grafana"]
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
    ports = {"api": 8000, "web": 3000, "postgres": 5432, "redis": 6379}
    ports |= {"prometheus": 9090, "grafana": 3000}
    assert published == {(name, "127.0.0.1", port) for name, port in ports.items()}


def test_prometheus_is_pinned_and_separated() -> None:
    prometheus = config(*MONITORED)["services"]["prometheus"]
    assert re.fullmatch(r"prom/prometheus:v\d+\.\d+\.\d+", prometheus["image"])
    assert prometheus["user"] == "nobody"
    assert set(prometheus["networks"]) == {"monitoring"}
    settings = [mount for mount in prometheus["volumes"] if mount["type"] == "bind"]
    assert len(settings) == 2
    assert all(mount["read_only"] for mount in settings)
    assert not any("--web.enable" in option for option in prometheus["command"])


def test_no_container_fills_the_disk_with_its_log() -> None:
    limit = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}
    for name, service in config(*MONITORED)["services"].items():
        assert service["logging"] == limit, name


def test_grafana_is_pinned_and_only_shows() -> None:
    grafana = config(*MONITORED)["services"]["grafana"]
    assert re.fullmatch(r"grafana/grafana:\d+\.\d+\.\d+", grafana["image"])
    assert set(grafana["networks"]) == {"monitoring"}
    assert all(mount["read_only"] for mount in grafana["volumes"])
    environment = grafana["environment"]
    assert environment["GF_AUTH_ANONYMOUS_ORG_ROLE"] == "Viewer"
    assert environment["GF_SECURITY_DISABLE_INITIAL_ADMIN_CREATION"] == "true"


def promtool(*command: str, folder: Path) -> str:
    """Without a network. The files of the folder are at the places that the container has."""
    image = config(*MONITORED)["services"]["prometheus"]["image"]
    options = ("--rm", "--network", "none", "--entrypoint", "promtool")
    done = subprocess.run(
        ["docker", "run", *options, "-v", f"{folder}:/etc/prometheus:ro", image, *command],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def test_prometheus_accepts_its_configuration_and_asks_the_right_port() -> None:
    promtool("check", "config", "/etc/prometheus/prometheus.yml", folder=MONITORING)
    text = (MONITORING / "prometheus.yml").read_text()
    assert set(re.findall(r"names: \[(\w+)\]", text)) == MEASURED
    assert re.findall(r" port: (\d+)", text) == ["9100"] * len(MEASURED)


def test_every_alert_fires_when_it_should_and_not_earlier() -> None:
    promtool("test", "rules", "/etc/prometheus/alerts.test.yml", folder=MONITORING)
    rules = (MONITORING / "alerts.yml").read_text()
    tested = (MONITORING / "alerts.test.yml").read_text()
    for name in re.findall(r"- alert: (\w+)", rules):
        assert f'alertname="{name}"' in tested, name


def dashboards() -> dict[str, str]:
    folder = ROOT / "infrastructure" / "grafana" / "dashboards"
    return {file.name: file.read_text() for file in folder.iterdir()}


def test_the_dashboards_are_those_that_the_script_builds() -> None:
    script = runpy.run_path(str(ROOT / "infrastructure" / "grafana" / "build.py"))
    assert dashboards() == script["built"]()


def test_dashboards_and_alerts_ask_only_for_metrics_and_labels_that_exist(tmp_path: Path) -> None:
    queries = [
        target["expr"]
        for text in dashboards().values()
        for panel in json.loads(text)["panels"]
        for target in panel.get("targets", [])
    ]
    assert len(queries) > 80
    known = {metric.name: set(metric.labels) for metric in CATALOGUE}
    # What Prometheus itself, and the library for the numbers of a process, add.
    general = {"le", "job", "instance"}
    known |= {name: set() for name in (*LIBRARY, "up", "flowforge_build_info")}
    rules = re.sub(r"\s+", " ", (MONITORING / "alerts.yml").read_text())
    alerts = re.findall(r"expr: (.*?) (?:for|labels):", rules)
    for query in (*queries, *alerts):
        used = re.findall(r"\b((?:flowforge|process)_\w+|up\b)(?:\{([^}]*)\})?", query)
        assert used, query
        labels = set(general)
        for name, selected in used:
            base = name if name in known else re.sub(r"_(bucket|count|sum)$", "", name)
            assert base in known, name
            labels |= known[base]
            assert set(re.findall(r"(\w+)(?:=|!=|=~)\"", selected)) <= known[base] | general, query
        for group in re.findall(r"by \(([^)]*)\)", query):
            assert set(re.split(r",\s*", group)) <= labels, query
    # Prometheus reads them all, as rules that nobody uses.
    named = [
        {"record": f"q:n{number}", "expr": query.replace("$__rate_interval", "1m")}
        for number, query in enumerate(queries)
    ]
    file = tmp_path / "queries.yml"  # JSON is YAML too.
    file.write_text(json.dumps({"groups": [{"name": "dashboards", "rules": named}]}))
    tmp_path.chmod(0o755)
    promtool("check", "rules", "/etc/prometheus/queries.yml", folder=tmp_path)
