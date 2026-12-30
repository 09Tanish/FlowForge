# Benchmark of the timeline, milestone 2D.2

Measured on 2026-12-28 on **one machine with 4 virtual cores** and 15 GiB. PostgreSQL 17 runs in Docker with the settings of the tests, and shares the cores with the API. Other development ran at the same time (load average 2 to 3),
so a quiet machine would be faster. These are measurements, not guarantees.

```bash
uv run python tests/benchmarks/timeline.py
```

Each number is a complete request in the same process, with its transaction, calculation and JSON, but without a real network connection. The goal is from the [plan](../architecture/distributed-tracing.md): P95 ≤ 200 ms for 1,000 steps, and 10,000 steps work.

| Run | Median | P95 | P99 | Longest | Requests | Goal |
| --- | --- | --- | --- | --- | --- | --- |
| 100 steps | 11.7 ms | 15.2 ms | 17.8 ms | 24.4 ms | 300 | – |
| **1,000 steps** | 34.3 ms | **43.8 ms** | 110.2 ms | 119.8 ms | 300 | **PASS** |
| 1,000 steps with 10 attempts each | 153.1 ms | 256.5 ms | 272.4 ms | 277.6 ms | 30 | None. Ten times as many attempts. |
| 10,000 steps | 243.0 ms | 351.5 ms | 359.3 ms | 360.8 ms | 30 | **PASS**: it works |

A run in the first series before gave 43.5 ms for the P95 of 1,000 steps.

- **Every page calculates the sums again**, because they are about the whole run. So reading all 200 pages of a run with 10,000 steps takes about a minute. Whoever wants the sums only asks once with `limit=1`.
- The calculation is done in a thread, so other requests go on meanwhile.
