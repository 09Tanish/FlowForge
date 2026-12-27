# 0013: Seeing what happens, measuring it, and proving that it lasts

- **Status:** **Accepted by the owner on 2026-12-27**, with the recommendations O-1 to O-12. Nothing is built, and each milestone needs its own approval.
- **Belongs to:** Phase 2D. Carries out P2-8 of [decision 0009](0009-redis-delivery.md) (`/metrics` in the Prometheus format) and P2-9 (measure the throughput of one large run again).
- **Details:** [assessment, bottlenecks, targets and milestones](../architecture/phase-2d-readiness.md) · [metrics](../architecture/metrics-catalogue.md) · [tracing and logs](../architecture/distributed-tracing.md) ·
  [capacity](../architecture/capacity-planning.md) · [dashboards](../architecture/operational-dashboards.md) · [reliability tests](../architecture/reliability-testing.md) · [backup](../architecture/backup-restoration.md) · [measurements](../benchmarks/phase-2d-baseline.md)

## Context

FlowForge survives nearly every breakdown that was tried. But an operator can't see much of it. `GET /operations` shows this moment and has no history. The processes count what happens, and only write it down when they stop. No duration of a
transaction, a claim or a handler is measured anywhere, and the logs don't connect a request with its run.

Two weaknesses are known and wait for 2D: one locked run delays other work by up to 8.7 seconds, and one large run doesn't get faster with more workers.

## The options

Costs were [measured](../benchmarks/phase-2d-baseline.md#what-a-measurement-costs) on this machine, everything else is a judgement.

| | A: Own metrics only | B: Prometheus format | C: OpenTelemetry | D: JSON logs | E: Grafana dashboards | F: Store for traces and logs | G: Analysis from PostgreSQL |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Purpose** | Counters in our own code, shown by the API | The same numbers in a format that others can collect | Traces and metrics across services | What happened to one run | Charts and alerts | Searching across processes and time | The history of every run, exactly |
| **Benefits** | No dependency | Everybody can read it. Histograms are correct. | One picture with foreign services | Exists already | Quick answers for operators | Convenient with many machines | Complete, survives everything, exists already |
| **Disadvantages** | Histograms, escaping and process numbers written by hand, and then nobody can read them | One dependency. Each process has its own numbers. | 15 more packages for traces, exporter for Prometheus is a beta | No sums, no trend | Needs Prometheus and Grafana | Two or three more services | Knows only what was saved: no waiting inside a worker, no memory |
| **Complexity** | Medium, all of it ours | **Low** | High | Low | Medium | High | Low |
| **Cost while running** | 0.1 µs for each event | 0.2 to 1.2 µs, + 9 MiB for each process | 5.4 µs for each metric, 43 µs for each span, + 17 MiB | 10 µs for each line | None in FlowForge | None in FlowForge | A query |
| **Storage** | None | None in FlowForge | A collector and a store | Output of the containers | About [1 to 2 bytes for each value](https://prometheus.io/docs/prometheus/latest/storage/) in Prometheus, so at most 1.7 GB for 15 days in development | A lot | None |
| **Care** | Ours for ever | Updates of one library | Conventions still change | Rotation | Dashboards age with the metrics | Updates, disks, access | None |
| **Fits the project** | Yes | **Yes, and P2-8 asks for it** | Partly | Yes | Yes, as an option | Not yet | **Yes, PostgreSQL holds the truth** |
| **Proposal** | No | **Yes** | **Prepared, not built** | **Yes, extended** | **Files only, optional** | **No** | **Yes** |

## Decision

**B, D and G, in this division of work:**

| Question | Answered by |
| --- | --- |
| *Is something wrong, since when, how much?* | **Metrics** (B). Only bounded labels. |
| *What happened to this run?* | **PostgreSQL** (G), as a timeline of the run |
| *Why did this process do that?* | **Logs** (D) |

1. **`prometheus-client` is the only new dependency.** It has no dependencies of its own. The existing `Monitor` stays the one place that is told what happens, and passes it on. So the code of the engine doesn't learn about Prometheus.
2. **Each process has `GET /metrics` of its own.** For the API it is on a **separate port**, not next to `/api/v1`, because there is no sign-in and the numbers tell how the installation is used. The engine gets a port that only answers this one path. All are bound to `127.0.0.1` or the network of the containers. **Switched off
   by default** (`METRICS_PORT` empty), so that nothing opens a port by itself.
3. **State is asked by the active orchestrator only,** every 15 seconds, with a time limit, on its existing connections. If that fails, the numbers get older and say so. **It never delays its real work.**
4. **Nothing in FlowForge decides on the basis of a metric,** and nothing fails because of one. An error in measuring is logged once and swallowed.
5. **The message in Redis stays as it is, and so do tables and transactions.** No migration.
6. **OpenTelemetry isn't built in 2D.** The [design](../architecture/distributed-tracing.md#opentelemetry) says how it fits, so that nothing blocks it. It becomes useful with the connectors of Phase 4.
7. **Prometheus and Grafana stay optional.** 2D delivers dashboards and alert rules as files, and an own Compose file that starts both for whoever wants it. The usual `docker compose up` doesn't change. Running them for others is Phase 5.
8. **Corrections of bottlenecks need a measurement before and after**, with the [same method](../benchmarks/phase-2d-baseline.md#the-method). Each one that changes an accepted rule comes to the owner by itself.
9. **Nothing is claimed about long operation** before the [tests over a long time](../architecture/reliability-testing.md#stability-over-a-long-time) have run.

## What this means

- **Better:** all the questions of an operator get an answer. A bottleneck shows itself instead of being searched for. A slow run can be explained without reading rows by hand.
- **Worse:** 72 metrics have to be cared for. Each process opens a port if somebody switches that on. About 9 MiB more memory each.
- **Later work:** cost of runs, detecting unusual behaviour and suggestions for repairs can build on the timeline and the metrics. None of that is prepared with extra code now.

## Not chosen

- **Workers push their numbers to PostgreSQL or Redis.** They do that today with their counters. It adds writes, needs rules for forgetting, and loses the last values. What the registry has stays, because `GET /operations` uses it.
- **One endpoint of the API that collects the numbers of all workers.** The API would need to know and reach every worker. That is what a collector is for.
- **Saving durations with each step.** Exact, but every transaction would write more, and it needs a migration. The logs keep slow ones.
- **`pg_stat_statements` as a requirement.** Useful, and explained as an option. FlowForge mustn't depend on a setting of the server.

## What the owner decided

All twelve recommendations were accepted. The list is in the [assessment](../architecture/phase-2d-readiness.md#decisions-for-the-owner).
