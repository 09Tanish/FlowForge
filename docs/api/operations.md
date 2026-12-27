# Operations API

How the workers and the queue are doing at this moment, for the people who run FlowForge. It is read-only and counts on demand: nothing is
collected over time, which is milestone 2D. General rules are in [workflows](workflows.md#rules-for-every-request).

| Request | Purpose | Success |
| --- | --- | --- |
| `GET /operations` | Read the state of the workers and the queue | 200 |

```bash
curl http://localhost:8000/api/v1/operations
```

This is the answer of a test system with two workers, after a third one was killed. One of the two was left out here:

```json
{
  "orchestrator_active": true,
  "runs": {"pending": 0, "running": 2, "parked": 0},
  "steps": {"waiting": 58, "oldest_waiting_seconds": 0.788778, "waiting_for_retry": 0, "active_leases": 8, "expired_leases": 0, "recovered_last_day": 4},
  "workers": {"starting": 0, "healthy": 2, "draining": 0, "offline": 1, "capacity": 8, "busy": 4},
  "claims": {"accepted": 43, "refused": 0, "duplicates": 0, "declined": 0},
  "worker_list": [
    {
      "id": "41309764-611b-4490-8603-d6e82f24acec",
      "name": "b2840a810563",
      "version": "0.1.0",
      "state": "healthy",
      "ended": null,
      "node_types": ["core.condition@1", "core.constant@1", "core.manual_start@1", "core.map_fields@1", "core.merge@1", "core.pass_through@1"],
      "capacity": 4,
      "busy": 4,
      "active_leases": 4,
      "started_at": "2026-12-24T13:57:38.468277Z",
      "last_heartbeat_at": "2026-12-24T13:57:41.567972Z"
    },
    {
      "id": "a8b7f690-26b3-47d4-b789-7308dc9c9659",
      "name": "1b1a18631b2d",
      "version": "0.1.0",
      "state": "offline",
      "ended": "silent",
      "node_types": ["core.condition@1", "core.constant@1", "core.manual_start@1", "core.map_fields@1", "core.merge@1", "core.pass_through@1"],
      "capacity": 4,
      "busy": 0,
      "active_leases": 0,
      "started_at": "2026-12-24T13:57:25.933624Z",
      "last_heartbeat_at": "2026-12-24T13:57:27.990074Z"
    }
  ]
}
```

The other worker had begun its steps after its last report, so `busy` is 4 and `active_leases` is 8.

## What the numbers mean

| Field | Meaning | When to worry |
| --- | --- | --- |
| `orchestrator_active` | A process holds the [leadership](../architecture/dispatcher-ownership.md). Asked from PostgreSQL itself. | `false` for more than 10 seconds: no run starts and nothing is sent |
| `runs` | Runs that haven't ended | `pending` grows: no orchestrator, or `ENGINE_MAX_ACTIVE_RUNS` is reached |
| `runs.parked` | Those of the running runs that only [wait for a retry](../architecture/retry-scheduling.md#parked-runs). They don't count for `ENGINE_MAX_ACTIVE_RUNS`. | Stays high although the times have passed: they wait for [places](../architecture/retry-scheduling.md#places) |
| `steps.waiting` | Ready, but not claimed yet. They wait in PostgreSQL, and at most a few of them in Redis. | It grows: there are too few workers |
| `steps.oldest_waiting_seconds` | Since when the oldest of them has been ready, or `null` | Long, while workers have free places: see [below](#waiting-steps-and-free-places) |
| `steps.waiting_for_retry` | Failed, and tried again later. They aren't part of `steps.waiting`. Always 0 while [retries are switched off](../architecture/phase-2c-readiness.md#the-switch). | Growing: a service that many workflows use is away |
| `steps.active_leases` | Attempts that a worker is executing | |
| `steps.expired_leases` | Attempts whose worker is gone | More than 0 for longer than a few seconds: no orchestrator recovers them |
| `steps.recovered_last_day` | Attempts of the last day that were lost, and whose steps became ready again. A step that [must not be repeated](../architecture/distributed-recovery.md#the-rule) fails instead and isn't counted. | Growing: workers crash, or lose their connection |
| `workers` | How many are in each [state](../architecture/worker-registry.md#states), and their places together. `offline` are those of the last day. | `healthy` is lower than the number that you started |
| `claims.accepted` | Steps that were claimed | |
| `claims.refused` | Messages that were out of date, of which `duplicates` were copies of a step that had been claimed | Nearly as many as `accepted`: more than one dispatcher, or `ENGINE_RECONCILE_SECONDS` is shorter than the time in the queue |
| `claims.declined` | Left for a worker that knows the type of node | Growing: some workers are older or newer than others |
| `worker_list` | At most 100 workers, those that reported last first. `id` belongs to the process, `name` to the container. | |

- **It is up to 5 seconds old.** Workers report their state, their busy places and their claims in that interval. The leases, runs and steps are exact.
- A worker that was killed can't say so. It becomes `offline` with `ended: "silent"` after 15 seconds without a report. **Its steps are recovered by their leases**, not by this.
- `claims` adds up what the workers of the last day have counted since they started. So it becomes smaller when a worker is forgotten.
- `busy` counts places. A handler that didn't end in time keeps its place, although its step has already failed, so `busy` can be higher than
  `active_leases`.

## Waiting steps and free places

If steps wait although workers have free places, look at these in this order:

1. `orchestrator_active` is `false`: start one, and read its log.
2. `claims.declined` grows: no healthy worker has the type of node in its `node_types`.
3. Redis can't be reached: `GET /ready` says so. Steps wait in PostgreSQL and continue on their own.
4. None of these: a message was lost. It is sent again after `ENGINE_RECONCILE_SECONDS`, 30 by default.

## What it doesn't show

Names of workflows, inputs, outputs, addresses, passwords and error texts. The names of workers are names of containers. There is no sign-in yet, so
[nobody else may reach the API](../KNOWN_ISSUES.md).
