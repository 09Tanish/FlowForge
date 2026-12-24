"""Demonstrates that Redis may fail, repeat and forget: uv run python tests/demos/deliver.py

Uses the stack and the options of demonstrate.py. Only the Redis of that stack is damaged.
"""

import json
import subprocess
import sys
import time
from collections import Counter
from typing import Any

from demonstrate import (
    API,
    ENVIRONMENT,
    ROLES,
    call,
    chain,
    check,
    compose,
    output,
    pages,
    submit,
    wait,
)

STREAM = "flowforge:steps"


def redis(*command: str) -> str:
    return compose("exec", "-T", "redis", "redis-cli", *command)


def progress(run_id: str) -> dict[str, int]:
    return dict(call("GET", f"/runs/{run_id}")["step_counts"])


def starts(run_id: str) -> Counter[str]:
    """How often each step was started, by the saved events."""
    events = pages(f"/runs/{run_id}/events")
    return Counter(event["node_id"] for event in events if event["type"] == "step_started")


def engine_events(since: str) -> Counter[str]:
    """The entries of the engine's log about messages, counted."""
    lines = compose("logs", "--no-log-prefix", "--since", since, *ROLES).splitlines()
    entries = [json.loads(line) for line in lines if line.startswith("{")]
    return Counter(
        f"{entry['event']} {entry.get('reason', '')}".strip()
        for entry in entries
        if "event" in entry
    )


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def show(events: Counter[str]) -> None:
    print("What the engine logged:\n\n| Event | Times |\n| --- | --- |")
    for event, number in sorted(events.items()):
        print(f"| {event} | {number} |")
    print()


def finished(run_id: str, steps: int, repeated: int = 0) -> None:
    run: dict[str, Any] = wait(run_id)
    counts = starts(run_id)
    print(f"Run `{run_id}` ended as **{run['state']}**: {run['step_counts']}.\n")
    check(f"the run succeeded with all {steps} steps", run["step_counts"] == {"succeeded": steps})
    check("the data arrived at the last step", output(run_id, f"step_{steps - 1:03}") == {"n": 1})
    more = {name: number for name, number in counts.items() if number > 1}
    allowed = "no step was" if not repeated else f"at most {repeated} step was"
    check(f"{allowed} started again", len(more) <= repeated)


def duplicates() -> None:
    print("## A. The same messages again and again\n")
    print("While a chain of 200 steps runs, 500 copies of old messages are added to the stream.\n")
    since = now()
    run_id = submit(chain("Duplicated messages", 200), {"n": 1})
    wait(run_id, steps=20)
    script = (
        "for i = 1, 500 do redis.call('XADD', KEYS[1], '*', 'v', '1', 'run_id', ARGV[1], "
        "'node_id', string.format('step_%03d', i % 15 + 1), 'attempt', '1') end return 500"
    )
    redis("EVAL", script, "1", STREAM, run_id)
    finished(run_id, 201)
    while int(redis("XLEN", STREAM)):
        time.sleep(0.1)
    events = engine_events(since)
    check("every copy was refused", events["claim_refused duplicate"] >= 500)
    check("the stream is empty again", redis("XLEN", STREAM) == "0")
    print()
    show(events)


def loss() -> None:
    print("## B. Redis loses everything\n")
    print("A chain of 300 steps. Redis is emptied five times, then removed with its volume.\n")
    since = now()
    run_id = submit(chain("Redis loses everything", 300), {"n": 1})
    for steps in range(20, 120, 20):
        wait(run_id, steps=steps)
        redis("FLUSHALL")
    print(f"After emptying it five times: {progress(run_id)}.")
    compose("rm", "--stop", "--force", "redis")
    volume = f"{ENVIRONMENT['COMPOSE_PROJECT_NAME']}_redis-data"
    subprocess.run(["docker", "volume", "rm", volume], capture_output=True, check=True)
    before = progress(run_id)
    time.sleep(3)
    after = progress(run_id)
    print(f"Without Redis: {before}. Three seconds later: {after}.")
    started = time.monotonic()
    compose("up", "--wait", "redis")
    moved = after["succeeded"]
    while progress(run_id)["succeeded"] == moved:
        time.sleep(0.02)
    print(f"From starting a new Redis to the next result: {time.monotonic() - started:.1f} s.\n")
    check("without Redis one step is ready and waits", after.get("ready") == 1)
    check("nothing that was finished got lost", after["succeeded"] >= before["succeeded"] >= 100)
    print()
    finished(run_id, 301)
    print()
    show(engine_events(since))


def both() -> None:
    print("## C. The engine is killed and Redis is emptied at the same time\n")
    since = now()
    run_id = submit(chain("Engine and Redis at once", 300), {"n": 1})
    wait(run_id, steps=50)
    compose("kill", "-s", "KILL", *ROLES)
    redis("FLUSHALL")
    print(f"After that: {progress(run_id)}.")
    started = time.monotonic()
    compose("up", "-d", *ROLES)
    wait(run_id)
    print(f"From the restart to the end of the run: {time.monotonic() - started:.1f} s.\n")
    finished(run_id, 301, repeated=1)
    print()
    show(engine_events(since))


if __name__ == "__main__":
    if "--remove" in sys.argv:
        compose("down", "--volumes")
        sys.exit()
    compose("up", "--build", "--wait")
    try:
        print(f"Everything goes through {API} and the Redis of this stack.\n")
        for demonstrate in (duplicates, loss, both):
            demonstrate()
    finally:
        if "--keep" not in sys.argv:
            compose("down", "--volumes")
