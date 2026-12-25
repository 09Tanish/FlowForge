# Demonstrations, milestone 2C.4

Ten recovery runs, carried out on 2026-12-25 in a Compose project of its own, whose data was deleted afterwards. **Everything between the lines was printed by the script**, from the public API
and from the service itself, which counts every call. Nothing was edited.

```bash
uv run python tests/demos/recover.py
```

It uses the stack of the [demonstrations of retries](phase-2c2.md), with a type of node that calls a service in another container, and an open
[switch](../architecture/phase-2c-readiness.md#the-switch). No real payment, email or other service is involved. CI repeats all ten for every change, and stops if one line isn't true. With `--keep`
the stack stays, and the pages are on http://localhost:13000/failures.

| | | Shows |
| --- | --- | --- |
| A | [Basic](#a-three-steps-succeeded-and-the-fourth-one-failed) | The first three steps aren't executed again |
| B | [Condition](#b-the-chosen-path-stays) | The skipped path stays skipped |
| C | [Parallel branches](#c-several-branches-and-one-of-them-failed) | Branches that succeeded are reused |
| D | [Unknown outcome](#d-nobody-knows-whether-the-customer-was-charged) | Without a confirmation, nothing is created or called |
| E | [Twenty requests at once](#e-twenty-requests-at-the-same-time) | One linked run |
| F | [Chain](#f-the-first-recovery-fails-as-well) | Failed, failed, succeeded. Results and identities of the first run stay. |
| G | [Cancelled at once](#g-a-recovery-run-is-cancelled-before-anything-happens) | Reused and skipped steps stay what they are |
| H | [Outage](#h-redis-and-the-worker-disappear-during-the-recovery) | Redis and the worker disappear. Nothing that was confirmed is repeated. |
| I | [Format 1](#i-a-workflow-in-format-1) | Runs of old workflows can be continued |
| J | [Deadline](#j-a-run-that-wasnt-finished-in-time) | The new run gets a deadline of its own |

## What it looks like

| | |
| --- | --- |
| Before: what would be reused, skipped and executed | ![The plan of a recovery on the page of a failure](images/recovery-preview.png) |
| A step in doubt needs a decision of its own | ![The dialog with one step whose outcome is unknown](images/recovery-confirmation.png) |
| A run of a chain, with its reused steps and the links to the others | ![A recovery run and its chain](images/recovery-chain.png) |
| The list of failures, with what was continued | ![The list of failures](images/failures-continued.png) |
| Dark, before | ![The plan in the dark theme](images/dark-recovery-preview.png) |
| Dark, afterwards | ![The chain in the dark theme](images/dark-recovery.png) |
| At 360 px | ![The dialog on a phone](images/phone-recovery.png) |

They were taken after another run of the same script, so the IDs differ. The colours are never the only difference: every state has its own symbol and word.

---

Everything goes through http://localhost:18100/api/v1. The lease is 5 seconds.

## A. Three steps succeeded, and the fourth one failed

Workflow:

```json
{
  "name": "Deliver an order",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "reserve",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Reserve the goods"
    },
    {
      "id": "charge",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Charge the customer"
    },
    {
      "id": "print",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Print the label"
    },
    {
      "id": "collect",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Order the courier",
      "settings": {
        "refusals": 1
      }
    },
    {
      "id": "done",
      "type": "core.pass_through",
      "type_version": 1,
      "name": "Done"
    }
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "reserve"
    },
    {
      "id": "e2",
      "source": "reserve",
      "target": "charge"
    },
    {
      "id": "e3",
      "source": "charge",
      "target": "print"
    },
    {
      "id": "e4",
      "source": "print",
      "target": "collect"
    },
    {
      "id": "e5",
      "source": "collect",
      "target": "done"
    }
  ]
}
```

What a new run would do:

```json
{
  "possible": true,
  "obstacle": null,
  "reused_step_count": 4,
  "skipped_step_count": 0,
  "repeated_step_count": 2,
  "needs_confirmation": []
}
```

The new run:

```json
{
  "id": "231999d1-a012-4646-b6e3-5791050c165c",
  "workflow_id": "a0281e2b-a7cd-48a5-a689-2b452daa009a",
  "workflow_version": 1,
  "workflow_name": "Deliver an order",
  "state": "pending",
  "created_at": "2026-12-25T21:21:09.421950Z",
  "started_at": null,
  "finished_at": null,
  "deadline_at": null,
  "error_code": null,
  "recovers_run_id": "e93ce08e-81e9-4ff5-ae1c-066bf2ff2fb2",
  "recovered_by_run_id": null,
  "origin_run_id": "e93ce08e-81e9-4ff5-ae1c-066bf2ff2fb2",
  "step_counts": {
    "pending": 2,
    "reused": 4
  },
  "input": {
    "order": "A-2001"
  }
}
```

Run 1: `e93ce08e-81e9-4ff5-ae1c-066bf2ff2fb2`, **failed**, {'cancelled': 1, 'failed': 1, 'succeeded': 4}

Timeline:

```text
21:21:08.697  run_created
21:21:09.132  run_started
21:21:09.182  step_started         start, attempt 1
21:21:09.200  step_succeeded       start, attempt 1
21:21:09.214  step_started         reserve, attempt 1
21:21:09.240  step_succeeded       reserve, attempt 1
21:21:09.253  step_started         charge, attempt 1
21:21:09.267  step_succeeded       charge, attempt 1
21:21:09.281  step_started         print, attempt 1
21:21:09.295  step_succeeded       print, attempt 1
21:21:09.307  step_started         collect, attempt 1
21:21:09.327  step_failed          collect, attempt 1
```

Run 2: `231999d1-a012-4646-b6e3-5791050c165c`, **succeeded**, {'reused': 4, 'succeeded': 2}

Timeline:

```text
21:21:09.449  run_created
21:21:09.664  run_started
21:21:09.686  step_started         collect, attempt 1
21:21:09.706  step_succeeded       collect, attempt 1
21:21:09.724  step_started         done, attempt 1
21:21:09.738  step_succeeded       done, attempt 1
```

| Step | Run 1 | Run 2 | Calls of the service |
| --- | --- | --- | --- |
| charge | succeeded, 1 | reused, from Run 1 | 1 |
| collect | failed, 1 | succeeded, 1 | 2 |
| done | cancelled, 0 | succeeded, 1 | 0 |
| print | succeeded, 1 | reused, from Run 1 | 1 |
| reserve | succeeded, 1 | reused, from Run 1 | 1 |
| start | succeeded, 1 | reused, from Run 1 | 0 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: the new run succeeded
- PASS: the first three were called once
- PASS: the fourth one twice: refused, and then accepted
- PASS: both runs show the same results
- PASS: of the old run, only its link has changed

## B. The chosen path stays

Workflow:

```json
{
  "name": "Review large orders",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "is_high",
      "type": "core.condition",
      "type_version": 1,
      "name": "Above 1000?",
      "settings": {
        "field": "total",
        "operator": "greater_than",
        "value": 1000
      }
    },
    {
      "id": "review",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Ask for a review",
      "settings": {
        "refusals": 1
      }
    },
    {
      "id": "accept",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Accept"
    },
    {
      "id": "join",
      "type": "core.merge",
      "type_version": 1,
      "name": "Bring both paths together"
    }
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "is_high"
    },
    {
      "id": "e2",
      "source": "is_high",
      "target": "review",
      "source_port": "true"
    },
    {
      "id": "e3",
      "source": "is_high",
      "target": "accept",
      "source_port": "false"
    },
    {
      "id": "e4",
      "source": "review",
      "target": "join"
    },
    {
      "id": "e5",
      "source": "accept",
      "target": "join"
    }
  ]
}
```

Run 1: `003fd67c-8aaa-4694-9b04-a226c096c550`, **failed**, {'cancelled': 1, 'failed': 1, 'skipped': 1, 'succeeded': 2}

Timeline:

```text
21:21:10.306  run_created
21:21:10.713  run_started
21:21:10.731  step_started         start, attempt 1
21:21:10.740  step_succeeded       start, attempt 1
21:21:10.752  step_started         is_high, attempt 1
21:21:10.765  step_succeeded       is_high, attempt 1
21:21:10.778  step_started         review, attempt 1
21:21:10.792  step_failed          review, attempt 1
```

Run 2: `5676769f-dcfd-408e-a508-9a64013612d6`, **succeeded**, {'reused': 2, 'skipped': 1, 'succeeded': 2}

Timeline:

```text
21:21:10.863  run_created
21:21:11.242  run_started
21:21:11.259  step_started         review, attempt 1
21:21:11.271  step_succeeded       review, attempt 1
21:21:11.283  step_started         join, attempt 1
21:21:11.294  step_succeeded       join, attempt 1
```

| Step | Run 1 | Run 2 | Calls of the service |
| --- | --- | --- | --- |
| accept | skipped, 0 | skipped, 0 | 0 |
| is_high | succeeded, 1 | reused, from Run 1 | 0 |
| join | cancelled, 0 | succeeded, 1 | 0 |
| review | failed, 1 | succeeded, 1 | 2 |
| start | succeeded, 1 | reused, from Run 1 | 0 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: the new run succeeded
- PASS: the other path is still skipped
- PASS: the decision was reused
- PASS: nobody called the skipped step
Output of `join` in the new run:

```json
[
  {
    "calls": 2
  }
]
```


## C. Several branches, and one of them failed

Workflow:

```json
{
  "name": "Tell everybody",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "mail",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Mail",
      "settings": {
        "seconds": 0.5
      }
    },
    {
      "id": "stock",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Stock",
      "settings": {
        "seconds": 0,
        "refusals": 1
      }
    },
    {
      "id": "invoice",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Invoice",
      "settings": {
        "seconds": 0.5
      }
    },
    {
      "id": "statistics",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Statistics",
      "settings": {
        "seconds": 0.5
      }
    },
    {
      "id": "all",
      "type": "core.merge",
      "type_version": 1,
      "name": "All of them"
    }
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "mail"
    },
    {
      "id": "e2",
      "source": "start",
      "target": "stock"
    },
    {
      "id": "e3",
      "source": "start",
      "target": "invoice"
    },
    {
      "id": "e4",
      "source": "start",
      "target": "statistics"
    },
    {
      "id": "e5",
      "source": "mail",
      "target": "all"
    },
    {
      "id": "e6",
      "source": "stock",
      "target": "all"
    },
    {
      "id": "e7",
      "source": "invoice",
      "target": "all"
    },
    {
      "id": "e8",
      "source": "statistics",
      "target": "all"
    }
  ]
}
```

Run 1: `7a8d450a-62a0-4de9-99b9-82cfe36fde9a`, **failed**, {'cancelled': 1, 'failed': 1, 'succeeded': 4}

Timeline:

```text
21:21:11.826  run_created
21:21:12.276  run_started
21:21:12.295  step_started         start, attempt 1
21:21:12.304  step_succeeded       start, attempt 1
21:21:12.315  step_started         invoice, attempt 1
21:21:12.343  step_started         mail, attempt 1
21:21:12.354  step_started         statistics, attempt 1
21:21:12.363  step_started         stock, attempt 1
21:21:12.380  step_failed          stock, attempt 1
21:21:12.834  step_succeeded       invoice, attempt 1
21:21:12.865  step_succeeded       mail, attempt 1
21:21:12.876  step_succeeded       statistics, attempt 1
```

Run 2: `fdd229b4-993b-4b7d-a8b4-82f30626d932`, **succeeded**, {'reused': 4, 'succeeded': 2}

Timeline:

```text
21:21:12.917  run_created
21:21:13.310  run_started
21:21:13.330  step_started         stock, attempt 1
21:21:13.346  step_succeeded       stock, attempt 1
21:21:13.358  step_started         all, attempt 1
21:21:13.370  step_succeeded       all, attempt 1
```

| Step | Run 1 | Run 2 | Calls of the service |
| --- | --- | --- | --- |
| all | cancelled, 0 | succeeded, 1 | 0 |
| invoice | succeeded, 1 | reused, from Run 1 | 1 |
| mail | succeeded, 1 | reused, from Run 1 | 1 |
| start | succeeded, 1 | reused, from Run 1 | 0 |
| statistics | succeeded, 1 | reused, from Run 1 | 1 |
| stock | failed, 1 | succeeded, 1 | 2 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: the new run succeeded
- PASS: 3 branches had succeeded, and are reused
- PASS: each was called once
- PASS: all four results arrived together

## D. Nobody knows whether the customer was charged

Workflow:

```json
{
  "name": "Charge a customer",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "charge",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Charge the customer",
      "settings": {
        "silences": 1
      }
    },
    {
      "id": "done",
      "type": "core.pass_through",
      "type_version": 1,
      "name": "Done"
    }
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "charge"
    },
    {
      "id": "e2",
      "source": "charge",
      "target": "done"
    }
  ]
}
```

The service did its work, and hung up before it answered.

What failed:

```json
{
  "node_id": "charge",
  "name": "Charge the customer",
  "type": "demo.charge",
  "attempts": 1,
  "retries": 0,
  "lost_attempts": 0,
  "reason": "outcome_unknown",
  "error": {
    "code": "service_failed",
    "message": "The service hung up.",
    "reference": "1cd67613-2d65-410b-b487-c23228e62d48"
  }
}
```

Without a confirmation, HTTP 409:

```json
{
  "code": "confirmation_required",
  "message": "Nobody knows whether these steps had their effect. Name them in \"confirm\" to execute them again.",
  "nodes": [
    "charge"
  ]
}
```

- PASS: the answer names the step
- PASS: a name that needs no confirmation is refused, too
- PASS: no run was created
- PASS: and nothing was called
Run 1: `8427c7f1-89ab-42a3-ab7e-501e7ff69ec0`, **failed**, {'cancelled': 1, 'failed': 1, 'succeeded': 1}

Timeline:

```text
21:21:13.854  run_created
21:21:14.345  run_started
21:21:14.365  step_started         start, attempt 1
21:21:14.376  step_succeeded       start, attempt 1
21:21:14.389  step_started         charge, attempt 1
21:21:14.403  step_failed          charge, attempt 1
```

Run 2: `90811198-2b0d-404a-98a3-f742b5c14c2d`, **succeeded**, {'reused': 1, 'succeeded': 2}

Timeline:

```text
21:21:15.939  run_created
21:21:16.407  run_started
21:21:16.427  step_started         charge, attempt 1
21:21:16.446  step_succeeded       charge, attempt 1
21:21:16.458  step_started         done, attempt 1
21:21:16.482  step_succeeded       done, attempt 1
```

| Step | Run 1 | Run 2 | Calls of the service |
| --- | --- | --- | --- |
| charge | failed, 1 | succeeded, 1 | 2 |
| done | cancelled, 0 | succeeded, 1 | 0 |
| start | succeeded, 1 | reused, from Run 1 | 0 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: with the confirmation, the new run succeeded
- PASS: **the customer was charged twice**, as the person has decided

Both calls had the same operation identity. A service that remembers it would have recognised the second one. FlowForge can't know that.


## E. Twenty requests at the same time

All 20 answers name `7ccb9964-2115-4689-87f7-daaac408b373`.

- PASS: there is one new run
- PASS: and the chain has two
Run 1: `05cad8e5-3f84-48af-b7c3-2468e9350168`, **failed**, {'failed': 1, 'succeeded': 2}

Timeline:

```text
21:21:17.000  run_created
21:21:17.447  run_started
21:21:17.465  step_started         start, attempt 1
21:21:17.476  step_succeeded       start, attempt 1
21:21:17.488  step_started         reserve, attempt 1
21:21:17.501  step_succeeded       reserve, attempt 1
21:21:17.513  step_started         send, attempt 1
21:21:17.533  step_failed          send, attempt 1
```

Run 2: `7ccb9964-2115-4689-87f7-daaac408b373`, **succeeded**, {'reused': 2, 'succeeded': 1}

Timeline:

```text
21:21:17.706  run_created
21:21:17.978  run_started
21:21:17.996  step_started         send, attempt 1
21:21:18.015  step_succeeded       send, attempt 1
```

| Step | Run 1 | Run 2 | Calls of the service |
| --- | --- | --- | --- |
| reserve | succeeded, 1 | reused, from Run 1 | 1 |
| send | failed, 1 | succeeded, 1 | 2 |
| start | succeeded, 1 | reused, from Run 1 | 0 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: the new run succeeded
- PASS: nothing was done too often

## F. The first recovery fails as well

Workflow:

```json
{
  "name": "Three tries",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "one",
      "type": "demo.charge",
      "type_version": 1,
      "name": "First"
    },
    {
      "id": "two",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Second",
      "settings": {
        "refusals": 1
      }
    },
    {
      "id": "three",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Third",
      "settings": {
        "refusals": 1
      }
    }
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "one"
    },
    {
      "id": "e2",
      "source": "one",
      "target": "two"
    },
    {
      "id": "e3",
      "source": "two",
      "target": "three"
    }
  ]
}
```

Run 1: `5b27d22c-595b-4369-9227-3d2fba44dedb`, **failed**, {'cancelled': 1, 'failed': 1, 'succeeded': 2}

Timeline:

```text
21:21:18.490  run_created
21:21:18.506  run_started
21:21:18.524  step_started         start, attempt 1
21:21:18.534  step_succeeded       start, attempt 1
21:21:18.547  step_started         one, attempt 1
21:21:18.561  step_succeeded       one, attempt 1
21:21:18.573  step_started         two, attempt 1
21:21:18.587  step_failed          two, attempt 1
```

Run 2: `e8224416-d204-4192-8641-10e2fc310432`, **failed**, {'failed': 1, 'reused': 2, 'succeeded': 1}

Timeline:

```text
21:21:18.649  run_created
21:21:19.032  run_started
21:21:19.049  step_started         two, attempt 1
21:21:19.061  step_succeeded       two, attempt 1
21:21:19.075  step_started         three, attempt 1
21:21:19.090  step_failed          three, attempt 1
```

Run 3: `b0c64428-8726-4340-a933-3f5b8d36c63c`, **succeeded**, {'reused': 3, 'succeeded': 1}

Timeline:

```text
21:21:19.160  run_created
21:21:19.558  run_started
21:21:19.574  step_started         three, attempt 1
21:21:19.587  step_succeeded       three, attempt 1
```

| Step | Run 1 | Run 2 | Run 3 | Calls of the service |
| --- | --- | --- | --- | --- |
| one | succeeded, 1 | reused, from Run 1 | reused, from Run 1 | 1 |
| start | succeeded, 1 | reused, from Run 1 | reused, from Run 1 | 0 |
| three | cancelled, 0 | failed, 1 | succeeded, 1 | 2 |
| two | failed, 1 | succeeded, 1 | reused, from Run 2 | 2 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: the second run failed, the third one succeeded
- PASS: each result comes from the run that produced it
- PASS: calls: 1, 2 and 2
- PASS: the chain can be read from any of its runs

## G. A recovery run is cancelled before anything happens

- PASS: nothing has a gap
Run 1: `52de332d-2335-4be5-a1e0-4e60042e3611`, **failed**, {'failed': 1, 'skipped': 1, 'succeeded': 2}

Timeline:

```text
21:21:20.174  run_created
21:21:20.594  run_started
21:21:20.611  step_started         start, attempt 1
21:21:20.620  step_succeeded       start, attempt 1
21:21:20.632  step_started         urgent, attempt 1
21:21:20.643  step_succeeded       urgent, attempt 1
21:21:20.654  step_started         now, attempt 1
21:21:20.668  step_failed          now, attempt 1
```

Run 2: `84f1ea98-28ce-4bfd-a505-90a21cf88f26`, **cancelled**, {'cancelled': 1, 'reused': 2, 'skipped': 1}

Timeline:

```text
21:21:21.043  run_created
21:21:21.064  run_cancelled
```

Run 3: `839f4df4-8d78-4b54-ae4b-2bed502296b0`, **succeeded**, {'reused': 2, 'skipped': 1, 'succeeded': 1}

Timeline:

```text
21:21:25.086  run_created
21:21:25.268  run_started
21:21:25.290  step_started         now, attempt 1
21:21:25.304  step_succeeded       now, attempt 1
```

| Step | Run 1 | Run 2 | Run 3 | Calls of the service |
| --- | --- | --- | --- | --- |
| later | skipped, 0 | skipped, 0 | skipped, 0 | 0 |
| now | failed, 1 | cancelled, 0 | succeeded, 1 | 2 |
| start | succeeded, 1 | reused, from Run 1 | reused, from Run 1 | 0 |
| urgent | succeeded, 1 | reused, from Run 1 | reused, from Run 1 | 0 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: the cancelled run could be continued, and that one succeeded
- PASS: the step was called twice in all

## H. Redis and the worker disappear during the recovery

Redis and the worker were killed while `slow` was in progress.

Run 1: `3f13a2a4-eb61-49b4-9072-c6374d8b4a64`, **failed**, {'cancelled': 2, 'failed': 1, 'succeeded': 2}

Timeline:

```text
21:21:25.809  run_created
21:21:26.312  run_started
21:21:26.331  step_started         start, attempt 1
21:21:26.340  step_succeeded       start, attempt 1
21:21:26.354  step_started         reserve, attempt 1
21:21:26.368  step_succeeded       reserve, attempt 1
21:21:26.380  step_started         send, attempt 1
21:21:26.395  step_failed          send, attempt 1
```

Run 2: `f9167c25-5809-4a2a-8967-a22a010d3bdd`, **succeeded**, {'reused': 2, 'succeeded': 3}

Timeline:

```text
21:21:26.437  run_created
21:21:26.839  run_started
21:21:26.858  step_started         send, attempt 1
21:21:26.873  step_succeeded       send, attempt 1
21:21:26.892  step_started         slow, attempt 1
21:21:32.275  step_lost            slow, attempt 1
21:21:36.410  step_started         slow, attempt 2
21:21:38.447  step_succeeded       slow, attempt 2
21:21:38.466  step_started         last, attempt 1
21:21:38.484  step_succeeded       last, attempt 1
```

| Step | Run 1 | Run 2 | Calls of the service |
| --- | --- | --- | --- |
| last | cancelled, 0 | succeeded, 1 | 1 |
| reserve | succeeded, 1 | reused, from Run 1 | 1 |
| send | failed, 1 | succeeded, 1 | 2 |
| slow | cancelled, 0 | succeeded, 2 | 2 |
| start | succeeded, 1 | reused, from Run 1 | 0 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: the new run succeeded
- PASS: what was done before stays done
- PASS: only the lost attempt was repeated

## I. A workflow in format 1

- PASS: the version is in format 1
Run 1: `5d9ddfa9-8276-4449-b122-10036aa474ef`, **failed**, {'failed': 1, 'succeeded': 1}

Timeline:

```text
21:21:38.984  run_created
21:21:39.119  run_started
21:21:39.138  step_started         start, attempt 1
21:21:39.149  step_succeeded       start, attempt 1
21:21:39.161  step_started         send, attempt 1
21:21:39.181  step_failed          send, attempt 1
```

Run 2: `91789196-1cbd-4f65-85f2-dae91d77a958`, **succeeded**, {'reused': 1, 'succeeded': 1}

Timeline:

```text
21:21:39.259  run_created
21:21:39.643  run_started
21:21:39.660  step_started         send, attempt 1
21:21:39.678  step_succeeded       send, attempt 1
```

| Step | Run 1 | Run 2 | Calls of the service |
| --- | --- | --- | --- |
| send | failed, 1 | succeeded, 1 | 2 |
| start | succeeded, 1 | reused, from Run 1 | 0 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
- PASS: the new run succeeded
- PASS: the version is the same as before
- PASS: the step was called twice

## J. A run that wasn't finished in time

Workflow:

```json
{
  "name": "Within four seconds",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "quick",
      "type": "demo.charge",
      "type_version": 1,
      "name": "Quick"
    },
    {
      "id": "order",
      "type": "demo.call",
      "type_version": 1,
      "name": "Order",
      "settings": {
        "refusals": 3
      },
      "retry": {
        "max_retries": 5,
        "initial_delay_seconds": 3,
        "max_delay_seconds": 3,
        "multiplier": 1,
        "jitter": "none"
      }
    }
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "quick"
    },
    {
      "id": "e2",
      "source": "quick",
      "target": "order"
    }
  ],
  "schema_version": 2,
  "limits": {
    "deadline_seconds": 4
  }
}
```

Run 1: `33375fd5-2e3f-4578-a0ec-40d8cc661221`, **failed**, {'cancelled': 1, 'succeeded': 2}

Timeline:

```text
21:21:40.163  run_created
21:21:40.685  run_started
21:21:40.704  step_started         start, attempt 1
21:21:40.715  step_succeeded       start, attempt 1
21:21:40.727  step_started         quick, attempt 1
21:21:40.741  step_succeeded       quick, attempt 1
21:21:40.753  step_started         order, attempt 1
21:21:40.768  step_retry_scheduled order, attempt 1
21:21:44.268  step_retry_due       order, attempt 1
21:21:44.282  step_started         order, attempt 2
21:21:44.297  step_retry_scheduled order, attempt 2
21:21:44.790  run_expired
```

Run 2: `aba2a983-461f-40aa-97eb-eb6fcf23a80c`, **succeeded**, {'reused': 2, 'succeeded': 1}

Timeline:

```text
21:21:44.868  run_created
21:21:45.318  run_started
21:21:45.334  step_started         order, attempt 1
21:21:45.352  step_retry_scheduled order, attempt 1
21:21:48.383  step_retry_due       order, attempt 1
21:21:48.396  step_started         order, attempt 2
21:21:48.411  step_succeeded       order, attempt 2
```

| Step | Run 1 | Run 2 | Calls of the service |
| --- | --- | --- | --- |
| order | cancelled, 2 | succeeded, 2 | 4 |
| quick | succeeded, 1 | reused, from Run 1 | 1 |
| start | succeeded, 1 | reused, from Run 1 | 0 |

The number after a state is the number of attempts.

- PASS: the service only ever saw the identity of the first run
First run:

```json
{
  "state": "failed",
  "error_code": "deadline_exceeded",
  "started_at": "2026-12-25T21:21:40.681032Z",
  "deadline_at": "2026-12-25T21:21:44.681032Z",
  "finished_at": "2026-12-25T21:21:44.790284Z"
}
```

New run:

```json
{
  "state": "succeeded",
  "error_code": null,
  "started_at": "2026-12-25T21:21:45.317002Z",
  "deadline_at": "2026-12-25T21:21:49.317002Z",
  "finished_at": "2026-12-25T21:21:48.411685Z"
}
```

- PASS: the first one ended at its deadline
- PASS: the new one had four seconds of its own
- PASS: and succeeded with them
- PASS: the quick step was called once
