# Demonstrations, Phase 1C.2

Six workflows that the engine really executed on 2026-12-22, in a Compose project of their own with PostgreSQL,
the API, the engine and the web interface. **Everything below the line was printed by the script from answers of the
public API.** Nothing was edited. Every run gets new IDs and times.

```bash
uv run python tests/demos/demonstrate.py --keep
```

It takes about a minute after the images are built. Look at the runs on http://localhost:13000, then remove everything
with `--remove`. The lease is 5 seconds here instead of 30, so that recovery doesn't take long. CI repeats it for every
change, and stops if one line isn't true.

The same runs in the interface:

| | |
| --- | --- |
| ![List of executions](images/executions.png) | ![A run that failed, with the reason](images/execution-failed.png) |
| ![A run with a skipped path and the data of a step](images/execution-branch.png) | ![Small screen](images/phone-executions.png) |

---

## A. Basic transformation

Workflow:

```json
{
  "name": "Prepare a customer",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "map",
      "type": "core.map_fields",
      "type_version": 1,
      "name": "Choose fields",
      "settings": {
        "fields": {
          "name": "full_name",
          "city": "town"
        }
      }
    },
    {
      "id": "result",
      "type": "core.pass_through",
      "type_version": 1,
      "name": "Result"
    }
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "map"
    },
    {
      "id": "e2",
      "source": "map",
      "target": "result"
    }
  ]
}
```

Input:

```json
{
  "full_name": "Ada",
  "town": "London",
  "unused": true
}
```

Output of `result`:

```json
{
  "city": "London",
  "name": "Ada"
}
```

Run `cb1807c3-f3f8-49a8-bc4d-0eaaf12bbecc` ended as **succeeded**: {'succeeded': 3}.

Timeline:

```text
23:39:50.566  run_created
23:39:50.736  run_started
23:39:51.207  step_started    start, attempt 1
23:39:51.231  step_succeeded  start, attempt 1
23:39:51.247  step_started    map, attempt 1
23:39:51.281  step_succeeded  map, attempt 1
23:39:51.291  step_started    result, attempt 1
23:39:51.311  step_succeeded  result, attempt 1
```

- PASS: the fields were renamed

## B. Conditional order processing

### Total 1250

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
      "id": "amount",
      "type": "core.map_fields",
      "type_version": 1,
      "name": "Read the amount",
      "settings": {
        "fields": {
          "order": "number",
          "total": "total"
        }
      }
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
      "id": "high",
      "type": "core.map_fields",
      "type_version": 1,
      "name": "Send to review",
      "settings": {
        "fields": {
          "review": "order",
          "total": "total"
        }
      }
    },
    {
      "id": "normal",
      "type": "core.map_fields",
      "type_version": 1,
      "name": "Accept",
      "settings": {
        "fields": {
          "accepted": "order"
        }
      }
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
      "target": "amount"
    },
    {
      "id": "e2",
      "source": "amount",
      "target": "is_high"
    },
    {
      "id": "e3",
      "source": "is_high",
      "target": "high",
      "source_port": "true"
    },
    {
      "id": "e4",
      "source": "is_high",
      "target": "normal",
      "source_port": "false"
    },
    {
      "id": "e5",
      "source": "high",
      "target": "join"
    },
    {
      "id": "e6",
      "source": "normal",
      "target": "join"
    }
  ]
}
```

Input:

```json
{
  "number": "A-1001",
  "total": 1250
}
```

Output of `join`:

```json
[
  {
    "review": "A-1001",
    "total": 1250
  }
]
```

Run `3da3fa68-b450-4b26-877a-ceead085bc64` ended as **succeeded**: {'skipped': 1, 'succeeded': 5}.

Timeline:

```text
23:39:51.427  run_created
23:39:51.782  run_started
23:39:51.827  step_started    start, attempt 1
23:39:51.843  step_succeeded  start, attempt 1
23:39:51.853  step_started    amount, attempt 1
23:39:51.871  step_succeeded  amount, attempt 1
23:39:51.883  step_started    is_high, attempt 1
23:39:51.903  step_succeeded  is_high, attempt 1
23:39:51.913  step_started    high, attempt 1
23:39:51.931  step_succeeded  high, attempt 1
23:39:51.941  step_started    join, attempt 1
23:39:51.959  step_succeeded  join, attempt 1
```

- PASS: `high` was executed
- PASS: `normal` was skipped
- PASS: the merge has the result of the path

### Total 80

Input:

```json
{
  "number": "A-1002",
  "total": 80
}
```

Output of `join`:

```json
[
  {
    "accepted": "A-1002"
  }
]
```

Run `d2db0111-99b5-4616-bd37-9dfadff2765e` ended as **succeeded**: {'skipped': 1, 'succeeded': 5}.

Timeline:

```text
23:39:52.104  run_created
23:39:52.309  run_started
23:39:52.475  step_started    start, attempt 1
23:39:52.489  step_succeeded  start, attempt 1
23:39:52.498  step_started    amount, attempt 1
23:39:52.514  step_succeeded  amount, attempt 1
23:39:52.524  step_started    is_high, attempt 1
23:39:52.541  step_succeeded  is_high, attempt 1
23:39:52.551  step_started    normal, attempt 1
23:39:52.567  step_succeeded  normal, attempt 1
23:39:52.577  step_started    join, attempt 1
23:39:52.592  step_succeeded  join, attempt 1
```

- PASS: `normal` was executed
- PASS: `high` was skipped
- PASS: the merge has the result of the path

## C. Parallel branches

Workflow:

```json
{
  "name": "Ask three departments",
  "nodes": [
    {
      "id": "start",
      "type": "core.manual_start",
      "type_version": 1,
      "name": "Start"
    },
    {
      "id": "stock",
      "type": "core.constant",
      "type_version": 1,
      "name": "Stock",
      "settings": {
        "value": {
          "stock": 1
        }
      }
    },
    {
      "id": "price",
      "type": "core.constant",
      "type_version": 1,
      "name": "Price",
      "settings": {
        "value": {
          "price": 2
        }
      }
    },
    {
      "id": "delivery",
      "type": "core.constant",
      "type_version": 1,
      "name": "Delivery",
      "settings": {
        "value": {
          "delivery": 3
        }
      }
    },
    {
      "id": "join",
      "type": "core.merge",
      "type_version": 1,
      "name": "Wait for all"
    }
  ],
  "edges": [
    {
      "id": "e1",
      "source": "start",
      "target": "stock"
    },
    {
      "id": "e2",
      "source": "start",
      "target": "price"
    },
    {
      "id": "e3",
      "source": "start",
      "target": "delivery"
    },
    {
      "id": "e4",
      "source": "stock",
      "target": "join"
    },
    {
      "id": "e5",
      "source": "price",
      "target": "join"
    },
    {
      "id": "e6",
      "source": "delivery",
      "target": "join"
    }
  ]
}
```

Input:

```json
{}
```

Output of `join`:

```json
[
  {
    "stock": 1
  },
  {
    "price": 2
  },
  {
    "delivery": 3
  }
]
```

Run `12ddd806-2808-4486-ba0a-b1e74411b8f3` ended as **succeeded**: {'succeeded': 5}.

Timeline:

```text
23:39:52.712  run_created
23:39:52.834  run_started
23:39:53.108  step_started    start, attempt 1
23:39:53.126  step_succeeded  start, attempt 1
23:39:53.136  step_started    delivery, attempt 1
23:39:53.148  step_started    price, attempt 1
23:39:53.158  step_succeeded  delivery, attempt 1
23:39:53.166  step_succeeded  price, attempt 1
23:39:53.175  step_started    stock, attempt 1
23:39:53.191  step_succeeded  stock, attempt 1
23:39:53.200  step_started    join, attempt 1
23:39:53.214  step_succeeded  join, attempt 1
```

- PASS: the merge started after every branch had ended
- PASS: the order of the connections decides the order of the list

## D. Failure

The workflow is the one of B. The total is text instead of a number.

Input:

```json
{
  "number": "A-1003",
  "total": "a lot"
}
```

Run `ff7d98cb-a548-4fc6-95eb-90c7a531438b` ended as **failed**: {'cancelled': 3, 'failed': 1, 'succeeded': 2}.

Timeline:

```text
23:39:53.311  run_created
23:39:53.358  run_started
23:39:53.730  step_started    start, attempt 1
23:39:53.743  step_succeeded  start, attempt 1
23:39:53.751  step_started    amount, attempt 1
23:39:53.767  step_succeeded  amount, attempt 1
23:39:53.777  step_started    is_high, attempt 1
23:39:53.797  step_failed     is_high, attempt 1
```

The failed step:

```json
{
  "node_id": "is_high",
  "state": "failed",
  "attempt": 1,
  "last_attempt": {
    "attempt": 1,
    "outcome": "failed",
    "started_at": "2026-12-22T23:39:53.776154Z",
    "finished_at": "2026-12-22T23:39:53.794586Z",
    "error": {
      "code": "invalid_input_type",
      "message": "The field 'total' isn't a number, so it can't be compared.",
      "reference": "22a9b23b-f9f1-44ce-8be3-506f861e6c62"
    }
  }
}
```

- PASS: the run failed
- PASS: nothing after the failed step was executed
- PASS: the reason doesn't contain the data

## E. Cancellation

A chain of 300 steps, cancelled while it runs.

Input:

```json
{
  "kept": true
}
```

Run `1da89735-f435-4f4c-a1ee-c9585555cfe6` ended as **cancelled**: {'cancelled': 280, 'succeeded': 21}.

Timeline:

```text
23:39:54.018  run_created
23:39:54.414  run_started
23:39:54.821  step_started    start, attempt 1
23:39:54.836  step_succeeded  start, attempt 1
... 38 more events ...
23:39:55.316  step_started    step_020, attempt 1
23:39:55.331  step_succeeded  step_020, attempt 1
23:39:55.343  step_started    step_021, attempt 1
23:39:55.368  run_cancelled
```

- PASS: the first request cancelled it
- PASS: repeating the request changed nothing
- PASS: nothing happened in the 3 seconds afterwards
- PASS: the finished steps are kept

## F. Crash recovery

A chain of 300 steps. The engine is ended with SIGKILL.

After the kill: run **running**, steps {'pending': 245, 'running': 1, 'succeeded': 55}.
Two seconds later: steps {'pending': 245, 'running': 1, 'succeeded': 55}.

From the restart to the end of the run: 11.1 seconds.

Input:

```json
{
  "kept": true
}
```

Output of `step_300`:

```json
{
  "kept": true
}
```

Run `372df739-4c91-4169-80a8-2da9c880b60c` ended as **succeeded**: {'succeeded': 301}.

Timeline:

```text
23:39:58.521  run_created
23:39:59.016  run_started
23:39:59.435  step_started    start, attempt 1
23:39:59.449  step_succeeded  start, attempt 1
... 598 more events ...
23:40:14.048  step_started    step_299, attempt 1
23:40:14.065  step_succeeded  step_299, attempt 1
23:40:14.105  step_started    step_300, attempt 1
23:40:14.123  step_succeeded  step_300, attempt 1
```

Lost attempts: [('step_055', 1)]. Started again: ['step_055'].

- PASS: nothing happened while the engine was dead
- PASS: the run succeeded with all 301 steps
- PASS: no finished step was repeated
- PASS: the data arrived at the last step
