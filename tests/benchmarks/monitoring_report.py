"""Tables for docs/benchmarks/ from what monitoring.py has measured.

    uv run python tests/benchmarks/monitoring_report.py results.jsonl... [--base off]
    uv run python tests/benchmarks/monitoring_report.py --check

A loss is the median of the differences within a round, with a 95 % interval by resampling. The goal
is PASS only if the whole interval is at most 5 %, and FAIL only if the whole interval is above.
Only complete rounds are compared. --check tests the calculation itself.
"""

import argparse
import json
import random
import statistics
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

GOAL = 5.0  # Percent of the throughput.
ENOUGH = 7  # Rounds, from the method in docs/benchmarks/phase-2d-baseline.md.
SAMPLES = 10_000

Row = dict[str, Any]
Rounds = list[dict[str, Row]]  # For each round, the row of each variant.
Grouped = dict[tuple[str, int], dict[tuple[str, int], dict[str, Row]]]  # Place, then round.


def interval(differences: list[float]) -> tuple[float, float, float]:
    """The median, and where 95 % of the medians of random selections are."""
    chance = random.Random(1)  # noqa: S311 - always the same table from the same file
    medians = sorted(
        statistics.median(chance.choices(differences, k=len(differences))) for _ in range(SAMPLES)
    )
    ends = medians[int(0.025 * SAMPLES)], medians[int(0.975 * SAMPLES) - 1]
    return statistics.median(differences), *ends


def verdict(lowest: float, highest: float, rounds: int) -> str:
    if rounds < ENOUGH:
        return f"NOT PROVABLE, fewer than {ENOUGH} rounds"
    if highest <= GOAL:
        return "**PASS**"
    return "**FAIL**" if lowest > GOAL else "**NOT PROVABLE**"


def direction(lowest: float, highest: float, rounds: int) -> str:
    if rounds < ENOUGH or lowest <= 0 <= highest:
        return "not provable"
    return "more" if lowest > 0 else "less"


def compared(rounds: Rounds, base: str, variant: str, value: Callable[[Row], float]) -> list[float]:
    """How much more the variant has, in percent, for each round that has both."""
    pairs = [(one[base], one[variant]) for one in rounds if base in one and variant in one]
    return [(value(b) / value(a) - 1) * 100 for a, b in pairs if value(a)]


def of_role(row: Row, name: str, role: str) -> list[float]:
    return [value for key, value in row.get(name, {}).items() if key.startswith(role)]


def cpu(row: Row) -> float:
    """Of FlowForge and what it uses, without this test and its readers."""
    return sum(v for key, v in row["cpu_ms"].items() if key not in ("test", "machine"))


VALUES: dict[str, Callable[[Row], float]] = {
    "Processor time, all parts": cpu,
    "Median duration": lambda row: row["ms"][0],
    "P95": lambda row: row["ms"][1],
    "P99": lambda row: row["ms"][2],
    "Median from ready to claimed": lambda row: row["claim_ms"][0],
    "Statements": lambda row: row["statements"],
    "Transactions": lambda row: row["transactions"],
    "Highest memory of one process": lambda row: max(row["memory_mib"].values()),
}


def show(cells: list[object]) -> None:
    print("|", " | ".join(map(str, cells)), "|")


def head(*names: str) -> None:
    print()
    show(list(names))
    show(["---"] * len(names))


def cuts(values: list[float]) -> str:
    return " / ".join(f"{value:.1f}" for value in values) or "-"


def middle(rows: list[Row], value: Callable[[Row], float]) -> str:
    return f"{statistics.median(map(value, rows)):.1f}"


def middles(rows: list[Row], name: str) -> str:
    """The median of the rounds, for each percentile."""
    found = [row[name] for row in rows if row.get(name)]
    return cuts([statistics.median(column) for column in zip(*found, strict=True)])


def comparisons(variants: set[str], base: str) -> list[tuple[str, str]]:
    others = sorted(variants - {base, "before"})
    pairs = [(base, variant) for variant in others if base in variants]
    if "before" in variants:
        pairs += [("before", v) for v in (base, *others) if v in variants]
    return pairs


def tables(kind: str, rows: list[Row], base: str) -> None:
    grouped: Grouped = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        if row["kind"] == kind:
            place = row["load"], row["workers"] if kind == "engine" else row["at_once"]
            grouped[place][row["session"], row["round"]][row["variant"]] = row
    if grouped:
        compare(kind, grouped, base)
        describe(kind, grouped)
    if grouped and kind == "engine":
        correctness(rows)


def compare(kind: str, grouped: Grouped, base: str) -> None:
    second, unit = ("Workers", "Steps/s") if kind == "engine" else ("At once", "Requests/s")
    print(f"\n## {'Engine' if kind == 'engine' else 'API'}: loss of throughput")
    head(
        "Load", second, "Compared", "Rounds", f"{unit} without", "With", "Loss", "Interval", "≤ 5 %"
    )
    everything = [
        (place, a, b, list(rounds.values()))
        for place, rounds in grouped.items()
        for a, b in comparisons({v for one in rounds.values() for v in one}, base)
    ]
    for place, a, b, rounds in everything:
        losses = [-more for more in compared(rounds, a, b, lambda row: row["per_second"])]
        if not losses:
            continue
        both = [one for one in rounds if a in one and b in one]
        loss, lowest, highest = interval(losses)
        speeds = [middle([one[v] for one in both], lambda row: row["per_second"]) for v in (a, b)]
        where = f"{lowest:+.1f} to {highest:+.1f} %"
        result = verdict(lowest, highest, len(losses))
        show([*place, f"{a} → {b}", len(losses), *speeds, f"{loss:+.1f} %", where, result])

    print("\n## What else is different")
    head("Load", second, "Compared", "What", "Difference", "Interval", "Verdict")
    for place, a, b, rounds in everything:
        for name, value in VALUES.items():
            if kind == "api" and name in (
                "Median from ready to claimed",
                "Statements",
                "Transactions",
            ):
                continue
            more = compared(rounds, a, b, value)
            if more:
                median, low, high = interval(more)
                where = f"{low:+.1f} to {high:+.1f} %"
                result = direction(low, high, len(more))
                show([*place, f"{a} → {b}", name, f"{median:+.1f} %", where, result])


def describe(kind: str, grouped: Grouped) -> None:
    second = "Workers" if kind == "engine" else "At once"
    print("\n## Medians of all rounds. Durations: median / P95 / P99 / longest")
    roles = ("orchestrator", "worker") if kind == "engine" else ("api",)
    parts = (*roles, "postgres", "redis") if kind == "engine" else roles
    names = ["Load", second, "Variant", "Measured", "Lowest to highest per s", "Duration, ms"]
    names += ["From ready to claimed, ms"] if kind == "engine" else []
    names += [f"Processor ms each: {', '.join(parts)}", f"MiB at most: {', '.join(roles)}"]
    names += ["Statements, transactions each"] if kind == "engine" else []
    names += ["Scrape ms", "KiB", f"Series: {', '.join(roles)}", "Scrapes failed", "Lines logged"]
    head(*names)
    for place, found in grouped.items():
        by_variant: dict[str, list[Row]] = defaultdict(list)
        for one in found.values():
            for variant, row in one.items():
                by_variant[variant].append(row)
        for variant, measured in sorted(by_variant.items()):
            speeds = [row["per_second"] for row in measured]
            cells: list[object] = [*place, variant, len(measured)]
            cells += [f"{min(speeds):.1f} to {max(speeds):.1f}", middles(measured, "ms")]
            cells += [middles(measured, "claim_ms")] if kind == "engine" else []
            cells += [", ".join(_sums(measured, "cpu_ms", part) for part in parts)]
            cells += [", ".join(_most(measured, "memory_mib", role) for role in roles)]
            if kind == "engine":
                values = (VALUES["Statements"], VALUES["Transactions"])
                cells += [", ".join(middle(measured, value) for value in values)]
            cells += [middles(measured, "scrape_ms")]
            sizes = [max(row["scrape_bytes"].values()) for row in measured if "series" in row]
            cells += [f"{max(sizes) / 1024:.0f}" if sizes else "-"]
            cells += [", ".join(_most(measured, "series", role) for role in roles)]
            cells += [sum(row["scrape_errors"] for row in measured)]
            cells += [sum(row.get("logged", 0) for row in measured)]
            show(cells)


def _sums(rows: list[Row], name: str, role: str) -> str:
    return f"{statistics.median(sum(of_role(row, name, role)) for row in rows):.2f}"


def _most(rows: list[Row], name: str, role: str) -> str:
    return f"{max((value for row in rows for value in of_role(row, name, role)), default=0):.0f}"


def correctness(rows: list[Row]) -> None:
    engine = [row for row in rows if row["kind"] == "engine"]
    measured = [row for row in engine if "counted_steps" in row]
    # The start of each run succeeds too, and all of them were executed.
    wrong = [row for row in measured if row["counted_steps"] != row["all_steps"]]
    print(
        f"\n- Every run succeeded. Repeated attempts: {sum(row['repeated'] for row in engine)}, "
        f"in {len(engine)} measurements.\n- The metrics counted exactly the steps that PostgreSQL "
        f"has in {len(measured) - len(wrong)} of {len(measured)} measurements."
    )
    # What else ran on this machine, besides the parts of FlowForge and this test.
    others = [
        (row["cpu_ms"]["machine"] - cpu(row) - row["cpu_ms"]["test"])
        * row["amount"]
        / row["seconds"]
        / 1000
        for row in engine
    ]
    print(
        f"- Processor cores used by anything else, with the network of Docker: "
        f"{statistics.median(others):.2f} in the middle, {max(others):.2f} at most."
    )


def endpoint(rows: list[Row]) -> None:
    rows = [row for row in rows if row["kind"] == "endpoint"]
    if rows:
        print("\n## An answer with every series that is possible. Nothing else happens")
        head("Role", "Series", "KiB", "Median / P95 / P99 / longest, ms", "Answers")
        for row in rows:
            kib = f"{row['bytes'] / 1024:.0f}"
            show([row["role"], row["series"], kib, cuts(row["ms"]), row["amount"]])


def check() -> None:
    assert interval([2.0] * 9) == (2, 2, 2)
    median, low, high = interval([-1.0, 0, 1, 2, 3, 4, 5, 6, 7])
    assert low < median == 3 < high
    assert verdict(-3, 5, 7) == "**PASS**"
    assert verdict(-3, 5.1, 30) == "**NOT PROVABLE**"
    assert verdict(5.1, 9, 30) == "**FAIL**"
    assert "NOT" in verdict(0, 1, 6)
    assert direction(0.1, 2, 7) == "more" and direction(-1, 2, 7) == "not provable"
    rounds = [{"off": {"x": 100.0}, "15": {"x": 95.0}}, {"off": {"x": 1.0}}]  # One is incomplete.
    assert [round(x, 6) for x in compared(rounds, "off", "15", lambda row: row["x"])] == [-5]
    assert comparisons({"off", "15", "before"}, "off") == [
        ("off", "15"),
        ("before", "off"),
        ("before", "15"),
    ]
    print("The calculation is correct")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Tables from the results of monitoring.py")
    parser.add_argument("files", type=Path, nargs="*")
    parser.add_argument(
        "--base", default="off", help="the variant that the others are compared with"
    )
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args()
    if options.check:
        check()
    rows = [json.loads(line) for file in options.files for line in file.read_text().splitlines()]
    seen = []
    for row in rows:
        if row["kind"] == "environment":
            about = {
                k: v
                for k, v in row.items()
                if k not in ("kind", "command", "before", "session", "busy_before")
            }
            if about not in seen:
                seen.append(about)
                print("- " + ", ".join(f"{name}: {value}" for name, value in about.items()))
    for what in ("engine", "api"):
        tables(what, rows, options.base)
    endpoint(rows)
