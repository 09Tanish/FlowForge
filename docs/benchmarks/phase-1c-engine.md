# Benchmark of the engine, Phase 1C.2

Complete runs, measured on 2026-12-22, with a real PostgreSQL and the real engine. **It isn't a comparison with n8n
or any other product.** That would need the same workflows, machine and guarantees on both sides, and nobody has
measured that.

## Method

- **Machine:** cloud container with 4 virtual Intel Xeon cores at 2.1 GHz and 15 GiB of memory, Python 3.13.18.
  PostgreSQL 17.12 with its default settings in Docker on the same machine.
- **One run at a time**, default settings: 4 steps at once, a pause of 0.5 seconds when there is nothing to do.
- **Nodes:** the built-in ones with tiny data, so nearly all of the time is FlowForge itself.
- **Shapes:** *linear* is a chain. *Branching* is a chain of conditions, where one of two paths is skipped each time.
  *Fan-out* is one start with everything else side by side. *Wide join* adds a merge at the end.
- **Total:** from creating the run to its end, as a client sees it. It includes up to a second of waiting for the
  first pauses to end.
- **Statements, transactions, claims, state:** counted and timed from outside the product code. *State* is the time to
  confirm or load the state of a run.
- **CPU and memory:** of the engine process, which here also contains the measuring and an API. 100 % is one core.
  Memory is the peak.
- Each line is **one** measurement on a shared machine. Read differences below 20 % as noise.

About a minute for up to 1,000 nodes, and about 5 minutes for each shape with 10,000:

```bash
uv run python tests/benchmarks/engine.py 10 100 1000 linear
```

## Results

TABLE

## What they say

- **The time for each step doesn't grow with the size of the run.** It is about 30 ms for 1,000 and for 10,000 nodes.
- **Saving is the bottleneck, not calculating.** A step needs three transactions with about 16 statements. The core
  needs about 0.1 ms of the 30.
- **Parallel steps of one run aren't faster than a chain.** Each result locks the run, so they take turns. Nodes that
  take long, which don't exist yet, would overlap: only their results are saved one after the other.
- Small runs look slow because of the pauses before the first step.

## The confirmed bottleneck, and its correction

Before this phase, every event loaded the state of the whole run. The same chain of 1,000 steps:

| | Loading each time | Remembering, and checking the last event |
| --- | --- | --- |
| Total | 43.53 s | 30.57 s |
| For each step | 43.5 ms | 30.6 ms |
| Statements for each step | 22.2 | 16.1 |
| State of the run | 7.5 ms | 1.0 ms |

The lock and the check in PostgreSQL remain, so [nothing is less safe](../architecture/execution-engine.md#the-cache).

## Recovery

A new engine finds an interrupted run. The wait for the lease of the interrupted step comes on top, up to 30 seconds.

| Steps | Until the run was checked | Until the next step was claimed |
| --- | --- | --- |
| 100 | 31 ms | 49 ms |
| 1,000 | 63 ms | 74 ms |
| 10,000 | 566 ms | 579 ms |

## Not improved on purpose

- **Fewer transactions**, for example saving several results together, would be faster. But a crash would then repeat
  more steps. No workload demands it yet.
- **Notifications instead of pauses** would save up to half a second at the start of a run. Simple first.
- **Redis isn't a shortcut here.** It would remove at most the search for the next step, and none of the saving.
