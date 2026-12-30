# Phase 2D.3: large runs and large results

Measured on 2026-12-28 on a machine with 4 cores and 16 GB, in a cloud container, with nothing else running. These are measurements, not guarantees. Raw data: [engine](phase-2d3.jsonl), [large data](phase-2d3-large.jsonl).

## Several steps of one run together

```bash
BEFORE=<folder of the release before> uv run python tests/benchmarks/monitoring.py engine results.jsonl --variants before,off --rounds 7
```

Real processes, measured from outside. Seven pairs, the order alternating. "Change" is the median of the seven pairs, with the smallest and largest one.

| Load | Workers | Before | After | Change | Rule: not below −5 % |
| --- | --- | --- | --- | --- | --- |
| **One run with 1,000 parallel steps** | 4 | 84 steps/s | **143 steps/s** | **+67 % (+58 to +76)** | PASS. The rule for keeping it was +30 %. |
| The same | 1 | 86 | 96 | +11 % (+6 to +16) | PASS |
| 40 runs with 25 parallel steps | 1 | 94 | 93 | −0.7 % (−5 to +4) | PASS |
| The same | 4 | 201 | 196 | +1.2 % (−6 to +8) | PASS |
| 100 chains of 10 steps | 4 | 178 | 177 | −1.5 % (−12 to +5) | PASS |
| 40 chains of 10 steps with 100 ms each | 4 | 116 | 114 | +0.2 % (−5 to +2) | PASS |

**Kept.** [How it works](../architecture/task-claiming.md#several-steps-of-one-run), and [what happens if something fails](../architecture/transaction-boundaries.md#several-results-in-one-transaction).

What was tried before, each against the same release or against each other:

| Trial | One large run, 4 workers | Decision |
| --- | --- | --- |
| Hold the lock for a shorter time | [No gain](phase-2d-baseline.md) in the trials of the plan | Dropped |
| Only save results together | +10 % in the only pair, on a busy machine | Not enough: results rarely wait at the same time |
| Only claim together | 92 to 97 steps/s in three rounds | Not enough |
| **Both** | 136 to 143 steps/s in the same rounds | Kept. Steps that begin together also end together. |

Its price: a transaction holds the lock for up to four steps instead of one, so others wait a little longer for it. How much wasn't measured. Reading a run needs no lock.

## Large definitions

`uv run python tests/benchmarks/large.py results.jsonl`

| Nodes | Size | Save | Check | Publish | Another request, longest |
| --- | --- | --- | --- | --- | --- |
| 100 | 16 KB | 13 ms | 9 ms | 18 ms | 4 ms |
| 1,000 | 163 KB | 41 ms | 33 ms | 66 ms | 10 ms |
| 10,000 | 1,639 KB | 428 ms | 392 ms | 601 ms | 147 ms |

"Another request" asks the same API for something small meanwhile. With 10,000 nodes, the work in Python stops it for a moment.

## Large results

Four workers, small runs beside them. Each step sends as many bytes as the table says.

| Bytes | Shape | Steps/s | MB/s | Step P50 | Step P95 | Small run P50 | Small run P99 | Worker, most memory |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 10 | chain | 145 | 0.0 | 24 ms | 36 ms | 1.0 s | 1.9 s | 85 MiB |
| 10 | fan-out | 171 | 0.0 | 23 ms | 36 ms | 0.8 s | 1.3 s | 86 MiB |
| 10,000 | chain | 147 | 1.5 | 28 ms | 39 ms | 1.0 s | 1.5 s | 87 MiB |
| 10,000 | fan-out | 163 | 1.6 | 25 ms | 39 ms | 0.8 s | 1.4 s | 87 MiB |
| 100,000 | chain | 102 | 10.2 | 44 ms | 64 ms | 0.6 s | 1.0 s | 88 MiB |
| 100,000 | fan-out | 110 | 11.0 | 41 ms | 69 ms | 0.6 s | 1.2 s | 89 MiB |
| 1,000,000 | chain | 24 | 24.4 | 145 ms | 286 ms | 0.5 s | 1.2 s | 99 MiB |
| 1,000,000 | fan-out | 31 | 31.2 | 239 ms | 375 ms | 0.7 s | 2.4 s | 103 MiB |

- **Up to 10 KB the size doesn't matter.** With 100 KB about a third of the steps is lost. With 1 MB the amount of data decides: 24 to 31 MB/s through JSON and PostgreSQL.
- The memory of a worker stays near 100 MiB.
- **Small runs take about a second beside any of these loads**, because the machine is full. The longest waits, 2.4 s in P99, are beside a fan-out of 1 MB.
- On the same machine with other development beside it, everything was two to four times slower.

**No change was made.** Files outside PostgreSQL would be new infrastructure, and nothing here needs them.

## A locked run

Not changed. The goal of 1 second isn't met: [R19](phase-2d4.md#r19-somebody-locks-one-run). [Proposal 0015](../decisions/0015-locked-runs.md) was [tried and refused](phase-2d-locked-runs.md).
