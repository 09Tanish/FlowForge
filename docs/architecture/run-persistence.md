# Run persistence

How the state of a run is saved, and how it can be continued. The [engine](execution-engine.md)
uses this for every step.

## What is saved

| Part of the core's state | Where |
| --- | --- |
| `Execution.run` | `runs.state` |
| `Step.state`, `Step.attempt` | `steps` |
| `Step.outputs`, the used ports | The rows of `step_outputs` |

`load_execution` puts them together again as the core's `Execution`. After every event, tests load the saved
state, compare it with what the core decided, and pass it to `recover`, which refuses a state that contradicts
itself. This also happens in runs with random successes, failures and lost workers.

## Only what changed is written

An event updates the steps that it changes, and no others. A test compares the internal row versions of
PostgreSQL to prove it. All changes of one event are parts of one statement. The core decides from the state of the whole run. A process reads it once, and
then only [what has changed since](execution-engine.md#the-cache). The data that steps sent is never read for a decision.

The time **without** that memory, measured on 2026-12-22 in Phase 1C.1 in the development container (4 cores, PostgreSQL 17.12 in Docker, one client), for a chain
of steps. The numbers show the growth. They aren't promises.

| Steps | Create a run | Save one event, median |
| --- | --- | --- |
| 10 | 36 ms | 8 ms |
| 100 | 21 ms | 9 ms |
| 1,000 | 186 ms | 13 ms |
| 10,000 | 628 ms | 41 ms |

Each process therefore keeps states in memory. How long complete runs take is in the
[engine benchmark](../benchmarks/phase-1c-engine.md).

## Continuing after a crash

Everything needed is saved: the version, the input, the state of each step, the outputs and the attempts with their
leases. [Crash recovery](crash-recovery.md) explains each moment.

## Prepared for later

| Feature | What is there | What is missing |
| --- | --- | --- |
| Replay, history, visual debugging | Ordered events with node and attempt, and all outputs | An interface |
| Redis Streams, since milestone 2A | `dispatched_at` and its index | – |
| Duration of a node | Start and end of each attempt | An evaluation |
| Cost of a node | One row for each attempt | A column, once something has a cost |
| Simulation | The core plans without a database | Example outputs |

## Keeping and deleting

Runs are deleted [90 days after their end](retention.md), if that is switched on. Otherwise the tables only grow. Deleting a row
in `runs` removes everything that belongs to it, and never a version or workflow.
