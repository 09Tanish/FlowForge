"""Ten demonstrations of recovery runs: uv run python tests/demos/recover.py

Uses the stack and the options of retry.py. The service counts for itself how often each operation
arrived, so it shows what was really done twice. A to J can be chosen by their letters:
recover.py D H
"""

import json
import sys
import time
import urllib.error
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import demonstrate
import retry  # Opens the switch in the environment of the stack, and adds the service.
from demonstrate import block, call, check, compose, node, output, pages, submit, timeline, wait


def service(name: str, title: str, kind: str = "charge", **settings: Any) -> dict[str, Any]:
    """A step that calls the service. "charge" must not be repeated, and "call" may be."""
    return node(name, kind, title, **settings) | {"type": f"demo.{kind}"}


def counted() -> dict[str, int]:
    """How often each operation arrived at the service. It says so itself."""
    script = "import urllib.request as r; print(r.urlopen('http://127.0.0.1:9000').read().decode())"
    return dict(json.loads(compose("exec", "-T", "service", "python", "-c", script)))


def recover(run_id: str, *confirm: str) -> dict[str, Any]:
    return dict(call("POST", f"/runs/{run_id}/recovery", {"confirm": list(confirm)}))


def refusal(action: Callable[[], Any]) -> tuple[int, dict[str, Any]]:
    try:
        action()
    except urllib.error.HTTPError as refused:
        error = json.load(refused)["error"]
        return refused.code, {name: error[name] for name in error if name != "request_id"}
    sys.exit("It should have been refused")


def show(*run_ids: str) -> dict[str, int]:
    """What each run of a chain did, step by step, and how often the service was called for it."""
    letters = {run_id: f"Run {number}" for number, run_id in enumerate(run_ids, 1)}
    for run_id, name in letters.items():
        run = call("GET", f"/runs/{run_id}")
        print(f"{name}: `{run_id}`, **{run['state']}**, {run['step_counts']}\n")
        timeline(run_id)
    arrived = counted()
    steps = [
        {step["node_id"]: step for step in pages(f"/runs/{run_id}/steps")} for run_id in run_ids
    ]
    print("| Step |", *(f"{name} |" for name in letters.values()), "Calls of the service |")
    print("| --- |", *("--- |" for _ in letters), "--- |")
    calls = {name: arrived.get(f"{run_ids[0]}/{name}", 0) for name in steps[0]}
    for name in steps[0]:
        cells = []
        for one in steps:
            step = one[name]
            source = letters.get(step["reused_from_run_id"])
            cells.append(f"{step['state']}, {f'from {source}' if source else step['attempt']}")
        print(f"| {name} |", *(f"{cell} |" for cell in cells), f"{calls[name]} |")
    print("\nThe number after a state is the number of attempts.\n")
    strangers = [name for name in arrived if name.split("/")[0] in run_ids[1:]]
    check("the service only ever saw the identity of the first run", strangers == [])
    return calls


def states(run_id: str) -> dict[str, str]:
    return demonstrate.states(run_id)


def basic() -> None:
    print("## A. Three steps succeeded, and the fourth one failed\n")
    names = ("reserve", "charge", "print")
    definition = demonstrate.workflow(
        "Deliver an order",
        [
            service("reserve", "Reserve the goods"),
            service("charge", "Charge the customer"),
            service("print", "Print the label"),
            service("collect", "Order the courier", refusals=1),
            node("done", "pass_through", "Done"),
        ],
        ["start -> reserve", "reserve -> charge", "charge -> print", "print -> collect",
         "collect -> done"],
    )  # fmt: skip
    block("Workflow", definition)
    first = submit(definition, {"order": "A-2001"})
    before = wait(first)
    block("What a new run would do", call("GET", f"/failures/{first}")["recovery"])
    created = recover(first)
    block("The new run", created)
    second = created["id"]
    run = wait(second)
    calls = show(first, second)
    check("the new run succeeded", run["state"] == "succeeded")
    check("the first three were called once", [calls[name] for name in names] == [1, 1, 1])
    check("the fourth one twice: refused, and then accepted", calls["collect"] == 2)
    check(
        "both runs show the same results",
        all(output(first, name) == output(second, name) for name in names),
    )
    after = call("GET", f"/runs/{first}")
    changed = [name for name in after if after[name] != before[name]]
    check("of the old run, only its link has changed", changed == ["recovered_by_run_id"])


def conditional() -> None:
    print("## B. The chosen path stays\n")
    definition = demonstrate.workflow(
        "Review large orders",
        [
            node("is_high", "condition", "Above 1000?", field="total", operator="greater_than",
                 value=1000),
            service("review", "Ask for a review", refusals=1),
            service("accept", "Accept"),
            node("join", "merge", "Bring both paths together"),
        ],
        ["start -> is_high", "is_high:true -> review", "is_high:false -> accept",
         "review -> join", "accept -> join"],
    )  # fmt: skip
    block("Workflow", definition)
    first = submit(definition, {"total": 4200})
    wait(first)
    second = recover(first)["id"]
    run = wait(second)
    calls = show(first, second)
    check("the new run succeeded", run["state"] == "succeeded")
    check("the other path is still skipped", states(second)["accept"] == "skipped")
    check("the decision was reused", states(second)["is_high"] == "reused")
    check("nobody called the skipped step", calls["accept"] == 0)
    block("Output of `join` in the new run", output(second, "join"))


def parallel() -> None:
    print("## C. Several branches, and one of them failed\n")
    names = ["mail", "stock", "invoice", "statistics"]
    # The others are still in progress when it fails, and may finish.
    branches = [service(n, n.capitalize(), seconds=0 if n == "stock" else 0.5) for n in names]
    branches[1]["settings"]["refusals"] = 1
    definition = demonstrate.workflow(
        "Tell everybody",
        [*branches, node("all", "merge", "All of them")],
        [*(f"start -> {name}" for name in names), *(f"{name} -> all" for name in names)],
    )
    block("Workflow", definition)
    first = submit(definition, {"order": "A-2003"})
    wait(first)
    before = states(first)
    second = recover(first)["id"]
    run = wait(second)
    calls = show(first, second)
    check("the new run succeeded", run["state"] == "succeeded")
    done = [name for name in names if before[name] == "succeeded"]
    check(f"{len(done)} branches had succeeded, and are reused", len(done) == 3)
    check("each was called once", [calls[name] for name in done] == [1] * len(done))
    check("all four results arrived together", len(output(second, "all")) == 4)


def unknown() -> None:
    print("## D. Nobody knows whether the customer was charged\n")
    definition = demonstrate.workflow(
        "Charge a customer",
        [
            service("charge", "Charge the customer", silences=1),
            node("done", "pass_through", "Done"),
        ],
        ["start -> charge", "charge -> done"],
    )
    block("Workflow", definition)
    first = submit(definition, {"customer": "C-7"})
    wait(first)
    print("The service did its work, and hung up before it answered.\n")
    (step,) = call("GET", f"/failures/{first}")["failed_steps"]
    block("What failed", step)
    everything = len(pages("/runs"))
    status, error = refusal(lambda: recover(first))
    block(f"Without a confirmation, HTTP {status}", error)
    check(
        "the answer names the step",
        (status, error["code"], error["nodes"]) == (409, "confirmation_required", ["charge"]),
    )
    status, error = refusal(lambda: recover(first, "charge", "done"))
    check("a name that needs no confirmation is refused, too", status == 422)
    time.sleep(1)
    check("no run was created", len(pages("/runs")) == everything)
    check("and nothing was called", counted()[f"{first}/charge"] == 1)
    second = recover(first, "charge")["id"]
    run = wait(second)
    calls = show(first, second)
    check("with the confirmation, the new run succeeded", run["state"] == "succeeded")
    check("**the customer was charged twice**, as the person has decided", calls["charge"] == 2)
    print(
        "\nBoth calls had the same operation identity. A service that remembers it would have "
        "recognised the second one. FlowForge can't know that.\n"
    )


def simultaneous() -> None:
    print("## E. Twenty requests at the same time\n")
    definition = demonstrate.workflow(
        "Once is enough",
        [service("reserve", "Reserve"), service("send", "Send", refusals=1)],
        ["start -> reserve", "reserve -> send"],
    )
    first = submit(definition, {})
    wait(first)
    with ThreadPoolExecutor(20) as pool:
        ids = set(pool.map(lambda _: recover(first)["id"], range(20)))
    print(f"All 20 answers name `{'`, `'.join(ids)}`.\n")
    check("there is one new run", len(ids) == 1)
    chain = [run["id"] for run in call("GET", f"/runs?chain_of={first}")["items"]]
    check("and the chain has two", chain == [*ids, first])
    run = wait(*ids)
    calls = show(first, *ids)
    check("the new run succeeded", run["state"] == "succeeded")
    check("nothing was done too often", calls == {"start": 0, "reserve": 1, "send": 2})


def chain() -> None:
    print("## F. The first recovery fails as well\n")
    definition = demonstrate.workflow(
        "Three tries",
        [
            service("one", "First"),
            service("two", "Second", refusals=1),
            service("three", "Third", refusals=1),
        ],
        ["start -> one", "one -> two", "two -> three"],
    )
    block("Workflow", definition)
    first = submit(definition, {})
    wait(first)
    second = recover(first)["id"]
    failed = wait(second)
    third = recover(second)["id"]
    run = wait(third)
    calls = show(first, second, third)
    check("the second run failed, the third one succeeded",
          (failed["state"], run["state"]) == ("failed", "succeeded"))  # fmt: skip
    sources = {s["node_id"]: s["reused_from_run_id"] for s in pages(f"/runs/{third}/steps")}
    check(
        "each result comes from the run that produced it",
        sources == {"start": first, "one": first, "two": second, "three": None},
    )
    check("calls: 1, 2 and 2", [calls[n] for n in ("one", "two", "three")] == [1, 2, 2])
    linked = [run["id"] for run in call("GET", f"/runs?chain_of={second}")["items"]]
    check("the chain can be read from any of its runs", linked == [third, second, first])


def cancelled() -> None:
    print("## G. A recovery run is cancelled before anything happens\n")
    definition = demonstrate.workflow(
        "Not today",
        [
            node("urgent", "condition", "Urgent?", field="urgent", operator="equals", value=True),
            service("now", "Do it now", refusals=1),
            service("later", "Do it later"),
        ],
        ["start -> urgent", "urgent:true -> now", "urgent:false -> later"],
    )
    first = submit(definition, {"urgent": True})
    wait(first)
    compose("stop", "orchestrator")  # So that nobody starts it.
    second = recover(first)["id"]
    call("POST", f"/runs/{second}/cancel")
    compose("up", "-d", "--no-recreate", "orchestrator")
    time.sleep(2)
    expected = {"start": "reused", "urgent": "reused", "now": "cancelled", "later": "skipped"}
    check("nothing has a gap", states(second) == expected)
    third = recover(second)["id"]
    run = wait(third)
    calls = show(first, second, third)
    check("the cancelled run could be continued, and that one succeeded",
          run["state"] == "succeeded")  # fmt: skip
    check("the step was called twice in all", (calls["now"], calls["later"]) == (2, 0))


def interrupted() -> None:
    print("## H. Redis and the worker disappear during the recovery\n")
    definition = demonstrate.workflow(
        "Bad weather",
        [
            service("reserve", "Reserve"),
            service("send", "Send", refusals=1),
            service("slow", "Slow, and harmless", "call", seconds=2),
            service("last", "Last"),
        ],
        ["start -> reserve", "reserve -> send", "send -> slow", "slow -> last"],
    )
    first = submit(definition, {})
    wait(first)
    second = recover(first)["id"]
    while states(second)["slow"] != "running":
        time.sleep(0.05)
    compose("kill", "redis", "worker")
    print("Redis and the worker were killed while `slow` was in progress.\n")
    time.sleep(2)
    compose("up", "-d", "--no-recreate", "--wait", "redis", "worker")
    run = wait(second)
    calls = show(first, second)
    check("the new run succeeded", run["state"] == "succeeded")
    check("what was done before stays done", (calls["reserve"], calls["send"]) == (1, 2))
    check("only the lost attempt was repeated", (calls["slow"], calls["last"]) == (2, 1))


def format_1() -> None:
    print("## I. A workflow in format 1\n")
    definition = demonstrate.workflow(
        "As before", [service("send", "Send", refusals=1)], ["start -> send"]
    )
    first = submit(definition, {"order": "A-2009"})
    old = wait(first)
    path = f"/workflows/{old['workflow_id']}/versions/{old['workflow_version']}"
    version = call("GET", path)
    check("the version is in format 1", version["definition"]["schema_version"] == 1)
    second = recover(first)["id"]
    run = wait(second)
    calls = show(first, second)
    check("the new run succeeded", run["state"] == "succeeded")
    check("the version is the same as before", call("GET", path) == version)
    check("the step was called twice", calls["send"] == 2)


def deadline() -> None:
    print("## J. A run that wasn't finished in time\n")
    definition = demonstrate.workflow(
        "Within four seconds",
        [service("quick", "Quick"), service("order", "Order", "call", refusals=3)],
        ["start -> quick", "quick -> order"],
    )
    policy = {"max_retries": 5, "initial_delay_seconds": 3, "max_delay_seconds": 3,
              "multiplier": 1, "jitter": "none"}  # fmt: skip
    definition["nodes"][2]["retry"] = policy
    definition |= {"schema_version": 2, "limits": {"deadline_seconds": 4}}
    block("Workflow", definition)
    first = submit(definition, {})
    old = wait(first)
    second = recover(first)["id"]
    run = wait(second)
    calls = show(first, second)
    for name, one in (("First", old), ("New", run)):
        about = {n: one[n] for n in ("state", "error_code", "started_at", "deadline_at")}
        block(f"{name} run", about | {"finished_at": one["finished_at"]})
    check("the first one ended at its deadline", old["error_code"] == "deadline_exceeded")
    length = [retry.seconds_of(r["deadline_at"]) - retry.seconds_of(r["started_at"])
              for r in (old, run)]  # fmt: skip
    check("the new one had four seconds of its own", all(3.9 < one < 4.1 for one in length))
    check("and succeeded with them", run["state"] == "succeeded")
    check("the quick step was called once", calls["quick"] == 1)


DEMONSTRATIONS: dict[str, Callable[[], None]] = {
    "A": basic,
    "B": conditional,
    "C": parallel,
    "D": unknown,
    "E": simultaneous,
    "F": chain,
    "G": cancelled,
    "H": interrupted,
    "I": format_1,
    "J": deadline,
}

if __name__ == "__main__":
    retry.DEMONSTRATIONS = DEMONSTRATIONS
    retry.main()
