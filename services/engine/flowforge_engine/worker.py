"""Claims the steps that messages name, executes them, and records what happened.

A claim, the execution and the result are three separate parts. No transaction is open while a node
works. A message is only a hint, and is acknowledged once PostgreSQL has confirmed or refused the
claim. docs/architecture/task-claiming.md and execution-leases.md explain the rules.
"""

import asyncio
import logging
import math
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import islice
from random import random
from threading import Thread
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, Text, case, cast, exists, func, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import ReturningUpdate

from flowforge_core.definition import Edge, Node
from flowforge_core.failures import FailureCode, NodeError
from flowforge_core.planning import (
    Decision,
    Execution,
    ExecutionPlan,
    StepStarted,
    StepSucceeded,
    active_inputs,
)
from flowforge_core.retries import FinalReason, Retry
from flowforge_core.states import RunState, StepState
from flowforge_engine import registry
from flowforge_engine.connectors import Context, Secret
from flowforge_engine.execution import execute_node
from flowforge_engine.handlers import Handlers
from flowforge_engine.messages import StepMessage
from flowforge_engine.monitoring import Happened
from flowforge_engine.storage import Loop, Storage, blaming
from flowforge_engine.stream import Delivery, TaskStream
from flowforge_shared.database import is_unavailable
from flowforge_shared.runs import (
    Failure,
    Lease,
    lease_end,
    load_locked_run,
    lock_run,
    node_type,
    save_event,
    save_failure,
)
from flowforge_shared.tables import Credential, Run, Step, StepAttempt, StepOutput
from flowforge_shared.vault import UnreadableSecretError, vault_of

logger = logging.getLogger(__name__)

RETRY_SECONDS = 0.5
SLOW_MS = 1000  # From here on, a step is worth a line in the log of every installation.


@dataclass(frozen=True, eq=False)
class Claim:
    run_id: UUID
    plan: ExecutionPlan
    node: str
    attempt: int
    sources: Mapping[str, tuple[Edge, ...]]  # The active connections to each input port.
    origin: UUID  # The first run of the chain, or this run itself.
    took: dict[str, int] = field(default_factory=dict)  # Milliseconds for each phase, for the log.

    @property
    def key(self) -> tuple[UUID, str, int]:
        return self.run_id, self.node, self.attempt

    @property
    def node_type(self) -> str:
        return node_type(self.plan, self.node)

    @property
    def operation(self) -> str:
        """The identity of what the node does, for services outside.

        The same for every attempt, and also in the runs that continue this one.
        """
        return f"{self.origin}/{self.node}"

    @property
    def about(self) -> dict[str, object]:
        return {"run_id": self.run_id, "node_id": self.node, "attempt": self.attempt}


class LeaseOverError(Exception):
    """This process may no longer decide about an attempt."""


class ClaimRefusedError(Exception):
    """The message is out of date. PostgreSQL has said so, and it can't become right again."""


class NotForUsError(Exception):
    """This worker has no handler for the step, but another one does."""


@dataclass(eq=False)
class _Result:
    """The end of an attempt that is to be saved, maybe together with others of its run."""

    claim: Claim
    outputs: Mapping[str, Any]
    failure: Failure | None
    saved: asyncio.Future[bool]  # False: not by the group, so do it alone.
    outcome: str | None = None


class Worker:
    def __init__(
        self, storage: Storage, handlers: Handlers, loop: Loop, stream: TaskStream, owner: UUID
    ) -> None:
        self.storage = storage
        self.handlers = handlers
        self.stream = stream
        self.owner = owner
        # Delivered, but neither claimed nor refused yet. Never more than there are free places.
        self._received: deque[Delivery] = deque()
        self._loop = loop
        self._tasks: dict[Claim, asyncio.Task[None]] = {}
        # Handlers that are still executing. The value: since when nobody waits for them any more.
        self._threads: dict[Claim, float | None] = {}
        # Until when each claim is surely ours, by the local clock. Shorter than in PostgreSQL.
        self._ours_until: dict[Claim, float] = {}
        # For each run whose lock a result waits for, the results that will be saved with it.
        self._joining: dict[UUID, list[_Result]] = {}
        self._looked_at: Delivery | None = None  # The last one, which may have to wait here.
        self._full_since_report = -math.inf
        monitor = storage.monitor
        self._forget_sources = (
            monitor.read("flowforge_worker_places", lambda: self._places),
            monitor.read("flowforge_worker_places_used", self._places_used),
            monitor.read("flowforge_worker_messages_received", lambda: len(self._received)),
        )

    async def work(self) -> bool:
        # An abandoned handler keeps its place, so that their number is limited.
        free = self._places - self.busy
        if free <= 0:
            if self.is_stuck:
                self._loop.stopping.set()
            if monotonic() - self._full_since_report >= 60:  # noqa: PLR2004 - seconds
                self._full_since_report = monotonic()
                about = {"used": self.busy, "limit": self._places}
                self.storage.monitor.report(Happened.PLACES_EXHAUSTED, about=about)
            return False  # The end of a step wakes the loop.
        if not self._received:
            self._received.extend(await self._loop.unless_stopping(self.stream.read(free)) or ())
            if not self.stream.is_open.is_set():
                self.storage.dispatch.set()  # The dispatcher has to create it, at first or again.
                return False
            return True  # Without messages, the reading was the pause.
        delivery = self._received[0]
        if delivery is not self._looked_at:
            self._looked_at = delivery
            self._took("local", delivery.received_at)
        if await self._begin_together(free):
            return True
        try:
            done = await self._consider(delivery)
        except Exception as error:
            # While PostgreSQL is away, the message waits here. Otherwise the run is unusable. Its
            # step is still ready, so the message isn't acknowledged. It expires.
            if not is_unavailable(error):
                self._received.popleft()
            raise
        self._received.popleft()
        if done:
            await self._acknowledge(delivery)
        return True

    async def _consider(self, delivery: Delivery) -> bool:
        """Claim the step of a message and begin to execute it. Return whether the message is used.

        If PostgreSQL doesn't answer, this raises, and nobody knows whether the claim was saved.
        Then nothing is executed. The next try finds out: either the claim succeeds now, or the
        attempt exists already, and its lease will end.
        """
        message = delivery.message
        if message is None:
            self.storage.monitor.report(
                Happened.MESSAGE_REFUSED, delivery.problem or "", {"message_id": delivery.id}
            )
            return True
        if message.run_id in self.storage.aside:
            return False
        try:
            claim = await self.claim(message)
        except NotForUsError:
            self.storage.monitor.report(
                Happened.CLAIM_DECLINED, FailureCode.UNSUPPORTED_NODE, message.about
            )
            return False  # It isn't acknowledged, so it goes to another worker.
        if claim:
            self._begin(claim)
        return True

    def _begin(self, claim: Claim) -> None:
        task = asyncio.create_task(self._handle(claim))
        self._tasks[claim] = task
        task.add_done_callback(lambda _: self._forget(claim))

    async def _begin_together(self, free: int) -> bool:
        """Claim the next steps with one transaction, if they belong to the same run.

        So a large run is locked less often. The order of the messages stays. False: nothing was
        claimed, because one of the steps isn't as its message says. Then each is considered alone.
        """
        messages = list[StepMessage]()
        for delivery in islice(self._received, free):
            message = delivery.message
            if message is None or (messages and message.run_id != messages[0].run_id):
                break
            if any(message.node_id == other.node_id for other in messages):
                break  # A copy.
            messages.append(message)
        if len(messages) <= 1 or messages[0].run_id in self.storage.aside:
            return False
        began = monotonic()
        try:
            claims = await self._claim_together(messages)
        except Exception as error:
            if is_unavailable(error):
                raise  # As in _consider.
            return False  # Alone, it is found out whose fault it is.
        used = [self._received.popleft() for _ in claims]
        for claim, delivery in zip(claims, used, strict=True):
            if delivery is not self._looked_at:
                self._took("local", delivery.received_at)
            self._took("claim", began, claim)
            self.storage.monitor.report(Happened.CLAIM_ACCEPTED, about=claim.about)
            self._begin(claim)
        for delivery in used:
            await self._acknowledge(delivery)
        return bool(claims)

    async def _acknowledge(self, delivery: Delivery) -> None:
        """Nothing depends on it. Without it the message comes again, and is refused."""
        try:
            left = await self.stream.acknowledge(delivery)
            # Refill the backlog in time, but not after every single step.
            if left == self.storage.settings.engine_dispatch_backlog // 2:
                self.storage.dispatch.set()
        except Exception as error:
            self.storage.monitor.report(
                Happened.ACKNOWLEDGEMENT_FAILED, error, {"message_id": delivery.id}
            )

    @property
    def _places(self) -> int:
        return self.storage.settings.engine_concurrency

    @property
    def busy(self) -> int:
        """Places in use, also by handlers that nobody waits for any more."""
        return len(self._tasks.keys() | self._threads.keys())

    def _places_used(self) -> Mapping[str, float]:
        """For the metrics, from another thread. So everything is copied before it is looked at."""
        abandoned = [since for since in list(self._threads.values()) if since is not None]
        return {"step": len(self._tasks), "abandoned": len(abandoned)}

    def _took(self, phase: str, since: float, claim: Claim | None = None) -> None:
        seconds = monotonic() - since
        self.storage.monitor.observe("flowforge_step_phase_seconds", seconds, phase=phase)
        if claim:
            claim.took[f"{phase}_ms"] = round(seconds * 1000)

    @property
    def is_stuck(self) -> bool:
        """Whether every place is held by a handler that didn't end long after its time was over.

        Nothing in Python can end a thread. Only a new process gets the places back.
        """
        patience = self.storage.settings.engine_step_timeout_seconds
        abandoned = [since for since in self._threads.values() if since is not None]
        return len(abandoned) >= self._places and monotonic() - max(abandoned) > patience

    async def finish(self, seconds: float) -> int:
        """Wait for the steps that are being executed, then leave the others to their leases."""
        end = "stuck" if self.is_stuck else "stopped"
        self.storage.monitor.count("flowforge_worker_ends_total", end=end)
        try:
            return await self._finish(seconds)
        finally:
            for forget in self._forget_sources:
                forget()

    async def _finish(self, seconds: float) -> int:
        if not self._tasks:
            return 0
        _, unfinished = await asyncio.wait(self._tasks.values(), timeout=max(0, seconds))
        for task in unfinished:
            task.cancel()  # Without waiting: ending a connection that hangs takes seconds.
        if unfinished:
            logger.warning("Stopped during steps", extra={"steps": len(unfinished)})
        return len(unfinished)

    async def claim(self, message: StepMessage) -> Claim | None:
        """Reserve exactly this attempt of this step, or refuse the message."""
        began = monotonic()
        try:
            claim = await self._claim(message)
        except ClaimRefusedError as refusal:
            reason = str(refusal)
            self.storage.monitor.report(Happened.CLAIM_REFUSED, reason, message.about)
            return None
        self._took("claim", began, claim)
        self.storage.monitor.report(Happened.CLAIM_ACCEPTED, about=message.about)
        return claim

    async def _claim_together(self, messages: list[StepMessage]) -> list[Claim]:
        """Reserve all of these steps of one run, or none."""
        run_id = messages[0].run_id
        lease = Lease(self.owner, self.storage.settings.engine_lease_seconds)
        claimed_from, claims = monotonic(), list[Claim]()
        async with self.storage.transaction("claim") as session:
            with self.storage.monitor.locking():
                run = (await session.execute(_lock_for(messages[0]))).one_or_none()
            if run is None:
                return []
            plan = await self.storage.plan(session, run.workflow_id, run.workflow_version)
            saved = await load_locked_run(session, run_id, self.storage.states.get, plan)
            if not all(self._is_ready(message, plan, saved.execution) for message in messages):
                return []
            for message in messages:
                node, attempt = message.node_id, message.attempt
                event = StepStarted(node, attempt)
                _, saved = await save_event(session, plan, saved, event, lease=lease)
                sources = active_inputs(plan, saved.execution, node)
                operation = run.origin_run_id or run_id
                claims.append(Claim(run_id, plan, node, attempt, sources, operation))
            self.storage.keep_when_committed(session, saved)
        for claim in claims:
            self._ours_until[claim] = claimed_from + lease.seconds
        return claims

    def _is_ready(self, message: StepMessage, plan: ExecutionPlan, execution: Execution) -> bool:
        step = execution.steps.get(message.node_id)
        if step is None or step.state is not StepState.READY or step.attempt != message.attempt - 1:
            return False
        contract = plan.contracts[message.node_id]
        return (contract.name, contract.version) in self.handlers

    async def _claim(self, message: StepMessage) -> Claim:
        settings = self.storage.settings
        run_id, node, attempt = message.run_id, message.node_id, message.attempt
        claimed_from = monotonic()
        async with self.storage.transaction("claim") as session:
            with self.storage.monitor.locking():
                run = (await session.execute(_lock_for(message))).one_or_none()
            if run is None:
                raise ClaimRefusedError(await _why_not(session, message))
            with blaming(run_id):
                plan = await self.storage.plan(session, run.workflow_id, run.workflow_version)
                saved = await load_locked_run(session, run_id, self.storage.states.get, plan)
                step = saved.execution.steps[node]
                contract = plan.contracts[node]
                kind = (contract.name, contract.version)
            # If no worker has ever had a handler, the step fails with that reason.
            if kind not in self.handlers and await registry.is_known(session, kind):
                raise NotForUsError
            # Again, because the step may have changed while this waited for the lock.
            if step.state is not StepState.READY or step.attempt != attempt - 1:
                raise ClaimRefusedError(await _why_not(session, message))
            with blaming(run_id):
                lease = Lease(self.owner, settings.engine_lease_seconds)
                event = StepStarted(node, attempt)
                _, saved = await save_event(session, plan, saved, event, lease=lease)
                sources = active_inputs(plan, saved.execution, node)
            self.storage.keep_when_committed(session, saved)
        # Committed. Only from here on may the step be executed.
        claim = Claim(run_id, plan, node, attempt, sources, run.origin_run_id or run_id)
        self._ours_until[claim] = claimed_from + settings.engine_lease_seconds
        return claim

    async def renew(self) -> None:
        """Extend the lease of every step in progress, one by one so that nothing can deadlock."""
        seconds = self.storage.settings.engine_lease_seconds
        for claim, task in list(self._tasks.items()):
            asked_at = monotonic()
            async with self.storage.transaction("renew") as session:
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
                self.storage.monitor.count("flowforge_lease_renewals_total", result="renewed")
            elif not task.done():
                self.storage.monitor.count("flowforge_lease_renewals_total", result="gone")
                # Cancelled, or given up while PostgreSQL was away. Nobody wants the result.
                logger.info("Step is no longer needed", extra=claim.about)
                task.cancel()

    async def renew_regularly(self) -> None:
        while True:
            await asyncio.sleep(self.storage.settings.engine_lease_seconds / 3)
            try:
                await self.renew()
            except Exception:
                self.storage.monitor.count("flowforge_lease_renewals_total", result="failed")
                logger.exception("Leases could not be renewed")

    async def signal_regularly(self) -> None:
        """Pass calls for the dispatcher on to its process. Several at once become one."""
        while True:
            await self.storage.dispatch.wait()
            self.storage.dispatch.clear()
            try:
                await self.stream.signal()
            except Exception as error:
                # The dispatcher needs Redis too, and looks again anyway when it is back.
                self.storage.monitor.report(Happened.SIGNAL_FAILED, error)

    def _forget(self, claim: Claim) -> None:
        self._tasks.pop(claim, None)
        self._ours_until.pop(claim, None)
        if claim in self._threads:
            self._threads[claim] = monotonic()
            self.storage.monitor.count(
                "flowforge_handlers_abandoned_total", node_type=claim.node_type
            )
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
            began = monotonic()
            outcome = await self._save(claim, outputs, failure)
            self._took("save", began, claim)
            if outcome:
                self._report_finished(claim, outcome)
        except LeaseOverError:
            logger.warning("Result given up, because the lease is over", extra=claim.about)
        except Exception:
            # Nothing was saved. When the lease ends, the step is tried again or fails.
            logger.exception("Result could not be saved", extra=claim.about)

    def _report_finished(self, claim: Claim, outcome: str) -> None:
        about = claim.about | {"node_type": claim.node_type, "outcome": outcome} | claim.took
        level = logging.INFO if sum(claim.took.values()) >= SLOW_MS else None
        self.storage.monitor.report(Happened.STEP_FINISHED, about=about, level=level)

    async def _save(
        self, claim: Claim, outputs: Mapping[str, Any], failure: Failure | None
    ) -> str | None:
        try:
            return await self._insist(claim, lambda: self.record(claim, outputs, failure))
        except LeaseOverError:
            raise
        except Exception:
            # Repeating the step would end the same way, so it fails with a reason instead.
            message = "The result could not be saved. The log has the details."
            internal = self._fail(claim, FailureCode.INTERNAL_ERROR, message, unexpected=True)
            return await self._insist(claim, lambda: self.record(claim, {}, internal))

    async def _execute(self, claim: Claim) -> tuple[Mapping[str, Any], Failure | None]:
        settings = self.storage.settings
        began = monotonic()
        node = next(n for n in claim.plan.definition.nodes if n.id == claim.node)
        try:
            received, run_input = await self._insist(claim, lambda: self.load_inputs(claim))
            context = await self._insist(claim, lambda: self.load_context(node))
            self._took("load", began, claim)
        except LeaseOverError:
            raise
        except NodeError as error:
            return {}, self._fail(claim, error.code, error.message)
        except Exception:
            message = "The inputs could not be loaded. The log has the details."
            return {}, self._fail(claim, FailureCode.INTERNAL_ERROR, message, unexpected=True)
        # Only this task reports the handler, so that one that goes on isn't measured twice.
        outcome, handler_took, began = "failed", list[float](), monotonic()
        try:
            async with asyncio.timeout(settings.engine_step_timeout_seconds):
                work = partial(
                    execute_node,
                    node,
                    claim.plan.contracts[claim.node],
                    self.handlers,
                    received,
                    run_input=run_input,
                    operation=claim.operation,
                    max_bytes=settings.engine_max_data_bytes,
                    handler_took=handler_took.append,
                    context=context,
                )
                outputs = await self._run_in_thread(claim, work)
            outcome = "succeeded"
        except NodeError as error:
            return {}, self._fail(claim, error.code, error.message, not_before=error.not_before)
        except TimeoutError:
            outcome = "timeout"
            message = f"The node took longer than {settings.engine_step_timeout_seconds:g} seconds."
            return {}, self._fail(claim, FailureCode.TIMEOUT, message)
        except Exception:
            message = "The node failed unexpectedly. The log has the details."
            return {}, self._fail(claim, FailureCode.NODE_FAILED, message, unexpected=True)
        except asyncio.CancelledError:
            outcome = ""  # Nobody wants to know any more.
            raise
        finally:
            context.stop.set()  # A connector ends its request, if it is still waiting for it.
            self._measure_execution(claim, outcome, handler_took, began)
        return outputs, None

    def _measure_execution(
        self, claim: Claim, outcome: str, handler_took: list[float], began: float
    ) -> None:
        if not outcome:
            return
        self._took("execute", began, claim)
        if outcome == "timeout" and not handler_took:
            handler_took = [monotonic() - began]
        for seconds in handler_took:  # None if the step failed before its handler began.
            self.storage.monitor.observe(
                "flowforge_node_execution_seconds",
                seconds,
                node_type=claim.node_type,
                outcome=outcome,
            )

    def _fail(
        self,
        claim: Claim,
        code: FailureCode,
        message: str,
        *,
        unexpected: bool = False,
        not_before: float = 0,
    ) -> Failure:
        reference = uuid4()
        extra = claim.about | {"code": code, "reference": reference}
        logger.warning("Step failed", extra=extra, exc_info=unexpected)
        return Failure(code, message, reference, not_before)

    async def load_inputs(self, claim: Claim) -> tuple[Mapping[str, list[Any]], Any]:
        """Load what the steps before it sent, in the order of the connections."""
        needed = {(e.source, e.source_port) for edges in claim.sources.values() for e in edges}
        limit = self.storage.settings.engine_max_data_bytes
        async with self.storage.transaction("load") as session:
            if not needed:
                run_input = select(Run.input).where(Run.id == claim.run_id)
                return {}, await session.scalar(run_input)
            # As two arrays, because PostgreSQL refuses a list of thousands of pairs.
            nodes, ports = (
                literal(list(column), ARRAY(Text)) for column in zip(*needed, strict=True)
            )
            pairs = func.unnest(nodes, ports).table_valued("node_id", "port").render_derived()
            sent = (
                Step.run_id == claim.run_id,
                Step.node_id == pairs.c.node_id,
                # A reused step has its result in the run that executed it.
                StepOutput.run_id == func.coalesce(Step.reused_from_run_id, Step.run_id),
                StepOutput.node_id == Step.node_id,
                StepOutput.port == pairs.c.port,
            )
            # PostgreSQL adds up the sizes, so that nothing too large is ever loaded.
            size = func.sum(func.octet_length(cast(StepOutput.data, Text))).over()
            data_if_small = case((size <= limit, StepOutput.data))
            query = select(StepOutput.node_id, StepOutput.port, size, data_if_small).where(*sent)
            found = (await session.execute(query)).all()
            if found and found[0][2] > limit:
                message = f"The inputs together are larger than {limit // 1024} KiB."
                raise NodeError(FailureCode.INPUT_TOO_LARGE, message)
            data = {(node, port): value for node, port, _, value in found}
        return {
            port: [data[edge.source, edge.source_port] for edge in edges]
            for port, edges in claim.sources.items()
        }, None

    async def load_context(self, node: Node) -> Context:
        """What a connector needs, with its credential decrypted for this execution only."""
        settings = self.storage.settings
        # Shorter than the limit of the step, so that a request ends by itself before it.
        limit = settings.engine_step_timeout_seconds
        context = Context(
            settings.connector_allowed_private_hosts,
            limit - min(1.0, limit / 10),
            settings.engine_max_data_bytes,
        )
        wanted = node.settings.get("credential")
        if not node.type.startswith("http.") or not isinstance(wanted, str):
            return context
        async with self.storage.transaction("load") as session:
            found = await session.get(Credential, UUID(wanted))
        if found is None or found.secret is None:
            message = "The credential doesn't exist or is disabled."
            raise NodeError(FailureCode.INVALID_CONFIGURATION, message)
        vault = vault_of(settings)
        try:
            if vault is None:
                raise UnreadableSecretError
            values = vault.open(found.secret)
        except UnreadableSecretError:
            message = "This worker can't decrypt the credential. Check CREDENTIALS_KEY."
            raise NodeError(FailureCode.INVALID_CONFIGURATION, message) from None
        secret = Secret(found.kind, tuple(found.allowed_hosts), found.header, values)
        return replace(context, credential=secret)

    async def record(
        self, claim: Claim, outputs: Mapping[str, Any], failure: Failure | None
    ) -> str | None:
        """Save the result, the end of the attempt and everything that follows, all together.

        Return how the attempt ended, or None if that was decided before.

        While this waits for the run, other results of the same run join it. One transaction then
        saves them all, in the order in which they came, so the run is locked less often. If it
        fails, each is saved alone: a result that can't be saved must not harm the others.
        """
        mine = _Result(claim, outputs, failure, asyncio.get_running_loop().create_future())
        if (joining := self._joining.get(claim.run_id)) is not None:
            joining.append(mine)
            if await mine.saved:
                return mine.outcome
            await self._record([mine], [])
            return mine.outcome
        group, joining = [mine], list[_Result]()
        self._joining[claim.run_id] = joining
        try:
            await self._record(group, joining)
        except Exception as error:
            if len(group) == 1 or is_unavailable(error):
                raise
            await self._record([mine], [])
        finally:
            self._close(claim.run_id, joining)
            for other in [*group[1:], *joining]:
                if not other.saved.done():
                    other.saved.set_result(False)
        return mine.outcome

    def _close(self, run_id: UUID, joining: list[_Result]) -> None:
        """Nobody may join any more. The next result begins a new group."""
        if self._joining.get(run_id) is joining:
            del self._joining[run_id]

    async def _record(self, group: list[_Result], joining: list[_Result]) -> None:
        run_id, plan = group[0].claim.run_id, group[0].claim.plan
        ends = list[tuple[Decision, Retry | FinalReason | None]]()
        async with self.storage.transaction("save") as session:
            saved = await lock_run(session, run_id, self.storage.states.get, plan)
            self._close(run_id, joining)
            group.extend(joining)
            joining.clear()
            for result in group:
                claim, follows = result.claim, None
                if result.failure:
                    step = (claim.node, claim.attempt)
                    # A new random number for each try to save it. Only the saved one counts.
                    chance = random()  # noqa: S311 - it spreads retries, and isn't a secret
                    decision, saved, follows = await save_failure(
                        session, plan, saved, step, result.failure, chance=chance
                    )
                else:
                    event = StepSucceeded(claim.node, claim.attempt, frozenset(result.outputs))
                    decision, saved = await save_event(
                        session, plan, saved, event, outputs=result.outputs
                    )
                ends.append((decision, follows))
            self.storage.keep_when_committed(session, saved)
        for result, (decision, follows) in zip(group, ends, strict=True):
            result.outcome = self._ended(result, decision, follows)
            if not result.saved.done():  # It is if its step has been cancelled meanwhile.
                result.saved.set_result(True)

    def _ended(
        self, result: _Result, decision: Decision, follows: Retry | FinalReason | None
    ) -> str | None:
        claim, failure = result.claim, result.failure
        if failure and isinstance(follows, Retry):
            about = claim.about | {"delay_seconds": round(follows.delay_seconds, 3)}
            self.storage.monitor.report(Happened.RETRY_SCHEDULED, failure.code, about)
        if decision.ready:
            self.storage.dispatch.set()
        if decision.ignored:
            logger.info("Result ignored", extra=claim.about | {"reason": decision.ignored})
            return None
        if failure is None:
            return "succeeded"
        return "retry_scheduled" if isinstance(follows, Retry) else "failed"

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


def _lock_for(message: StepMessage) -> ReturningUpdate[UUID, int, UUID | None]:
    """Lock the run of a message, if it still names the next attempt of a step that is ready."""
    # Part of the statement that locks the run. So a copy, of which there may be many, costs
    # neither the lock nor the state of the whole run.
    is_next = exists().where(
        Step.run_id == message.run_id,
        Step.node_id == message.node_id,
        Step.state == StepState.READY,
        Step.attempt == message.attempt - 1,
    )
    return (
        update(Run)
        .where(Run.id == message.run_id, Run.state == RunState.RUNNING, is_next)
        .values(claimed_at=func.clock_timestamp())
        .returning(Run.workflow_id, Run.workflow_version, Run.origin_run_id)
        .execution_options(synchronize_session=False)
    )


async def _why_not(session: AsyncSession, message: StepMessage) -> str:
    """Name the reason why a message was refused. The decision has been made before."""
    if await session.scalar(select(Run.state).where(Run.id == message.run_id)) != RunState.RUNNING:
        return "run_not_running"
    attempt = await session.scalar(
        select(Step.attempt).where(Step.run_id == message.run_id, Step.node_id == message.node_id)
    )
    if attempt is None:
        return "unknown_step"
    if message.attempt > attempt + 1:
        return "unknown_attempt"  # Such as after restoring an older backup.
    if message.attempt <= attempt:
        # The same message once more, or one about an attempt that is long over.
        return "duplicate" if message.attempt == attempt else "outdated"
    return "step_not_ready"
