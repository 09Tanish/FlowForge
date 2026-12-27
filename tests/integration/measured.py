"""The metrics of the process of a test, which plays all roles."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from prometheus_client.parser import text_string_to_metric_families

from flowforge_shared import metrics
from flowforge_shared.metric_catalogue import ALL, CATALOGUE

LABELS = {metric.name: tuple(metric.labels) for metric in CATALOGUE}


class Numbers:
    def __init__(self, everything: metrics.Metrics) -> None:
        self._everything = everything

    def __getitem__(self, name: str) -> dict[tuple[str, ...], float]:
        """The series of a metric that aren't 0, by their labels in the order of the catalogue."""
        full = f"flowforge_{name}"
        labels = LABELS[full.removesuffix("_count").removesuffix("_sum")]
        return {
            tuple(sample.labels[label] for label in labels): sample.value
            for family in text_string_to_metric_families(self._everything.text().decode())
            for sample in family.samples
            if sample.name == full and sample.value
        }


@contextmanager
def measured() -> Iterator[Numbers]:
    """Without a port. Real processes have only some of the roles."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(metrics, "ENGINE", ALL)  # What the role "all" means.
        everything = metrics.Metrics("all", "test")
        patch.setattr(metrics, "_active", everything)
        yield Numbers(everything)
