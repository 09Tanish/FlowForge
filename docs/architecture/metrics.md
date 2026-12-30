# How metrics work

**Built in Phase 2D.1.** What each of the 72 metrics means is in the [catalogue](metrics-catalogue.md), and how to switch them on in the [guide](../development/monitoring.md).
The decisions behind this are in [decision 0013](../decisions/0013-observability-and-reliability.md).

```mermaid
flowchart LR
    subgraph process["Each process: API, orchestrator, worker"]
        code["API and shared code"] --> metrics
        engine["Engine"] --> monitor["Monitor"] --> metrics["metrics.py<br>numbers in memory"]
        monitor --> log["Log and registry,<br>as before"]
        metrics --> port["GET /metrics<br>own port, own thread"]
    end
    pg[("PostgreSQL")] -- "snapshot, every 15 s,<br>only the active orchestrator" --> metrics
    prometheus["Prometheus<br>optional"] -- "every 15 s" --> port
```

## The parts

| Part | What it does |
| --- | --- |
| `metric_catalogue.py` in `packages/shared` | The catalogue as data: name, type, roles, and the complete list of values of each label |
| `metrics.py` in `packages/shared` | The only module that knows Prometheus. Counts, checks labels, answers `GET /metrics`. |
| `Monitor` in the engine | The one place that the engine tells what happens. It logs and counts as before, and passes numbers on. |
| `snapshot.py` in the engine | Asks PostgreSQL and Redis for the state, only while this orchestrator is the active one |

## Rules

1. **Off without `METRICS_PORT`.** Then no port is opened, the library isn't even loaded, and every call returns at once. The dispatcher's search has one more column in any case, because a second
   version of that query would be harder to keep right.
2. **A metric never decides anything**, and an error in measuring never reaches the work. It is logged once for each metric, without the value, and swallowed. If the port is in use, the process
   says so and works without metrics.
3. **An event is counted after its commit.** `when_committed` keeps it until PostgreSQL has confirmed the transaction. After a rollback it is forgotten. If the process dies in between, or the
   answer to the commit is lost, the metric misses the event, and PostgreSQL doesn't. The transaction then counts as `failed`.
4. **A label has a list.** A value that isn't in it becomes `other` where the catalogue has that, and otherwise isn't counted. So an ID, a name or a message can't become a label, even by mistake.
5. **Only the active orchestrator has a state.** The state metrics appear when it becomes active and disappear at the end of its term. A standby shows `flowforge_leader 0` and none of them.
6. **An old number says that it is old.** If the snapshot fails, the last numbers stay, and `flowforge_snapshot_age_seconds` grows. Without any success the age counts from the start of the term.
   Table sizes and open failures are asked only every 5 minutes. If that fails, they disappear, and are asked again after a minute.

## What to know about the numbers

- **The snapshot borrows one of the three connections of the orchestrator**, for a second at most for each query. In theory a loop waits for it then. In the review, none of 1,724 requests for a connection
  waited longer than 0.1 seconds, although the snapshot had one nearly all the time.
- **`flowforge_dependency_up` is about answers.** A full pool or a statement that PostgreSQL ended isn't an outage. A transaction that reaches its own time limit is shown as one until the next success, because a
  long lock and a dead server look the same.
- **The lock on a run is measured where somebody queues for it.** Whoever skips runs in use doesn't wait, and isn't in these numbers.
- **`failed` transactions aren't an alarm.** They include claims that were refused on purpose, such as those of a second message for the same step.
- **Cancelled steps are counted a moment later.** Cancelling works without the definition, so the types are asked afterwards, for one run after another. If that fails, they count as `other`. If the process ends
  before, all runs that still wait for it are missing. After very many cancellations at once these can be many.
- **Events are entered in groups.** Each number and duration is only noted at first, and up to 100 are entered together, always before an answer. One at a time cost several times as much in the real processes. An answer has all of them, except one that is being entered at that moment. A transaction hands over the times of its statements when it ends, so the statements of a transaction that is still open are missing until then.
- **Delivery compares two clocks**, that of Redis and that of the worker. If they differ, so does the number.

## The port

`GET /metrics` has its own port and thread, so it answers while the event loop is busy or PostgreSQL is away. It serves 50 readers at the same time, and hangs up on others.
The port has no sign-in, answers no other path and changes nothing. It is bound to `127.0.0.1`
unless `METRICS_HOST` says something else, which only the [optional Compose file](../development/monitoring.md) does, inside its network. **Never publish it.** It isn't part of the API: not under
`/api/v1`, not in the OpenAPI document.

A process has one set of numbers. If one engine has both roles (`ENGINE_ROLE=all`), it shows the metrics of both, and `flowforge_build_info` says `role="all"`.

## Adding a metric

A new metric needs a row in the catalogue, an entry in `metric_catalogue.py`, a test that proves its value, and an answer to the question which decision it helps with. A test compares the
catalogue with the code, and fails if one of them is missing.
