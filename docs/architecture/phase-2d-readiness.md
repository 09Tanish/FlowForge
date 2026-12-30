# Phase 2D: assessment, bottlenecks, targets and milestones

**Planning only.** Nothing of it is built. The owner accepted the decision, [0013](../decisions/0013-observability-and-reliability.md), on 2026-12-27. *Proposed* means: planned, not proven.

How evidence is marked in this document:

| Mark | Meaning |
| --- | --- |
| **New** | Measured on 2026-12-27 for this plan, in a throwaway copy of `main` at `1e53e2a`: [measurements](../benchmarks/phase-2d-baseline.md) |
| **Before** | From an earlier milestone, with a link |
| **Read** | Follows from the code, not measured |
| **Proposed** | A design or a target, without evidence that it works |

## In short

- **FlowForge is reliable, but quiet.** It knows nearly everything about each run, and tells an operator little about itself: no history, no durations, no resource numbers.
- **The way to the reason is missing more than the data.** Most answers are in PostgreSQL already. They need a timeline, bounded metrics and connected logs. No new infrastructure is necessary.
- **Measuring is cheap enough.** Prometheus metrics cost 0.6 to 4.2 % in the real engine, traces 8 to 11 %. So metrics are proposed, and traces are only prepared.
- **The worst known delay is still there and harder than expected.** One locked run delays others by up to 8.2 s. The obvious corrections were tried and don't help. A second reason is likely: its messages fill the queue.
- **One large run is limited by the lock on its row.** New is that the statements themselves execute for only about a tenth of the time in which the lock is held. That is where to begin.
- **Nothing is known about long operation.** The longest test ever took minutes.

## What can be seen today

| Source | Shows | Doesn't show |
| --- | --- | --- |
| [`GET /operations`](../api/operations.md) | This moment: orchestrator, runs, waiting steps, leases, workers with their places, claims | History, durations, resources. The counters fall when a worker is forgotten after a day. |
| PostgreSQL | Every run, attempt and event with its times, for ever | Where the time inside an attempt went, waiting inside a worker |
| Logs, one JSON object for each line | Start, end, failures and outages, with the ID of the run | Durations, publishing, creating and cancelling runs, resources |
| Counters of the engine (`Monitor`) | 18 kinds of events | **Lost when a process ends without stopping properly.** Those of the orchestrator appear only in its last log entry. |
| `/health`, `/ready`, health checks of the containers | Whether a process works | Why it doesn't |

### The questions of an operator

| Question | Today | With the proposal |
| --- | --- | --- |
| Is the platform healthy? | Partly: `/operations` and `/ready` | Dashboard 1, alerts |
| How many workflows are running? | **Yes** | The same, over time |
| Why is a workflow slow? | By reading rows by hand | Timeline of the run |
| Where is the time spent? | **No** | `step_phase_seconds` |
| Which worker is overloaded? | Partly: places used at this moment | CPU, event loop, messages waiting in it |
| How much work is waiting? | **Yes** | The same, over time |
| Which database queries are expensive? | **No** | By operation. By query with `pg_stat_statements`, optional |
| Is Redis delivery delayed? | **No** | Phases `dispatch` and `delivery` |
| Are retries accumulating? | Partly: number of waiting steps | Planned against executed, overdue ones |
| Do workers lose leases again and again? | Partly: lost in the last day | Rate, by type of node and worker |
| Is memory growing? | **No** | `process_resident_memory_bytes` |
| How many workflows can run safely? | From reports only | [Capacity](capacity-planning.md), dashboard 9 |
| How long does recovery take? | From reports only | `loss_detection_seconds`, `dependency_outage_seconds` |
| What happens during a long outage? | **Tried only for seconds** | [R4 and R5](reliability-testing.md#failure-matrix) |

## The path of a run

```mermaid
flowchart LR
    A[API] --> B[(PostgreSQL)]
    B --> C[Orchestrator<br/>starts, wakes, recovers]
    C --> B
    B --> D[Dispatcher]
    D --> E[(Redis stream)]
    E --> F[Worker: claim]
    F --> B
    F --> G[Handler]
    G --> H[Worker: result]
    H --> B
```

### What is measured and what is missing

| | Component | Measured today | Missing |
| --- | --- | --- | --- |
| 1 | API request | Method, path, status, duration in the log | Rates and percentiles by route, requests in progress, waiting for a connection |
| 2 | Publishing | Only as a request | Event in the log, number, size |
| 3 | Creating a run | Only as a request | Event with request ID **and** run ID |
| 4 | PostgreSQL | "Did not answer", once for each outage | Durations, waiting for locks, pool, connections, deadlocks, size |
| 5 | Admission by the orchestrator | Pending and running at this moment | Waiting time before the start, distance to the limit |
| 6 | Readiness of steps | `ready_at` in the row | Age distribution |
| 7 | Dispatcher | Sent, sent again, failed: only when it stops | Duration of a pass, time from ready to sent |
| 8 | Redis Streams | Outages | Length, pending, taken over, duration of commands |
| 9 | Claim | Accepted, refused with the reason, in the registry | Duration, **waiting inside the worker** |
| 10 | Handler | Start and end together with everything around | Time of the handler alone, abandoned handlers |
| 11 | Result | Lost, given up | Duration, waiting for the lock |
| 12 | Retries | Planned, due | Lag, success rate, overdue |
| 13 | Recovery from lost leases | Lost, postponed | How late a loss is noticed |
| 14 | End of a run | Log entry with the state | Duration, number of steps |

### What can go wrong, and what covers it

| | Component | Failure and risk | First limit | Tested today | Recommended |
| --- | --- | --- | --- | --- | --- |
| 1 | API request | Many large bodies at once use a lot of memory. No sign-in. | One process, 15 connections | Outages, limits of size, timeouts | Metrics by route. Limits: Phase 5. |
| 2 | Publishing | A large definition occupies the process | 10 MiB, 10,000 steps | Validation, races | Measure in 2D.3 |
| 3 | Creating a run | Same request twice | Transactions of the pool | Keys against repetition, 100 at once | Log entry |
| 4 | PostgreSQL | **Single point of failure.** Disk full was never tried. | CPU on one machine, then connections | Outage of seconds, frozen, restart | R4, R7, R8. Alerts for connections and size |
| 5 | Admission | New runs wait behind 1,000 active ones | `ENGINE_MAX_ACTIVE_RUNS` | Limit, fairness | Waiting time as a metric |
| 6 | Readiness | Whole run is loaded after a restart | 50,000 steps in memory | Reconstruction from events | Count complete loads |
| 7 | Dispatcher | Only one is active | One command at a time | Taking over, frozen | Duration of a pass |
| 8 | Redis | No limit for memory is set. The stream is small by design. | Far from any limit | Loss of everything, frozen, outage of seconds | R5, R6 |
| 9 | Claim | **One locked run holds up a worker** | One claim at a time | Yes, with the known result | [Correction](#d-and-e-one-locked-run-holds-up-other-work) in 2D.3 |
| 10 | Handler | Can't be stopped, so it keeps its place | `ENGINE_CONCURRENCY`, one core for Python | Hanging handlers, restart | Count abandoned ones |
| 11 | Result | Waits for the run, then gives up at the end of the lease | Lock on the run | Outage while saving, late results | Waiting and holding time |
| 12 | Retries | Thousands due at once | Room of 1,000 active runs | 10,000 due at once | Lag, overdue |
| 13 | Lost leases | A mass of lost attempts | One run at a time | F-24 | Lateness as a metric |
| 14 | End of a run | – | – | Every test checks it | Duration |

The largest gaps, in order: **no duration of any phase** (9, 10, 11), **counters that disappear** (7 to 13), **no link between request, run and worker** (3), **nothing about resources** (4, 10), **no long operation** (all).

## Bottlenecks

How each one was reproduced is in the [measurements](../benchmarks/phase-2d-baseline.md). "Correction" is a **candidate**: 2D.3 has to prove it before and after, with all tests unchanged.

| | Suspected | Result | What follows |
| --- | --- | --- | --- |
| A | Throughput of one large run | **Confirmed.** 69 to 85 steps per second with 1 to 8 workers | Trial in 2D.3 |
| B | Lock on the run | **It is the reason for A** | The same |
| C | Loading the whole state | **Not a bottleneck** in normal work: less than one complete load for 100 steps | Count it, nothing else |
| D, E | One locked run holds up a worker | **Confirmed**: up to 8.2 s instead of 0.3 s | **Correct in 2D.3** |
| F | Pool of connections | Not reached on one machine | Watch, check the limit at the start |
| G | Redis | **Not a bottleneck**: 16,000 messages sent and 2,000 used in a second | Nothing |
| H | Storm of retries | Corrected in 2C.5, weakness with several steps known | Watch |
| I | Pauses by the garbage collection | Up to 90 ms, if the memory is full of plans | Measure in operation |
| J | Large definitions | 402 ms for 10,000 steps, once for each worker and version | Watch |
| K | Large results | Not measured under load | Measure in 2D.3 |
| L | Loading recovery chains | **Not a bottleneck**: the length changes nothing | Nothing |

### A and B: one large run

- **Evidence.** *New:* a run of 1,000 parallel steps reaches 81, 85, 80 and 69 steps per second with 1, 2, 4 and 8 workers. *Before:* 118, 122, 112 and 104 [in 2B](../benchmarks/phase-2b.md), on a quicker day of the same machine.
- **Reproduce:** `scaling.py`, shape *one fan-out of 1000*.
- **Measured reason:** every claim and every result changes the row of the run, so they come one after the other. The lock is held for 10.6 ms for each step with one worker, and for 13.8 ms with eight, because the machine is full. That allows 94 and 72 steps per second, so the lock is occupied for 86 to 96 % of the time.
  **Waiting for it** grows from 7 to 180 ms for each step. With one worker, its core is the second limit (0.9 of 1).
- **Not the reason:** the disk. Without waiting for it when committing (`synchronous_commit=off`), three rounds gave 94, 80 and 96 steps per second instead of 84, 80 and 85, at most a tenth. And it would risk losing accepted results.

| Candidate | Expected | Risk for correctness | Needs |
| --- | --- | --- | --- |
| Save several results of one run in one transaction ([decision 0010](../decisions/0010-distributed-workers.md#alternatives)) | Lock 2.6 → 1.7 ms for each change with 8 at once, measured before without everything around it. So **at most a third**, and only if several results wait. | One bad result must not take the others with it. Attempts and events stay in order. | Second trial, if the first isn't enough |
| **Hold the lock for a shorter time**: catch up on the state before, fewer round trips while holding it | **The largest potential.** The statements execute for only about 1 of the 10.6 to 13.8 ms. How much of the rest can be moved is unknown. | The state may be old when the lock comes, so its number has to be compared again | **First trial in 2D.3** |
| Divide the state of a run, so that parallel steps don't meet | Large | **High**: whether a step is ready, the end of a run, and the order of events all rely on this lock | **Not in 2D.** An own decision, if somebody needs it. |

- **Tests:** all of `test_engine_contention.py`, `test_distributed_contention.py`, `test_engine_invariants.py`, the random workflows, and the mutations of F-24. **New:** a batch with a failing result, a crash between results of a batch.

### C: loading the state of a whole run

- **Evidence.** *New:* a process loads a state completely 0.00 to 0.01 times for each step, at 10 to 13 ms for 1,000 steps. It catches up from the events twice for each step, 2.7 to 3.3 ms together. *Before:* checking a run of 10,000 steps after a start took [566 ms](../benchmarks/phase-1c-engine.md).
- **Reproduce:** `profiling.py`. After a start of a worker, or with more than 50,000 remembered steps, complete loads appear.
- **Reason:** solved in 2B with the [cache](execution-engine.md#the-cache). It returns when many large runs are active together.
- **Candidate:** none. The metric `state_loads_total` shows if it ever matters.
- **Tests:** `test_a_remembered_state_catches_up_from_the_events`, `test_the_state_is_remembered_with_parallel_steps`.

### D and E: one locked run holds up other work

- **Evidence.** *Before:* up to [8.7 s](../benchmarks/phase-2c2.md#beside-a-run-that-stays-locked). *New:* 60 small runs of 4 steps beside a run that somebody locks for 8 of 10 seconds, two workers, three rounds:

  | From ready to claimed | Median | P99 | Longest |
  | --- | --- | --- | --- |
  | Without the locked run | 10 ms | 197 ms | 261 ms |
  | **Beside it** | 188 ms | 7,660 ms | 8,177 ms |

- **Reproduce:** `lab.py hol`, described in the [measurements](../benchmarks/phase-2d-baseline.md#one-locked-run-beside-small-ones).
- **Reason, in two parts.** The known one: a worker claims one step at a time, in the order in which they arrived, and waits up to 10 s for a locked run. **A new one, supported by the trials but not measured directly: the messages of the locked run fill the queue.** They are sent, wait, and take the room in Redis that is meant for others.
- **So the obvious corrections don't help.** Going on with the next message after 250 ms, and claiming all received messages at the same time, were both tried: the delay stays, because all workers soon hold nothing but steps of the locked run.
- **Both parts together were tried as well**: a worker leaves a locked run alone after 500 ms, and one run gets at most half of the room in the queue. The first version halved the longest delay, but made one large run four times slower. The second one avoided that, but its longest delay was between 2.6 and 19.6 s.
- **So there is no proven correction yet.** 2D.3 begins with a design. Its starting point: the *dispatcher* has to know that a run is locked, and send nothing more of it for a while. Then its messages can't fill anything. How it learns that, without a new table and without new waiting for F-24, is the open question. *(Answered on 2026-12-30: [decision 0015](../decisions/0015-locked-runs.md), tried and refused.)*
- **Risks for correctness:** a step that was left mustn't be forgotten: the message stays in Redis until it is acknowledged, and is delivered again. A run that is *always* busy mustn't lose its turn: that was F-24, so the waiting time has to grow for it. Fairness of 2C.5 has to stay.
- **Tests:** F-24 and `test_a_retry_in_a_run_that_is_always_in_use`, `test_engine_fairness.py`, `test_the_backlog_is_limited_and_shared_fairly`. **New:** this scenario with a limit, one run alone still uses all places, two locked runs at once.

### F: connections and pools

- **Evidence.** *New:* two busy workers together had at most 7 connections open, of 14 allowed. With 25 connections for a need of 60, 114 were refused, and all runs ended. *Before:* at most 36 with 8 workers in 2B.
- **Reproduce:** `lab.py exhaust` with a small `max_connections`.
- **Reason:** no bottleneck, but a limit that nobody checks: 11 workers fit. See [capacity](capacity-planning.md#connections).
- **Candidate:** at its start, a process compares `max_connections` with what the registry says is running, and **warns**. It must not refuse to start: the registry can be out of date.
- **Risk:** none for correctness. **Tests:** `test_few_connections_are_enough`. **New:** R7.

### G: Redis

- **Evidence.** *New:* The stream alone takes 16,000 to 19,000 messages per second, and 1,200 to 2,400 are received and acknowledged, in one Python process. The engine reaches 200 steps per second. *Before:* sending took [1.0 to 1.7 ms](../benchmarks/phase-2a.md) for up to 20 messages.
- **Reproduce:** the stream alone, with the real `TaskStream`, without PostgreSQL.
- **Result:** at least six times what PostgreSQL and the workers manage. Delivery takes long when many steps wait for a place, and that isn't Redis.
- **Candidate:** none.

### H: storm of retries

- **Evidence.** *Before:* [2C.5](../benchmarks/phase-2c5.md): beside 10,000 due retries, a new small run takes 0.84 to 0.99 s (P99) instead of up to 68. **Still open:** 3,000 runs with several steps left delay it by 7 to 8 s.
- **Reproduce:** the storm in `retries.py`. Not repeated for this plan.
- **Reason of the rest:** after their retry, runs are ordinary ones, and each step waits for one turn of up to 1,000 runs.
- **Candidate:** weights between workflows or people, [option H](../decisions/0012-fairness-after-an-outage.md#options) of decision 0012. The owner put that off to Phase 5, and nothing new speaks against it.
- **Tests:** `test_engine_fairness.py`, `test_new_runs_beside_many_due_retries`.

### I: pauses by the garbage collection

- **Evidence.** *New:* with plans of 50,000 steps in memory, one collection of the oldest generation stops the process for 90.45 ms. Without any it is 0.02 ms.
- **Reproduce:** `plan.py`: plans of 2,500 steps are kept, and `gc.callbacks` takes the time.
- **Reason:** Python looks through all objects of the oldest generation. `gc.freeze()` at the start leaves out what exists then, but not the plans and states that are remembered later.
- **Candidate:** first the metric `gc_pause_seconds`. If it shows long pauses in real operation: smaller caches, or freezing again after a large plan was loaded.
- **Risk:** freezing hides garbage, so memory could grow. **Tests:** the endurance tests.

### J: large definitions

- **Evidence.** *New:* reading the JSON of 10,000 steps takes 8.4 (9.1) ms, checking the format 111.4 (194.8) ms, with planning 402.5 (422.9) ms, the longest in brackets. The plan needs 48.9 MiB. The API needs 0.3 s to show such a workflow and 0.6 s to start it.
- **Reproduce:** `plan.py`.
- **Reason:** reading, checking and planning are pure Python and need the processor. The engine does it in a thread, which leaves the loop some room, but it shares the same core.
- **Candidate:** none now. The plan is remembered, so each worker does it once for each version.
- **Tests:** `test_validation.py`, `compare_speed.py`.

### K: large results

- **Evidence.** *Before:* [Phase 1](../benchmarks/phase-1-load.md): with 1 MB for each step, 263 ms in the median and 80 MiB more memory. **With several workers and under load: NOT RUN.**
- **Reproduce:** a chain and a fan-out with outputs of 10 KB, 100 KB and 1 MB.
- **Suspected reason:** JSON is written and read several times, and PostgreSQL compresses it.
- **Candidate:** only after the measurement. Files outside PostgreSQL would be new infrastructure and need their own decision.
- **Risk:** the order of saving output and state. **Tests:** `test_the_inputs_of_a_step_are_limited_together`.

### L: recovery chains

- **Evidence.** *Before:* [2C.4](../benchmarks/phase-2c4.md): chains of 11, 101 and 1,001 runs take the same time. Only the size counts: 21, 31, 95 and 845 ms for 10, 100, 1,000 and 10,000 steps.
- **Reproduce:** `recovery_runs.py`. Not repeated.
- **Reason:** each step points directly to the run that has its result, so nobody walks along the chain.
- **Candidate:** none. The 845 ms are one transaction, [known](../TECHNICAL_DEBT.md#planned-improvements).

## Proposed targets

These are **goals to check**, not promises. "Basis" says what is known. Where nothing is known, 2D.1 measures first, and the owner then fixes the value.

| | Known today | Proposed goal | Basis |
| --- | --- | --- | --- |
| Overhead of metrics | 0.6 to 4.2 %, interval up to 6.4 % | **Below 5 %**, with the whole interval | New |
| Throughput after any change | Rounds differ by up to a third | **No unexplained loss above 5 %**, all shapes, measured in pairs | – |
| Throughput with more workers | 1.7 times with 2, 2.0 with 4 on four cores. Steps of 100 ms: 2.0 and 3.4 times. | 4 workers at least 1.8 times one, 3.2 times for steps that wait | New. **Several machines: unknown** |
| From ready to claimed, free places | P95 117 ms, P99 197 ms | P95 ≤ 200 ms | New, two workers, small runs |
| The same beside a locked run | P99 7.7 s | P99 ≤ 1 s. **It isn't known whether that can be reached.** | New |
| Dispatch: from ready to sent | Only together with the claim | Fix after 2D.1 | None |
| Pool of connections | Never full on one machine | Waiting for a connection P99 ≤ 100 ms, connections ≤ 80 % of the limit | New |
| Lost lease until it is saved | ≤ 0.8 s, 3.5 s beside a locked run | **≤ 2 s**, as F-24 promises. Beside a locked run: what is [documented](../reviews/f24-lock-starvation.md) stays allowed. | Before |
| Retry: from its time to ready | P99 525 ms in a storm of 10,000 | P99 ≤ 1 s | [Before](../benchmarks/phase-2c5.md) |
| Start of a new run | P99 0.84 to 0.99 s beside 10,000 due retries | P99 ≤ 1 s, as 2C.5 promises | Before |
| Waiting work | Returns to 0 after every test | At 70 % of the throughput, **it returns to 0 again and again** | Read |
| API, 10 at once | Reading a run P95 53 ms, creating one 160 ms | P95 ≤ 100 and ≤ 250 ms | New |
| Memory | ≤ 128 MiB for an engine process | After the first 10 % of a long test, no more than 5 % each hour and 20 MiB in all | **None** |
| Stopping a worker | ≤ 16 s calculated, 20 s allowed | ≤ 16 s, also in an outage | [Before](graceful-shutdown.md) |
| Accepted results | Never two for one step, in every test | **Never two.** No goal but a rule. | Before |
| Fairness | Every run ends | **No run that could go on stands still** while others are served | Before |

Rules for measuring: at least [seven pairs in turn](../benchmarks/phase-2d-baseline.md#the-method), because results on this machine differ by up to a third between rounds. A difference that is smaller than the scatter is reported as **not provable**, never as "no difference".

## Milestones

The five that were proposed and their order are kept, because the evidence supports them. Metrics come first because all others need them. Bottlenecks are corrected before the long tests, so that those don't have to be repeated. **2D.2 is smaller than expected**, because PostgreSQL has most of the data. **2D.3 is less certain than expected**, because the obvious corrections failed.

| | 2D.1 Metrics | 2D.2 Timeline and logs | 2D.3 Bottlenecks | 2D.4 Limits and failures | 2D.5 Endurance, backup, acceptance |
| --- | --- | --- | --- | --- | --- |
| **Content** | Metrics of the catalogue, `/metrics` for API and engine, optional Compose file with Prometheus | `GET /runs/{id}/timeline`, new log events, request ID with the run, durations | Design for D/E, then its correction. Trials for A/B. Profile again | Limits of connections, scenarios R1 to R20, dashboards and alerts as files | Tests of 30 min, 2 h, 8 h, backup script with a test, acceptance record |
| **Depends on** | This decision | 2D.1 for the phases | 2D.1 for proof | 2D.1, 2D.3 | All |
| **Delivers** | Code, tests, how to switch it on, cost measured | Code, tests, guide "Why is my run slow?" | Before/after of each correction, own decision if a rule changes | Matrix with results, measured capacity | Reports, raw data, `phase-2d-acceptance.md` |
| **Not included** | Dashboards, OpenTelemetry | OpenTelemetry, web interface | Splitting the state of a run, other databases | Kubernetes, several regions | Opening the switch, a real deployment |
| **Accepted if** | Every metric has a test. No label outside its list. **Overhead not above 5 %**. Off by default. | Every question "why slow" of a prepared set is answered by the timeline. No secret in any new entry. | D/E: small runs beside a locked one P99 ≤ 1 s, **or a report why not, for the owner to decide**. Nothing else more than 5 % slower. All 1,591 tests unchanged. | All 20 scenarios PASS or have a finding with a number | 30 min, 2 h and 8 h PASS. Backup restored on another server. |
| **Tests** | Counting after the commit, crash in between, scrape during an outage, 5,000 series limit | Timeline of all kinds of runs, 10,000 steps, no secrets | F-24, fairness, contention, failure matrix, mutations of the new code | R1 to R20, first in CI, large ones on demand | Endurance, backup as an automated test |
| **Targets** | Overhead, API times | Timeline of 1,000 steps P95 ≤ 200 ms | Claim, dispatch, throughput | Saturation, recovery, queue | Memory, stability |
| **Risks** | A metric that counts twice. A port that is open by mistake. | Too much log | **A change in the heart of the engine** | Tests that depend on the speed of the machine | Machine that ends before the test does |
| **Effort** | Medium | Small to medium | Large, uncertain | Medium | Small in code, long in time |

- Effort is a comparison between these milestones and no forecast in days. 2C.4 would be "large" on this scale.
- **Schedules for workflows stay in Phase 2E.** So does everything else that isn't named here.
- After each milestone the work stops until the owner accepts it, as before.

## Decisions for the owner

**All recommendations were accepted on 2026-12-27.** Still open are the machine for the 8 hours (O-9), and the design for the locked run (O-6), which comes to the owner in 2D.3.

| | Question | Recommendation |
| --- | --- | --- |
| **O-1** | The division of work: metrics for *what*, PostgreSQL for *which run*, logs for *why* | Yes |
| **O-2** | `prometheus-client` as the only new dependency | Yes |
| **O-3** | `/metrics` on a separate port, off by default | Yes |
| **O-4** | OpenTelemetry | Not in 2D. Prepared, decided again with Phase 4. |
| **O-5** | Grafana and Prometheus | Files and an own Compose file, optional. The usual start doesn't change. |
| **O-6** | Correct "one locked run holds up a worker" in 2D.3 | Yes, but **four trials failed**, so 2D.3 begins with a design that comes to the owner first |
| **O-7** | One large run: first try to hold the lock for a shorter time, then saving several results together (decision 0010) | **Try both in 2D.3. Build only what gains at least 30 % for a large run.** |
| **O-8** | The [targets](#proposed-targets) | Accept as goals, fix the values after 2D.1 |
| **O-9** | Tests of 30 min, 2 h and 8 h as a condition, 24 h optional. Where do they run? | Yes. The 8 hours need a machine that stays on: **the owner's, or a rented one** |
| **O-10** | The [conditions](backup-restoration.md#before-api_retries_enabled-may-be-opened) for opening `API_RETRIES_ENABLED` | Accept. The switch stays closed in all of 2D. |
| **O-11** | Changes that this plan couldn't make: own CI job for long tests, limits for the logs of the containers | Yes, in 2D.1 and 2D.5 |
| **O-12** | The [order of the open findings](../TECHNICAL_DEBT.md#what-has-to-be-done-when) | Accept |
