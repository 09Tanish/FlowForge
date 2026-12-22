# Run persistence

How the state of a run is saved, and how it can be continued. **Nothing executes runs yet**: every new run
stays `pending` until Phase 1C.2.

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
PostgreSQL to prove it. The state of a run is **read** completely for each event, because the core decides from
all of it. The data that steps sent is never read for a decision.

Measured on 2026-12-22 in the development container (4 cores, PostgreSQL 17.12 in Docker, one client), for a chain
of steps. The numbers show the growth. They aren't promises.

| Steps | Create a run | Save one event, median |
| --- | --- | --- |
| 10 | 36 ms | 8 ms |
| 100 | 21 ms | 9 ms |
| 1,000 | 186 ms | 13 ms |
| 10,000 | 628 ms | 41 ms |

A step needs two events, so a chain of 10,000 steps would spend about 14 minutes on saving alone. Up to about
1,000 steps, the size of the run hardly matters.

Phase 1C.2 can keep the state of a run in memory between events, as long as it holds the run alone. It has to
be loaded again after a restart. This isn't built, because no measurement demands it yet.

## Continuing after a crash

Everything needed is saved: the version, the input, the state of each step, the outputs and the open attempts.

| Crash | What is found | What Phase 1C.2 has to do |
| --- | --- | --- |
| While creating a run | No run | Nothing. The client repeats its request. |
| Before `StepStarted` was saved | A ready step | Claim it |
| After `StepStarted`, before the result | A running step with an open attempt | Send `StepLost` when its lease has expired |
| While saving a result | The state before it | The same |
| After saving a result | The next steps are ready | Claim them |

### Prerequisites for Phase 1C.2

These don't exist yet:

1. **Leases.** `step_attempts` needs the time at which a claim expires, and who holds it. That is a new
   migration.
2. **Claiming** with `FOR UPDATE SKIP LOCKED`. The index on ready steps exists.
3. **Finding work after a start**: pending and running runs. An index for it should come with the query.
4. **Why a step failed.** An attempt records that it failed, but not the reason. The reason must not contain
   secrets or data.
5. **Limits and type checks for outputs.** The core's contract asks for the types. `record_event` checks only
   that the ports match.
6. **A tool to cancel a run.** The core and the storage know it, and there is no endpoint.

## Prepared for later

| Feature | What is there | What is missing |
| --- | --- | --- |
| Replay, history, visual debugging | Ordered events with node and attempt, and all outputs | An interface |
| Redis Streams, Phase 2 | `dispatched_at` and its index | Sending and the sweep |
| Duration of a node | Start and end of each attempt | An evaluation |
| Cost of a node | One row for each attempt | A column, once something has a cost |
| Simulation | The core plans without a database | Example outputs |

## Keeping and deleting

Nothing deletes runs yet, so the tables only grow. A retention rule needs the owner's decision. Deleting a row
in `runs` removes everything that belongs to it, and never a version or workflow.
