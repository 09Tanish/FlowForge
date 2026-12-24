# Demonstrations, milestone 2B

Several workers in containers of their own, which are killed, added, removed and cut off while they execute real runs. Carried out on 2026-12-24 in a Compose
project of its own, whose data was deleted afterwards. **Everything below the line was printed by the script**, from the public API and from PostgreSQL. Nothing
was edited.

```bash
uv run python tests/demos/distribute.py
```

It takes about two and a half minutes after the images are built. Letters choose some of the ten, as in `distribute.py C J`. `--keep` and `--remove` work as in the
[demonstrations of Phase 1](phase-1c.md). CI repeats all of them for every change, and stops if one line isn't true.

| | What it shows |
| --- | --- |
| [A](#a-one-workflow-on-four-workers), [B](#b-many-workflows-at-the-same-time) | Four workers share one run, and twelve runs |
| [C](#c-a-worker-is-killed-while-it-executes-steps) | A killed worker: others repeat its steps |
| [D](#d-more-workers-during-the-work), [E](#e-fewer-workers-during-the-work) | Workers come and go during the work |
| [F](#f-redis-loses-everything-while-four-workers-execute), [G](#g-postgresql-is-away-for-a-while) | Redis loses everything, PostgreSQL is stopped |
| [H](#h-the-orchestrator-restarts-while-the-workers-continue) | Without an orchestrator the workers go on for a while |
| [I](#i-cancellation-while-four-workers-execute) | Cancelling is final |
| [J](#j-one-large-workflow-and-many-small-ones) | A large run doesn't hold up small ones |

**To make something visible**, a node that passes data through takes 0.2 seconds here, a lease lasts 5 seconds instead of 30, and workers report every second instead of
every 5. Everything else is the released code with its default settings. A worker is called by the ID of its container, and the eight characters behind it
are the beginning of the ID of its process.

---

Everything goes through http://localhost:18100/api/v1. The lease is 5 seconds.

## A. One workflow on four workers

Workers: `720b09901426` (e610259a), `9449a29bc1a3` (51ef8d7e), `7d3b1c99ffc1` (f4a33589), `949116abfcac` (6375b634)

80 steps of 0.2 seconds that all follow the start, and one that waits for all.

The first two of its nodes and connections:

```json
{
  "name": "Eighty at once",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "step_001",
      "type": "core.pass_through",
      "type_version": 1,
      "name": "step_001"
    },
    "..."
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "step_001"
    },
    {
      "id": "e2",
      "source": "start",
      "target": "step_002"
    },
    "..."
  ]
}
```

Timeline:

```text
   0.1 s  run fd0c484e-e367-4c9b-8937-9995a6672020 submitted
   1.9 s  ended, {'succeeded': 82}
```

| Worker | Completed steps |
| --- | --- |
| 720b09901426 | 20 |
| 7d3b1c99ffc1 | 22 |
| 9449a29bc1a3 | 20 |
| 949116abfcac | 20 |

Runs: `fd0c484e-e367-4c9b-8937-9995a6672020`

- PASS: the run ended as succeeded
- PASS: all 82 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'succeeded': 82}.

- PASS: every worker took part
- PASS: no attempt was lost

## B. Many workflows at the same time

Workers: `720b09901426` (e610259a), `9449a29bc1a3` (51ef8d7e), `7d3b1c99ffc1` (f4a33589), `949116abfcac` (6375b634)

Four chains of 5 steps, four with 10 steps at once and four with 3 steps at once.

Timeline:

```text
   0.3 s  12 runs submitted
   2.2 s  all ended, up to 12 were in progress at the same time
```

| Worker | Completed steps |
| --- | --- |
| 720b09901426 | 26 |
| 7d3b1c99ffc1 | 21 |
| 9449a29bc1a3 | 23 |
| 949116abfcac | 22 |

Runs: `8b2d396b-39aa-4422-8f13-800cdfcf572e`, `9d1a6b38-9151-448b-b974-bfd02dd814af`, `8596c60f-1f61-4399-899f-d60a8feae1dd`, `906cb856-653c-45b2-9fd8-9b8f90bd5f51`, `cd04eb1e-d654-4f34-93de-98a71f76db77`, `eac7d95b-2e71-45a4-add4-84e42816f624`, `c96e0401-094e-4615-8de9-6f9f73e318ae`, `33b437e3-53ef-4538-b6a5-e44c9488800c`, `0cf31f9d-3598-4ce9-8e63-6b4ea1c36192`, `593652fb-a82c-4c68-a06e-8af63b0e10e8`, `6598cd00-96dc-453b-a37a-d7de558bf4aa`, `7bbe2a6e-a9a0-435f-ab31-cf378d6bf807`

- PASS: all 12 runs ended as succeeded
- PASS: all 92 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'succeeded': 92}.

- PASS: several runs were in progress at the same time
- PASS: no attempt was lost

## C. A worker is killed while it executes steps

Workers: `720b09901426` (e610259a), `9449a29bc1a3` (51ef8d7e), `7d3b1c99ffc1` (f4a33589), `949116abfcac` (6375b634)

80 steps at once. The lease is 5 seconds.

Timeline:

```text
   0.1 s  run afdcd6fa-ea94-44ce-91fc-5fba49313080 submitted
   1.0 s  720b09901426 ended with SIGKILL, {'pending': 1, 'ready': 37, 'running': 13, 'succeeded': 31}
   3.7 s  the registry shows 720b09901426 as offline
   6.0 s  the leases of its steps ended, so they are ready again
   7.3 s  ended, {'succeeded': 82}
```

| Worker | Completed steps |
| --- | --- |
| 720b09901426 | 7 |
| 7d3b1c99ffc1 | 24 |
| 9449a29bc1a3 | 25 |
| 949116abfcac | 26 |

Runs: `afdcd6fa-ea94-44ce-91fc-5fba49313080`

- PASS: the run ended as succeeded
- PASS: all 82 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'lost': 4, 'succeeded': 82}.

- PASS: only steps of the killed worker were lost
- PASS: no more than its four places

## D. More workers during the work

Workers: `7d3b1c99ffc1` (f4a33589)

Timeline:

```text
   0.2 s  4 runs of 60 steps at once submitted, with 1 worker
   2.7 s  19 steps per second
   6.6 s  4 workers are ready
   8.2 s  69 steps per second
   8.6 s  all ended
```

| Worker | Completed steps |
| --- | --- |
| 264bd2bec22b | 32 |
| 3a091f156d9f | 37 |
| 3e4159abddd3 | 38 |
| 7d3b1c99ffc1 | 141 |

Runs: `7c3f5db7-7818-4791-bdad-2627531cfdd5`, `6067cfbe-fa19-4e33-8aa2-1547b0fae689`, `e92221f5-257e-4b25-831a-cb12e890f745`, `758600b4-8b5e-4751-a24d-df589dcdc9df`

- PASS: all 4 runs ended as succeeded
- PASS: all 248 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'succeeded': 248}.

- PASS: four workers were at least twice as fast as one
- PASS: no attempt was lost

## E. Fewer workers during the work

Workers: `3a091f156d9f` (e955cbd8), `7d3b1c99ffc1` (f4a33589), `264bd2bec22b` (d67bf7f2), `3e4159abddd3` (45c371a8)

Timeline:

```text
   0.2 s  3 runs of 60 steps at once submitted, with 4 workers
   3.6 s  264bd2bec22b and 3e4159abddd3 stopped, as with every normal stop
   5.1 s  all ended
```

| Worker | Completed steps |
| --- | --- |
| 264bd2bec22b | 11 |
| 3a091f156d9f | 83 |
| 3e4159abddd3 | 12 |
| 7d3b1c99ffc1 | 80 |

Runs: `3f6e4546-79d3-4148-8225-1fc735415cbc`, `6b71cbba-5b67-4b5d-a07f-16f3ba09f478`, `5c91503e-1471-42d8-873c-1437b5ae892a`

- PASS: all 3 runs ended as succeeded
- PASS: all 186 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'succeeded': 186}.

- PASS: both said goodbye
- PASS: they had completed steps, and none was lost
- PASS: those steps are part of the result

## F. Redis loses everything while four workers execute

Workers: `f2db4192045d` (58b9b9de), `3a091f156d9f` (e955cbd8), `7d3b1c99ffc1` (f4a33589), `3b5c95e5d0a9` (a5da0587)

Timeline:

```text
   0.1 s  runs 82891030-564a-408d-ad79-b947055c47ef and 7e09b08b-d808-428e-8b24-e64d8bca290a submitted
   1.1 s  Redis emptied, {'pending': 1, 'ready': 46, 'running': 13, 'succeeded': 22}
   1.4 s  Redis emptied, {'pending': 1, 'ready': 26, 'running': 13, 'succeeded': 42}
   1.7 s  Redis emptied, {'pending': 1, 'ready': 5, 'running': 14, 'succeeded': 62}
   2.0 s  Redis killed
  10.0 s  Redis is back, {'succeeded': 82}
  10.6 s  both ended
```

| Worker | Completed steps |
| --- | --- |
| 3a091f156d9f | 30 |
| 3b5c95e5d0a9 | 24 |
| 7d3b1c99ffc1 | 28 |
| f2db4192045d | 21 |

Runs: `82891030-564a-408d-ad79-b947055c47ef`, `7e09b08b-d808-428e-8b24-e64d8bca290a`

- PASS: all 2 runs ended as succeeded
- PASS: all 103 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'succeeded': 103}.

- PASS: no attempt was lost, because claims and results don't need Redis

## G. PostgreSQL is away for a while

Workers: `3a091f156d9f` (e955cbd8), `7d3b1c99ffc1` (f4a33589), `3b5c95e5d0a9` (a5da0587), `f2db4192045d` (58b9b9de)

Timeline:

```text
   0.1 s  runs f339f19c-1c0e-4b24-87f5-e1eb11f0c12d and d1fee896-48dc-465d-82c9-d70b1a1d890a submitted
   1.4 s  PostgreSQL stopped
   9.9 s  PostgreSQL is back, {'succeeded': 82}
  12.4 s  both ended
```

| Worker | Completed steps |
| --- | --- |
| 3a091f156d9f | 22 |
| 3b5c95e5d0a9 | 27 |
| 7d3b1c99ffc1 | 27 |
| f2db4192045d | 27 |

Runs: `f339f19c-1c0e-4b24-87f5-e1eb11f0c12d`, `d1fee896-48dc-465d-82c9-d70b1a1d890a`

- PASS: all 2 runs ended as succeeded
- PASS: all 103 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'succeeded': 103}.

- PASS: every result from before is unchanged
- PASS: no more was lost than what was in progress
- PASS: the same processes continue

## H. The orchestrator restarts while the workers continue

Workers: `f2db4192045d` (58b9b9de), `3a091f156d9f` (e955cbd8), `7d3b1c99ffc1` (f4a33589), `3b5c95e5d0a9` (a5da0587)

Timeline:

```text
   0.1 s  runs 0f2ef209-cc51-411f-b15a-ab6f71fa1f09 and 483f2b03-3b81-447c-867a-dd34218d72be submitted
   1.5 s  orchestrator ended with SIGKILL, 44 steps of the first run are done
   3.5 s  without an orchestrator: 67 steps
   6.5 s  another orchestrator is active
  10.6 s  all ended
```

| Worker | Completed steps |
| --- | --- |
| 3a091f156d9f | 26 |
| 3b5c95e5d0a9 | 27 |
| 7d3b1c99ffc1 | 26 |
| f2db4192045d | 27 |

Runs: `0f2ef209-cc51-411f-b15a-ab6f71fa1f09`, `483f2b03-3b81-447c-867a-dd34218d72be`, `d9c93ffb-fa6e-4950-a527-53f61cfa4890`

- PASS: all 3 runs ended as succeeded
- PASS: all 106 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'succeeded': 106}.

- PASS: the API showed that there was none
- PASS: the workers completed what had been sent
- PASS: no attempt was lost
- PASS: the same workers continue

## I. Cancellation while four workers execute

Workers: `f2db4192045d` (58b9b9de), `3a091f156d9f` (e955cbd8), `7d3b1c99ffc1` (f4a33589), `3b5c95e5d0a9` (a5da0587)

Timeline:

```text
   0.1 s  runs 9219b6fe-5ef0-49dd-b985-88a75276e133 and db44ea36-7d44-4027-8ed1-832367380aa8 submitted
   1.4 s  the first one cancelled while 16 steps were in progress
   4.3 s  the other one ended
```

The cancelled run: {'cancelled': 156, 'succeeded': 46}.

Runs: `9219b6fe-5ef0-49dd-b985-88a75276e133`

- PASS: the run ended as cancelled
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'cancelled': 13, 'succeeded': 46}.

- PASS: the answer was final
- PASS: nothing happened to the run afterwards
- PASS: steps in progress were given up
- PASS: the other run was not affected

## J. One large workflow and many small ones

Workers: `f2db4192045d` (58b9b9de), `3a091f156d9f` (e955cbd8), `7d3b1c99ffc1` (f4a33589), `3b5c95e5d0a9` (a5da0587)

The large one has 2000 steps at once. Then 10 chains of 3 steps come one by one.

Timeline:

```text
   0.5 s  run 7d6e13e1-cb52-40cb-b66b-3269f1153804 submitted
  22.0 s  10 small runs ended one after another, the large one: {'pending': 1, 'ready': 624, 'running': 15, 'succeeded': 1362}
  31.6 s  the large one ended
```

Seconds from submitting to the end: 1.7, 2.1, 2.0, 2.0, 2.3, 2.0, 1.8, 2.2, 2.0, 2.0

| Worker | Completed steps |
| --- | --- |
| 3a091f156d9f | 510 |
| 3b5c95e5d0a9 | 513 |
| 7d3b1c99ffc1 | 510 |
| f2db4192045d | 509 |

Runs: `7d6e13e1-cb52-40cb-b66b-3269f1153804`, `1d874425-32b4-44d4-b418-f2cc26455b06`, `98d9a04b-3a20-4ce8-b094-79b27e43f51e`, `2257b1a0-3ab1-449b-a7b1-0e0ca9d8e1c6`, `11d8462f-13e3-4a73-b1f3-3a97273e112c`, `ecbc6af8-612d-4858-87e2-c5e347b7a31c`, `d5a95a55-53e2-4a8b-81e3-c6d7c6bc8973`, `6be89bbd-9ebd-48f5-aa11-a01aba83993a`, `2079fff6-fc9b-4e7f-a567-ad1821d60b8f`, `a875d3b5-c4da-44db-8aae-ea58bbd3f3e5`, `d4926053-7a4c-4f7c-87d5-eac2b5e76f6b`

- PASS: all 11 runs ended as succeeded
- PASS: all 2042 steps have exactly one result
- PASS: no step started before those that it depends on, or after it had a result
- PASS: no attempt is left open

Attempts: {'succeeded': 2042}.

- PASS: the large run still had hundreds of steps to do
- PASS: each small run took less than 5 seconds, of which 0.6 are its nodes
- PASS: no attempt was lost

