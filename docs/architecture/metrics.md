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

1. **Off without `METRICS_PORT`.** Then no port is opened, the library isn't even loaded, and every call returns at once.
2. **A metric never decides anything**, and an error in measuring never reaches the work. It is logged once for each metric, without the value, and swallowed. If the port is in use, the process
   says so and works without metrics.
3. **An event is counted after its commit.** `when_committed` keeps it until PostgreSQL has confirmed the transaction. After a rollback it is forgotten. If the process dies in between, the metric
   misses one event, and PostgreSQL doesn't.
4. **A label has a list.** A value that isn't in it becomes `other` where the catalogue has that, and otherwise isn't counted. So an ID, a name or a message can't become a label, even by mistake.
5. **Only the active orchestrator has a state.** The state metrics appear when it becomes active and disappear at the end of its term. A standby shows `flowforge_leader 0` and none of them.
6. **An old number says that it is old.** If the snapshot fails, the last numbers stay, and `flowforge_snapshot_age_seconds` grows. Without any success the age counts from the start of the term.

## The port

`GET /metrics` has its own port and thread, so it answers while the event loop is busy or PostgreSQL is away. The port has no sign-in, answers no other path and changes nothing. It is bound to `127.0.0.1`
unless `METRICS_HOST` says something else, which only the [optional Compose file](../development/monitoring.md) does, inside its network. **Never publish it.** It isn't part of the API: not under
`/api/v1`, not in the OpenAPI document.

A process has one set of numbers. If one engine has both roles (`ENGINE_ROLE=all`), it shows the metrics of both, and `flowforge_build_info` says `role="all"`.

## Adding a metric

A new metric needs a row in the catalogue, an entry in `metric_catalogue.py`, a test that proves its value, and an answer to the question which decision it helps with. A test compares the
catalogue with the code, and fails if one of them is missing.
