# Demonstrations, milestone 2C.2

Failed steps that are tried again, and a run with a deadline. Carried out on 2026-12-25 in a Compose project of its own, whose data was deleted afterwards.
**Everything below the line was printed by the script**, from the public API. Nothing was edited.

```bash
uv run python tests/demos/retry.py
```

It takes about a minute after the images are built. Letters choose some of the seven, as in `retry.py C D`. `--keep` and `--remove` work as in the
[demonstrations of Phase 1](phase-1c.md). CI repeats all of them for every change, and stops if one line isn't true.

| | What it shows |
| --- | --- |
| [A](#a-a-service-refuses-twice-and-then-answers), [B](#b-the-service-is-away-for-a-while) | A step is tried again until the service answers, or is back |
| [C](#c-the-orchestrator-is-killed-during-the-delay) | The time of the next attempt is saved in PostgreSQL, so it survives a crash |
| [D](#d-the-worker-is-killed-during-the-second-attempt) | A lost attempt during a retry uses up no retry |
| [E](#e-the-deadline-of-a-run), [F](#f-a-waiting-run-is-cancelled) | A deadline and a cancellation end the waiting |
| [G](#g-the-switch-is-closed-while-a-run-waits) | Closing the switch stops new use, and runs that exist go on |

**To make this possible**, the stack has a small service that refuses requests, a type of node that calls it, and an open [switch](../architecture/phase-2c-readiness.md#the-switch).
All three exist for the demonstration only: see `tests/demos/unreliable.py`. A lease lasts 5 seconds instead of 30. Everything else is the released code. The
policies have no jitter, so that the times can be compared: the first retry comes after 2 seconds, and all others after 4.

---

Everything goes through http://localhost:18100/api/v1. The lease is 5 seconds.

## A. A service refuses twice, and then answers

The step:

```json
{
  "id": "order",
  "type": "demo.call",
  "type_version": 1,
  "name": "Send the order",
  "settings": {
    "refusals": 2
  },
  "retry": {
    "max_retries": 5,
    "initial_delay_seconds": 2,
    "max_delay_seconds": 4,
    "jitter": "none"
  }
}
```

While it waits:

```json
{
  "state": "waiting",
  "attempt": 1,
  "retries": 1,
  "retry_at": "2026-12-25T11:07:15.115465Z"
}
```


Run `9fe547ef-d14e-4e7f-961b-0ab5617a1011`

Timeline:

```text
11:07:12.943  run_created
11:07:13.013  run_started
11:07:13.054  step_started         start, attempt 1
11:07:13.069  step_succeeded       start, attempt 1
11:07:13.082  step_started         order, attempt 1
11:07:13.115  step_retry_scheduled order, attempt 1
11:07:15.583  step_retry_due       order, attempt 1
11:07:15.599  step_started         order, attempt 2
11:07:15.614  step_retry_scheduled order, attempt 2
11:07:19.665  step_retry_due       order, attempt 2
11:07:19.678  step_started         order, attempt 3
11:07:19.693  step_succeeded       order, attempt 3
11:07:19.703  step_started         done, attempt 1
11:07:19.715  step_succeeded       done, attempt 1
```

| Attempt | Outcome | Code | Why no other one | Seconds since the last |
| --- | --- | --- | --- | --- |
| 1 | retry_scheduled | rate_limited | - | - |
| 2 | retry_scheduled | rate_limited | - | 2.5 |
| 3 | succeeded | - | - | 4.1 |

- PASS: the run succeeded
- PASS: two retries, and then the result
- PASS: the service was called three times

## B. The service is away for a while


Run `058ddfef-b769-4cb6-be84-5e4772ca2f1d`

Timeline:

```text
11:07:21.474  run_created
11:07:21.720  run_started
11:07:21.739  step_started         start, attempt 1
11:07:21.749  step_succeeded       start, attempt 1
11:07:21.759  step_started         order, attempt 1
11:07:21.773  step_retry_scheduled order, attempt 1
11:07:24.274  step_retry_due       order, attempt 1
11:07:24.285  step_started         order, attempt 2
11:07:24.298  step_retry_scheduled order, attempt 2
11:07:28.346  step_retry_due       order, attempt 2
11:07:28.359  step_started         order, attempt 3
11:07:28.371  step_succeeded       order, attempt 3
11:07:28.380  step_started         done, attempt 1
11:07:28.389  step_succeeded       done, attempt 1
```

| Attempt | Outcome | Code | Why no other one | Seconds since the last |
| --- | --- | --- | --- | --- |
| 1 | retry_scheduled | dependency_unavailable | - | - |
| 2 | retry_scheduled | dependency_unavailable | - | 2.5 |
| 3 | succeeded | - | - | 4.1 |

- PASS: the run succeeded without anybody's help
- PASS: the last attempt is the one that counts
- PASS: the service was called once

## C. The orchestrator is killed during the delay

- PASS: the retry is due, and still saved

Run `91171d19-f207-408e-a19e-cd7fdc762d5d`

Timeline:

```text
11:07:28.884  run_created
11:07:29.376  run_started
11:07:29.394  step_started         start, attempt 1
11:07:29.402  step_succeeded       start, attempt 1
11:07:29.411  step_started         order, attempt 1
11:07:29.424  step_retry_scheduled order, attempt 1
11:07:35.608  step_retry_due       order, attempt 1
11:07:35.635  step_started         order, attempt 2
11:07:35.646  step_succeeded       order, attempt 2
11:07:35.656  step_started         done, attempt 1
11:07:35.666  step_succeeded       done, attempt 1
```

| Attempt | Outcome | Code | Why no other one | Seconds since the last |
| --- | --- | --- | --- | --- |
| 1 | retry_scheduled | rate_limited | - | - |
| 2 | succeeded | - | - | 6.2 |

- PASS: the next orchestrator went on
- PASS: the service was called twice

## D. The worker is killed during the second attempt


Run `8fb86892-2d9f-4d6c-8b06-59946c9f6cb0`

Timeline:

```text
11:07:36.075  run_created
11:07:36.180  run_started
11:07:36.197  step_started         start, attempt 1
11:07:36.204  step_succeeded       start, attempt 1
11:07:36.213  step_started         order, attempt 1
11:07:37.728  step_retry_scheduled order, attempt 1
11:07:39.757  step_retry_due       order, attempt 1
11:07:39.769  step_started         order, attempt 2
11:07:45.700  step_lost            order, attempt 2
11:07:45.740  step_started         order, attempt 3
11:07:47.274  step_succeeded       order, attempt 3
11:07:47.287  step_started         done, attempt 1
11:07:47.301  step_succeeded       done, attempt 1
```

| Attempt | Outcome | Code | Why no other one | Seconds since the last |
| --- | --- | --- | --- | --- |
| 1 | retry_scheduled | rate_limited | - | - |
| 2 | lost | lease_lost | - | 2.0 |
| 3 | succeeded | - | - | 0.0 |

- PASS: the run succeeded
- PASS: the attempt got lost
- PASS: which used up no retry

The service was called three times, because the lost attempt had already called it. This node says that it may be repeated. One with effects would end here as `outcome_unknown`.

- PASS: three calls

## E. The deadline of a run


Run `a111f60a-e659-4d56-8136-6fb356c48266`

Timeline:

```text
11:07:47.855  run_created
11:07:47.919  run_started
11:07:47.938  step_started         start, attempt 1
11:07:47.948  step_succeeded       start, attempt 1
11:07:47.962  step_started         order, attempt 1
11:07:47.980  step_retry_scheduled order, attempt 1
11:07:50.478  step_retry_due       order, attempt 1
11:07:50.490  step_started         order, attempt 2
11:07:50.506  step_retry_scheduled order, attempt 2
11:07:53.034  run_expired
```

| Attempt | Outcome | Code | Why no other one | Seconds since the last |
| --- | --- | --- | --- | --- |
| 1 | retry_scheduled | rate_limited | - | - |
| 2 | retry_scheduled | rate_limited | - | 2.5 |

The run:

```json
{
  "state": "failed",
  "error_code": "deadline_exceeded",
  "deadline_at": "2026-12-25T11:07:52.916659Z",
  "finished_at": "2026-12-25T11:07:53.034814Z"
}
```

- PASS: it ended 0.12 seconds after its deadline
- PASS: because of the deadline

## F. A waiting run is cancelled


Run `24893028-eb5e-4605-8c20-3fd6c8afe807`

Timeline:

```text
11:07:53.098  run_created
11:07:53.570  run_started
11:07:53.589  step_started         start, attempt 1
11:07:53.599  step_succeeded       start, attempt 1
11:07:53.609  step_started         order, attempt 1
11:07:53.623  step_retry_scheduled order, attempt 1
11:07:53.664  run_cancelled
```

| Attempt | Outcome | Code | Why no other one | Seconds since the last |
| --- | --- | --- | --- | --- |
| 1 | retry_scheduled | rate_limited | - | - |

- PASS: it stays cancelled
- PASS: the service wasn't called again

## G. The switch is closed while a run waits

A new draft, and a new run:

```json
[
  [
    422,
    "invalid_format"
  ],
  [
    409,
    "retries_not_enabled"
  ]
]
```

- PASS: both are refused

Run `207ca23f-40c8-4453-a240-10e7ab9225e8`

Timeline:

```text
11:07:57.118  run_created
11:07:57.153  run_started
11:07:57.169  step_started         start, attempt 1
11:07:57.177  step_succeeded       start, attempt 1
11:07:57.187  step_started         order, attempt 1
11:07:57.200  step_retry_scheduled order, attempt 1
11:07:59.211  step_retry_due       order, attempt 1
11:07:59.222  step_started         order, attempt 2
11:07:59.235  step_retry_scheduled order, attempt 2
11:08:03.278  step_retry_due       order, attempt 2
11:08:03.289  step_started         order, attempt 3
11:08:03.301  step_succeeded       order, attempt 3
11:08:03.310  step_started         done, attempt 1
11:08:03.319  step_succeeded       done, attempt 1
```

| Attempt | Outcome | Code | Why no other one | Seconds since the last |
| --- | --- | --- | --- | --- |
| 1 | retry_scheduled | rate_limited | - | - |
| 2 | retry_scheduled | rate_limited | - | 2.0 |
| 3 | succeeded | - | - | 4.1 |

- PASS: the run that existed went on

