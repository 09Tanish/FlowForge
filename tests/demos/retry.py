"""Eight demonstrations of retries, deadlines and failed runs: uv run python tests/demos/retry.py

Uses the stack and the options of demonstrate.py, with the switch for format 2 open, and with a node
that calls a service in another container: unreliable.py. That service counts for itself how often
it was called. A to H can be chosen by their letters: retry.py C E
"""

import json
import os
import sys
import time
import urllib.error
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import uuid4

import demonstrate
from demonstrate import ENVIRONMENT, block, call, check, compose, node, submit, timeline, wait

ENVIRONMENT |= {
    "COMPOSE_FILE": f"{os.environ.get('COMPOSE_FILE', 'docker-compose.yml')}"
    ":tests/demos/compose.retries.yml",
    "API_RETRIES_ENABLED": "true",
}
POLICY = {"max_retries": 5, "initial_delay_seconds": 2, "max_delay_seconds": 4, "jitter": "none"}


def ordering(title: str, *, within: int | None = None, **settings: Any) -> dict[str, Any]:
    """A workflow that calls the service once, and then passes its answer on."""
    order = node("order", "call", "Send the order", **settings) | {"type": "demo.call"}
    body = demonstrate.workflow(
        title,
        [order | {"retry": POLICY}, node("done", "pass_through", "Done")],
        ["start -> order", "order -> done"],
    )
    return body | {"schema_version": 2, "limits": {"deadline_seconds": within}}


def seconds_of(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def step(run_id: str) -> dict[str, Any]:
    return dict(call("GET", f"/runs/{run_id}/steps/order"))


def until(run_id: str, state: str, attempt: int = 1) -> dict[str, Any]:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        found = step(run_id)
        if (found["state"], found["attempt"]) == (state, attempt):
            return found
        time.sleep(0.02)
    sys.exit(f"The step of {run_id} was never {state} in attempt {attempt}")


def calls(run_id: str) -> int:
    """How often the service was called for this step. It says so itself."""
    script = "import urllib.request as r; print(r.urlopen('http://127.0.0.1:9000').read().decode())"
    counted = json.loads(compose("exec", "-T", "service", "python", "-c", script))
    return int(counted.get(f"{run_id}/order", 0))


def show(run_id: str) -> list[Any]:
    print(f"\nRun `{run_id}`\n")
    timeline(run_id)
    print("| Attempt | Outcome | Code | Why no other one | Seconds since the last |")
    print("| --- | --- | --- | --- | --- |")
    attempts = step(run_id)["attempts"][::-1]
    before = None
    for one in attempts:
        begun = seconds_of(one["started_at"])
        pause = f"{begun - before:.1f}" if before else "-"
        error = (one["error"] or {}).get("code", "-")
        print(
            f"| {one['attempt']} | {one['outcome']} | {error} | {one['reason'] or '-'} | {pause} |"
        )
        before = seconds_of(one["finished_at"]) if one["finished_at"] else None
    print()
    return [one["outcome"] for one in attempts]


def refused_twice() -> None:
    print("## A. A service refuses twice, and then answers\n")
    definition = ordering("The service is busy", refusals=2)
    block("The step", definition["nodes"][1])
    run_id = submit(definition, {})
    waiting = until(run_id, "waiting")
    block("While it waits", {k: waiting[k] for k in ("state", "attempt", "retries", "retry_at")})
    run = wait(run_id)
    outcomes = show(run_id)
    check("the run succeeded", run["state"] == "succeeded")
    check(
        "two retries, and then the result",
        outcomes == ["retry_scheduled", "retry_scheduled", "succeeded"],
    )
    check("the service was called three times", calls(run_id) == 3)


def service_away() -> None:
    print("## B. The service is away for a while\n")
    compose("stop", "service")
    run_id = submit(ordering("The service is away"), {})
    until(run_id, "waiting", 2)
    compose("up", "-d", "--wait", "service")
    run = wait(run_id)
    outcomes = show(run_id)
    check("the run succeeded without anybody's help", run["state"] == "succeeded")
    check("the last attempt is the one that counts", outcomes[-1] == "succeeded")
    check("the service was called once", calls(run_id) == 1)


def orchestrator_killed() -> None:
    print("## C. The orchestrator is killed during the delay\n")
    run_id = submit(ordering("Nobody watches the clock", refusals=1), {})
    until(run_id, "waiting")
    compose("kill", "orchestrator")
    time.sleep(3)
    check("the retry is due, and still saved", step(run_id)["state"] == "waiting")
    compose("up", "-d", "--no-recreate", "orchestrator")
    run = wait(run_id)
    show(run_id)
    check("the next orchestrator went on", run["state"] == "succeeded")
    check("the service was called twice", calls(run_id) == 2)


def worker_killed() -> None:
    print("## D. The worker is killed during the second attempt\n")
    run_id = submit(ordering("The worker disappears", refusals=1, seconds=1.5), {})
    until(run_id, "running", 2)
    time.sleep(0.5)
    compose("kill", "worker")
    compose("up", "-d", "--no-recreate", "worker")
    run = wait(run_id)
    outcomes = show(run_id)
    check("the run succeeded", run["state"] == "succeeded")
    check("the attempt got lost", outcomes == ["retry_scheduled", "lost", "succeeded"])
    check("which used up no retry", step(run_id)["retries"] == 1)
    print(
        "\nThe service was called three times, because the lost attempt had already called it. "
        "This node says that it may be repeated. One with effects would end here as "
        "`outcome_unknown`.\n"
    )
    check("three calls", calls(run_id) == 3)


def deadline() -> None:
    print("## E. The deadline of a run\n")
    run_id = submit(ordering("Not after five seconds", refusals=9, within=5), {})
    run = wait(run_id)
    show(run_id)
    block("The run", {k: run[k] for k in ("state", "error_code", "deadline_at", "finished_at")})
    late = seconds_of(run["finished_at"]) - seconds_of(run["deadline_at"])
    check(f"it ended {late:.2f} seconds after its deadline", 0 <= late < 1)
    check(
        "because of the deadline",
        (run["state"], run["error_code"]) == ("failed", "deadline_exceeded"),
    )


def cancelled() -> None:
    print("## F. A waiting run is cancelled\n")
    run_id = submit(ordering("Not needed any more", refusals=9), {})
    until(run_id, "waiting")
    call("POST", f"/runs/{run_id}/cancel")
    time.sleep(3)
    show(run_id)
    check("it stays cancelled", call("GET", f"/runs/{run_id}")["state"] == "cancelled")
    check("the service wasn't called again", calls(run_id) == 1)


def switched_off() -> None:
    print("## G. The switch is closed while a run waits\n")
    waiting = submit(ordering("Goes on", refusals=2), {})
    until(waiting, "waiting")
    ENVIRONMENT["API_RETRIES_ENABLED"] = "false"
    compose("up", "-d", "--wait", "api")
    workflow = call("GET", f"/runs/{waiting}")["workflow_id"]
    answers = []
    for path, body in (("/workflows", ordering("New")), (f"/workflows/{workflow}/runs", {})):
        try:
            call("POST", path, body, Idempotency_Key=str(uuid4()))
        except urllib.error.HTTPError as refused:
            answers.append((refused.code, json.load(refused)["error"]["code"]))
    block("A new draft, and a new run", answers)
    check(
        "both are refused",
        answers == [(422, "invalid_format"), (409, "retries_not_enabled")],
    )
    run = wait(waiting)
    show(waiting)
    check("the run that existed went on", run["state"] == "succeeded")
    ENVIRONMENT["API_RETRIES_ENABLED"] = "true"
    compose("up", "-d", "--wait", "api")


def reviewed() -> None:
    print("## H. Three failed runs, and what a person does about them\n")
    busy = ordering("Send orders to the shop", refusals=9)
    busy["nodes"][1]["retry"] = {**POLICY, "max_retries": 2}
    ids = {
        "the service refuses for good": submit(busy, {}),
        "the input is wrong": submit(demonstrate.ORDER, {"number": "A-1004", "total": "a lot"}),
        "the deadline passes": submit(ordering("Order in time", refusals=9, within=3), {}),
    }
    runs = {name: wait(run_id) for name, run_id in ids.items()}
    print("| | Step that failed | Attempts | Code | Why no other attempt | Review |")
    print("| --- | --- | --- | --- | --- | --- |")
    found = {name: call("GET", f"/failures/{run_id}") for name, run_id in ids.items()}
    for name, one in found.items():
        for step in one["failed_steps"] or [None]:
            cells = (
                (step["name"], step["attempts"], step["error"]["code"], step["reason"])
                if step
                else ("None", "-", "-", one["error_code"])
            )
            print("|", *(f"{cell} |" for cell in (name.capitalize(), *cells)), end=" ")
            print(f"{one['review']['status']} |")
    print()
    first = ids["the service refuses for good"]
    attempts = call("GET", f"/runs/{first}/steps/order/attempts")["items"]
    check(
        "all three attempts are kept, newest first",
        [(a["attempt"], a["outcome"]) for a in attempts]
        == [(3, "failed"), (2, "retry_scheduled"), (1, "retry_scheduled")],
    )
    query = "/failures?reason=retries_exhausted&code=rate_limited&review="
    check(
        "the filters find it", first in [f["run_id"] for f in call("GET", f"{query}open")["items"]]
    )
    note = {"status": "investigating", "note": "The shop has a new limit. Asked them to raise it."}
    block("The review that was saved", call("PUT", f"/failures/{first}/review", note))
    check("it isn't open any more", first not in str(call("GET", f"{query}open")))
    check(
        "it is among those that somebody looks at",
        first in str(call("GET", f"{query}investigating")),
    )
    check(
        "no run was changed by it",
        all(call("GET", f"/runs/{run_id}") == runs[name] for name, run_id in ids.items()),
    )


DEMONSTRATIONS: dict[str, Callable[[], None]] = {
    "A": refused_twice,
    "B": service_away,
    "C": orchestrator_killed,
    "D": worker_killed,
    "E": deadline,
    "F": cancelled,
    "G": switched_off,
    "H": reviewed,
}


def main() -> None:
    if "--remove" in sys.argv:
        compose("down", "--volumes")
        sys.exit()
    chosen = [letter for letter in DEMONSTRATIONS if letter in sys.argv[1:]] or [*DEMONSTRATIONS]
    compose("up", "--build", "--wait")
    try:
        print(f"Everything goes through {demonstrate.API}. The lease is 5 seconds.\n")
        for letter in chosen:
            DEMONSTRATIONS[letter]()
            print()
    finally:
        if "--keep" not in sys.argv:
            compose("down", "--volumes")


if __name__ == "__main__":
    main()
