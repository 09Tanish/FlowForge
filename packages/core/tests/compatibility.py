"""Compares the rules of today with the accepted ones from before Phase 2C.1, on format 1.

The accepted core comes from the Git history, so it can't change together with today's. Both get
the same random workflows, events and saved states, and have to give the same answers. In pytest
this happens a few hundred times. For a long run, with a seed that makes it repeatable:

    uv run python packages/core/tests/compatibility.py --workflows 100000 --seed 1
"""

import argparse
import copy
import importlib
import json
import random
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import fields, is_dataclass
from functools import cache, partial
from pathlib import Path
from types import ModuleType
from typing import Any

from core_helpers import TYPES
from simulation import random_document

ROOT = Path(__file__).parents[3]
ACCEPTED = "b97ec502eb91cfd04a2555767a395f0d32b3db45"  # main when Phase 2C.1 began.
SOURCE = "packages/core/flowforge_core"
MODULES = ("builtin", "contracts", "definition", "json_values", "planning", "serialization")
STATES = ("pending", "ready", "running", "succeeded", "failed", "skipped", "cancelled")
EXAMPLES = sorted((ROOT / "docs" / "architecture" / "examples").glob("*.json"))
STRANGE: tuple[Any, ...] = (
    None,
    "",
    "main",
    "a b",
    "x" * 70,
    0,
    -1,
    1,
    2,
    1.0,
    1.5,
    True,
    [],
    {},
    [1],
    {"a": None},
)


def accepted_file(path: str) -> str:
    command = ["git", "-C", str(ROOT), "show", f"{ACCEPTED}:{path}"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError("The accepted commit is missing. Run: git fetch --unshallow origin")
    return result.stdout


class Core:
    """The modules of one release of the core, and the same types of nodes for each."""

    def __init__(self, package: str) -> None:
        self.package = package
        self.modules = {name: importlib.import_module(f"{package}.{name}") for name in MODULES}
        self.modules["validation"] = importlib.import_module(f"{package}.validation")
        self.planning = self.modules["planning"]
        contracts = self.modules["contracts"]
        self.types = contracts.NodeRegistry(
            contracts.NodeType(
                kind.name,
                kind.version,
                kind.title,
                kind.settings,
                inputs=_ports(contracts, "InputPort", kind.inputs),
                outputs=_ports(contracts, "OutputPort", kind.outputs),
            )
            for name in TYPES.names
            for kind in TYPES.versions(name).values()
        )
        self.builtin_types = self.modules["builtin"].BUILTIN_TYPES

    def state(self, run: str, steps: Mapping[str, tuple[str, int, frozenset[str]]]) -> Any:
        states = importlib.import_module(f"{self.package}.states")
        saved = {
            node: self.planning.Step(states.StepState(state), attempt, outputs)
            for node, (state, attempt, outputs) in steps.items()
        }
        return self.planning.Execution(states.RunState(run), saved)

    def read(self, document: object) -> Any:
        """As the API and the engine read format 1."""
        model = self.modules["definition"].WorkflowDefinition
        return self.modules["json_values"].parse_strictly(model, document)


def _ports(contracts: ModuleType, name: str, ports: Any) -> tuple[Any, ...]:
    def convert(port: Any) -> Any:
        values = {field.name: getattr(port, field.name) for field in fields(port)}
        return getattr(contracts, name)(
            **values | {"data_type": contracts.DataType(port.data_type.value)}
        )

    return tuple(map(convert, ports))


@cache
def both() -> tuple[Core, Core]:
    """The accepted core, under another name, and today's."""
    listed = ["git", "-C", str(ROOT), "ls-tree", "--name-only", ACCEPTED, f"{SOURCE}/"]
    names = subprocess.run(listed, capture_output=True, text=True, check=False).stdout.split()
    if not names:
        accepted_file(SOURCE)  # Explains what is missing.
    with tempfile.TemporaryDirectory() as folder:
        package = Path(folder) / "accepted_core"
        package.mkdir()
        for name in names:
            text = accepted_file(name).replace("flowforge_core", "accepted_core")
            (package / Path(name).name).write_text(text, encoding="utf-8")
        sys.path.insert(0, folder)
        try:
            return Core("accepted_core"), Core("flowforge_core")
        finally:
            sys.path.remove(folder)


def plain(value: Any) -> Any:
    """Make results of both releases comparable. Everything that they have in common counts."""
    if isinstance(value, str | int | float | None):
        return str(value) if isinstance(value, str) else value
    if is_dataclass(value):
        found = {field.name: plain(getattr(value, field.name)) for field in fields(value)}
        if type(value).__name__ == "Step":
            assert not found.pop("retries", 0), "format 1 has no retries"
        return type(value).__name__, found
    if isinstance(value, Mapping):
        return {plain(key): plain(entry) for key, entry in value.items()}
    if isinstance(value, frozenset | set):
        return sorted(map(plain, value))
    if isinstance(value, tuple | list):
        return [plain(entry) for entry in value]
    return plain(value.model_dump())


class Comparison:
    def __init__(self, rng: random.Random, stats: Counter[str]) -> None:
        self.rng, self.stats = rng, stats
        self.cores = both()

    def same(self, what: str, ask: Callable[[Core], Any]) -> list[Any] | None:
        """Ask both, and return their answers, or None if both refused in the same way."""
        answers: list[Any] = []
        comparable: list[tuple[Any, ...]] = []
        for core in self.cores:
            try:
                answer = ask(core)
            except Exception as error:
                code, node = getattr(error, "code", None), getattr(error, "node", None)
                comparable.append(("refused", type(error).__name__, str(code), str(error), node))
            else:
                answers.append(answer)
                comparable.append(("answered", plain(answer)))
        assert comparable[0] == comparable[1], f"{what} is different"
        kind = comparable[0][0]
        if kind == "refused" and comparable[0][2] != "None":
            kind = comparable[0][2]
        self.stats[f"{what}: {kind}"] += 1
        return answers or None

    def workflow(self) -> None:
        document, is_builtin = random_document(self.rng, schema_version=1), False
        if self.rng.random() < 0.1:
            document = json.loads(self.rng.choice(EXAMPLES).read_text(encoding="utf-8"))
            is_builtin = True
        for _ in range(self.rng.choice((0, 0, 0, 1, 1, 2))):
            spoil(self.rng, document)

        def types(core: Core) -> Any:
            return core.builtin_types if is_builtin else core.types

        self.same(
            "validation", lambda c: c.modules["validation"].validate_document(document, types(c))
        )
        text = json.dumps(document)
        if self.rng.random() < 0.1:
            text = text[: self.rng.randrange(len(text))]
        self.same(
            "validation of text", lambda c: c.modules["validation"].validate_text(text, types(c))
        )
        definitions = self.same("reading", lambda c: c.read(document))
        if not definitions:
            return
        ways = dict(zip(self.cores, definitions, strict=True))
        self.same("text", lambda c: c.modules["serialization"].to_json(ways[c]))
        plans = self.same("graph", lambda c: _outline(c.planning.plan_execution(ways[c], types(c))))
        if not plans:
            return
        self.run({c: c.planning.plan_execution(ways[c], types(c)) for c in self.cores})

    def run(self, plans: dict[Core, Any]) -> None:
        """The same events for both, also impossible ones, and questions about each state."""
        states = {core: core.planning.initial_execution(plan) for core, plan in plans.items()}
        for _ in range(self.rng.randint(1, 40)):
            old = states[self.cores[0]]
            kind, *arguments = self.random_event(old, plans[self.cores[0]])

            decisions = self.same("event", partial(self.send, plans, states, kind, arguments))
            if decisions:
                states = {c: found[0].execution for c, found in zip(states, decisions, strict=True)}
            self.about(plans, states)
        self.about(plans, self.contradictory(plans))

    def send(
        self,
        plans: dict[Core, Any],
        states: dict[Core, Any],
        kind: str,
        arguments: list[Any],
        core: Core,
    ) -> Any:
        event = getattr(core.planning, kind)(*arguments)
        decision = core.planning.apply_event(plans[core], states[core], event)
        return decision, decision.ready

    def about(self, plans: dict[Core, Any], states: dict[Core, Any]) -> None:
        self.same("check of a saved state", lambda c: c.planning.recover(plans[c], states[c]))
        self.same("cancellation", lambda c: c.planning.cancel(states[c]))
        node = self.rng.choice(plans[self.cores[0]].order)
        self.same("inputs", lambda c: c.planning.active_inputs(plans[c], states[c], node))

        def progress(core: Core) -> Any:
            found = plain(core.planning.summarize(plans[core], states[core]))
            return found[1] | {"steps": {name: found[1]["steps"][name] for name in STATES}}

        self.same("progress", progress)

    def random_event(self, execution: Any, plan: Any) -> tuple[Any, ...]:
        if execution.run == "pending" and self.rng.random() < 0.8:
            return ("StartRun",)
        node = self.rng.choice(plan.order)
        # Mostly something about a step that is ready or running, so that the run goes on.
        busy = [n for n, step in execution.steps.items() if step.state in ("ready", "running")]
        likely = self.rng.random() < 0.8
        if busy and likely:
            node = self.rng.choice(busy)
        attempt = execution.steps[node].attempt
        outputs = [port.name for port in plan.contracts[node].outputs]
        used = frozenset(self.rng.sample(outputs, self.rng.randint(0, len(outputs))))
        if likely and execution.steps[node].state == "ready":
            return "StepStarted", node, attempt + 1
        roll = self.rng.random()
        if not likely:
            attempt += self.rng.randint(-1, 2)
            node = "nobody" if self.rng.random() < 0.05 else node
            used |= {"unknown"} if self.rng.random() < 0.1 else frozenset()
            if roll < 0.1:
                return self.rng.choice((("CancelRun",), ("StartRun",)))
            if roll < 0.3:
                return "StepStarted", node, attempt
        if roll < 0.7:
            return "StepSucceeded", node, attempt, used
        return ("StepFailed" if roll < 0.75 else "StepLost"), node, attempt

    def contradictory(self, plans: dict[Core, Any]) -> dict[Core, Any]:
        """A saved state that is mostly impossible."""
        plan = plans[self.cores[0]]
        few = self.rng.sample(STATES, self.rng.randint(1, 4))
        steps = {}
        for node in plan.order:
            outputs = [port.name for port in plan.contracts[node].outputs]
            state = self.rng.choice(few)
            has_outputs = state == "succeeded" or self.rng.random() < 0.05
            used = self.rng.sample(outputs, self.rng.randint(0, len(outputs)) if has_outputs else 0)
            started = state in ("running", "succeeded", "failed") and self.rng.random() < 0.95
            steps[node] = (state, int(started), frozenset(used))
        run = self.rng.choice(("pending", "running", "running", "succeeded", "failed", "cancelled"))
        return {core: core.state(run, steps) for core in self.cores}


def _outline(plan: Any) -> dict[str, Any]:
    """Everything in a plan, except what is new in it."""
    names = ("graph", "order", "position", "incoming")
    contracts = {node: (kind.name, kind.version) for node, kind in plan.contracts.items()}
    nodes = [node.model_dump(exclude={"retry"}) for node in plan.definition.nodes]
    return {name: getattr(plan, name) for name in names} | {"nodes": nodes, "types": contracts}


def spoil(rng: random.Random, document: Any) -> None:
    """Change one place at random, such as a missing field, a wrong value or a loop."""
    places = [document]
    for place in places:
        inner = place.values() if isinstance(place, dict) else place
        places += [entry for entry in inner if isinstance(entry, dict | list)]
    place = rng.choice(places)
    if not place:
        return
    key = rng.choice(list(place)) if isinstance(place, dict) else rng.randrange(len(place))
    match rng.randrange(8):
        case 0:
            del place[key]
        case 1:
            place[key] = copy.deepcopy(rng.choice(STRANGE))
        case 2 if isinstance(place, dict):
            unknown = ("retry", "limits", "on", "deadline_seconds", "extra")
            place[rng.choice(unknown)] = copy.deepcopy(rng.choice(({"max_retries": 3}, *STRANGE)))
        case 3 if isinstance(place, list):
            place.append(copy.deepcopy(place[key]))
        case 4 if isinstance(place, list):
            rng.shuffle(place)
        case 5 if isinstance(document.get("schema_version"), int):
            document["schema_version"] = rng.choice((0, 2, 2, 2, 3, "1", "2", 1.0, 2.0, True, None))
        case _ if isinstance(place, dict) and "source" in place and "target" in place:
            place["source"], place["target"] = place["target"], place["source"]


def compare(seed: int, share: int, shares: int, workflows: int) -> Counter[str]:
    stats: Counter[str] = Counter()
    for number in range(share, workflows, shares):
        try:
            Comparison(random.Random(f"{seed}/{number}"), stats).workflow()  # noqa: S311
        except Exception as error:
            error.add_note(f"Again: --seed {seed} --workflow {number}")
            raise
    return stats


def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--workflows", type=int, default=100_000)
    options.add_argument("--seed", type=int, default=1)
    options.add_argument("--processes", type=int, default=4)
    options.add_argument("--workflow", type=int, help="only this one, to look at a problem")
    chosen = options.parse_args()
    if chosen.workflow is not None:
        compare(chosen.seed, chosen.workflow, 1, chosen.workflow + 1)
        return
    began, shares = time.monotonic(), chosen.processes
    with ProcessPoolExecutor(shares) as pool:
        jobs = [
            pool.submit(compare, chosen.seed, share, shares, chosen.workflows)
            for share in range(shares)
        ]
        stats = sum((job.result() for job in jobs), Counter[str]())
    print(f"Seed {chosen.seed}, {chosen.workflows:,} workflows, {time.monotonic() - began:.0f} s")
    print(f"{stats.total():>12,}  answers compared, all the same")
    for name, number in sorted(stats.items()):
        print(f"{number:>12,}  {name}")


if __name__ == "__main__":
    main()
