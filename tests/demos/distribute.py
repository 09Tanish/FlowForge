"""Ten demonstrations of several workers: uv run python tests/demos/distribute.py

Every orchestrator and worker is a container of its own. Uses the stack and the options of
demonstrate.py, but with nodes that take 0.2 seconds: slow_worker.py. A to J can be chosen by their
letters: distribute.py C J
"""

import os
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

import demonstrate
from demonstrate import (
    ENVIRONMENT,
    block,
    call,
    chain,
    check,
    compose,
    node,
    pages,
    submit,
    wait,
    workflow,
)

ENVIRONMENT |= {
    "COMPOSE_FILE": f"{os.environ.get('COMPOSE_FILE', 'docker-compose.yml')}"
    ":tests/demos/compose.slow.yml",
    "ENGINE_HEARTBEAT_SECONDS": "1",
    "HANDLER_SECONDS": "0.2",
}


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def query(sql: str) -> list[list[str]]:
    lines = compose("exec", "-T", "postgres", "psql", "-U", "flowforge", "-tAc", sql).splitlines()
    return [line.split("|") for line in lines]


def scale(number: int) -> None:
    compose("up", "-d", "--no-recreate", "--scale", f"worker={number}", "worker")

    def is_ready() -> bool:
        return bool(operations()["workers"]["healthy"] == number)

    until(is_ready)


def until(condition: Callable[[], bool], seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            sys.exit(f"{condition.__name__} did not become true")
        time.sleep(0.05)


def operations() -> dict[str, Any]:
    return dict(call("GET", "/operations"))


def online() -> dict[str, str]:
    """The name of each worker, which is the ID of its container, and the ID of its process."""
    workers = operations()["worker_list"]
    return {w["name"]: w["id"] for w in workers if w["state"] != "offline"}


class Record:
    """What happened from outside, with the seconds since the start."""

    def __init__(self) -> None:
        self._begun = time.monotonic()
        self._entries: list[str] = []

    @property
    def seconds(self) -> float:
        return time.monotonic() - self._begun

    def note(self, text: str) -> None:
        self._entries.append(f"{self.seconds:6.1f} s  {text}")

    def show(self) -> None:
        print("Timeline:\n\n```text")
        print("\n".join(self._entries))
        print("```\n")


def fan_out(name: str, width: int) -> dict[str, Any]:
    names = [f"step_{i:03}" for i in range(1, width + 1)]
    return workflow(
        name,
        [*(node(n, "pass_through", n) for n in names), node("join", "merge", "Wait for all")],
        [*(f"start -> {n}" for n in names), *(f"{n} -> join" for n in names)],
    )


def progress(run_id: str) -> dict[str, int]:
    return dict(call("GET", f"/runs/{run_id}")["step_counts"])


def show_workers(names: dict[str, str]) -> None:
    print("Workers: " + ", ".join(f"`{name}` ({id_[:8]})" for name, id_ in names.items()) + "\n")


def shares(*run_ids: str) -> Counter[str]:
    """How many attempts of these runs each worker has completed."""
    chosen = ", ".join(f"'{run_id}'" for run_id in run_ids)
    rows = query(
        "SELECT coalesce(name, 'forgotten'), count(*) FROM step_attempts LEFT JOIN workers "  # noqa: S608
        f"ON id = lease_owner WHERE run_id IN ({chosen}) AND outcome = 'succeeded' GROUP BY 1"
    )
    return Counter({name: int(number) for name, number in rows})


def show_shares(counted: Counter[str]) -> None:
    print("| Worker | Completed steps |\n| --- | --- |")
    for name, number in sorted(counted.items()):
        print(f"| {name} | {number} |")
    print()


def verify(run_ids: list[str], steps: int, *, state: str = "succeeded") -> Counter[str]:
    """Check what must hold after every run, and return how its attempts ended."""
    outcomes: Counter[str] = Counter()
    ordered = True
    for run_id in run_ids:
        run = wait(run_id)
        if run["state"] != state:
            check(f"run `{run_id}` ended as {state}", False)
        version = call("GET", f"/workflows/{run['workflow_id']}/versions/{run['workflow_version']}")
        sources: dict[str, set[str]] = {}
        for edge in version["definition"]["edges"]:
            sources.setdefault(edge["target"], set()).add(edge["source"])
        done: set[str] = set()
        for event in pages(f"/runs/{run_id}/events"):
            if event["type"] == "step_started":
                ordered &= sources.get(event["node_id"], set()) <= done
                ordered &= event["node_id"] not in done
            elif event["type"] == "step_succeeded":
                done.add(event["node_id"])
        rows = query(
            "SELECT coalesce(outcome, 'open'), count(*), count(DISTINCT node_id) "  # noqa: S608
            f"FROM step_attempts WHERE run_id = '{run_id}' GROUP BY 1"
        )
        for outcome, attempts, nodes in rows:
            outcomes[outcome] += int(attempts)
            if outcome == "succeeded" and attempts != nodes:
                check(f"every step of `{run_id}` has one result", False)
    number = f"the run ended as {state}"
    check(number if len(run_ids) == 1 else f"all {len(run_ids)} runs ended as {state}", True)
    if state == "succeeded":
        check(f"all {steps} steps have exactly one result", outcomes["succeeded"] == steps)
    check("no step started before those that it depends on, or after it had a result", ordered)
    check("no attempt is left open", not outcomes["open"])
    print(f"\nAttempts: {dict(outcomes)}.\n")
    return outcomes


def one_run() -> None:
    print("## A. One workflow on four workers\n")
    scale(4)
    names = online()
    show_workers(names)
    definition = fan_out("Eighty at once", 80)
    print("80 steps of 0.2 seconds that all follow the start, and one that waits for all.\n")
    block("The first two of its nodes and connections", shortened(definition))
    record = Record()
    run_id = submit(definition, {"n": 1})
    record.note(f"run {run_id} submitted")
    wait(run_id)
    record.note(f"ended, {progress(run_id)}")
    record.show()
    counted = shares(run_id)
    show_shares(counted)
    outcomes = verify([run_id], 82)
    check("every worker took part", counted.keys() == names.keys())
    check("no attempt was lost", not outcomes["lost"])
    print()


def shortened(definition: dict[str, Any]) -> dict[str, Any]:
    return definition | {
        "nodes": [*definition["nodes"][:2], "..."],
        "edges": [*definition["edges"][:2], "..."],
    }


def many_runs() -> None:
    print("## B. Many workflows at the same time\n")
    scale(4)
    show_workers(online())
    print("Four chains of 5 steps, four with 10 steps at once and four with 3 steps at once.\n")
    record = Record()
    bodies = [chain("Five in a row", 5), fan_out("Ten at once", 10), fan_out("Three at once", 3)]
    run_ids = [submit(body, {"n": 1}) for _ in range(4) for body in bodies]
    record.note("12 runs submitted")
    most = 0
    while any(call("GET", f"/runs/{run_id}")["state"] != "succeeded" for run_id in run_ids):
        most = max(most, operations()["runs"]["running"])
    record.note(f"all ended, up to {most} were in progress at the same time")
    record.show()
    print("Runs: " + ", ".join(f"`{run_id}`" for run_id in run_ids) + "\n")
    show_shares(shares(*run_ids))
    outcomes = verify(run_ids, 4 * (6 + 12 + 5))
    check("several runs were in progress at the same time", most >= 4)
    check("no attempt was lost", not outcomes["lost"])
    print()


def kill_worker() -> None:
    print("## C. A worker is killed while it executes steps\n")
    scale(4)
    names = online()
    show_workers(names)
    print("80 steps at once. The lease is 5 seconds.\n")
    record = Record()
    run_id = submit(fan_out("A worker dies", 80), {"n": 1})
    record.note(f"run {run_id} submitted")
    wait(run_id, steps=20)
    victim = next(iter(names))
    docker("kill", "--signal", "KILL", victim)
    record.note(f"{victim} ended with SIGKILL, {progress(run_id)}")

    def is_shown() -> bool:
        return any(w["name"] == victim and w["ended"] == "silent" for w in shown())

    until(is_shown)
    record.note(f"the registry shows {victim} as offline")

    def is_recovered() -> bool:
        return any(e["type"] == "step_lost" for e in pages(f"/runs/{run_id}/events"))

    until(is_recovered)
    record.note("the leases of its steps ended, so they are ready again")
    wait(run_id)
    record.note(f"ended, {progress(run_id)}")
    record.show()
    show_shares(shares(run_id))
    outcomes = verify([run_id], 82)
    check("only steps of the killed worker were lost", owners_of_lost(run_id) == {names[victim]})
    check("no more than its four places", 1 <= outcomes["lost"] <= 4)
    print()


def shown() -> list[dict[str, Any]]:
    return list(operations()["worker_list"])


def owners_of_lost(run_id: str) -> set[str]:
    sql = "SELECT DISTINCT lease_owner FROM step_attempts WHERE outcome = 'lost' AND run_id = "
    return {row[0] for row in query(f"{sql}'{run_id}'")}


def add_workers() -> None:
    print("## D. More workers during the work\n")
    scale(1)
    show_workers(online())
    record = Record()
    run_ids = [submit(fan_out(f"Growing {n}", 60), {"n": 1}) for n in range(1, 5)]
    record.note("4 runs of 60 steps at once submitted, with 1 worker")

    def done() -> int:
        return sum(progress(run_id).get("succeeded", 0) for run_id in run_ids)

    def speed(seconds: float) -> float:
        before, begun = done(), time.monotonic()
        time.sleep(seconds)
        return (done() - before) / (time.monotonic() - begun)

    until(lambda: done() > 4)
    alone = speed(2)
    record.note(f"{alone:.0f} steps per second")
    scale(4)
    record.note("4 workers are ready")
    together = speed(1.5)
    record.note(f"{together:.0f} steps per second")
    for run_id in run_ids:
        wait(run_id)
    record.note("all ended")
    record.show()
    show_shares(shares(*run_ids))
    outcomes = verify(run_ids, 4 * 62)
    check("four workers were at least twice as fast as one", together > 2 * alone)
    check("no attempt was lost", not outcomes["lost"])
    print()


def remove_workers() -> None:
    print("## E. Fewer workers during the work\n")
    scale(4)
    names = online()
    show_workers(names)
    record = Record()
    run_ids = [submit(fan_out(f"Shrinking {n}", 60), {"n": 1}) for n in range(1, 4)]
    record.note("3 runs of 60 steps at once submitted, with 4 workers")
    wait(run_ids[0], steps=10)
    scale(2)
    left = online()
    gone = names.keys() - left.keys()
    record.note(f"{' and '.join(sorted(gone))} stopped, as with every normal stop")
    for run_id in run_ids:
        wait(run_id)
    record.note("all ended")
    record.show()
    counted = shares(*run_ids)
    show_shares(counted)
    outcomes = verify(run_ids, 3 * 62)
    ends = {w["name"]: w["ended"] for w in shown() if w["name"] in gone}
    check("both said goodbye", ends == dict.fromkeys(gone, "stopped"))
    check("they had completed steps, and none was lost", not outcomes["lost"])
    check("those steps are part of the result", all(counted[name] for name in gone))
    print()


def lose_redis() -> None:
    print("## F. Redis loses everything while four workers execute\n")
    scale(4)
    show_workers(online())
    record = Record()
    run_ids = [submit(fan_out("Many at once", 80), {"n": 1}), submit(chain("A row", 20), {"n": 1})]
    record.note(f"runs {' and '.join(run_ids)} submitted")
    for steps in (10, 30, 50):
        wait(run_ids[0], steps=steps)
        compose("exec", "-T", "redis", "redis-cli", "FLUSHALL")
        record.note(f"Redis emptied, {progress(run_ids[0])}")
    compose("kill", "-s", "KILL", "redis")
    record.note("Redis killed")
    time.sleep(2)
    compose("up", "--wait", "redis")
    record.note(f"Redis is back, {progress(run_ids[0])}")
    for run_id in run_ids:
        wait(run_id)
    record.note("both ended")
    record.show()
    show_shares(shares(*run_ids))
    outcomes = verify(run_ids, 82 + 21)
    check("no attempt was lost, because claims and results don't need Redis", not outcomes["lost"])
    print()


def lose_postgres() -> None:
    print("## G. PostgreSQL is away for a while\n")
    scale(4)
    names = online()
    show_workers(names)
    record = Record()
    run_ids = [submit(fan_out("Many at once", 80), {"n": 1}), submit(chain("A row", 20), {"n": 1})]
    record.note(f"runs {' and '.join(run_ids)} submitted")
    wait(run_ids[0], steps=20)
    before = accepted(run_ids)
    compose("stop", "postgres")
    record.note("PostgreSQL stopped")
    time.sleep(3)
    compose("up", "--wait", "postgres")
    record.note(f"PostgreSQL is back, {progress(run_ids[0])}")
    for run_id in run_ids:
        wait(run_id)
    record.note("both ended")
    record.show()
    show_shares(shares(*run_ids))
    outcomes = verify(run_ids, 82 + 21)
    check("every result from before is unchanged", before <= accepted(run_ids))
    check("no more was lost than what was in progress", outcomes["lost"] <= 16)
    check("the same processes continue", online() == names)
    print()


def accepted(run_ids: list[str]) -> set[tuple[str, ...]]:
    chosen = ", ".join(f"'{run_id}'" for run_id in run_ids)
    rows = query(
        "SELECT run_id, node_id, attempt, finished_at FROM step_attempts "  # noqa: S608
        f"WHERE outcome = 'succeeded' AND run_id IN ({chosen})"
    )
    return {tuple(row) for row in rows}


def restart_orchestrator() -> None:
    print("## H. The orchestrator restarts while the workers continue\n")
    scale(4)
    names = online()
    show_workers(names)
    record = Record()
    run_ids = [submit(fan_out("Many at once", 80), {"n": 1}), submit(chain("A row", 20), {"n": 1})]
    record.note(f"runs {' and '.join(run_ids)} submitted")
    wait(run_ids[0], steps=20)
    compose("kill", "-s", "KILL", "orchestrator")
    at_the_end = progress(run_ids[0])["succeeded"]
    record.note(f"orchestrator ended with SIGKILL, {at_the_end} steps of the first run are done")
    time.sleep(2)
    without = progress(run_ids[0])["succeeded"]
    active = operations()["orchestrator_active"]
    record.note(f"without an orchestrator: {without} steps")
    late = submit(chain("Submitted meanwhile", 2), {"n": 1})
    compose("up", "-d", "--no-recreate", "orchestrator")
    until(lambda: bool(operations()["orchestrator_active"]))
    record.note("another orchestrator is active")
    for run_id in (*run_ids, late):
        wait(run_id)
    record.note("all ended")
    record.show()
    show_shares(shares(*run_ids, late))
    outcomes = verify([*run_ids, late], 82 + 21 + 3)
    check("the API showed that there was none", active is False)
    check("the workers completed what had been sent", without > at_the_end)
    check("no attempt was lost", not outcomes["lost"])
    check("the same workers continue", online() == names)
    print()


def cancel() -> None:
    print("## I. Cancellation while four workers execute\n")
    scale(4)
    show_workers(online())
    record = Record()
    run_id, other = (
        submit(fan_out("Cancelled", 200), {"n": 1}),
        submit(chain("Other", 10), {"n": 1}),
    )
    record.note(f"runs {run_id} and {other} submitted")
    wait(run_id, steps=40)
    leases = operations()["steps"]["active_leases"]
    answer = call("POST", f"/runs/{run_id}/cancel")
    record.note(f"the first one cancelled while {leases} steps were in progress")
    after = len(pages(f"/runs/{run_id}/events"))
    wait(other)
    time.sleep(1)
    record.note("the other one ended")
    record.show()
    print(f"The cancelled run: {progress(run_id)}.\n")
    outcomes = verify([run_id], 0, state="cancelled")
    check("the answer was final", answer["state"] == "cancelled")
    check("nothing happened to the run afterwards", len(pages(f"/runs/{run_id}/events")) == after)
    check("steps in progress were given up", 1 <= outcomes["cancelled"] <= 16)
    check("the other run was not affected", progress(other) == {"succeeded": 11})
    print()


def be_fair() -> None:
    print("## J. One large workflow and many small ones\n")
    scale(4)
    show_workers(online())
    print("The large one has 2000 steps at once. Then 10 chains of 3 steps come one by one.\n")
    record = Record()
    large = submit(fan_out("Large", 2000), {"n": 1})
    record.note(f"run {large} submitted")
    wait(large, steps=20)
    waited = []
    small = []
    for _ in range(10):
        begun = time.monotonic()
        small.append(submit(chain("Small", 3), {"n": 1}))
        wait(small[-1])
        waited.append(time.monotonic() - begun)
    still = progress(large)
    record.note(f"10 small runs ended one after another, the large one: {still}")
    wait(large)
    record.note("the large one ended")
    record.show()
    print("Seconds from submitting to the end: " + ", ".join(f"{s:.1f}" for s in waited) + "\n")
    show_shares(shares(large, *small))
    outcomes = verify([large, *small], 2002 + 10 * 4)
    check("the large run still had hundreds of steps to do", still.get("ready", 0) >= 500)
    check("each small run took less than 5 seconds, of which 0.6 are its nodes", max(waited) < 5)
    check("no attempt was lost", not outcomes["lost"])
    print()


DEMONSTRATIONS = {
    "A": one_run,
    "B": many_runs,
    "C": kill_worker,
    "D": add_workers,
    "E": remove_workers,
    "F": lose_redis,
    "G": lose_postgres,
    "H": restart_orchestrator,
    "I": cancel,
    "J": be_fair,
}

if __name__ == "__main__":
    if "--remove" in sys.argv:
        compose("down", "--volumes")
        sys.exit()
    chosen = [letter for letter in DEMONSTRATIONS if letter in sys.argv[1:]] or [*DEMONSTRATIONS]
    compose("up", "--build", "--wait")
    try:
        print(f"Everything goes through {demonstrate.API}. The lease is 5 seconds.\n")
        for letter in chosen:
            DEMONSTRATIONS[letter]()
    finally:
        if "--keep" not in sys.argv:
            compose("down", "--volumes")
