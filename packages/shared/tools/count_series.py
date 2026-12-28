"""Write the number of series into docs/architecture/metrics-catalogue.md.

Needed after a new route or node type: uv run python packages/shared/tools/count_series.py
The tests still check the limit, and that the document is right.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DOCUMENT = ROOT / "docs/architecture/metrics-catalogue.md"
sys.path.insert(0, str(ROOT / "packages/shared/tests"))

import test_metric_catalogue as catalogue  # noqa: E402

from flowforge_shared.metric_catalogue import LIBRARY  # noqa: E402


def main() -> None:
    text = DOCUMENT.read_text()
    series: dict[str, int] = {}
    for name, row in catalogue.ROWS.items():
        series[name] = 1 if name in LIBRARY else catalogue.most_series(name)
        if series[name] != row.series:
            line = next(x for x in text.splitlines() if x.startswith(f"| `{name}` |"))
            pattern = rf"\| {row.series:,} \||\| {row.series} \|"
            text = text.replace(line, re.sub(pattern, f"| {series[name]} |", line, count=1))

    def total(role: str) -> int:
        return sum(series[name] for name, row in catalogue.ROWS.items() if role in row.roles)

    api, orchestrator, worker = map(total, ("api", "orchestrator", "worker"))
    both = sum(series[name] for name, row in catalogue.ROWS.items() if row.roles != {"api"})
    for label, number in {
        "One API process": api,
        "The orchestrator": orchestrator,
        "One worker": worker,
        "One engine with both roles": both,
        "Development: API, orchestrator, 4 workers": api + orchestrator + 4 * worker,
        "Two API processes, two orchestrators, 10 workers": 2 * (api + orchestrator) + 10 * worker,
    }.items():
        text = re.sub(rf"\| {re.escape(label)} \| [\d,]+ \|", f"| {label} | {number:,} |", text)
    DOCUMENT.write_text(text)


if __name__ == "__main__":
    main()
