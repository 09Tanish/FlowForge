# Demonstrations, milestone 2A

Redis repeats, loses and is taken away, while the engine executes real runs. Carried out on 2026-12-23 in a Compose project of its own.
**Everything below the line was printed by the script**, from the public API and the log of the engine. Nothing was edited.

```bash
uv run python tests/demos/deliver.py
```

It takes about a minute after the images are built. `--keep` and `--remove` work as in the
[demonstrations of Phase 1](phase-1c.md), which now run through Redis as well. The lease is 5 seconds here instead of 30. CI repeats this for
every change, and stops if one line isn't true. "From starting a new Redis" contains the start of the container, of which Compose needs 5 seconds
to call it healthy.

---

Everything goes through http://localhost:18100/api/v1 and the Redis of this stack.

## A. The same messages again and again

While a chain of 200 steps runs, 500 copies of old messages are added to the stream.

Run `56aa4355-f702-492f-87e3-6cbf4df4bfb9` ended as **succeeded**: {'succeeded': 201}.

- PASS: the run succeeded with all 201 steps
- PASS: the data arrived at the last step
- PASS: no step was started again
- PASS: every copy was refused
- PASS: the stream is empty again

What the engine logged:

| Event | Times |
| --- | --- |
| claim_refused duplicate | 500 |

## B. Redis loses everything

A chain of 300 steps. Redis is emptied five times, then removed with its volume.

After emptying it five times: {'pending': 194, 'ready': 1, 'succeeded': 106}.
Without Redis: {'pending': 187, 'ready': 1, 'succeeded': 113}. Three seconds later: {'pending': 187, 'ready': 1, 'succeeded': 113}.
From starting a new Redis to the next result: 6.0 s.

- PASS: without Redis one step is ready and waits
- PASS: nothing that was finished got lost

Run `c06362c1-9a27-4d4b-9000-3fa13f453efc` ended as **succeeded**: {'succeeded': 301}.

- PASS: the run succeeded with all 301 steps
- PASS: the data arrived at the last step
- PASS: no step was started again

What the engine logged:

| Event | Times |
| --- | --- |
| acknowledgement_failed ConnectionError | 1 |
| redis_recovered | 2 |
| sending_failed ConnectionError | 3 |
| stream_created stream_missing | 6 |

## C. The engine is killed and Redis is emptied at the same time

After that: {'pending': 245, 'ready': 1, 'succeeded': 55}.
From the restart to the end of the run: 11.2 s.

Run `de4e35f3-04d8-4135-922c-46cb462c450e` ended as **succeeded**: {'succeeded': 301}.

- PASS: the run succeeded with all 301 steps
- PASS: the data arrived at the last step
- PASS: at most 1 step was started again

What the engine logged:

| Event | Times |
| --- | --- |
| stream_created stream_missing | 1 |
