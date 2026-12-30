"""What becomes a metric, and with which labels."""

from collections.abc import AsyncIterator

import pytest
from redis.exceptions import AuthenticationError, ResponseError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from flowforge_engine.monitoring import FAILED, MEASURED, Happened, Monitor, cause_of
from flowforge_engine.stream import Found
from flowforge_shared import metrics
from flowforge_shared.config import Settings
from flowforge_shared.metric_catalogue import CATALOGUE

# Measured where PostgreSQL saves it, by the client of Redis, or only logged.
ELSEWHERE = {
    Happened.ATTEMPT_LOST,
    Happened.RETRY_SCHEDULED,
    Happened.RETRY_DUE,
    Happened.RUN_EXPIRED,
    Happened.RECOVERY_POSTPONED,
    Happened.DUE_POSTPONED,
    Happened.WORKER_SILENT,
    Happened.REDIS_RECOVERED,
    Happened.STEP_FINISHED,  # Its phases are measured one by one.
    Happened.PLACES_EXHAUSTED,
    Happened.CONNECTIONS_SHORT,
}
# All reasons that the engine gives, except for errors.
REASONS = {
    Happened.MESSAGE_SENT: ("first", "again"),
    Happened.CLAIM_REFUSED: (
        "run_not_running",
        "unknown_step",
        "unknown_attempt",
        "duplicate",
        "outdated",
        "step_not_ready",
    ),
    Happened.STREAM_CREATED: (Found.NOTHING.value, Found.NO_GROUP.value),
}


@pytest.fixture
async def active(unused_tcp_port: int) -> AsyncIterator[metrics.Metrics]:
    settings = Settings(
        postgres_host="unused",
        postgres_user="unused",
        postgres_password="unused",
        postgres_db="unused",
        metrics_port=unused_tcp_port,
    )
    async with metrics.measuring(settings, "all", "1"):
        assert metrics._active
        yield metrics._active


def test_everything_is_measured_or_deliberately_not() -> None:
    assert MEASURED.keys() | ELSEWHERE == set(Happened)
    assert not MEASURED.keys() & ELSEWHERE


async def test_every_report_gets_a_series_of_its_own(
    active: metrics.Metrics, caplog: pytest.LogCaptureFixture
) -> None:
    monitor = Monitor()
    for what in MEASURED:
        for reason in REASONS.get(what, ("text of a reason",)):
            monitor.report(what, reason, number=3, cause="missing")
    assert "could not be measured" not in caplog.text
    names = {name for name, _ in MEASURED.values()}
    counted = [
        sample
        for family in active.registry.collect()
        for sample in family.samples
        if sample.name in names and sample.value
    ]
    assert {sample.value for sample in counted} == {3}
    # So no two reports are confused, and every result of a claim can happen.
    assert len(counted) == sum(len(REASONS.get(what, ("",))) for what in MEASURED)
    (claims,) = (metric for metric in CATALOGUE if metric.name == "flowforge_claims_total")
    seen = {sample.labels["result"] for sample in counted if sample.name == claims.name}
    assert seen == set(claims.labels["result"])


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (RedisConnectionError(), "unavailable"),
        (RedisTimeoutError(), "unavailable"),
        (AuthenticationError(), "unavailable"),
        (ResponseError("OOM command not allowed"), "refused"),
        (ResponseError("NOGROUP No such key"), "missing"),
    ],
)
async def test_an_error_is_logged_by_its_type_and_measured_by_its_cause(
    active: metrics.Metrics, error: Exception, cause: str
) -> None:
    assert cause_of(error) == cause
    monitor = Monitor()
    monitor.report(Happened.SIGNAL_FAILED, error)
    assert monitor.summary() == {f"signal_failed.{type(error).__name__}": 1}
    labels = {"step": "signal", "reason": cause}
    assert active.registry.get_sample_value(FAILED, labels) == 1
