"""Writes the nine dashboards of docs/architecture/operational-dashboards.md as files for Grafana.

    uv run python infrastructure/grafana/build.py

Change this file, not the results. A test compares them, and checks every query with Prometheus.
"""

import json
import sys
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).with_name("dashboards")
DOCUMENT = "docs/architecture/operational-dashboards.md"
SOURCE = {"type": "prometheus", "uid": "flowforge"}
RATE = "[$__rate_interval]"
WIDTH = 24
Panel = dict[str, Any]


def name(query: str) -> str:
    return query.replace("ff_", "flowforge_").replace("[r]", RATE)


def panel(  # noqa: PLR0913 - each is a setting of the panel
    title: str,
    kind: str,
    queries: dict[str, str],
    *,
    unit: str = "short",
    width: int = 12,
    height: int = 8,
    help: str = "",
    limits: tuple[float, float] | None = None,
    low_is_bad: bool = False,
    top: float | None = None,
    stacked: bool = False,
    words: dict[str, str] | None = None,
) -> Panel:
    """`limits` are where it becomes a warning and a fault. `words` replace single values."""
    defaults: dict[str, Any] = {"unit": unit, "min": 0}
    if top is not None:
        defaults["max"] = top
    if limits:
        colors = ("red", "orange", "green") if low_is_bad else ("green", "orange", "red")
        defaults["color"] = {"mode": "thresholds"}
        defaults["thresholds"] = {
            "mode": "absolute",
            "steps": [
                {"color": color, "value": value}
                for color, value in zip(colors, (None, *sorted(limits)), strict=True)
            ],
        }
    if words:
        options = {value: {"text": text} for value, text in words.items()}
        defaults["mappings"] = [{"type": "value", "options": options}]
    options_of: dict[str, Any] = {}
    if kind == "timeseries":
        defaults["custom"] = {
            "fillOpacity": 25 if stacked else 0,
            "stacking": {"mode": "normal" if stacked else "none"},
            "thresholdsStyle": {"mode": "line" if limits else "off"},
        }
        if limits:
            defaults["color"] = {"mode": "palette-classic"}
        options_of = {
            "legend": {"displayMode": "list", "placement": "bottom"},
            "tooltip": {"mode": "multi", "sort": "desc"},
        }
    elif kind in ("stat", "bargauge"):
        options_of = {"reduceOptions": {"calcs": ["lastNotNull"]}}
        if kind == "stat":
            options_of |= {"graphMode": "none", "colorMode": "value" if limits else "none"}
        else:
            options_of |= {"orientation": "horizontal", "displayMode": "basic"}
    is_now = kind != "timeseries"
    return {
        "title": title,
        "type": kind,
        "description": help,
        "datasource": SOURCE,
        "gridPos": {"w": width, "h": height},
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": options_of,
        "targets": [
            {
                "refId": chr(65 + number),
                "datasource": SOURCE,
                "expr": name(query),
                "legendFormat": legend,
                "instant": is_now,
                "range": not is_now,
                "format": "table" if kind == "table" else "time_series",
            }
            for number, (legend, query) in enumerate(queries.items())
        ],
    }


def stat(title: str, query: str, **more: Any) -> Panel:
    return panel(title, "stat", {title: query}, **{"width": 4, "height": 4, **more})


def chart(title: str, queries: dict[str, str], **more: Any) -> Panel:
    return panel(title, "timeseries", queries, **more)


def quantiles(metric: str, *shares: float, where: str = "", by: str = "") -> dict[str, str]:
    group = f"le, {by}" if by else "le"
    found = f"sum by ({group}) (rate({metric}_bucket{where}[r]))"
    return {
        f"P{round(q * 100)}{f' {{{{{by}}}}}' if by else ''}": f"histogram_quantile({q}, {found})"
        for q in shares
    }


def text(content: str, height: int = 3) -> Panel:
    return {
        "title": "What to do",
        "type": "text",
        "gridPos": {"w": WIDTH, "h": height},
        "options": {"mode": "markdown", "content": content},
    }


NODE = "{{node_type}}"
DASHBOARDS: dict[str, tuple[str, str, list[Panel]]] = {
    "overview": (
        "1 Platform overview",
        "Is the platform healthy? How much is running, and how much is waiting?",
        [
            stat(
                "Active orchestrators",
                "sum(ff_leader) or vector(0)",
                limits=(1, 1.5),
                help="Exactly one. Without one, nothing is started and nothing is recovered.",
                words={"0": "none", "1": "1 active"},
            )
            | {"_exactly_one": True},
            stat(
                "Healthy workers",
                'max(ff_workers{state="healthy"})',
                limits=(1, 1),
                low_is_bad=True,
            ),
            stat(
                "PostgreSQL",
                'min(ff_dependency_up{dependency="postgres"})',
                limits=(1, 1),
                low_is_bad=True,
                words={"0": "away", "1": "up"},
            ),
            stat(
                "Redis",
                'min(ff_dependency_up{dependency="redis"})',
                limits=(1, 1),
                low_is_bad=True,
                words={"0": "away", "1": "up"},
            ),
            stat(
                "Numbers are this old",
                "max(ff_snapshot_age_seconds)",
                unit="s",
                limits=(30, 60),
                help="Above 60 seconds, trust none of the others. Look at PostgreSQL first.",
            ),
            stat("Runs that may be active", "max(ff_runs_limit)", unit="none"),
            chart(
                "Runs that haven't ended",
                {"{{state}}": "max by (state) (ff_runs)"},
                stacked=True,
            ),
            chart(
                "Runs that ended, each second",
                {"{{state}}": "sum by (state) (rate(ff_runs_finished_total[r]))"},
                unit="ops",
                stacked=True,
            ),
            chart(
                "Waiting for the longest time",
                {
                    "run": "max(ff_oldest_pending_run_seconds)",
                    "step": "max(ff_oldest_ready_step_seconds)",
                },
                unit="s",
                limits=(30, 60),
            ),
            chart(
                "Share of runs that failed",
                {
                    "failed": '(sum(rate(ff_runs_finished_total{state="failed"}[r])) or vector(0))'
                    " / sum(rate(ff_runs_finished_total[r]))"
                },
                unit="percentunit",
                top=1,
            ),
            chart(
                "API: requests, each second",
                {"{{status}}": "sum by (status) (rate(ff_http_request_seconds_count[r]))"},
                unit="reqps",
                stacked=True,
            ),
            chart("API: duration", quantiles("ff_http_request_seconds", 0.5, 0.95, 0.99), unit="s"),
            text(
                "Runs fail or are slow: **2**. Work is waiting: **4**. Something is close to its "
                "limit: **9**. For single runs: `GET /api/v1/runs?state=running`."
            ),
        ],
    ),
    "execution": (
        "2 Workflow execution",
        "Why is a workflow slow? Where is the time spent?",
        [
            chart(
                "Where the time of a step goes, P95",
                quantiles("ff_step_phase_seconds", 0.95, by="phase"),
                unit="s",
                width=WIDTH,
                stacked=True,
                help="local above 1 s: too few workers, or one locked run.",
            ),
            chart(
                "Duration of runs", quantiles("ff_run_duration_seconds", 0.5, 0.95, 0.99), unit="s"
            ),
            chart(
                "Runs wait before their start",
                quantiles("ff_run_queue_seconds", 0.5, 0.95),
                unit="s",
            ),
            chart(
                "Only the nodes themselves, P95",
                quantiles("ff_node_execution_seconds", 0.95, by="node_type"),
                unit="s",
            ),
            chart(
                "Steps that ended, each second",
                {"{{state}}": "sum by (state) (rate(ff_steps_finished_total[r]))"},
                unit="ops",
                stacked=True,
            ),
            text(
                "**execute** is large: the node or the service behind it is slow. **local** or "
                "**delivery**: too few workers, or one locked run. **claim** or **save**: many "
                "steps of one large run, dashboard **5**. "
                "One run: `GET /api/v1/runs/{id}/timeline`."
            ),
        ],
    ),
    "workers": (
        "3 Workers",
        "Which worker is overloaded? Do workers lose their leases again and again?",
        [
            chart(
                "Places used, of each worker",
                {
                    "{{instance}}": "sum by (instance) (ff_worker_places_used)"
                    " / sum by (instance) (ff_worker_places)"
                },
                unit="percentunit",
                top=1,
            ),
            chart(
                "Places that an abandoned handler holds",
                {"{{instance}}": 'sum by (instance) (ff_worker_places_used{by="abandoned"})'},
                limits=(1, 2),
            ),
            chart(
                "Received, and waiting for a place",
                {"{{instance}}": "sum by (instance) (ff_worker_messages_received)"},
            ),
            chart("Workers by state", {"{{state}}": "max by (state) (ff_workers)"}, stacked=True),
            chart(
                "Lost attempts in 10 minutes, by type of node",
                {NODE: "sum by (node_type) (increase(ff_attempts_lost_total[10m]))"},
                limits=(1, 5),
            ),
            chart(
                "Extensions of leases that didn't work, each second",
                {
                    "{{result}}": "sum by (result) "
                    '(rate(ff_lease_renewals_total{result!="renewed"}[r]))'
                },
                unit="ops",
            ),
            chart(
                "Workers that ended silently in 1 hour",
                {"silent": 'sum(increase(ff_worker_ends_total{end="silent"}[1h]))'},
            ),
            chart(
                "Oldest sign of life",
                {"heartbeat": "max(ff_worker_heartbeat_age_seconds)"},
                unit="s",
                limits=(10, 15),
            ),
            text(
                "Many lost attempts and more memory (**8**): probably killed by the system. "
                "Abandoned handlers: find the type of node, and correct its time limit or its code."
                " `GET /api/v1/operations` has the same workers with their ID."
            ),
        ],
    ),
    "delivery": (
        "4 Queue and delivery",
        "How much work is waiting? Is Redis delayed?",
        [
            stat("Ready in PostgreSQL", 'max(ff_steps{state="ready"})', width=6),
            stat("In Redis", 'max(ff_stream_messages{state="all"})', width=6),
            stat("In the workers", "sum(ff_worker_messages_received)", width=6),
            stat("Executing", 'sum(ff_worker_places_used{by="step"})', width=6),
            chart(
                "Work, and places for it",
                {
                    "ready": 'max(ff_steps{state="ready"})',
                    "running": 'max(ff_steps{state="running"})',
                    "places": "sum(ff_worker_places)",
                },
            ),
            chart(
                "Oldest ready step",
                {"step": "max(ff_oldest_ready_step_seconds)"},
                unit="s",
                limits=(30, 60),
                help="A fault only while places are free.",
            ),
            chart(
                "Delivery, P95",
                quantiles(
                    "ff_step_phase_seconds",
                    0.95,
                    where='{phase=~"dispatch|delivery|local"}',
                    by="phase",
                ),
                unit="s",
            ),
            chart(
                "Commands to Redis, P95",
                quantiles("ff_redis_command_seconds", 0.95, by="command"),
                unit="s",
            ),
            chart(
                "Messages that weren't used, each second",
                {"{{result}}": 'sum by (result) (rate(ff_claims_total{result!="accepted"}[r]))'},
                unit="ops",
            ),
            chart(
                "Messages sent, each second",
                {"{{kind}}": "sum by (kind) (rate(ff_messages_sent_total[r]))"},
                unit="ops",
                stacked=True,
            ),
            chart(
                "Something was lost or refused, in 10 minutes",
                {
                    "stream created again": "sum(increase(ff_reconciliations_total[10m]))",
                    "taken over": "sum(increase(ff_messages_reclaimed_total[10m]))",
                    "failed": "sum(increase(ff_messages_failed_total[10m]))",
                },
                width=WIDTH,
            ),
            text(
                "A long queue with full places is no fault, only more work than workers. After a "
                "loss of Redis: nothing, the orchestrator sends everything again. **Never** delete "
                "the stream by hand."
            ),
        ],
    ),
    "database": (
        "5 Database performance",
        "Which queries are expensive? What waits for what?",
        [
            chart(
                "Lock on a run, P95: waiting",
                quantiles("ff_db_run_lock_wait_seconds", 0.95, by="operation"),
                unit="s",
            ),
            chart(
                "Lock on a run, P95: held",
                quantiles("ff_db_run_lock_held_seconds", 0.95, by="operation"),
                unit="s",
            ),
            chart(
                "Connections to the server",
                {"{{state}}": 'max by (state) (ff_db_server_connections{state!="limit"})'},
                stacked=True,
            ),
            chart(
                "Waiting for a connection of the pool, P99",
                quantiles("ff_db_checkout_seconds", 0.99, by="job"),
                unit="s",
                limits=(0.05, 0.1),
            ),
            chart(
                "Transactions, P95",
                quantiles("ff_db_transaction_seconds", 0.95, by="operation"),
                unit="s",
            ),
            chart(
                "Statements for each step",
                {
                    "statements": 'sum(rate(ff_db_statement_seconds_count{job="worker"}[r]))'
                    ' / sum(rate(ff_step_attempts_total{job="worker"}[r]))'
                },
            ),
            chart(
                "How the state of a run was loaded, each second",
                {"{{how}}": "sum by (how) (rate(ff_state_loads_total[r]))"},
                unit="ops",
                stacked=True,
                help="complete is the expensive one.",
            ),
            chart(
                "Oldest open transaction",
                {"transaction": "max(ff_db_oldest_transaction_seconds)"},
                unit="s",
                limits=(5, 10),
            ),
            chart(
                "Deadlocks and connections that wait for a lock",
                {
                    "deadlocks in 1 hour": "max(increase(ff_db_deadlocks_total[1h]))",
                    "waiting": "max(ff_db_server_waiting)",
                },
            ),
            chart(
                "Size",
                {"{{table}}": "max by (table) (ff_db_size_bytes)"},
                unit="bytes",
                stacked=True,
            ),
            text(
                "Long waits for a lock that is held shortly: one large run, and more workers don't "
                "help. Held for long: look for the oldest transaction in `pg_stat_activity`, and "
                "whom it belongs to (`application_name`)."
            ),
        ],
    ),
    "retries": (
        "6 Retries and recovery",
        "Do retries pile up? How long does recovery take? "
        "Empty while API_RETRIES_ENABLED is false, apart from lost attempts.",
        [
            chart(
                "Retries, each second",
                {
                    "planned": "sum(rate(ff_step_retries_total[r]))",
                    "executed": "sum(rate(ff_step_retries_due_total[r]))",
                },
                unit="ops",
            ),
            chart(
                "Steps that wait for their next attempt",
                {"waiting": 'max(ff_steps{state="waiting"})', "overdue": "max(ff_steps_overdue)"},
            ),
            chart(
                "Retried steps, by their end, each second",
                {"{{state}}": "sum by (state) (rate(ff_retried_steps_total[r]))"},
                unit="ops",
                stacked=True,
            ),
            chart(
                "Late after the planned time",
                quantiles("ff_retry_lag_seconds", 0.5, 0.99),
                unit="s",
            ),
            chart(
                "Runs that continue another one, in 1 hour",
                {"{{state}}": "sum by (state) (increase(ff_recovery_runs_finished_total[1h]))"},
            ),
            chart(
                "Losses are noticed after the end of the lease",
                quantiles("ff_loss_detection_seconds", 0.5, 0.99),
                unit="s",
                limits=(1, 2),
            ),
            text(
                "Many retries with `dependency_unavailable`: the service is away, wait. "
                "What can be continued: `GET /api/v1/failures?recovered=false`."
            ),
        ],
    ),
    "failures": (
        "7 Failures and incidents",
        "What fails, since when, and does a person have to act?",
        [
            stat(
                "Unknown outcomes in 24 hours",
                'sum(increase(ff_steps_failed_total{reason="outcome_unknown"}[24h])) or vector(0)',
                limits=(0.5, 0.5),
                width=8,
                help="Look in the other system before you continue such a run.",
            ),
            stat(
                "Internal errors in 24 hours",
                'sum(increase(ff_steps_failed_total{code="internal_error"}[24h])) or vector(0)',
                limits=(0.5, 0.5),
                width=8,
            ),
            stat("Failed runs that nobody has reviewed", "max(ff_failures_open)", width=8),
            chart(
                "Failed steps, each second, by code",
                {"{{code}}": "sum by (code) (rate(ff_steps_failed_total[r]))"},
                unit="ops",
                stacked=True,
                width=WIDTH,
            ),
            panel(
                "What failed in 24 hours",
                "table",
                {"": "sum by (node_type, code, reason) (increase(ff_steps_failed_total[24h])) > 0"},
                width=WIDTH,
            ),
            chart(
                "Outages in 1 hour",
                {
                    "{{dependency}}": "sum by (dependency) "
                    "(increase(ff_dependency_outage_seconds_count[1h]))"
                },
            ),
            chart(
                "Answers of the API with 5xx, each second",
                {
                    "{{route}}": 'sum by (route) (rate(ff_http_request_seconds_count{status="5xx"}'
                    "[r]))"
                },
                unit="ops",
            ),
            text(
                "`GET /api/v1/failures?code=…`, then the timeline of the run, then the log by "
                "`run_id`."
            ),
        ],
    ),
    "resources": (
        "8 Resources",
        "Does memory grow? Is a process blocked?",
        [
            chart(
                "Processor, in cores",
                {"{{job}} {{instance}}": "rate(process_cpu_seconds_total[r])"},
                limits=(0.7, 0.9),
                help="Python uses one core for each process. Add workers, not places.",
            ),
            chart(
                "Memory",
                {"{{job}} {{instance}}": "process_resident_memory_bytes"},
                unit="bytes",
            ),
            chart("Threads", {"{{job}} {{instance}}": "ff_process_threads"}),
            chart("Open files", {"{{job}} {{instance}}": "process_open_fds"}),
            chart(
                "Event loop is late, P99",
                quantiles("ff_event_loop_delay_seconds", 0.99, by="instance"),
                unit="s",
                limits=(0.1, 0.25),
            ),
            chart(
                "Pauses of the garbage collection, P99",
                quantiles("ff_gc_pause_seconds", 0.99, by="job"),
                unit="s",
            ),
            chart(
                "One pass of a loop, P95",
                quantiles("ff_loop_pass_seconds", 0.95, by="loop"),
                unit="s",
            ),
            chart(
                "Since a loop last worked",
                {"{{loop}} {{instance}}": "time() - ff_loop_last_success_seconds"},
                unit="s",
                limits=(20, 30),
            ),
            text("Memory grows with the same load: restart that worker, which costs nothing."),
        ],
    ),
    "capacity": (
        "9 Capacity",
        "How much more is possible? What is the next limit?",
        [
            panel(
                "Used of each limit",
                "bargauge",
                {
                    "Connections of PostgreSQL": "sum(max by (state) "
                    '(ff_db_server_connections{state!="limit"}))'
                    ' / max(ff_db_server_connections{state="limit"})',
                    "Fullest pool of a process": 'max(ff_db_pool_connections{state="used"}'
                    ' / ignoring(state) ff_db_pool_connections{state="limit"})',
                    "Places for steps": "sum(ff_worker_places_used) / sum(ff_worker_places)",
                    "Active runs": 'max(ff_runs{state="running"}) / max(ff_runs_limit)',
                },
                unit="percentunit",
                top=1,
                limits=(0.6, 0.8),
                width=WIDTH,
            ),
            chart(
                "Steps that ended, each second",
                {"steps": "sum(rate(ff_steps_finished_total[r]))"},
                unit="ops",
            ),
            chart(
                "Size of the database",
                {
                    "now": "sum(max by (table) (ff_db_size_bytes))",
                    "in 14 days": "sum(max by (table) "
                    "(predict_linear(ff_db_size_bytes[6h], 14 * 86400)))",
                },
                unit="bytes",
                help="The free space of the disk isn't known here.",
            ),
            text(
                "What to do about each limit: `docs/architecture/capacity-planning.md`. "
                "More workers can also make things slower."
            ),
        ],
    ),
}


def placed(panels: list[Panel]) -> list[Panel]:
    """From left to right, and into the next line when it is full."""
    x = y = tallest = 0
    for number, one in enumerate(panels, 1):
        if one.pop("_exactly_one", False):
            steps = one["fieldConfig"]["defaults"]["thresholds"]["steps"]
            for step, color in zip(steps, ("red", "green", "red"), strict=True):
                step["color"] = color
        place = one["gridPos"]
        if x + place["w"] > WIDTH:
            x, y, tallest = 0, y + tallest, 0
        place |= {"x": x, "y": y}
        one["id"] = number
        x += place["w"]
        tallest = max(tallest, place["h"])
    return panels


def built() -> dict[str, str]:
    found = {}
    for file, (title, question, panels) in DASHBOARDS.items():
        dashboard = {
            "uid": f"flowforge-{file}",
            "title": title,
            "description": f"{question} {DOCUMENT}",
            "tags": ["flowforge"],
            "schemaVersion": 42,
            "editable": False,
            "refresh": "30s",
            "time": {"from": "now-1h", "to": "now"},
            "links": [
                {
                    "type": "dashboards",
                    "title": "FlowForge",
                    "tags": ["flowforge"],
                    "asDropdown": False,
                    "keepTime": True,
                }
            ],
            "panels": placed(panels),
        }
        found[f"{file}.json"] = json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n"
    return found


if __name__ == "__main__":
    FOLDER.mkdir(exist_ok=True)
    for file, content in built().items():
        (FOLDER / file).write_text(content, encoding="utf-8")
    sys.stdout.write(f"{len(DASHBOARDS)} dashboards\n")
