# Why is my run slow?

Ask FlowForge. It keeps the times of every attempt, so this also works for a run from last month.

```bash
curl -s http://localhost:8000/api/v1/runs/<run-id>/timeline | jq '{state, elapsed_ms, main_phase, phases, slowest: [.slowest[] | {node_id, attempt, queue_ms, executing_ms}]}'
```

`main_phase` names what took most of the time. [All fields](../api/runs.md#timeline).

| `main_phase` | What it means | What to look at | What helps |
| --- | --- | --- | --- |
| `place` | The run waited before anything began | Is an orchestrator active: `sum(flowforge_leader)` is 1? How many runs are active? | Start an orchestrator. If there are many active runs, more workers, or a larger `ENGINE_MAX_ACTIVE_RUNS`. |
| `queue` with `dispatched_at` | The step was sent, and no worker took it | `places_exhausted` in the logs of the workers, and the list of workers | More workers, or a larger `ENGINE_CONCURRENCY` |
| `queue` without `dispatched_at` | The step wasn't even sent | `dependency_lost` with Redis in the log of the orchestrator. Otherwise the queue is full, which is the case above. | Start Redis again |
| `executing` | A step itself took long | `slowest`, and `step_finished` in the log of the worker, see below | Improve that step, or split it |
| `lost` | A worker disappeared, and FlowForge waited until its lease ended | `attempt_lost` and `worker_silent` in the log of the orchestrator | Find out why the worker ended. Usually memory. |
| `retry` | A step failed temporarily, and waited for its next attempt | `error_code` of the attempts | Repair the service, or change the delay in the workflow |
| `other` | The moments between steps. Large only in runs with thousands of steps, or from a time that wasn't saved. | The number of steps | Combine small steps |

## A step took long

`executing_ms` includes loading the inputs, the work of the node, and saving the result. The worker that executed it logs each part if the whole took at least a second:

```json
{"level": "INFO", "message": "Step finished", "run_id": "…", "node_id": "report", "attempt": 1, "event": "step_finished", "node_type": "core.pass_through@1", "outcome": "succeeded", "claim_ms": 4, "load_ms": 3, "execute_ms": 1002, "save_ms": 6}
```

| Large | Reason |
| --- | --- |
| `execute_ms` | The node itself |
| `load_ms` | Large inputs, or PostgreSQL is slow |
| `claim_ms` or `save_ms` | Usually another step of the same run was being saved: only one can be at a time. See `flowforge_db_run_lock_wait_seconds`. |

`LOG_LEVEL=DEBUG` shows this for every step.

## From a request to its run

Every answer of the API has an `X-Request-ID`. The log of the API has it in the entry `run_created`, with the run:

```bash
docker compose logs --no-log-prefix api | jq -R 'fromjson? | select(.event == "run_created" and .request_id == "<request-id>") | .run_id'
```

And everything that the engine said about a run:

```bash
docker compose logs --no-log-prefix orchestrator worker | jq -R 'fromjson? | select(.run_id == "<run-id>")'
```

## What it can't show

- The wait before the first of several attempts isn't saved. It is `null`, and part of `other`.
- The repeated request of an old `Idempotency-Key` gives the old run. Its timeline is short although you have waited long: look at `created_at`.
- A run that is still pending has no steps yet, so only `place`.
