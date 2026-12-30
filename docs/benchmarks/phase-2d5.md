# Phase 2D.5: backup and endurance

Measured on 2026-12-28 on a machine with 4 cores and 16 GB, in a cloud container that others may share. PostgreSQL 17.12 with
the defaults of its image.

## Backup

`uv run python tests/benchmarks/backup.py` fills a database with 100,001 finished runs, saves it with the
[script](../architecture/backup-restoration.md) and restores it into another, empty server.

| | |
| --- | --- |
| Rows | 100,001 runs, 1,100,011 steps, attempts and outputs each, 2,400,024 events |
| Size of the database | 1,111 MB |
| Backup with checksums of all tables | **17.9 s**, of it `pg_dump` 15.0 s |
| Size of the file | 130.1 MiB |
| Check of the file | 0.3 s |
| Restoration, and comparison of every table | **67.2 s** |

One measurement, without other load. A larger database takes longer about in proportion, which wasn't measured.

## Endurance

[The plan](../architecture/reliability-testing.md#stability-over-a-long-time) has the load and the limits, and none of the limits was changed. Real time, no pauses, nothing added up from shorter tests.
Load: small runs, chains, runs of 400 steps, retries, runs that fail and are continued, cancellations. All runs are checked at the end.

| Test | Result | Runs | Steps | Breakdowns | Memory of a worker | Raw data |
| --- | --- | --- | --- | --- | --- | --- |
| 30 minutes, 2 workers, half load, caches of 50,000 steps as in the product | **FAIL** | 3,155 | 134,666 | 5 | 95 to 116 MiB, then constant | [jsonl](phase-2d5-30min-large-caches.jsonl) |
| **30 minutes**, the same with caches of 5,000 steps | **PASS** | 2,796 | 103,673 | 5 | 95.4 MiB, +0.2 in 28 minutes | [jsonl](phase-2d5-30min.jsonl) |
| **2 hours**, 4 workers, 70 % load, caches of 5,000 steps | **PASS** | 15,686 | 740,963 | 23 | 94.5 MiB, +3.4 in 104 minutes | [jsonl](phase-2d5-2h.jsonl) |
| **8 hours**, 4 workers, 60 % load, caches of 5,000 steps | **FAIL**, because of [a wrong comparison in the test](#why-the-8-hours-failed) | 54,786 | 2,662,682 | 31 | 95.8 MiB, +6.9 in 7 hours 13 minutes | [jsonl](phase-2d5-8h.jsonl) |
| **8 hours, the complete repetition** with the corrected comparison, on 2026-12-29 | [**PASS**](#the-8-hours-that-passed) | 53,186 | 2,597,426 | 31 | 97.1 MiB, +7.0 in 5 hours 11 minutes | [jsonl](phase-2d5-8h-2.jsonl) |

In all of them every run ended as it should, and each step had one result. In the 2 hours, 338 requests had no answer, because PostgreSQL was away three times for a minute. Workers, orchestrators, a frozen worker, an emptied Redis, and outages of both services took turns every 5 minutes.

### Why the first one failed

- **Memory:** one worker grew by more than 5 % for each hour and more than 20 MiB. Its caches were filling. The orchestrator stopped growing after about 48,000 steps, and the limit of a cache is 50,000. With caches of a tenth, memory stays the same from the first
  minute to the last. **So nothing else grows.** A process with full caches needs about 120 MiB here, and more with other workflows: the program calculates with about 200 MiB for full caches.
- **Files and connections:** each worker opened one more connection in the first three minutes, and none in the 27 after them. The test compared with a moment before. It now runs five minutes with the same load first, which don't count for the 30.

### Why the 8 hours failed

The test said: `orchestrator-b has more threads: 1, then 2`, and `more files: 7, then 12`. Nothing else was over a limit.

- **The active orchestrator always has 2 threads and 12 files, the other one 1 and 7**, in the samples from the first to the last minute, apart from outages and moments of a change. It leads and sends, so it has more connections.
- Seven planned breakdowns killed the active one, and each time the other took over. After an odd number of them, `orchestrator-b` was active instead of `orchestrator-a`. The test compared each name with itself. The 2 hours had an even result by chance.
- The test now compares the active one with the active one, and the other with the other. No limit changed, and [a test](../../tests/integration/test_endurance_check.py) shows that real growth is still found. With that comparison the recorded values of the 8 hours have no problem.

**This test stays a FAIL.** The [complete repetition](#the-8-hours-that-passed) passed. What the first one showed otherwise:

- Every run ended as it should. 300 of them were replayed from their events, and 6,828 effects outside were compared.
- The speed was the same at the end: 93.3 steps per second in the first tenth, 92.3 in the last.
- 17 attempts were lost, all around breakdowns, and repeated. 1,151 requests had no answer, while PostgreSQL was away.
- **Workers grew slowly but steadily, by about 1 MiB an hour**, also with constant caches. That is about 1 % an hour, and the limit is 5 %. Its cause isn't known. At that rate it would be about 160 MiB more after a week, which wasn't measured.
- During the test, small tests and checks of the source ran beside it on the same machine.

### The 8 hours that passed

Commit `144c8df`, 480.05 minutes without a pause, finished on 2026-12-29 at 19:35 UTC. No limit was changed. The other tests of the project didn't run beside it, only short checks of its state.

- Every run ended as it should. 300 of them were replayed from their events, and 6,555 effects outside were compared, without a problem.
- The speed didn't fall: 90.1 steps per second in the first tenth, 97.0 in the last.
- 25 attempts were lost and repeated, all around the breakdown of a worker or of PostgreSQL. 1,054 requests had no answer.
- **Workers again grew by about 1 MiB an hour**, 0.9 to 2.0 %. The cause still isn't known. The limit is 5 %.
- **For orchestrators the program reports up to 22 % an hour, and that isn't a leak.** One takes about 11 MiB more within minutes when it becomes the active one, and a line drawn through both parts looks steep. Before and after that it grew by about 1 MiB an hour too.
  The test objects only to more than 5 % an hour together with more than 20 MiB, and the most was 17.3 MiB.

It says nothing about days or weeks of operation, several machines, or a higher load.

### The 8 hours

A breakdown every 15 minutes, and once each 10 minutes without Redis and without PostgreSQL. It needs a machine that stays on, with Docker, 4 cores, 16 GB and 12 GB of free disk space:

```bash
uv run python tests/reliability/endurance.py --minutes 480 --workers 4 --share 0.6 --every 900 --outage 600 --cached-steps 5000 --faults worker,orchestrator,freeze,redis,worker,orchestrator,freeze,redis,worker,redis_away,freeze,redis,worker,orchestrator,freeze,redis,worker,orchestrator,postgres_away,redis,worker,orchestrator,freeze,redis,worker,orchestrator,freeze,redis,worker,orchestrator,freeze --output endurance-8h.jsonl
```

The last line says PASS or FAIL. A test that was interrupted has no such line, and counts as NOT RUN.
