# Trial of proposal 0015: going on beside a locked run

**Result: refused.** Measured on 2026-12-29 and 2026-12-30 on 4 cores and 16 GB, in a cloud container, with nothing else running. The trial is commit `14bf32f` on the local branch `trial/locked-runs`, compared with `fb8b9ce`. Nothing of it is in the product.
Every round of this version is in [phase-2d-locked-runs.jsonl](phase-2d-locked-runs.jsonl). The two versions took turns, and swapped their order each round.

| [Rule](../decisions/0015-locked-runs.md#rules-for-the-decision-after-a-trial) | Result | |
| --- | --- | --- |
| P99 of the wait beside a locked run at most 1 s, in each of five rounds | 0.16 to 0.41 s, today 6.6 to 8.7 s | **PASS** |
| No other workload more than 5 % slower | Without a lock, small runs beside a large one: **P99 of the wait 7.0 % longer** | **FAIL** |
| All tests | All 795 integration tests passed. The scenarios R13 and R19, the mutations, and the unit tests weren't run on it, because it was refused before. | Incomplete |

## Beside a locked run

P99 from ready to claimed, for small runs. The lowest and the highest of five rounds:

| Load | Today | Trial |
| --- | --- | --- |
| 8 workers, locked three times for 9 s | 7.8 to 8.7 s | 0.21 to 0.41 s |
| 2 workers, locked once for 8 s | 7.5 to 7.6 s | 0.16 to 0.21 s |
| 4 workers, locked 2 s before the small runs begin | 6.6 to 6.8 s | 0.20 to 0.26 s |

## The same without a lock

One run with 1,000 steps and small ones beside it, 8 workers. Means of 81 pairs of rounds, with the range in which the difference lies with 95 % certainty:

| | Today | Trial | Difference |
| --- | --- | --- | --- |
| Wait, median | 97 ms | 98 ms | +0.8 % (−2 to +4) |
| Wait, P95 | 209 ms | 216 ms | +3.5 % (+1 to +7) |
| **Wait, P99** | **260 ms** | **278 ms** | **+7.0 % (+3 to +11)** |
| Wait, longest | 304 ms | 334 ms | +9.7 % (+4 to +16) |
| Duration of a run, median | 583 ms | 583 ms | +0.1 % (−1 to +2) |
| Duration of a run, P99 | 933 ms | 937 ms | +0.4 % (−2 to +2) |

**How this was decided.** The first 16 rounds gave about +5 % for the P99, with a range from −2 to +17 %: too uncertain for either answer. So, before going on, this was written down: one extension of 60 rounds and no other, all rounds count, and median, P95 and P99 of the waits and durations must each be at most 5 % worse.
The 60 rounds alone gave +6.7 %. The reason wasn't searched for.

## Speed

Steps per second, means of six rounds. None is more than 5 % slower.

| Load | Workers | Today | Trial | |
| --- | --- | --- | --- | --- |
| One fan-out of 1,000 | 1 | 91.6 | 92.6 | +1.1 % |
| One fan-out of 1,000 | 4 | 135.7 | 132.6 | −2.2 % |
| One fan-out of 1,000 | 8 | 107.0 | 109.7 | +2.6 % |
| 40 fan-outs of 25 | 1 | 88.4 | 88.9 | +0.6 % |
| 40 fan-outs of 25 | 4 | 186.2 | 188.6 | +1.3 % |
| 100 chains of 10 | 4 | 167.5 | 168.9 | +0.9 % |
| 40 chains of 10, 100 ms each | 4 | 115.4 | 113.3 | −1.8 % |

## What the trial needed beyond the proposal

Whoever takes it up again should know that the proposal alone wasn't enough. Added were:

- A worker goes on after waiting 0.4 s for a claim. Without this patience, one large run was 12 % slower.
- Results that wait for the same run are saved together and give up their places. Otherwise they fill a worker.
- With a full queue, the dispatcher looks every 0.1 s, and sends one step of another run to find out whether anybody overtakes.
- A worker gives back messages for which it has no place any more.

Two limits stayed: each locked run still takes up to two places of a worker, so as many locked runs as places block everybody, as today. And a worker needed no more than its 7 connections.

Earlier versions of the trial were measured as well. They aren't in the data, because their code was changed afterwards.
