"""Claims ready steps, executes them, and records what happened.

A claim, the execution and the result are three separate parts. No transaction is open while a node
works. docs/architecture/task-claiming.md and execution-leases.md explain the rules.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from threading import Thread
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, Text, cast, exists, func, literal, select, update

from flowforge_core.definition import Edge
from flowforge_core.failures import FailureCode, NodeError
from flowforge_core.planning import (
    ExecutionPlan,
    StepFailed,
    StepStarted,
    StepSucceeded,
    active_inputs,
)
from flowforge_core.states import RunState, StepState
from flowforge_engine.execution import execute_node
from flowforge_engine.handlers import Handlers
from flowforge_engine.storage import Loop, Storage, blaming
from flowforge_shared.database import is_unavailable
from flowforge_shared.runs import Failure, Lease, lease_end, load_locked_run, lock_run, save_event
from flowforge_shared.tables import Run, Step, StepAttempt, StepOutput

logger = logging.getLogger(__name__)

RETRY_SECONDS = 0.5


@dataclass(frozen=True, eq=False)
class Claim:
    run_id: UUID
    plan: ExecutionPlan
    node: str
    attempt: int
    sources: Mapping[str, tuple[Edge, ...]]  # The active connections to each input port.

    @property
    def key(self) -> tuple[UUID, str, int]:
        return self.run_id, self.node, self.attempt

    @property
    def about(self) -> dict[str, object]:
        return {"run_id": self.run_id, "node_id": self.node, "attempt": self.attempt}


class LeaseOverError(Exception):
    """This process may no longer decide about an attempt."""


class Worker:
    def __init__(self, storage: Storage, handlers: Handlers, loop: Loop) -> None:
        self.storage = storage
        self.handlers = handlers
        self.owner = uuid4()
        self._loop = loop
        self._tasks: dict[Claim, asyncio.Task[None]] = {}
        # Handlers that are still executing. The value: since when nobody waits for them any more.
        self._threads: dict[Claim, float | None] = {}
        # Until when each claim is surely ours, by the local clock. Shorter than in PostgreSQL.
        self._ours_until: dict[Claim, float] = {}

    async def work(self) -> bool:
        # An abandoned handler keeps its place, so that their number is limited.
        if len(self._tasks.keys() | self._threads.keys()) >= self._places:
            if self.is_stuck:
                self._loop.stopping.set()
            return False  # The end of a step wakes the loop.
        claim = await self.claim()
        if claim is None:
            return False
        task = asyncio.create_task(self._handle(claim))
        self._tasks[claim] = task
        task.add_done_callback(lambda _: self._forget(claim))
        return True

    @property
    def _places(self) -> int:
        return self.storage.settings.engine_concurrency

    @property
    def is_stuck(self) -> bool:
        """Whether every place is held by a handler that didn't end long after its time was over.

        Nothing in Python can end a thread. Only a new process gets the places back.
        """
        patience = self.storage.settings.engine_step_timeout_seconds
        abandoned = [since for since in self._threads.values() if since is not None]
        return len(abandoned) >= self._places and monotonic() - max(abandoned) > patience

    async def finish(self) -> None:
        """Wait for the steps that are being executed, then leave the others to their leases."""
        if self._tasks:
            limit = self.storage.settings.engine_shutdown_seconds
            _, unfinished = await asyncio.wait(self._tasks.values(), timeout=limit)
            for task in unfinished:
                task.cancel()
            await asyncio.gather(*unfinished, return_exceptions=True)
            if unfinished:
                logger.warning("Stopped during steps", extra={"steps": len(unfinished)})

    async def claim(self) -> Claim | None:
        """Reserve one ready step, of the run that has waited longest."""
        settings = self.storage.settings
        claimed_from = monotonic()
        async with self.storage.transaction() as session:
            has_ready = exists().where(Step.run_id == Run.id, Step.state == StepState.READY)
            waiting = (
                select(Run.id)
                .where(Run.state == RunState.RUNNING, has_ready)
                .where(Run.id.not_in(self.storage.aside))
                .order_by(Run.claimed_at.nulls_first(), Run.created_at, Run.id)
                .limit(1)
                .with_for_update(skip_locked=True, of=Run)
                .scalar_subquery()
            )
            run = (
                await session.execute(
                    update(Run)
                    .where(Run.id == waiting)
                    .values(claimed_at=func.clock_timestamp())
                    .returning(Run.id, Run.workflow_id, Run.workflow_version)
                    .execution_options(synchronize_session=False)
                )
            ).one_or_none()
            if run is None:
                return None
            # Only now, because the run may have changed before it was locked.
            node = await session.scalar(
                select(Step.node_id)
                .where(Step.run_id == run.id, Step.state == StepState.READY)
                .order_by(Step.node_id)
                .limit(1)
            )
            if node is None:
                return None
            with blaming(run.id):
                plan = await self.storage.plan(session, run.workflow_id, run.workflow_version)
                saved = await load_locked_run(session, run.id, self.storage.states.get)
                attempt = saved.execution.steps[node].attempt + 1
                lease = Lease(self.owner, settings.engine_lease_seconds)
                event = StepStarted(node, attempt)
                _, saved = await save_event(session, plan, saved, event, lease=lease)
                sources = active_inputs(plan, saved.execution, node)
        # Committed. Only from here on may the step be executed.
        self.storage.keep(saved)
        claim = Claim(run.id, plan, node, attempt, sources)
        self._ours_until[claim] = claimed_from + settings.engine_lease_seconds
        return claim

    async def renew(self) -> None:
        """Extend the lease of every step in progress, one by one so that nothing can deadlock."""
        seconds = self.storage.settings.engine_lease_seconds
        for claim, task in list(self._tasks.items()):
            asked_at = monotonic()
            async with self.storage.transaction() as session:
                renewed = await session.scalar(
                    update(StepAttempt)
                    .where(
                        StepAttempt.run_id == claim.run_id,
                        StepAttempt.node_id == claim.node,
                        StepAttempt.attempt == claim.attempt,
                        StepAttempt.lease_owner == self.owner,
                        StepAttempt.outcome.is_(None),
                    )
                    .values(lease_expires_at=lease_end(seconds))
                    .returning(StepAttempt.attempt)
                    .execution_options(synchronize_session=False)
                )
            if renewed:
                self._ours_until[claim] = asked_at + seconds
            elif not task.done():
                # Cancelled, or given up while PostgreSQL was away. Nobody wants the result.
                logger.info("Step is no longer needed", extra=claim.about)
                task.cancel()

    async def renew_regularly(self) -> None:
        while True:
            await asyncio.sleep(self.storage.settings.engine_lease_seconds / 3)
            try:
                await self.renew()
            except Exception:
                logger.exception("Leases could not be renewed")

    def _forget(self, claim: Claim) -> None:
        self._tasks.pop(claim, None)
        self._ours_until.pop(claim, None)
        if claim in self._threads:
            self._threads[claim] = monotonic()
            logger.warning("A handler continues although nobody waits for it", extra=claim.about)
        self._loop.wake.set()  # A place is free, and other steps may be ready.

    def _run_in_thread[T](self, claim: Claim, work: Callable[[], T]) -> asyncio.Future[T]:
        """Like asyncio.to_thread, but a thread that never ends can't hold up anything else.

        The threads of asyncio are few, are needed for other work too, and Python waits for them
        before it exits.
        """
        loop = asyncio.get_running_loop()
        result: Future[T] = Future()
        result.set_running_or_notify_cancel()

        def run() -> None:
            try:
                result.set_result(work())
            except BaseException as error:
                result.set_exception(error)
            with suppress(RuntimeError):  # The engine has stopped in the meantime.
                loop.call_soon_threadsafe(self._leave, claim)

        Thread(target=run, name=f"node-{claim.node}", daemon=True).start()
        self._threads[claim] = None
        return asyncio.wrap_future(result)

    def _leave(self, claim: Claim) -> None:
        if self._threads.pop(claim) is not None:
            self._loop.wake.set()  # Otherwise the end of the step does it, after saving.

    async def _handle(self, claim: Claim) -> None:
        try:
            outputs, failure = await self._execute(claim)
            await self._save(claim, outputs, failure)
        except LeaseOverError:
            logger.warning("Result given up, because the lease is over", extra=claim.about)
        except Exception:
            # Nothing was saved. When the lease ends, the step is tried again or fails.
            logger.exception("Result could not be saved", extra=claim.about)

    async def _save(
        self, claim: Claim, outputs: Mapping[str, Any], failure: Failure | None
    ) -> None:
        try:
            await self._insist(claim, lambda: self.record(claim, outputs, failure))
        except LeaseOverError:
            raise
        except Exception:
            # Repeating the step would end the same way, so it fails with a reason instead.
            message = "The result could not be saved. The log has the details."
            internal = self._fail(claim, FailureCode.INTERNAL_ERROR, message, unexpected=True)
            await self._insist(claim, lambda: self.record(claim, {}, internal))

    async def _execute(self, claim: Claim) -> tuple[Mapping[str, Any], Failure | None]:
        settings = self.storage.settings
        try:
            received, run_input = await self._insist(claim, lambda: self.load_inputs(claim))
        except LeaseOverError:
            raise
        except NodeError as error:
            return {}, self._fail(claim, error.code, error.message)
        except Exception:
            message = "The inputs could not be loaded. The log has the details."
            return {}, self._fail(claim, FailureCode.INTERNAL_ERROR, message, unexpected=True)
        try:
            async with asyncio.timeout(settings.engine_step_timeout_seconds):
                work = partial(
                    execute_node,
                    next(n for n in claim.plan.definition.nodes if n.id == claim.node),
                    claim.plan.contracts[claim.node],
                    self.handlers,
                    received,
                    run_input=run_input,
                    max_bytes=settings.engine_max_data_bytes,
                )
                outputs = await self._run_in_thread(claim, work)
        except NodeError as error:
            return {}, self._fail(claim, error.code, error.message)
        except TimeoutError:
            message = f"The node took longer than {settings.engine_step_timeout_seconds:g} seconds."
            return {}, self._fail(claim, FailureCode.TIMEOUT, message)
        except Exception:
            message = "The node failed unexpectedly. The log has the details."
            return {}, self._fail(claim, FailureCode.NODE_FAILED, message, unexpected=True)
        return outputs, None

    def _fail(
        self, claim: Claim, code: FailureCode, message: str, *, unexpected: bool = False
    ) -> Failure:
        reference = uuid4()
        extra = claim.about | {"code": code, "reference": reference}
        logger.warning("Step failed", extra=extra, exc_info=unexpected)
        return Failure(code, message, reference)

    async def load_inputs(self, claim: Claim) -> tuple[Mapping[str, list[Any]], Any]:
        """Load what the steps before it sent, in the order of the connections."""
        needed = {(e.source, e.source_port) for edges in claim.sources.values() for e in edges}
        limit = self.storage.settings.engine_max_data_bytes
        async with self.storage.transaction() as session:
            if not needed:
                run_input = select(Run.input).where(Run.id == claim.run_id)
                return {}, await session.scalar(run_input)
            # As two arrays, because PostgreSQL refuses a list of thousands of pairs.
            nodes, ports = (
                literal(list(column), ARRAY(Text)) for column in zip(*needed, strict=True)
            )
            pairs = func.unnest(nodes, ports).table_valued("node_id", "port").render_derived()
            sent = (
                StepOutput.run_id == claim.run_id,
                StepOutput.node_id == pairs.c.node_id,
                StepOutput.port == pairs.c.port,
            )
            size = func.sum(func.octet_length(cast(StepOutput.data, Text)))
            if (await session.scalar(select(size).where(*sent)) or 0) > limit:
                message = f"The inputs together are larger than {limit // 1024} KiB."
                raise NodeError(FailureCode.INPUT_TOO_LARGE, message)
            query = select(StepOutput.node_id, StepOutput.port, StepOutput.data).where(*sent)
            data = {(node, port): value for node, port, value in await session.execute(query)}
        return {
            port: [data[edge.source, edge.source_port] for edge in edges]
            for port, edges in claim.sources.items()
        }, None

    async def record(
        self, claim: Claim, outputs: Mapping[str, Any], failure: Failure | None
    ) -> None:
        """Save the result, the end of the attempt and everything that follows, all together."""
        event = (
            StepFailed(claim.node, claim.attempt)
            if failure
            else StepSucceeded(claim.node, claim.attempt, frozenset(outputs))
        )
        async with self.storage.transaction() as session:
            saved = await lock_run(session, claim.run_id, self.storage.states.get)
            decision, saved = await save_event(
                session, claim.plan, saved, event, outputs=outputs, failure=failure
            )
        self.storage.keep(saved)
        if decision.ignored:
            logger.info("Result ignored", extra=claim.about | {"reason": decision.ignored})
        elif saved.execution.run.is_terminal:
            extra = {"run_id": claim.run_id, "state": saved.execution.run}
            logger.info("Run finished", extra=extra)

    async def _insist[T](self, claim: Claim, action: Callable[[], Awaitable[T]]) -> T:
        """Repeat something while PostgreSQL is unavailable, as long as the step is ours."""
        while True:
            try:
                return await action()
            except Exception as error:
                if not is_unavailable(error):
                    raise
                if monotonic() + RETRY_SECONDS > self._ours_until.get(claim, 0):
                    raise LeaseOverError from error
            await asyncio.sleep(RETRY_SECONDS)
