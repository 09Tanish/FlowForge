"""What a process measures about itself, and how somebody else can read it: GET /metrics

Only this module knows Prometheus. Without METRICS_PORT nothing here does anything. Nothing in
FlowForge decides on the basis of a metric, and nothing fails because of one: an error in measuring
is logged once and swallowed. docs/architecture/metrics.md explains the rules.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import threading
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from contextlib import (
    AbstractContextManager,
    asynccontextmanager,
    contextmanager,
    nullcontext,
    suppress,
)
from contextvars import ContextVar
from functools import wraps
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic, perf_counter
from typing import TYPE_CHECKING, Any, Literal, Self

from flowforge_shared.metric_catalogue import (
    CATALOGUE,
    ENGINE,
    LIBRARY,
    OTHER,
    Metric,
    Role,
)

if TYPE_CHECKING:
    from prometheus_client import CollectorRegistry
    from prometheus_client.metrics_core import Metric as Family

    from flowforge_shared.config import Settings

logger = logging.getLogger(__name__)

LOOP_TIMER_SECONDS = 0.5
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
# At the same time. Each has a thread and an open file, which the process needs for its real work.
MAX_READERS = 50
REQUEST_SECONDS = 5  # A reader that stops in the middle of its request is cut off.
# So many combinations of labels start at 0, so that their first event is an increase too.
MAX_STARTING_AT_ZERO = 12
# So many notes are entered together. One at a time, each costs several times as much, probably
# because the real work in between has pushed the library out of the caches of the processor.
NOTES_AT_ONCE = 100

Value = float | Mapping[str, float]  # One number, or one for each value of the only label.
Source = Callable[[], Value]


class Metrics:
    """All numbers of one process."""

    def __init__(
        self,
        role: Literal["api", "all", "orchestrator", "worker"],
        version: str,
        routes: Iterable[str] = (),
    ) -> None:
        # Here, so that a process without metrics doesn't load the library.
        from prometheus_client import (  # noqa: PLC0415
            CollectorRegistry,
            Counter,
            Gauge,
            Histogram,
            disable_created_metrics,
        )

        disable_created_metrics()  # type: ignore[no-untyped-call]
        roles: set[Role] = set(ENGINE) if role == "all" else {role}
        given = {"route": (*routes, OTHER), "version": (version,)}
        self.metrics = {m.name: m for m in CATALOGUE if roles & set(m.roles)}
        self.values = {
            name: {label: given.get(label, allowed) for label, allowed in metric.labels.items()}
            for name, metric in self.metrics.items()
        }
        self.registry: CollectorRegistry = CollectorRegistry()
        self.registry.register(_Notes(self))  # The first one, so before all events.
        self._families: dict[str, Any] = {}
        self._children: dict[tuple[object, ...], Any] = {}
        for name, metric in self.metrics.items():
            if metric.source != "event":
                continue
            about: dict[str, Any] = {"registry": self.registry, "labelnames": tuple(metric.labels)}
            if metric.kind == "histogram":
                about["buckets"] = metric.buckets
            kinds = {"counter": Counter, "gauge": Gauge, "histogram": Histogram}
            self._families[name] = kinds[metric.kind](name, metric.help, **about)
            self._start_at_zero(metric)
        self.sources: dict[str, list[Source]] = {}
        # What was counted or lasted, until it is entered. Several numbers have the same labels.
        self.notes: deque[tuple[str, float | list[float], dict[str, str]]] = deque()
        self.snapshot: dict[str, Value] = {}
        self.leading_since: float | None = None
        self.is_leading: Callable[[], bool] = lambda: False
        self.collected_at: float | None = None
        self._down_since: dict[str, float] = {}
        self._works: dict[str, bool] = {}
        self._reported: set[str] = set()
        self.registry.register(_Readings(self))
        self.registry.register(_Library())
        self.sources["flowforge_build_info"] = []  # Has two labels, so _Readings writes it.
        self.about = {"version": version, "role": role}

    def _start_at_zero(self, metric: Metric) -> None:
        if metric.kind != "counter" or len(metric.labels) != 1:
            return
        ((label, values),) = self.values[metric.name].items()
        if len(values) <= MAX_STARTING_AT_ZERO:
            for value in values:
                self.child(metric.name, {label: value})

    def child(self, name: str, labels: Mapping[str, str]) -> Any:
        """The series with these labels, or None if this role doesn't have the metric."""
        key = (name, *labels.items())
        if known := self._children.get(key):
            return known
        if name not in self._families:
            if name not in _NAMES:
                raise KeyError(name)
            return None
        checked = {}
        allowed = self.values[name]
        if labels.keys() != allowed.keys():
            raise ValueError(f"{name} has the labels {sorted(allowed)}")
        for label, value in labels.items():
            if value in allowed[label]:
                checked[label] = str(value)
            elif OTHER in allowed[label]:
                checked[label] = OTHER
            else:
                # Without the value, which may be anything.
                raise ValueError(f"{name} got a value for {label} that isn't in its list")
        family = self._families[name]
        child = family.labels(**checked) if checked else family
        if all(checked[label] == labels[label] for label in labels):
            self._children[key] = child  # Never for unknown values, which could be many.
        return child

    def complain(self, what: str, error: Exception) -> None:
        if what not in self._reported:
            self._reported.add(what)
            logger.error("Something could not be measured", exc_info=error, extra={"metric": what})

    def knows(self, name: str, *, works: bool) -> bool:
        """As after nearly every transaction."""
        return self._works.get(name) is works

    def dependency(self, name: str, *, works: bool) -> None:
        self._works[name] = works
        up = self.child("flowforge_dependency_up", {"dependency": name})
        if not works:
            self._down_since.setdefault(name, monotonic())
        elif since := self._down_since.pop(name, None):
            lasted = self.child("flowforge_dependency_outage_seconds", {"dependency": name})
            lasted.observe(monotonic() - since)
        up.set(works)

    def note(self, name: str, value: float | list[float], labels: dict[str, str]) -> None:
        self.notes.append((name, value, labels))
        if len(self.notes) >= NOTES_AT_ONCE:
            self.enter_notes()

    def enter_notes(self) -> None:
        """From any thread. Nothing is lost or entered twice, because a deque allows that."""
        while self.notes:
            try:
                name, value, labels = self.notes.popleft()
            except IndexError:  # Another thread was faster.
                return
            try:
                if (child := self.child(name, labels)) is None:
                    continue
                if self.metrics[name].kind == "counter":
                    child.inc(value)
                else:
                    for one in value if isinstance(value, list) else (value,):
                        child.observe(max(0.0, one))
            except Exception as error:
                self.complain(name if name in _NAMES else "note", error)

    def text(self) -> bytes:
        from prometheus_client import generate_latest  # noqa: PLC0415

        return generate_latest(self.registry)


_NAMES = {metric.name for metric in CATALOGUE}
_active: Metrics | None = None


class _Notes:
    """Has nothing to show. It enters what is still waiting whenever somebody reads the numbers."""

    def __init__(self, metrics: Metrics) -> None:
        self._metrics = metrics

    def describe(self) -> list[Family]:
        return []

    def collect(self) -> list[Family]:
        self._metrics.enter_notes()
        return []


class _Readings:
    """Numbers that somebody else keeps: sources are asked, and a snapshot is as old as it is."""

    def __init__(self, metrics: Metrics) -> None:
        self._metrics = metrics

    def describe(self) -> list[Family]:
        return []

    def collect(self) -> Iterator[Family]:
        from prometheus_client.metrics_core import (  # noqa: PLC0415
            CounterMetricFamily,
            GaugeMetricFamily,
        )

        metrics = self._metrics
        found: dict[str, Value] = {}
        for name, sources in list(metrics.sources.items()):
            with _guarded(name):
                if values := [source() for source in list(sources)]:
                    found[name] = _add_up(values)
        # Asked now: this thread may be the first one that works again after the process was frozen.
        leading_since = metrics.leading_since if metrics.is_leading() else None
        if "flowforge_leader" in metrics.metrics:
            found["flowforge_leader"] = leading_since is not None
        if leading_since is not None:
            found |= metrics.snapshot
            newest = metrics.collected_at or leading_since
            found["flowforge_snapshot_age_seconds"] = monotonic() - newest
        for name, value in found.items():
            if value == {}:  # Withdrawn, because nobody knows it at the moment.
                continue
            with _guarded(name):
                metric = metrics.metrics[name]
                kind = CounterMetricFamily if metric.kind == "counter" else GaugeMetricFamily
                family = kind(name, metric.help, labels=tuple(metric.labels))
                if isinstance(value, Mapping):
                    ((_, allowed),) = metrics.values[name].items()
                    for label, number in value.items():
                        if label not in allowed:
                            raise ValueError(f"{name} got a value that isn't in its list")
                        family.add_metric([label], number)
                else:
                    family.add_metric([], value)
                yield family
        about = GaugeMetricFamily(
            "flowforge_build_info", "Release and role of the process", labels=("version", "role")
        )
        about.add_metric([metrics.about["version"], metrics.about["role"]], 1)
        yield about


class _Library:
    """What the library knows about the process, without what the catalogue leaves out."""

    def __init__(self) -> None:
        from prometheus_client import ProcessCollector  # noqa: PLC0415

        self._collector = ProcessCollector(registry=None)

    def describe(self) -> list[Family]:
        return []

    def collect(self) -> Iterator[Family]:
        for family in self._collector.collect():
            if {family.name, f"{family.name}_total"} & set(LIBRARY):
                yield family


def _add_up(values: list[Value]) -> Value:
    """Several sources in one process, such as the two pools of an engine with both roles."""
    if not isinstance(values[0], Mapping):
        return sum(value for value in values if not isinstance(value, Mapping))
    total: dict[str, float] = {}
    for value in values:
        if isinstance(value, Mapping):
            for label, number in value.items():
                total[label] = total.get(label, 0) + number
    return total


@contextmanager
def _guarded(what: str) -> Iterator[None]:
    try:
        yield
    except Exception as error:
        if metrics := _active:
            metrics.complain(what, error)


def _harmless[**P](action: Callable[P, None]) -> Callable[P, None]:
    """Whoever measures something must never fail because of it."""

    @wraps(action)
    def guarded(*args: P.args, **kwargs: P.kwargs) -> None:
        if _active is not None:
            try:
                action(*args, **kwargs)
            except Exception as error:
                what = str(args[0]) if args and args[0] in _NAMES else action.__name__
                _active.complain(what, error)

    return guarded


def is_on() -> bool:
    """For whatever costs something before it is measured, such as one more column in a query."""
    return _active is not None


def count(name: str, number: float = 1, **labels: str) -> None:
    """Only noted here, like a duration, and entered with others or when somebody reads."""
    if (active := _active) is not None:
        active.note(name, number, labels)


def observe(name: str, value: float, **labels: str) -> None:
    """Add a duration in seconds. Clocks of two machines may differ, so nothing is below 0."""
    if (active := _active) is not None:
        active.note(name, value, labels)


@_harmless
def show(name: str, value: float, **labels: str) -> None:
    """Set a gauge that is known when something happens."""
    if _active and (child := _active.child(name, labels)):
        child.set(value)


def dependency(name: Literal["postgres", "redis"], *, works: bool) -> None:
    """Say after each use whether it answered. A refused statement is an answer too."""
    if (active := _active) is not None and not active.knows(name, works=works):
        with _guarded("flowforge_dependency_up"):
            active.dependency(name, works=works)


def read(name: str, source: Source) -> Callable[[], None]:
    """Ask this source at each scrape, from another thread. The result: how to stop that.

    Several sources of one metric are added up.
    """
    metrics = _active
    if metrics is None or name not in metrics.metrics:
        return lambda: None
    metrics.sources.setdefault(name, []).append(source)

    def forget() -> None:
        with suppress(ValueError):
            metrics.sources[name].remove(source)

    return forget


@_harmless
def lead(is_leading: Callable[[], bool] = lambda: True) -> None:
    """This process has become the active orchestrator. From now on its snapshots count.

    Each scrape asks `is_leading`, from another thread.
    """
    if _active:
        _active.snapshot, _active.collected_at, _active.is_leading = {}, None, is_leading
        _active.leading_since = monotonic()


@_harmless
def stop_leading() -> None:
    """Take back what only the active orchestrator says, so that it isn't said twice."""
    if _active:
        _active.leading_since, _active.collected_at = None, None
        _active.snapshot = {}


@_harmless
def publish(values: Mapping[str, Value], *, renews_age: bool = True) -> None:
    """Replace these numbers of the snapshot. Ignored if this process isn't the active one."""
    if _active and _active.leading_since is not None:
        _active.snapshot = _active.snapshot | dict(values)
        if renews_age:
            _active.collected_at = monotonic()


class Unit:
    """One transaction, as it is seen by whoever measures it.

    database.transaction says when it was committed, and the engine says when a statement begins
    and ends. An engine that was created before the metrics says nothing.
    """

    def __init__(self, operation: str) -> None:
        self.operation = operation
        self.committed = False
        self.waiting: list[Callable[[], None]] = []
        self.began_at: float | None = None  # The first statement, not the wait for a connection.
        self.statements: list[float] = []  # Entered together at the end, which is much cheaper.
        self.is_locking = False
        self.locked_at: float | None = None

    def __enter__(self) -> Self:
        self._token = _unit.set(self)
        return self

    def __exit__(self, *_: object) -> None:
        with suppress(ValueError):  # Python ends a forgotten transaction in another task.
            _unit.reset(self._token)
        if self.committed:
            for action in self.waiting:
                with _guarded("after_commit"):
                    action()
        else:
            self._end("failed")

    def commit(self, _session: object) -> None:
        """PostgreSQL has confirmed it. What comes after can't undo that."""
        self.committed = True
        self._end("committed")
        if self.locked_at is not None:
            held = perf_counter() - self.locked_at
            observe("flowforge_db_run_lock_held_seconds", held, operation=self.locks_for)

    @property
    def locks_for(self) -> str:
        """The API locks a run for one reason only."""
        return "cancel" if self.operation == "request" else self.operation

    def _end(self, result: str) -> None:
        if self.began_at is not None:
            lasted = perf_counter() - self.began_at
            if _active is not None:
                labels = {"operation": self.operation}
                _active.note("flowforge_db_statement_seconds", self.statements, labels)
            name = "flowforge_db_transaction_seconds"
            observe(name, lasted, operation=self.operation, result=result)


_unit: ContextVar[Unit | None] = ContextVar("unit", default=None)


def current_unit() -> Unit | None:
    return _unit.get()


def when_committed(action: Callable[[], None]) -> None:
    """Measure something about the transaction that is open, if and when it is committed.

    Outside of `database.transaction`, or without metrics, nothing happens.
    """
    if _active is not None and (unit := _unit.get()):
        unit.waiting.append(action)


def unit_of(operation: str) -> AbstractContextManager[Unit | None]:
    """Only for database.transaction, which says when it was committed."""
    return nullcontext() if _active is None else Unit(operation)


def execute_measured(execute: Callable[..., None], *arguments: object) -> None:
    """Execute one statement, and measure it whether it works or not."""
    unit = _unit.get()
    began_at = perf_counter()
    if unit is None:
        try:
            execute(*arguments)
        finally:
            lasted = perf_counter() - began_at
            observe("flowforge_db_statement_seconds", lasted, operation="request")
        return
    if unit.began_at is None:
        unit.began_at = began_at
    works = False
    try:
        execute(*arguments)
        works = True
    finally:
        now = perf_counter()
        unit.statements.append(now - began_at)
        if unit.is_locking:
            waited = now - began_at
            observe("flowforge_db_run_lock_wait_seconds", waited, operation=unit.locks_for)
            if works and unit.locked_at is None:
                unit.locked_at = now


class locking:  # noqa: N801 - used like a function, and cheaper than a generator
    """Around the one statement that locks a run and may have to wait for that.

    The operation is that of the transaction. The time is that of the statement, without the wait
    for a connection. From its success the run is ours, until the commit.
    """

    def __enter__(self) -> None:
        self._unit = _unit.get()
        if self._unit:
            self._unit.is_locking = True

    def __exit__(self, *_: object) -> None:
        if self._unit:
            self._unit.is_locking = False


@asynccontextmanager
async def measuring(
    settings: Settings,
    role: Literal["api", "all", "orchestrator", "worker"],
    version: str,
    routes: Iterable[str] = (),
) -> AsyncIterator[None]:
    """Measure and answer GET /metrics while the block runs, if there is a port for it."""
    global _active  # noqa: PLW0603 - a process has one set of numbers, as it has one memory
    server = timer = None
    if settings.metrics_port and _active is None:
        try:
            metrics = Metrics(role, version, routes)
            server = _serve(metrics, settings.metrics_host, settings.metrics_port)
        except Exception as error:
            # Such as a port that another process has.
            logger.error("Metrics are not available", exc_info=error)
        else:
            _active = metrics
            read("flowforge_process_threads", threading.active_count)
            gc.callbacks.append(_watch_collection)
            timer = asyncio.create_task(_watch_loop())
            logger.info("Metrics are available", extra={"port": settings.metrics_port})
    try:
        yield
    finally:
        if server and timer:
            _active = None
            timer.cancel()
            gc.callbacks.remove(_watch_collection)
            # In a thread, because it waits up to half a second for the server.
            stopping = threading.Thread(target=_stop, args=(server,), daemon=True)
            stopping.start()
            await asyncio.to_thread(stopping.join, 1)


def _serve(metrics: Metrics, host: str, port: int) -> ThreadingHTTPServer:
    one_at_a_time = threading.Lock()
    places = threading.BoundedSemaphore(MAX_READERS)

    class Handler(BaseHTTPRequestHandler):
        timeout = REQUEST_SECONDS

        def do_GET(self) -> None:
            if self.path.partition("?")[0] != "/metrics":
                self._answer(404, b"Only /metrics exists here.\n", "text/plain; charset=utf-8")
                return
            try:
                with one_at_a_time:
                    text = metrics.text()
            except Exception as error:
                metrics.complain("scrape", error)
                self._answer(500, b"", "text/plain; charset=utf-8")
                return
            self._answer(200, text, CONTENT_TYPE)

        def _answer(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def version_string(self) -> str:
            return "FlowForge"

        def log_message(self, *_: object) -> None:
            """Whoever reads the numbers every few seconds would fill the log."""

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 64  # With 5, some of 20 readers at once waited for a second.

        def process_request(self, request: Any, client_address: Any) -> None:
            if not places.acquire(blocking=False):
                self.shutdown_request(request)
                return
            try:
                super().process_request(request, client_address)
            except BaseException:  # No thread was started, so none gives the place back.
                places.release()
                raise

        def process_request_thread(self, request: Any, client_address: Any) -> None:
            try:
                super().process_request_thread(request, client_address)
            finally:
                places.release()

        def handle_error(self, *_: object) -> None:
            """Somebody has hung up. The library would print a stack trace."""

    server = Server((host, port), Handler)
    threading.Thread(target=server.serve_forever, name="metrics", daemon=True).start()
    return server


def _stop(server: ThreadingHTTPServer) -> None:
    server.shutdown()
    server.server_close()


async def _watch_loop() -> None:
    while True:
        while _collections:
            generation, lasted = _collections.popleft()
            observe("flowforge_gc_pause_seconds", lasted, generation=generation)
        asked_at = perf_counter()
        await asyncio.sleep(LOOP_TIMER_SECONDS)
        observe(
            "flowforge_event_loop_delay_seconds", perf_counter() - asked_at - LOOP_TIMER_SECONDS
        )


_collecting_since = 0.0
_collections: deque[tuple[str, float]] = deque(maxlen=10_000)


def _watch_collection(phase: str, about: Mapping[str, int]) -> None:
    """Only note it. Python may collect while a metric is locked, and would wait for itself."""
    global _collecting_since  # noqa: PLW0603 - only one collection runs at a time
    if phase == "start":
        _collecting_since = perf_counter()
    else:
        _collections.append((str(about["generation"]), perf_counter() - _collecting_since))
