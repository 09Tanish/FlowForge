# Following one run through all processes

**Proposed for Phase 2D. Not built.** It belongs to [decision 0013](../decisions/0013-observability-and-reliability.md), which waits for the owner.

## The proposal in short

1. **FlowForge already has the best trace of a run: PostgreSQL.** Every attempt has a row with its worker and its times. An endpoint shows them as a timeline. This covers *all* runs, also those from last month, and needs no other service.
2. **The logs get the identities that are missing**, so that a request leads to its run and an entry of a worker leads to its step.
3. **OpenTelemetry is optional and comes last.** Its place is prepared: the trace ID follows from the run ID, so **no message, table or transaction changes for it**.

## What identifies what

| Identity | Example | Made by | Lives in | Used for |
| --- | --- | --- | --- | --- |
| Request ID | `X-Request-ID` | The caller or the API | Logs of the API | From a request to its run. **Missing today**, see [below](#the-missing-link-from-the-request) |
| Run ID | UUID | API | Everywhere | **The main identity.** Each run is one trace. |
| Step and attempt | `charge`, 2 | Core | PostgreSQL, message, logs | One attempt is one span |
| Worker | UUID of the process | Worker | `lease_owner`, registry, logs | Which process executed it |
| Lineage | `origin_run_id`, `recovers_run_id` | API | PostgreSQL | From one run to the ones that continue it |
| Original operation | The key that a node passes to a service, from the run, step and attempt that first used it. See [the operation](linked-recovery.md). | Core | PostgreSQL | The same outside effect, across attempts and runs |
| Trace ID | 16 bytes | **Calculated** from the run ID | Nowhere: anybody can calculate it again | Only for OpenTelemetry |

## How the context crosses each border

| Border | How it crosses | What changes |
| --- | --- | --- |
| Caller → FastAPI | `X-Request-ID` as today. `traceparent` is only read when tracing is on, and becomes a **link**, never the parent: a stranger must not decide what is recorded. | – |
| FastAPI → PostgreSQL | The run is a row. The log entry "Run created" has both IDs, and is written **after the commit**. | One log entry |
| PostgreSQL → dispatcher → Redis | The message has the run, step and attempt since 2A. **Nothing is added.** | Nothing |
| Redis → worker | The worker calculates the trace ID from the run ID | Nothing |
| Worker → thread of the handler | Python's `contextvars`, copied when the thread starts | Only in the logs |
| Attempt → next attempt | Same run, so same trace. The number tells them apart. | Nothing |
| Run → recovery run | A new run is a new trace, with a **link** to the one it continues | Nothing |

Why the [minimal message](message-contracts.md) stays as it is: a message can be sent twice, by different orchestrators, or be created again from PostgreSQL after Redis lost everything. A context inside it would then be another one or none. What
follows from the run ID survives all of that. Losing Redis also loses no trace.

A broker is where traces usually break. The conventions of OpenTelemetry for messaging are [still in development](https://opentelemetry.io/docs/specs/semconv/messaging/messaging-spans/), and [measurements from December 2026](https://www.cncf.io/blog/2026/12/25/when-opentelemetry-context-survives-a-message-broker-and-when-it-doesnt/)
show that consumers of several libraries begin a new trace without any error. FlowForge avoids the question instead of answering it.

## The timeline of a run

**New, only reads, no new table: `GET /runs/{run_id}/timeline`**, page by page like the [events](../api/runs.md).

| Phase | From | To | Stored today? |
| --- | --- | --- | --- |
| Waiting for a place | `runs.created_at` | `runs.started_at` | Yes |
| Waiting to be sent | `steps.ready_at` | `steps.dispatched_at` | Yes, **but only of the latest attempt** |
| Waiting for a worker | `steps.dispatched_at` | `step_attempts.started_at` | The same |
| Executing | `step_attempts.started_at` | `step_attempts.finished_at` | Yes, for every attempt. It includes loading the inputs and waiting for the lock before saving. |
| Waiting for a retry | `step_attempts.finished_at` | event `step_retry_due` | Yes |

- It answers *Why is this workflow slow?* with four sums (waiting for a place, for a worker, executing, waiting for retries) and a list of the slowest steps.
- **What it can't show:** how the time inside "executing" is divided between the handler and FlowForge, and the waiting times of earlier attempts. Those times were measured by the worker and are then forgotten. The log entry "Step finished" keeps them, see [logging](#structured-logs).
  Saving them in PostgreSQL would need a migration and write more in each transaction, so it isn't proposed.
- Clocks: nearly all of these times come from the clock of PostgreSQL, so different machines don't matter. Durations inside a worker use its own steady clock.

## Structured logs

Every entry stays one line of JSON. **New:** a field `event` with a fixed name, so that a search doesn't depend on a sentence, and fields for durations.

| Category | Today | Proposed `event` | Level | New fields |
| --- | --- | --- | --- | --- |
| Start and stop | Yes, API and engine | `process.started`, `process.stopped` | INFO | `role`, `version`, and the settings that aren't secret |
| Publishing a workflow | **Only as a request** | `workflow.published` | INFO | `workflow_id`, `version`, `request_id`, number of steps |
| Creating a run | **Only as a request** | `run.created` | INFO | `run_id`, `request_id`, `recovers_run_id` |
| Start and end of a run | Yes | `run.started`, `run.finished` | INFO | `state`, `code`, `queue_ms`, `duration_ms`, `steps` |
| End of an attempt | **Only if it failed** | `step.finished` | DEBUG, and INFO if slower than 1 second or failed | `attempt`, `worker`, `outcome`, `delivery_ms`, `local_ms`, `claim_ms`, `load_ms`, `execute_ms`, `save_ms` |
| Registering a worker | **No** | `worker.registered` | INFO | `worker`, `places` |
| Health of a worker | Silent ones only | `worker.silent`, `worker.stuck` | WARNING | Age of the last report |
| Dispatching | DEBUG | `step.sent`, `messages.failed` | DEBUG, WARNING | `reason` |
| Claims | DEBUG, refused ones INFO | `claim.accepted`, `claim.refused` | DEBUG, INFO | `reason` |
| Lost leases | Yes | `attempt.lost`, `leases.not_renewed` | WARNING | `overdue_ms` |
| Retries | Yes | `retry.scheduled`, `retry.due` | INFO, DEBUG | `code`, `delay_ms`, `late_ms` |
| Cancelling | **Only as a request** | `run.cancelled` | INFO | `run_id`, `request_id` |
| PostgreSQL and Redis | Yes, once for each outage and loop | `dependency.lost`, `dependency.back` | WARNING, INFO | `dependency`, `outage_ms` |
| Leadership | Taking and losing it | `leader.taken`, `leader.lost` | INFO | – |
| Exhausted resources | **No** | `pool.exhausted`, `places.exhausted` | WARNING | `used`, `limit` |

Rules:

- **What protects data today stays:** no inputs, outputs, settings or messages of exceptions, only our frames, no secrets in the settings that are logged. A test sends a known secret through every new event and searches the output for it.
- **Volume.** [Measured](../benchmarks/phase-2d-baseline.md#logs): a run leaves two entries, about 400 bytes together. Entries for each step would be about 300 bytes each, 3 GB for ten million steps. So they are DEBUG, except for slow and failed ones.
- **No sampling of logs.** A missing entry can't be told from an event that didn't happen. The level is the control.
- **No duplicates.** The process whose transaction saved something writes the entry, after the commit. An outage is reported once for each loop, as today, and a pool or a place that is exhausted at most once a minute with the number of times.
- **Retention isn't FlowForge's job.** It writes to standard output. Docker keeps that **without a limit** by default. Recommended is `max-size: 10m`, `max-file: 5` for each container. That is a setting of Compose, so it is a proposal for 2D.1 and not part of this document's change.

### The missing link from the request

Today the access log knows the request ID and the path, but not which run came out. `run.created` closes the gap without a new column. Storing the request ID with the run would survive the end of the logs, but needs a
migration and stores something that a stranger chose. Not proposed.

## OpenTelemetry

| Question | Finding | Proposal |
| --- | --- | --- |
| What would it add? | A picture across FlowForge **and** the services that nodes call. Until Phase 4 no node calls any. | Prepare it, but don't build it in 2D |
| What does it cost? | [Measured](../benchmarks/phase-2d-baseline.md#what-a-measurement-costs): 43 µs for each recorded span, 6 µs for one that isn't sampled, 17 MiB of memory for each process | Acceptable for a sample |
| What does it need? | SDK and exporter, which are 15 packages, a collector, and a store for traces | Not before somebody needs it |
| Metrics through it? | [Measured](../benchmarks/phase-2d-baseline.md#what-a-measurement-costs): 5.4 µs for a counter instead of 0.2 to 1.2. The exporter for Prometheus is a beta. | No |

### If it is built

- **Trace:** one for each run. **Trace ID:** the 16 bytes of the run ID.
- **Spans:** `run`, and for each attempt `step` with the children `claim`, `load`, `execute`, `save`. Their attributes are the identities above and the labels of the [metrics](metrics-catalogue.md). **Never** inputs, outputs, settings, names that users chose, or messages of errors. SQL statements aren't
  recorded, not even without parameters.
- **Long runs:** a span exists in the memory of a process until it ends. A run can last for days and is touched by many processes, so nobody can hold its span. The span `run` is written **at the end**, by the process that saved the end, with both times
  from PostgreSQL. Until then the attempts appear without a parent, which tools show as an incomplete trace.
- **Retries and recovery runs:** all attempts are in one trace. A recovery run links to the run that it continues, so a chain isn't one endless trace.
- **Sampling:** decided from the run ID, so every process comes to the same answer without asking.

> **A trap that was found while preparing this.** The usual sampler (`TraceIdRatioBased`) looks at the last 8 bytes of the trace ID. In a random UUID, two bits there are fixed. With 100,000 run IDs it recorded **nothing** at 1, 10, 40 and 50 %, 39.9 % at
> 60 %, and **everything** at 75 and 90 %. Nothing reports that. The last 7 bytes are random: with them the same ratios gave 0.97, 9.98, 39.9 and 49.8 %, and 60.0, 75.1 and 89.9 %. FlowForge needs a sampler of its own, of about five lines, with a test for the ratio.

- **Failed runs:** whether a run fails is only known at its end, so a sample at the start misses most failures. Keeping all failed ones needs a collector that waits for the end of each trace (*tail sampling*), which can't wait for days. **The timeline from PostgreSQL covers every failed run**, so this isn't needed.
- **When the collector is away:** a bounded queue in memory, whose oldest spans are thrown away and counted. A step never waits for tracing.

## Example: a step that was slow

1. `flowforge_step_phase_seconds{phase="local"}` shows a P99 of several seconds: steps wait inside workers.
2. `GET /runs?state=running` and the timeline of a slow run show a long time *waiting for a worker*, with one worker ID.
3. The log of that worker, `event="step.finished"` with `local_ms` above 1,000, and before it one with a `claim_ms` just as long and **another** `run_id`: that is the locked run that held everybody up.

Today only the second step is possible, by reading rows by hand.
