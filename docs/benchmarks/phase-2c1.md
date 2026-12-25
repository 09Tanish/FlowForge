# Benchmark of the core, milestone 2C.1

Measured on 2026-12-25. Only the core: no database, no network, no real work. **Nothing here says how fast a retry will be**, because nothing executes one
yet. It isn't a comparison with another product.

## In short

- **Format 1 costs the same as before, except planning, which takes 20 to 40 % longer.** With 100 nodes that is up to half a millisecond, once for each run
  in each process.
- **Format 2 with a policy at every node** takes about 20 % longer to read, 37 to 66 % longer to check and 30 to 83 % longer to write than the same workflow
  in format 1. An event costs the same.
- **A decision about a failure takes 7 µs with 100 steps and 0.4 ms with 10,000.** Saving it will take longer than that.
- **Nothing grows faster than the workflow**, apart from what is known since Phase 1: each event copies the state of all steps.

## Method

- **Machine:** cloud container with 4 virtual Intel Xeon cores at 2.1 GHz and 15 GiB of memory, Linux, Python 3.13.18. One process and one thread, and nothing
  else was running.
- **Three candidates that take turns** in the same process, so that a slow moment of the machine meets all of them: *Before* is the accepted core at
  `b97ec50`, loaded from Git beside today's. *Format 1* is today's core with the same documents. *Format 2* is today's core with the same workflow, a
  retry policy at every node and a deadline.
- **Shapes** as in [Phase 1B](phase-1b.md#method): a chain, everything side by side, and conditions with two paths each.
- **Times:** median of 21 rounds, and of 7 for 10,000 nodes. *Plan* includes validation. *One event* is the average over the first 500 steps of a run.
- **Memory:** peak that Python allocated while reading and planning, measured with `tracemalloc`.
- The machine is shared. Single values that can't have changed differ by 10 to 20 % too, so only differences that repeat in several rows mean something.

To repeat it, about a minute for each part:

```bash
uv run python packages/core/tests/compare_speed.py linear
```

```bash
uv run python packages/core/tests/compare_speed.py wide
```

```bash
uv run python packages/core/tests/compare_speed.py branching
```

```bash
uv run python packages/core/tests/compare_speed.py decisions
```

It needs the Git history, because it reads the accepted core from it.

## New decisions

All steps but the first and the last are side by side and wait for a retry. Times in microseconds, median of 21 rounds.

| New, in µs | 10 nodes | 100 nodes | 1,000 nodes | 10,000 nodes |
| --- | --- | --- | --- | --- |
| Classify a failure | 0.667 | 0.688 | 0.673 | 2.49 |
| Decide about a failure | 3.73 | 7.15 | 44.1 | 397 |
| Decide about a loss | 0.514 | 0.487 | 0.564 | 2.4 |
| Plan a retry (event) | 6.74 | 11 | 54.4 | 604 |
| Wake one step | 4.1 | 5.19 | 10.7 | 157 |
| Wake all steps together | 17 | 187 | 1,883 | 19,860 |
| Wake: nothing is due | 3.26 | 3.33 | 8.83 | 193 |
| Deadline: not yet | 0.899 | 0.923 | 1.19 | 3.59 |
| Deadline: end the run | 22.8 | 150 | 1,993 | 17,960 |
| Count the attempts | 1.82 | 1.34 | 1.7 | 5.07 |

- **Classifying and counting** don't depend on the size of the workflow. The differences at 10,000 nodes come from the memory of the processor.
- **Deciding about a failure looks at all steps**, because a step isn't tried again if [another one has already failed](../architecture/retry-policy.md#the-decision-step-by-step). It
  costs as much as an event, which looks at all steps anyway. A counter could avoid that, but would be one more number that can be wrong.
- **Waking all steps together** takes 2 µs for each. Waking them one at a time would copy the state each time, so 10,000 of them would take 1.6 seconds of pure
  calculation instead of 0.02. That is why `wake` accepts several, and why 2C.2 should pass all that are due.
- **Looking when nothing is due** costs almost nothing in a small run, and 0.2 ms with 10,000 waiting steps.

## Both formats compared with the accepted core

### Linear

| What, in µs | Nodes | Before | Format 1 | Format 2 | Format 1 / before | Format 2 / format 1 |
| --- | --- | --- | --- | --- | --- | --- |
| Read | 10 | 211 | 229 | 248 | 1.09 | 1.08 |
| Validate | 10 | 210 | 195 | 267 | 0.93 | 1.37 |
| Plan | 10 | 228 | 312 | 326 | 1.37 | 1.05 |
| Write | 10 | 111 | 111 | 145 | 1.00 | 1.31 |
| Check a saved state | 10 | 73.4 | 67.7 | 70.4 | 0.92 | 1.04 |
| One event | 10 | 13.5 | 14.8 | 14.8 | 1.10 | 1.00 |
| Peak memory, MiB | 10 | 0.0356 | 0.042 | 0.0413 | 1.18 | 0.98 |
| Read | 100 | 1,681 | 1,701 | 2,089 | 1.01 | 1.23 |
| Validate | 100 | 998 | 986 | 1,638 | 0.99 | 1.66 |
| Plan | 100 | 1,302 | 1,782 | 1,984 | 1.37 | 1.11 |
| Write | 100 | 529 | 532 | 853 | 1.01 | 1.60 |
| Check a saved state | 100 | 163 | 163 | 164 | 1.00 | 1.01 |
| One event | 100 | 7.26 | 7.87 | 7.95 | 1.08 | 1.01 |
| Peak memory, MiB | 100 | 0.313 | 0.361 | 0.367 | 1.15 | 1.02 |
| Read | 1,000 | 12,004 | 11,945 | 14,547 | 1.00 | 1.22 |
| Validate | 1,000 | 7,668 | 7,900 | 13,052 | 1.03 | 1.65 |
| Plan | 1,000 | 8,973 | 12,554 | 14,199 | 1.40 | 1.13 |
| Write | 1,000 | 4,570 | 4,567 | 7,610 | 1.00 | 1.67 |
| Check a saved state | 1,000 | 1,278 | 1,289 | 1,281 | 1.01 | 0.99 |
| One event | 1,000 | 11 | 11.5 | 11.5 | 1.05 | 1.00 |
| Peak memory, MiB | 1,000 | 2.96 | 3.31 | 3.49 | 1.12 | 1.06 |
| Read | 10,000 | 160,699 | 160,231 | 196,999 | 1.00 | 1.23 |
| Validate | 10,000 | 115,312 | 119,863 | 185,348 | 1.04 | 1.55 |
| Plan | 10,000 | 135,687 | 187,890 | 210,160 | 1.38 | 1.12 |
| Write | 10,000 | 45,658 | 46,178 | 84,556 | 1.01 | 1.83 |
| Check a saved state | 10,000 | 18,671 | 19,531 | 19,485 | 1.05 | 1.00 |
| One event | 10,000 | 87.1 | 90.5 | 94 | 1.04 | 1.04 |
| Peak memory, MiB | 10,000 | 30.4 | 31.4 | 35.7 | 1.04 | 1.14 |

### Wide

| What, in µs | Nodes | Before | Format 1 | Format 2 | Format 1 / before | Format 2 / format 1 |
| --- | --- | --- | --- | --- | --- | --- |
| Read | 10 | 195 | 196 | 228 | 1.01 | 1.16 |
| Validate | 10 | 158 | 164 | 230 | 1.04 | 1.40 |
| Plan | 10 | 211 | 292 | 289 | 1.38 | 0.99 |
| Write | 10 | 116 | 115 | 153 | 0.99 | 1.33 |
| Check a saved state | 10 | 57.8 | 56.7 | 55.3 | 0.98 | 0.97 |
| One event | 10 | 11 | 10.8 | 10.8 | 0.98 | 1.00 |
| Peak memory, MiB | 10 | 0.0398 | 0.0462 | 0.0455 | 1.16 | 0.98 |
| Read | 100 | 1,352 | 1,348 | 1,619 | 1.00 | 1.20 |
| Validate | 100 | 933 | 951 | 1,426 | 1.02 | 1.50 |
| Plan | 100 | 1,077 | 1,385 | 1,556 | 1.29 | 1.12 |
| Write | 100 | 525 | 508 | 770 | 0.97 | 1.51 |
| Check a saved state | 100 | 172 | 152 | 163 | 0.88 | 1.08 |
| One event | 100 | 7.46 | 8 | 7.95 | 1.07 | 0.99 |
| Peak memory, MiB | 100 | 0.383 | 0.419 | 0.436 | 1.10 | 1.04 |
| Read | 1,000 | 12,416 | 12,233 | 15,890 | 0.99 | 1.30 |
| Validate | 1,000 | 12,100 | 12,324 | 18,871 | 1.02 | 1.53 |
| Plan | 1,000 | 14,398 | 18,989 | 21,475 | 1.32 | 1.13 |
| Write | 1,000 | 5,828 | 5,864 | 9,018 | 1.01 | 1.54 |
| Check a saved state | 1,000 | 1,026 | 1,025 | 1,020 | 1.00 | 0.99 |
| One event | 1,000 | 13 | 13.5 | 13.5 | 1.04 | 1.00 |
| Peak memory, MiB | 1,000 | 3.88 | 3.88 | 4.42 | 1.00 | 1.14 |
| Read | 10,000 | 195,549 | 196,930 | 180,467 | 1.01 | 0.92 |
| Validate | 10,000 | 102,573 | 101,640 | 157,483 | 0.99 | 1.55 |
| Plan | 10,000 | 114,995 | 149,002 | 173,902 | 1.30 | 1.17 |
| Write | 10,000 | 37,750 | 39,231 | 67,721 | 1.04 | 1.73 |
| Check a saved state | 10,000 | 12,414 | 11,696 | 14,281 | 0.94 | 1.22 |
| One event | 10,000 | 210 | 175 | 177 | 0.83 | 1.01 |
| Peak memory, MiB | 10,000 | 41.5 | 41.5 | 46.8 | 1.00 | 1.13 |

### Branching

| What, in µs | Nodes | Before | Format 1 | Format 2 | Format 1 / before | Format 2 / format 1 |
| --- | --- | --- | --- | --- | --- | --- |
| Read | 10 | 316 | 297 | 360 | 0.94 | 1.21 |
| Validate | 10 | 251 | 249 | 345 | 0.99 | 1.39 |
| Plan | 10 | 286 | 396 | 414 | 1.39 | 1.04 |
| Write | 10 | 157 | 157 | 210 | 1.00 | 1.34 |
| Check a saved state | 10 | 68.6 | 69 | 67.7 | 1.01 | 0.98 |
| One event | 10 | 13.2 | 14.5 | 13.9 | 1.09 | 0.96 |
| Peak memory, MiB | 10 | 0.0369 | 0.0433 | 0.0426 | 1.17 | 0.98 |
| Read | 100 | 2,059 | 2,046 | 2,391 | 0.99 | 1.17 |
| Validate | 100 | 1,295 | 1,311 | 1,996 | 1.01 | 1.52 |
| Plan | 100 | 1,499 | 2,007 | 2,278 | 1.34 | 1.14 |
| Write | 100 | 812 | 808 | 1,198 | 0.99 | 1.48 |
| Check a saved state | 100 | 165 | 166 | 166 | 1.01 | 1.00 |
| One event | 100 | 8.41 | 8.8 | 8.78 | 1.05 | 1.00 |
| Peak memory, MiB | 100 | 0.339 | 0.385 | 0.393 | 1.13 | 1.02 |
| Read | 1,000 | 15,390 | 15,504 | 18,074 | 1.01 | 1.17 |
| Validate | 1,000 | 8,210 | 8,301 | 13,818 | 1.01 | 1.66 |
| Plan | 1,000 | 9,369 | 12,065 | 14,436 | 1.29 | 1.20 |
| Write | 1,000 | 4,470 | 4,617 | 6,762 | 1.03 | 1.46 |
| Check a saved state | 1,000 | 1,108 | 1,132 | 1,087 | 1.02 | 0.96 |
| One event | 1,000 | 11.7 | 12.2 | 12.3 | 1.04 | 1.00 |
| Peak memory, MiB | 1,000 | 3.24 | 3.53 | 3.77 | 1.09 | 1.07 |
| Read | 10,000 | 136,294 | 130,953 | 163,523 | 0.96 | 1.25 |
| Validate | 10,000 | 102,210 | 106,776 | 164,114 | 1.04 | 1.54 |
| Plan | 10,000 | 101,077 | 120,987 | 138,656 | 1.20 | 1.15 |
| Write | 10,000 | 37,199 | 40,591 | 68,028 | 1.09 | 1.68 |
| Check a saved state | 10,000 | 29,754 | 28,998 | 30,271 | 0.97 | 1.04 |
| One event | 10,000 | 216 | 187 | 202 | 0.87 | 1.08 |
| Peak memory, MiB | 10,000 | 33.3 | 33.9 | 38.6 | 1.02 | 1.14 |

## What was looked into

| Observation | Reason | What follows |
| --- | --- | --- |
| Planning format 1 takes 20 to 40 % longer | The plan has every workflow [as format 2](../architecture/workflow-versioning.md#migration), so that the rules exist once. That copies the objects of the nodes, not their settings: about 4 µs for each node. Measured alone, it explains nearly the whole difference. | Left as it is. A process plans a run once and remembers it. The copy grows with the number of nodes and not faster. |
| Planning needs up to 1 MiB more for 1,000 to 10,000 nodes in format 1, and 5 MiB more for 10,000 in format 2 | The same copy, and the policies | Left as it is |
| Checking format 2 takes up to 66 % longer | Every node of this benchmark has a policy, and each of its codes is compared with the contract of the node: 5 to 7 µs for each node. Workflows with a few policies are close to format 1. | Left as it is |
| Writing format 2 takes up to 83 % longer | Its text is longer: seven more values for each node | Expected |
| One event costs up to 10 % more in runs of up to 1,000 steps | Two more fields in the state of a step, and two more states to look at. At most 1.3 µs. | Left as it is |
| An event costs 7 to 15 µs up to 1,000 nodes, but 90 to 220 µs with 10,000 | It copies the state of all steps, since Phase 1: see [technical debt](../TECHNICAL_DEBT.md#planned-improvements) | Not changed by this milestone |
| Checking a saved state of a branching workflow takes 26 to 28 times as long with 10,000 nodes as with 1,000, before and after | Looked into separately: exactly 4 calls and 1.0 to 1.3 µs for each node from 1,000 to 10,000. So it is linear. In the table, three workflows of this size compete for the memory of the processor. | Nothing to correct |

No other copy and no step that grows quadratically was found. Except for the events and the row above, ten times the nodes take 5 to 17 times as long.

## Not measured

Finding, planning and waking retries in PostgreSQL, the load of many waiting runs, and the delay until a retry starts. They don't exist before 2C.2: see the
[plan](../architecture/phase-2c-readiness.md#benchmarks).
