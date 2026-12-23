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

| Shape | Nodes | Executed | Total s | ms per step | Statements per step | Transaction ms, median / p95 | Claim ms, median / p95 | State ms | Loaded completely | CPU | Memory MiB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| linear | 10 | 10 | 0.78 | 78.1 | 17.6 | 6.7 / 20.2 | 11.8 / 17.6 | 1.0 | 10.0 % | 33 % | 94 |
| branching | 10 | 5 | 0.65 | 129.6 | 19.4 | 6.7 / 25.0 | 11.7 / 21.2 | 1.0 | 20.0 % | 28 % | 94 |
| fan-out | 10 | 10 | 0.75 | 75.0 | 17.0 | 10.3 / 28.6 | 14.3 / 26.9 | 1.3 | 20.0 % | 35 % | 95 |
| wide join | 10 | 10 | 0.73 | 72.8 | 16.8 | 10.4 / 26.3 | 12.9 / 26.3 | 1.2 | 10.0 % | 33 % | 95 |
| linear | 100 | 100 | 3.28 | 32.8 | 16.3 | 7.2 / 12.7 | 10.3 / 14.2 | 0.9 | 1.0 % | 61 % | 97 |
| branching | 100 | 77 | 2.65 | 34.5 | 16.6 | 7.9 / 13.5 | 10.3 / 14.3 | 0.9 | 1.3 % | 58 % | 97 |
| fan-out | 100 | 100 | 2.58 | 25.8 | 15.2 | 9.5 / 20.3 | 11.1 / 17.0 | 1.1 | 1.0 % | 67 % | 97 |
| wide join | 100 | 100 | 2.68 | 26.8 | 15.3 | 9.8 / 20.1 | 11.9 / 16.5 | 1.1 | 1.0 % | 67 % | 99 |
| linear | 1,000 | 1,000 | 29.35 | 29.4 | 16.1 | 7.7 / 13.0 | 11.0 / 13.5 | 0.9 | 0.1 % | 68 % | 107 |
| branching | 1,000 | 797 | 25.23 | 31.7 | 16.4 | 8.2 / 13.8 | 11.1 / 14.0 | 0.9 | 0.1 % | 67 % | 108 |
| fan-out | 1,000 | 1,000 | 22.97 | 23.0 | 15.1 | 10.0 / 19.6 | 12.1 / 15.3 | 1.1 | 1.1 % | 79 % | 108 |
| wide join | 1,000 | 1,000 | 23.38 | 23.4 | 15.1 | 10.4 / 20.8 | 12.4 / 15.5 | 1.1 | 0.6 % | 79 % | 111 |
| linear | 10,000 | 10,000 | 292.08 | 29.2 | 16.1 | 7.5 / 12.9 | 10.8 / 13.9 | 0.9 | – | 67 % | 183 |
| branching | 10,000 | 7,997 | 231.40 | 28.9 | 16.4 | 7.6 / 13.3 | 10.6 / 14.1 | 0.9 | – | 68 % | 202 |
| fan-out | 10,000 | 10,000 | 244.67 | 24.5 | 15.1 | 10.0 / 18.9 | 13.0 / 17.8 | 1.2 | 0.8 % | 80 % | 190 |
| wide join | 10,000 | 10,000 | 237.65 | 23.8 | 15.1 | 9.9 / 18.5 | 12.7 / 17.6 | 1.1 | 0.6 % | 81 % | 212 |

*Loaded completely* is how often the engine couldn't use the remembered state, for each step. It wasn't counted for the
first two lines with 10,000 nodes. Those were also measured before the second correction below, which doesn't affect
runs with one step at a time.

## What they say

- **The time for each step doesn't grow with the size of the run.** It is 23 to 32 ms for 1,000 nodes and 24 to 29 ms
  for 10,000.
- **Saving is the bottleneck, not calculating.** A step needs three transactions with about 16 statements. The core
  needs about 0.1 ms of it.
- **Parallel steps of one run are only about 20 % faster than a chain.** Each result locks the run, so they take turns. Nodes that
  take long, which don't exist yet, would overlap: only their results are saved one after the other.
- Small runs look slow because of the pauses before the first step.

## Confirmed bottlenecks, and their corrections

**1. Every event loaded the state of the whole run.** The engine now remembers it, and checks the number of the last
event. A chain of 1,000 steps took 43.5 s without and 30.6 s with it, and 22.2 instead of 16.1 statements for each step.

**2. With parallel steps, the remembered state was nearly always outdated.** A result looked it up, then waited for the
lock, and meanwhile another step changed the run. A fan-out of 10,000 nodes was stopped after 14 minutes with 7,772
steps, about 107 ms each. The engine now looks after it has the lock: 24.5 ms each, 245 seconds for all. A test counts
the loads.

The lock and the check in PostgreSQL remain, so [nothing is less safe](../architecture/execution-engine.md#the-cache).

**Also found:** a merge with 9,998 inputs failed with `internal_error`, because the query for them was too complex for
PostgreSQL. It is corrected and has a test, `test_a_merge_can_have_very_many_inputs`.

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
