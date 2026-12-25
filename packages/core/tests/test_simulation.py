import random
from collections import Counter

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from simulation import play, play_workflow


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.randoms(use_true_random=False))
def test_the_rules_hold_in_every_run(rng: random.Random) -> None:
    """Hypothesis looks for a short example of a problem. See simulation.py for what is checked."""
    play_workflow(rng, Counter())


@pytest.mark.parametrize("seed", [1, 2])
def test_random_runs_reach_every_situation(seed: int) -> None:
    """Otherwise the rules above would hold because nothing happens."""
    stats = play(seed, share=0, shares=1, runs=1500)
    expected = {
        "run succeeded", "run failed", "run cancelled", "deadline passed", "parked", "woken",
        "retries", "lost attempts", "recovery runs", "reused results", "confirmed by a person",
        "final outcome_unknown", "final losses_exhausted", "final permanent", "final not_in_policy",
        "final run_already_failed", "final retries_exhausted", "final time_exhausted",
        "repeated: late", "repeated: duplicate",
        "refused: conflicting_result", "refused: unknown_attempt",
    }  # fmt: skip
    assert {name for name in expected if stats[name] < 5} == set()
    assert stats["most starts of a step"] >= 8
