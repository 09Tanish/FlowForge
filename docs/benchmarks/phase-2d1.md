# Phase 2D.1: what the metrics cost

**The goal: at most 5 % less throughput with the metrics switched on, and the whole 95 % interval has to say so. It is reached for all six loads of the engine and all six kinds of requests to the API.**

It took three series of the engine and three of the API. The first two of the engine didn't prove it for every load. After each of them the metrics became cheaper, and everything was measured again. In the API nothing was changed: there it
took more rounds. No metric was removed, and the goal stayed the same.

## How it was measured

- **Machine:** Intel Xeon at 2.10 GHz with 4 cores, 15.7 GiB of memory, Linux, Python 3.13.18, PostgreSQL 17 and Redis 8 in Docker with an own project. Everything is on this one machine, also what sends the requests. Nothing else ran.
- **A round** has each variant once, directly after one another, and the next round begins with another variant. FlowForge logs with `LOG_LEVEL=ERROR`.
- **Two kinds of numbers:** the columns "before" and "with metrics" are medians of all rounds. The loss is the median of the differences *within* a round. So the two don't fit exactly: 211.2 and 202.9 are 3.9 % apart, while the loss of the same
  load is 2.4 %. The loss is the better number, because a slow quarter of an hour of the machine hits both variants.
- **A failed run or request ends the program**, so a finished series has none. That is a condition and not a result.
- **After the last series** two corrections were made that no step and no request passes through: when a failed rare query is asked again, and what happens at the end of a process.
- **Raw results**, a line for each measurement: engine [first](phase-2d1-engine-1.jsonl), [second](phase-2d1-engine-2.jsonl) and [third series](phase-2d1-engine-3.jsonl), the last one with the endpoint alone and the first series of the API,
  [several readers](phase-2d1-readers.jsonl), API [second](phase-2d1-api-2.jsonl) and [third series](phase-2d1-api-3.jsonl), [switched off](phase-2d1-off.jsonl).

A directory with the release before this milestone is needed once, in `BEFORE`. Then for the engine and the API, and the tables from the results:

```bash
BEFORE=../flowforge-before uv run python tests/benchmarks/monitoring.py engine engine.jsonl --variants before,15
```

```bash
BEFORE=../flowforge-before uv run python tests/benchmarks/monitoring.py api api.jsonl --variants before,15
```

```bash
uv run python tests/benchmarks/monitoring_report.py engine.jsonl api.jsonl
```

## The rules, written before each series

| | Second series | Third series |
| --- | --- | --- |
| Compared | The release before this milestone (`8966341`), and `9c4bbe7` with `METRICS_PORT` and a reader every 15 seconds. That is the whole price: new code and measuring. | The same, with the code of `a01c845` |
| Rounds | 40 for each load | 40, but **80 for "one fan-out of 1000" with 4 workers and "40 fan-outs of 25" with 1 worker.** Both were not provable in the second series, and differ so much from round to round that 40 are too few. |
| Number of rounds | Fixed before the start. Nobody stops earlier because the result is good, or goes on because it is bad. | The same |
| Result of a load | The median of the differences within a round, with a 95 % interval by resampling | The same |
| Passed | The upper end of the interval is at most 5 % | The same |
| Left out | Nothing. Every complete round counts. | The same. Rounds of the second series don't count, because their code was another one. |

## The second series: four of six loads

| Load | Workers | Loss | Interval | At most 5 % |
| --- | --- | --- | --- | --- |
| one fan-out of 1000 | 1 | 2.0 % | 0.9 to 3.4 % | PASS |
| one fan-out of 1000 | 4 | 2.7 % | -0.2 to 5.2 % | **NOT PROVABLE** |
| 40 fan-outs of 25 | 1 | 2.9 % | 2.0 to 5.1 % | **NOT PROVABLE** |
| 40 fan-outs of 25 | 4 | 2.4 % | 1.8 to 4.6 % | PASS |
| 100 chains of 10 | 4 | 2.2 % | 1.2 to 3.4 % | PASS |
| 40 chains of 10, 100 ms each | 4 | 1.5 % | 1.1 to 2.2 % | PASS |

40 rounds each, 480 measurements. The metrics counted exactly the steps that PostgreSQL has.

## The third series: all six loads

| Load | Workers | Rounds | Steps/s before | With metrics | Loss | Interval | At most 5 % |
| --- | --- | --- | --- | --- | --- | --- | --- |
| one fan-out of 1000 | 1 | 40 | 98.8 | 95.6 | 2.5 % | 1.4 to 2.9 % | **PASS** |
| one fan-out of 1000 | 4 | 80 | 104.9 | 103.6 | 1.4 % | 0.6 to 2.6 % | **PASS** |
| 40 fan-outs of 25 | 1 | 80 | 113.5 | 110.0 | 3.2 % | 2.7 to 3.9 % | **PASS** |
| 40 fan-outs of 25 | 4 | 40 | 230.0 | 222.1 | 3.1 % | 2.0 to 3.9 % | **PASS** |
| 100 chains of 10 | 4 | 40 | 211.2 | 202.9 | 2.4 % | 1.9 to 3.8 % | **PASS** |
| 40 chains of 10, 100 ms each | 4 | 40 | 127.2 | 125.1 | 1.3 % | 0.9 to 2.0 % | **PASS** |

640 measurements on 2026-12-28. No attempt was repeated, and the metrics counted exactly the steps of PostgreSQL in 320 of 320. Everything else on the machine used 0.20 cores in the
middle and 0.46 at most.

### What else it costs

Before → with metrics, medians. In brackets the difference within a round and its interval.

| Load, workers | Median ms of an attempt | P95 ms | P99 ms | Processor time |
| --- | --- | --- | --- | --- |
| one fan-out of 1000, 1 | 14.8 → 15.1 (+2.1 %, 1.2 to 2.6) | 17.2 → 17.5 (+2.1 %) | 18.9 → 19.4 (+1.6 %, −0.2 to 3.8) | +3.0 % |
| one fan-out of 1000, 4 | 35.0 → 35.5 (+1.0 %, 0.0 to 2.8) | 69.0 → 70.4 (+1.5 %) | 91.3 → 93.2 (0.0 %, −1.5 to 2.0) | +3.1 % |
| 40 fan-outs of 25, 1 | 10.7 → 11.1 (+3.4 %, 2.7 to 4.0) | 13.0 → 13.4 (+3.7 %) | 15.0 → 15.7 (+4.5 %, 3.2 to 5.4) | +3.8 % |
| 40 fan-outs of 25, 4 | 20.1 → 20.7 (+2.8 %, 1.5 to 4.4) | 29.2 → 30.3 (+2.7 %) | 39.6 → 41.8 (**+6.1 %**, 1.0 to 9.2) | +4.1 % |
| 100 chains of 10, 4 | 21.0 → 21.8 (+2.6 %, 1.6 to 3.9) | 30.3 → 31.2 (+2.7 %) | 34.9 → 36.6 (+3.5 %, 1.2 to 4.9) | +3.3 % |
| 40 chains of 10, 100 ms each, 4 | 113.1 → 113.9 (+0.5 %, 0.4 to 0.7) | 120.4 → 121.8 (+0.8 %) | 125.2 → 127.9 (+1.5 %, 0.9 to 2.1) | +3.9 % |

- **Unfavourable:** the slowest 1 % of the attempts got up to 6.1 % slower with 40 runs at once. That is 2 ms. The goal is about throughput, so this doesn't fail it.
- **Memory:** 3 MiB more in each process, 3.7 to 4.0 %. At most 88 MiB.
- **PostgreSQL:** between 0.6 % fewer and 0.3 % more transactions, and between 0.4 % fewer and 0.2 % more statements. The snapshot is hidden in that.
- **A scrape** takes 7 to 14 ms in the middle, and the slowest one of a measurement usually up to 21 ms. It gives 45 KiB. An orchestrator has 554 series and a worker 543 to 560. None failed.

## Several readers

8 rounds of "40 fan-outs of 25" with 4 workers, each process read **every second**, compared with one reader every 15 seconds:

| Readers of each process | Loss | Interval | P99 of an attempt | Scrape, median |
| --- | --- | --- | --- | --- |
| 1 every second | 1.1 % | −0.2 to 3.1 % | +4.0 %, not provable | 12 ms |
| 5 every second | **4.9 %** | 1.8 to 8.8 % | **+40 %** | 35 ms |
| 20 every second | **14.8 %** | 12.2 to 16.9 % | **+110 %** | 117 ms |

**So one Prometheus is meant, or two, every 15 seconds.** Writing the answer takes processor time from the same process that does the work. The goal of 5 % is about one reader every 15 seconds. Whoever can reach the port can slow
FlowForge down. That is one more reason why it is never public.

## The first series, and what was changed after each

12 rounds with the code of `ca4babe`, of the 100 ms chains only 11 complete ones: three loads passed, three were not provable, with intervals up to 10.1 %.

| After | Changed | Commit |
| --- | --- | --- |
| First series | Durations are only noted, and entered 100 at a time or when somebody reads | `9c4bbe7` |
| Second series | Counters too, and the statements of a transaction together | `a01c845` |

A short profile, with samples every 2 ms, gave the metrics 4.1 % of the processor time of the engine at first, 3.2 % after the first change and an **estimated** 2.2 % after the second. Doing it one at a time is
expensive because the real work in between probably pushes the library out of the caches of the processor.

## The API, and the rules of its second series

The first series of the API had 12 rounds. Five of six kinds of requests were below 5 % with the whole interval. **`GET /operations` with 10 at once was not provable: 4.0 %, 0.1 to 5.2 %.** With 10 runs started at once, the slowest 1 % of the requests took 124 ms and not 84 ms.

A probe explains both. Each process of the API does a full garbage collection, of about 60 ms, twice in the whole measurement, **with metrics, without them and in the release before.** Each part took only 2 to 6 seconds, so a collection was in it or wasn't. In the samples of the profile, the metrics have about 1.5 % of the processor time.

**This series doesn't even show the price of being read:** the first reader comes after 7.5 seconds, and no part lasted that long. In all 72 measurements with metrics nobody read them. The independent review found that, and it is
one more reason why this series counts for nothing.

So nothing was changed in the metrics. The second series, whose rules were written before it, measures longer:

- the release before this milestone and the code of `a01c845` with a reader every 15 seconds, no third variant
- four times as many requests in each part, and 24 rounds. The number is fixed.
- `GET /operations` comes before the runs are started. It then has less to do, and the share of the metrics can only be larger.
- passed, if the upper end of the interval is at most 5 %, for each of the six. The first series doesn't count.

### Its result: five of six

24 rounds, 288 measurements, on 2026-12-28.

| Request | At once | Requests/s before | With metrics | Loss | Interval | At most 5 % |
| --- | --- | --- | --- | --- | --- | --- |
| `GET /runs/{id}` | 1 | 189.8 | 186.2 | 1.5 % | 1.0 to 2.6 % | PASS |
| `GET /runs/{id}` | 10 | 464.3 | 447.1 | 3.4 % | 2.6 to 4.5 % | PASS |
| `GET /operations` | 1 | 206.4 | 205.2 | 1.0 % | −1.0 to 2.6 % | PASS |
| `GET /operations` | 10 | 631.8 | 626.4 | 1.6 % | 0.9 to 2.4 % | PASS |
| `POST /workflows/{id}/runs` | 1 | 62.0 | 61.0 | 1.7 % | −1.1 to 5.4 % | **NOT PROVABLE** |
| `POST /workflows/{id}/runs` | 10 | 136.6 | 132.9 | 3.0 % | 1.6 to 3.9 % | PASS |

By its own rules this series isn't passed as a whole.

### One more series for the one that is left

Starting runs one at a time differs by 5.8 percentage points from round to round (standard deviation), about as much in both variants. For an interval that is narrow enough, 24 rounds are too few. **Written before it was measured:**

- only `POST /workflows/{id}/runs`, one at a time, with the same code (`a01c845`), the same amount of requests and the same reader
- 96 rounds. The number is fixed, and this is the last series: whatever it says is the result.
- Because nothing was changed since the second series, those rounds may not be forgotten. Passed only if the upper end of the interval is at most 5 % **both** for the 96 new rounds alone **and** for all 120 together.

#### Its result: passed

96 rounds, 192 measurements, on 2026-12-28.

| Rounds | Loss | Interval | At most 5 % |
| --- | --- | --- | --- |
| The 96 new ones alone | 1.0 % | 0.2 to 2.0 % | PASS |
| All 120 together | 1.1 % | 0.3 to 2.1 % | PASS |

**Which variant goes first matters a little.** Whoever went first was slightly slower, or it is chance: the intervals overlap. Every other round begins with the other variant, so it cancels out, but it adds to the spread:

| First in the round | Rounds | Loss | Interval |
| --- | --- | --- | --- |
| Before | 48 of the 96 | 0.5 % | −0.5 to 1.8 % |
| With metrics | 48 of the 96 | 1.7 % | 0.3 to 2.4 % |
| Before | 12 of the 24 | −0.3 % | −2.6 to 3.8 % |
| With metrics | 12 of the 24 | 4.2 % | 0.4 to 6.1 % |

### What else it costs the API

From the second series, and for "`POST`, 1" from the last one. The difference within a round and its interval:

| Request, at once | Median duration | P95 | P99 | Processor time |
| --- | --- | --- | --- | --- |
| `GET /runs/{id}`, 1 | +1.6 % | +1.4 % | +1.5 % (−0.9 to 3.3) | +3.0 % |
| `GET /runs/{id}`, 10 | +3.3 % | +3.1 % | +2.4 % (−2.9 to 6.3) | +3.5 % |
| `GET /operations`, 1 | +0.4 % | +0.4 % | +1.0 % (−2.7 to 4.0) | +2.7 % |
| `GET /operations`, 10 | +3.6 % | −4.4 % | −4.9 % (−6.3 to −2.4) | +3.7 % |
| `POST`, 1 | +1.4 % | +0.6 % | +1.2 % (0.0 to 2.0) | +2.1 % |
| `POST`, 10 | +2.8 % | +3.5 % | **+10.4 %** (3.8 to 14.0) | +3.2 % |

- **Unfavourable:** with 10 runs started at once, the slowest 1 % took 100.2 ms and not 92.7 ms.
- **Memory:** 1.7 to 2.4 % more, at most 101 MiB.
- **A scrape** takes 4 to 11 ms in the middle and gives 14 to 19 KiB with 153 to 204 series. None failed.
- **The largest possible answers**, with every combination of labels: a worker has 2,677 series and takes 14 ms, an orchestrator 2,248 and 12 ms. The API would have 8,133 and take 53 ms, but most of its combinations can't occur. A test proves
  that at most 2,676 can.

## What the new code costs while the metrics are switched off

They are switched off by default, so this concerns everybody. **Written before it was measured:** the release before this milestone and the finished code without `METRICS_PORT`. The engine with "40 fan-outs of 25" and 4 workers, 24 rounds, and the
API with 10 requests at once, 12 rounds. The numbers are fixed. There is no goal in decision 0013 for this, so nothing passes or fails: it is only reported.

| | Per second before | Switched off | Loss | Interval |
| --- | --- | --- | --- | --- |
| 40 fan-outs of 25, 4 workers | 202.8 | 200.5 | −0.4 % | −1.6 to 3.0 % |
| `GET /runs/{id}`, 10 at once | 433.9 | 416.6 | 2.1 % | −1.0 to 5.0 % |
| `GET /operations`, 10 at once | 562.3 | 535.2 | 3.7 % | −1.9 to 8.9 % |
| `POST /workflows/{id}/runs`, 10 at once | 125.2 | 123.1 | 3.4 % | −2.6 to 6.2 % |

**This series proves no loss, but for the API it excludes none either.** Every interval contains 0, and those of the API are wide. The estimate for `GET /operations` is higher than the one *with* metrics in the second series, 1.6 %, although switched off does
less. So this short series is too coarse for the API. The true cost is most likely below the one with metrics, 1.0 to 3.4 %.

Two older comparisons, with 12 rounds each, did prove a small loss while switched off: `GET /operations` with 10 at once 2.1 % (0.4 to 3.9 %), and "one fan-out of 1000" with 1 worker 4.1 % (0.5 to 6.7 %). The second one is from the first version of
the code, which was changed twice since then. Memory: 0.1 to 1.5 % more.
