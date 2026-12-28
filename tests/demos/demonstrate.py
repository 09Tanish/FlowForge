"""Six demonstrations of the engine against a real stack: uv run python tests/demos/demonstrate.py

Starts a Compose project of its own, flowforge-demo, with its own ports and volumes. Everything goes
through the public API. The report, in Markdown, goes to standard output. With --keep, the stack
stays, so that you can look at http://localhost:13000. --remove removes it.
"""

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
API = "http://localhost:18100/api/v1"
FINAL = ("succeeded", "failed", "cancelled")
ROLES = ("orchestrator", "worker")  # Together, the engine.
START = {"id": "start", "type": "core.manual_start", "type_version": 1, "name": "Start"}
ENVIRONMENT = {
    **os.environ,
    "API_AUTH_ENABLED": "false",  # The demonstrations are about the engine.
    "COMPOSE_PROJECT_NAME": "flowforge-demo",
    "API_PORT": "18100",
    "WEB_PORT": "13000",
    "POSTGRES_PORT": "15533",
    "REDIS_PORT": "16480",
    "NEXT_PUBLIC_API_URL": "http://localhost:18100",
    "CORS_ORIGINS": "http://localhost:13000",
    "ENGINE_LEASE_SECONDS": "5",
}


def compose(*args: str) -> str:
    command = ["docker", "compose", "--env-file", ".env.example", *args]
    done = subprocess.run(
        command, cwd=ROOT, env=ENVIRONMENT, capture_output=True, text=True, check=False
    )
    if done.returncode:
        sys.exit(f"{' '.join(args)} failed:\n{done.stderr}")
    return done.stdout.strip()


def call(method: str, path: str, body: object = None, **headers: str) -> Any:
    request = urllib.request.Request(  # noqa: S310 - fixed address
        API + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}
        | {name.replace("_", "-"): value for name, value in headers.items()},
    )
    with urllib.request.urlopen(request, timeout=30) as reply:  # noqa: S310
        return json.load(reply)


def pages(path: str) -> list[Any]:
    items, cursor = [], ""
    while True:
        page = call("GET", f"{path}?limit=100{cursor}")
        items += page["items"]
        if page["next_cursor"] is None:
            return items
        cursor = f"&cursor={page['next_cursor']}"


def node(name: str, kind: str, title: str, **settings: Any) -> dict[str, Any]:
    result = {"id": name, "type": f"core.{kind}", "type_version": 1, "name": title}
    return result | ({"settings": settings} if settings else {})


def workflow(name: str, nodes: list[dict[str, Any]], edges: list[str]) -> dict[str, Any]:
    connections = []
    for number, text in enumerate(edges, 1):
        source, target = text.split(" -> ")
        source, _, port = source.partition(":")
        connections.append(
            {"id": f"e{number}", "source": source, "target": target}
            | ({"source_port": port} if port else {})
        )
    return {"name": name, "nodes": [START, *nodes], "edges": connections}


def submit(definition: dict[str, Any], run_input: dict[str, Any]) -> str:
    created = call("POST", "/workflows", definition)
    path = f"/workflows/{created['id']}"
    call("POST", f"{path}/publish", If_Match=f'"{created["revision"]}"')
    return str(
        call("POST", f"{path}/runs", {"input": run_input}, Idempotency_Key=str(uuid4()))["id"]
    )


def wait(run_id: str, *, steps: int = 0) -> dict[str, Any]:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        run = call("GET", f"/runs/{run_id}")
        if run["state"] in FINAL or (steps and run["step_counts"].get("succeeded", 0) >= steps):
            return dict(run)
        time.sleep(0.05)
    sys.exit(f"Run {run_id} did not finish")


def block(title: str, value: object) -> None:
    print(f"{title}:\n\n```json\n{json.dumps(value, indent=2, ensure_ascii=False)}\n```\n")


def check(claim: str, holds: bool) -> None:
    print(f"- {'PASS' if holds else 'FAIL'}: {claim}")
    if not holds:
        sys.exit(f"Not true: {claim}")


def timeline(run_id: str, *, most: int = 40) -> list[Any]:
    events = pages(f"/runs/{run_id}/events")
    print("Timeline:\n\n```text")
    for event in events if len(events) <= most else [*events[:4], None, *events[-4:]]:
        if event is None:
            print(f"... {len(events) - 8} more events ...")
            continue
        about = f"{event['node_id']}, attempt {event['attempt']}" if event["node_id"] else ""
        print(f"{event['occurred_at'][11:23]}  {event['type']:<20} {about}".rstrip())
    print("```\n")
    return events


def report(
    run_id: str, definition: dict[str, Any] | None, output_of: str | None = None
) -> dict[str, Any]:
    """Describe a finished run with what the API says about it."""
    run = dict(call("GET", f"/runs/{run_id}"))
    if definition:
        block("Workflow", definition)
    block("Input", run["input"])
    if output_of:
        step = call("GET", f"/runs/{run_id}/steps/{output_of}")
        block(f"Output of `{output_of}`", json.loads(step["outputs"][0]["text"]))
    print(f"Run `{run_id}` ended as **{run['state']}**: {run['step_counts']}.\n")
    timeline(run_id)
    return run


def states(run_id: str) -> dict[str, str]:
    return {step["node_id"]: step["state"] for step in pages(f"/runs/{run_id}/steps")}


def output(run_id: str, name: str) -> Any:
    return json.loads(call("GET", f"/runs/{run_id}/steps/{name}")["outputs"][0]["text"])


ORDER = workflow(
    "Review large orders",
    [
        node(
            "amount", "map_fields", "Read the amount", fields={"order": "number", "total": "total"}
        ),
        node(
            "is_high",
            "condition",
            "Above 1000?",
            field="total",
            operator="greater_than",
            value=1000,
        ),
        node("high", "map_fields", "Send to review", fields={"review": "order", "total": "total"}),
        node("normal", "map_fields", "Accept", fields={"accepted": "order"}),
        node("join", "merge", "Bring both paths together"),
    ],
    [
        "start -> amount",
        "amount -> is_high",
        "is_high:true -> high",
        "is_high:false -> normal",
        "high -> join",
        "normal -> join",
    ],
)


def chain(name: str, length: int) -> dict[str, Any]:
    names = [f"step_{i:03}" for i in range(1, length + 1)]
    edges = [f"{a} -> {b}" for a, b in zip(["start", *names], names, strict=False)]
    return workflow(name, [node(n, "pass_through", n) for n in names], edges)


def basic() -> None:
    print("## A. Basic transformation\n")
    definition = workflow(
        "Prepare a customer",
        [
            node(
                "map", "map_fields", "Choose fields", fields={"name": "full_name", "city": "town"}
            ),
            node("result", "pass_through", "Result"),
        ],
        ["start -> map", "map -> result"],
    )
    run_id = submit(definition, {"full_name": "Ada", "town": "London", "unused": True})
    wait(run_id)
    report(run_id, definition, "result")
    check("the fields were renamed", output(run_id, "result") == {"name": "Ada", "city": "London"})
    print()


def conditional() -> None:
    print("## B. Conditional order processing\n")
    for number, total, taken, other, expected in (
        ("A-1001", 1250, "high", "normal", [{"review": "A-1001", "total": 1250}]),
        ("A-1002", 80, "normal", "high", [{"accepted": "A-1002"}]),
    ):
        print(f"### Total {total}\n")
        run_id = submit(ORDER, {"number": number, "total": total})
        wait(run_id)
        report(run_id, ORDER if total == 1250 else None, "join")
        found = states(run_id)
        check(f"`{taken}` was executed", found[taken] == "succeeded")
        check(f"`{other}` was skipped", found[other] == "skipped")
        check("the merge has the result of the path", output(run_id, "join") == expected)
        print()


def parallel() -> None:
    print("## C. Parallel branches\n")
    names = ["stock", "price", "delivery"]
    definition = workflow(
        "Ask three departments",
        [
            *(node(n, "constant", n.title(), value={n: i}) for i, n in enumerate(names, 1)),
            node("join", "merge", "Wait for all"),
        ],
        [*(f"start -> {n}" for n in names), *(f"{n} -> join" for n in names)],
    )
    run_id = submit(definition, {})
    wait(run_id)
    report(run_id, definition, "join")
    events = [(e["type"], e["node_id"]) for e in pages(f"/runs/{run_id}/events")]
    merged = events.index(("step_started", "join"))
    check(
        "the merge started after every branch had ended",
        all(events.index(("step_succeeded", n)) < merged for n in names),
    )
    check(
        "the order of the connections decides the order of the list",
        output(run_id, "join") == [{"stock": 1}, {"price": 2}, {"delivery": 3}],
    )
    print()


def failure() -> None:
    print("## D. Failure\n\nThe workflow is the one of B. The total is text instead of a number.\n")
    run_id = submit(ORDER, {"number": "A-1003", "total": "a lot"})
    wait(run_id)
    run = report(run_id, None)
    step = call("GET", f"/runs/{run_id}/steps/is_high")
    block("The failed step", {k: step[k] for k in ("node_id", "state", "attempt", "last_attempt")})
    found = states(run_id)
    check("the run failed", run["state"] == "failed")
    check(
        "nothing after the failed step was executed",
        {found[n] for n in ("high", "normal", "join")} == {"cancelled"},
    )
    check("the reason doesn't contain the data", "a lot" not in json.dumps(step["last_attempt"]))
    print()


def cancellation() -> None:
    print("## E. Cancellation\n\nA chain of 300 steps, cancelled while it runs.\n")
    run_id = submit(chain("Long chain to cancel", 300), {"kept": True})
    wait(run_id, steps=20)
    answer = call("POST", f"/runs/{run_id}/cancel")
    again = call("POST", f"/runs/{run_id}/cancel")
    count = len(pages(f"/runs/{run_id}/events"))
    time.sleep(3)
    run = report(run_id, None)
    check("the first request cancelled it", answer["state"] == "cancelled")
    check("repeating the request changed nothing", again == answer)
    check(
        "nothing happened in the 3 seconds afterwards",
        len(pages(f"/runs/{run_id}/events")) == count,
    )
    check("the finished steps are kept", run["step_counts"]["succeeded"] >= 20)
    print()


def crash() -> None:
    print("## F. Crash recovery\n\nA chain of 300 steps. The engine is ended with SIGKILL.\n")
    run_id = submit(chain("Long chain with a crash", 300), {"kept": True})
    wait(run_id, steps=50)
    compose("kill", "-s", "KILL", *ROLES)
    dead = call("GET", f"/runs/{run_id}")
    time.sleep(2)
    still = call("GET", f"/runs/{run_id}")
    print(f"After the kill: run **{dead['state']}**, steps {dead['step_counts']}.")
    print(f"Two seconds later: steps {still['step_counts']}.\n")
    before = states(run_id)
    started = time.monotonic()
    compose("up", "-d", *ROLES)
    run = wait(run_id)
    print(f"From the restart to the end of the run: {time.monotonic() - started:.1f} seconds.\n")
    report(run_id, None, "step_300")
    events = pages(f"/runs/{run_id}/events")
    lost = [(e["node_id"], e["attempt"]) for e in events if e["type"] == "step_lost"]
    started_twice = {
        e["node_id"] for e in events if e["type"] == "step_started" and e["attempt"] > 1
    }
    print(f"Lost attempts: {lost}. Started again: {sorted(started_twice)}.\n")
    check("nothing happened while the engine was dead", still["step_counts"] == dead["step_counts"])
    check("the run succeeded with all 301 steps", run["step_counts"] == {"succeeded": 301})
    finished = {name for name, state in before.items() if state == "succeeded"}
    check("no finished step was repeated", not finished & started_twice)
    check("the data arrived at the last step", output(run_id, "step_300") == {"kept": True})
    print()


if __name__ == "__main__":
    if "--remove" in sys.argv:
        compose("down", "--volumes")
        sys.exit()
    compose("up", "--build", "--wait")
    try:
        for demonstrate in (basic, conditional, parallel, failure, cancellation, crash):
            demonstrate()
    finally:
        if "--keep" not in sys.argv:
            compose("down", "--volumes")
