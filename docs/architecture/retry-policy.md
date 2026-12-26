# Retry policy, kinds of failures and outside effects

**Built, and switched off.** The policy, its checks and the decision are in the core: `retries.py`, `failures.py` and `decide_failure` in `planning.py`.
Since milestone 2C.2 the engine acts on them, for workflows in format 2. Those can't be created until [the switch](phase-2c-readiness.md#the-switch) is
opened, which the owner decides after 2C.4. The reasons and alternatives are in [decision
0011](../decisions/0011-retries-and-terminal-failures.md), R-2, R-3, R-4 and R-8.

## Example

A workflow in format 2. `crm.update_contact` doesn't exist. It stands for a connector of Phase 4.

```json
{
  "schema_version": 2,
  "id": "order-sync",
  "version": 1,
  "name": "Send customers to the CRM",
  "limits": { "deadline_seconds": 86400 },
  "nodes": [
    { "id": "start", "type": "core.manual_start", "type_version": 1, "name": "Start" },
    {
      "id": "send",
      "type": "crm.update_contact",
      "type_version": 1,
      "name": "Update the contact",
      "settings": { "contact_field": "customer" },
      "retry": {
        "max_retries": 5,
        "initial_delay_seconds": 30,
        "max_delay_seconds": 600,
        "multiplier": 2,
        "jitter": "full",
        "give_up_after_seconds": 7200,
        "on": ["dependency_unavailable", "rate_limited", "service_failed", "timeout"]
      }
    }
  ],
  "edges": [{ "id": "e1", "source": "start", "target": "send" }]
}
```

The shortest policy is `"retry": { "max_retries": 3 }`. The other values are then filled in, as everywhere in the format.

## Fields

| Field of `retry` | Required | Allowed | If missing | Meaning |
| --- | --- | --- | --- | --- |
| `max_retries` | Yes | 1 to 10 | – | **Additional** attempts after a reported failure |
| `initial_delay_seconds` | No | 1 to 86,400 | 5 | Longest delay before the first retry |
| `max_delay_seconds` | No | 1 to 86,400, not less than the first | 300 | No delay is longer |
| `multiplier` | No | Whole number from 1 to 10 | 2 | By how much the longest delay grows each time. 1 means that it stays the same. |
| `jitter` | No | `full`, `none` | `full` | `full`: a random time between 0 and the longest delay. `none`: always the longest. |
| `give_up_after_seconds` | No | 1 to 604,800 (a week), not less than the first delay | 3,600 | No retry is planned later than this after the **first** start of the step |
| `on` | No | 1 to 20 different codes | The four temporary ones | Which failures are tried again |

**Without `retry`, or with `"retry": null`, a node has no retries.** That is the default, and the behaviour of every workflow today.

| Field of `limits` | Required | Allowed | If missing | Meaning |
| --- | --- | --- | --- | --- |
| `deadline_seconds` | No | 1 to 2,592,000 (30 days) | None | How long the whole run may take: see [below](#deadline-of-a-run) |

### Attempts and retries

`max_retries: 3` allows **four** attempts that report a failure: the first one and three more. Attempts that are lost because a worker disappeared
don't count here and have their own limit. Together a step starts at most `max_retries + 3` times: see [counters](retry-state-machine.md#counters).

### Delays

> longest delay = the smaller of `max_delay_seconds` and `initial_delay_seconds` × `multiplier`ⁿ, where n is the number of retries so far

With the values that are filled in, and full jitter:

| Before retry | 1 | 2 | 3 | 4 | 5 | 6 | 7 to 10 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Random time, in seconds | 0 to 5 | 0 to 10 | 0 to 20 | 0 to 40 | 0 to 80 | 0 to 160 | 0 to 300 |

If less time is left than the delay needs, it is shortened to what is left. So the last possible retry comes exactly at the end of the time. A retry
that was planned still happens if FlowForge itself was away in the meantime.

**Worked examples**, all calculated by `next_retry`. A test has the same numbers. "Shortest" and "longest" are the answers for the random numbers 0
and 1. The first two have the values that are filled in, and `max_retries: 3`. The others have the policy of the [example](#example): 30 s, 600 s, × 2,
7,200 s.

| Retries so far | Since the first start | Wanted by the service | Shortest | Longest | Why |
| --- | --- | --- | --- | --- | --- |
| 0 | 2 s | – | 0 s | 5 s | The first delay |
| 2 | 40 s | – | 0 s | 20 s | 5 × 2² |
| 4 | 1,000 s | – | 0 s | 480 s | 30 × 2⁴ |
| 4 | 7,000 s | – | 0 s | 200 s | Only 200 s are left |
| 4 | 7,200 s | – | `time_exhausted` | `time_exhausted` | Nothing is left. The end itself is too late to plan. |
| 5 | 10 s | – | `retries_exhausted` | `retries_exhausted` | All five are used up |
| 1 | 100 s | 120 s | 120 s | 180 s | 120 s, and up to 30 × 2 more |
| 1 | 7,100 s | 90 s | 90 s | 100 s | Never before the wanted time, never after the end |
| 1 | 7,100 s | 120 s | `time_exhausted` | `time_exhausted` | The service wants to wait longer than the time that is left |

If all five retries of that policy are used, the delays take 930 seconds at most: 30 + 60 + 120 + 240 + 480. A clock that was set back gives no
additional time: a negative time since the first start counts as 0.

### What is refused

Before saving, with the path to the field, as for all other fields:

| Policy | Refused because |
| --- | --- |
| `{}` | `max_retries` is required |
| `{"max_retries": 0}`, `-1`, `null`, `11`, `"3"` or `2.5` | Whole numbers from 1 to 10 only. **There is no value that means "unlimited".** To switch retries off, leave `retry` out. |
| `{"max_retries": 3, "initial_delay_seconds": 0}` | At least one second |
| `{"max_retries": 3, "initial_delay_seconds": 60, "max_delay_seconds": 30}` | The longest delay is shorter than the first |
| `{"max_retries": 3, "initial_delay_seconds": 60, "give_up_after_seconds": 30}` | The time is over before the first retry could come |
| `{"max_retries": 3, "initial_delay_seconds": 600}` | The longest delay is filled in with 300, which is shorter. Whoever sets a longer first delay has to set the others, too. |
| `{"max_retries": 3, "give_up_after_seconds": 2592000}` | More than a week |
| `{"max_retries": 3, "on": []}`, or a code twice | At least one code, and each only once |
| `{"max_retries": 3, "attempts": 4}` | Unknown fields are refused |

When the workflow is checked, before publishing:

| Code | Severity | When |
| --- | --- | --- |
| `unknown_failure_code` | Error | `on` has a code that this release doesn't know |
| `failure_not_retryable` | Error | `on` has a code that is never tried again, such as `invalid_input_type` |
| `retry_without_effect` | Warning | The node can't report any of the codes, or isn't tried again after them because it has effects |

The last one is a warning, because the filled-in list contains codes that not every node can have. Codes are checked here and not by the format, so a
later code needs no format 3.

## Which outage does a policy survive?

**Choose a policy by the outage that it should survive, not by the number of retries.** The share of steps that get through, if the service fails at
their first attempt and stays away for this long. Simulated with full jitter and 40,000 steps for each number:

| First delay 5 s, longest 300 s | 1 retry | 3 | 5 | 8 | 10 |
| --- | --- | --- | --- | --- | --- |
| 10 seconds | 0 % | 85 % | 100 % | 100 % | 100 % |
| 30 seconds | 0 % | 2 % | 97 % | 100 % | 100 % |
| 1 minute | 0 % | 0 % | 72 % | 100 % | 100 % |
| 5 minutes | 0 % | 0 % | 0 % | 87 % | 100 % |
| 15 minutes | 0 % | 0 % | 0 % | 0 % | 22 % |

| First delay 60 s, longest 3,600 s | 1 retry | 3 | 5 | 8 | 10 |
| --- | --- | --- | --- | --- | --- |
| 1 minute | 0 % | 98 % | 100 % | 100 % | 100 % |
| 5 minutes | 0 % | 15 % | 98 % | 100 % | 100 % |
| 15 minutes | 0 % | 0 % | 53 % | 100 % | 100 % |
| 1 hour | 0 % | 0 % | 0 % | 87 % | 100 % |
| 4 hours | 0 % | 0 % | 0 % | 0 % | 1 % |

The second table needs a `give_up_after_seconds` that is long enough, such as a day. The values that are filled in are meant for short disturbances:
three retries are over after 35 seconds at the latest.

## Why full jitter

Many steps often fail at the same moment, because they need the same service. Without chance they would also come back at the same moment. Simulated:
10,000 steps fail in the same second, the service is away for a minute, first delay 5 s, longest 300 s, no other limit:

| Strategy | Most calls in one second after the service is back | Retries for each step | 99 % are done after | All are done after |
| --- | --- | --- | --- | --- |
| No jitter | 10,000 | 4.0 | 75 s | 75 s |
| Equal jitter: half fixed, half random | 468 | 4.7 | 136 s | 140 s |
| Decorrelated jitter: depends on the last delay | 331 | 4.1 | 152 s | 186 s |
| **Full jitter** | **248** | 5.3 | 238 s | 355 s |

Full jitter is gentlest to a service that has just come back. The price: more attempts, and some steps finish later. The names and formulas are those
of [AWS](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/), which recommends jitter for the same reason. `none` is useful for
tests, and if a service asks for a fixed interval.

## Deadline of a run

| | |
| --- | --- |
| Counted from | The start of the run (`started_at`), not its creation. Waiting for a free place doesn't count. `deadline_of` calculates it. |
| Saved as | `runs.deadline_at`, by the clock of PostgreSQL, when the run starts |
| When it has passed | The active orchestrator ends the run as **failed**, with the code `deadline_exceeded` and the event `run_expired`. Whatever hasn't ended is cancelled, also steps in progress. |
| Results that arrive later | Ignored, as after a cancellation. **Effects outside can't be undone.** |
| Retries | Don't look at it. A retry that is planned for later is simply cut off. |
| Difference to `give_up_after_seconds` | That one belongs to a node, and only decides whether *another* retry is planned. It never interrupts anything. |

What happens exactly at the deadline, and which end wins, is in [states and counters](retry-state-machine.md#deadlines).

## The decision, step by step

For each reported failure. The first line that fits ends the search:

| | Question | If so, the step fails with |
| --- | --- | --- |
| 1 | Could the attempt have had an effect that must not happen twice? | `outcome_unknown` |
| 2 | Was it lost for the last time that is allowed? | `losses_exhausted` |
| 3 | Is it a failure that another attempt can't change? | `permanent` |
| 4 | Is there no policy, or doesn't it name the code? | `not_in_policy` |
| 5 | Has another step already failed for good? | `run_already_failed` |
| 6 | Are all retries used up? | `retries_exhausted` |
| 7 | Is the time over? | `time_exhausted` |
| – | None of them | The step waits, and is tried again |

This is the **final reason**. It is saved beside the code. The code says what went wrong, and the reason says why there is no further attempt.

## Which failure means what

A node is **repeatable** if trying again is harmless, as today. "With effects" means that it isn't. The first group are failures that a service
causes, the second those of data and workflow, the third those of FlowForge itself.

| What happened | Code | Repeatable node | Node with effects | Reconciliation: someone has to find out what happened | Human intervention |
| --- | --- | --- | --- | --- | --- |
| Network timeout before anything was sent | `dependency_unavailable`, new | Retry | Retry | No | Only when the retries are used up |
| Network timeout while waiting for the answer | `timeout` | Retry | **Never** | Yes | Yes |
| Temporary outage of a service that can't be reached | `dependency_unavailable`, new | Retry | Retry | No | Only when used up |
| Too many requests: refused, not executed | `rate_limited`, new | Retry | Retry | No | Only when used up |
| Temporary failure inside the service, such as HTTP 500 or 503 | `service_failed`, new | Retry | **Never** | Yes | Yes |
| Sign-in refused | `authentication_failed`, new | No | No | No | Yes: correct the credential |
| Outcome unknown, reported by the node itself | `outcome_unknown` | No | **Never** | Yes | Yes |
| Settings don't fit | `invalid_configuration` | No | No | No | Yes: new version of the workflow |
| Wrong type, or too large | `invalid_input_type`, `input_too_large` | No | No | No | Yes: data or workflow |
| Required data is missing | `missing_input` | No | No | No | Yes: data or workflow |
| The node returned something invalid | `invalid_output` | No | **Never** | Yes, with effects | Yes: a defect of the node |
| Its output is too large | `output_too_large` | No | **Never** | Yes, with effects | Yes: workflow |
| Unexpected error in the node | `node_failed` | Only if `on` names it | **Never** | Yes, with effects | Yes |
| The worker crashed | `lease_lost` | At once, 3 losses at most. Not a retry. | **Never**: `outcome_unknown` | Yes, with effects | Only after the last one |
| The lease ended for another reason, such as a frozen worker | `lease_lost` | The same, because nobody can tell the two apart | The same | The same | The same |
| Lost in every attempt that is allowed | `recovery_limit_exceeded` | No | – | No | Yes: something ends the workers |
| No worker knows the type of node | `unsupported_node` | No | No | No | Yes: update the workers |
| Inputs or result couldn't be loaded or saved | `internal_error` | No | **Never** | Yes, with effects | Yes |
| Deadline of the run | `deadline_exceeded`, for the run | No | No | Yes, for steps with effects that were in progress | Yes |

"Retry" means retryable, if the policy names the code. "No" and "Never" mean non-retryable. "Never" after an unclear failure of a node with effects
gets the reason `outcome_unknown`, and the code stays what was observed.

**Some codes are a promise.** `dependency_unavailable`, `rate_limited`, `authentication_failed` and the codes about inputs and settings say that
*nothing happened outside*. A node with effects may only use them if that is certain. In doubt it reports `service_failed` or `outcome_unknown`.

**Two executions can overlap.** A handler can't be interrupted. After a `timeout` the first one may still be running when the retry starts, as after a
loss today. So "repeatable" has to mean that this is harmless, too. The abandoned handler [keeps its place](node-execution.md#what-can-be-interrupted)
in the worker until it returns. A connector therefore needs time limits of its own that are shorter than `ENGINE_STEP_TIMEOUT_SECONDS`. Then it also
knows better what happened, and can report it.

### What today's nodes can have

| Node | What can go wrong because of its data | Temporary? |
| --- | --- | --- |
| `core.pass_through` | Nothing | – |
| `core.manual_start`, `core.constant` | `output_too_large`, if the input of the run or the value is too large. This page said "nothing" before 2C.1. | No |
| `core.map_fields` | `invalid_input_type`, `missing_input`, `output_too_large` | No |
| `core.condition` | `invalid_input_type`, `missing_input` | No |
| `core.merge` | `input_too_large`, `output_too_large` | No |
| All of them | `timeout` if the machine is overloaded, and what FlowForge itself causes, such as `internal_error` | Only the `timeout`, and only in theory |

**So none has a temporary failure worth a retry.** They only calculate, and the same input gives the same failure again. The proposal builds the basis
for connectors and proves it with nodes that exist in tests only. No connector is built in 2C.

## Effects outside FlowForge

**A timeout doesn't prove that an operation failed.** FlowForge accepts one result for each step. It can't promise that something outside happens
exactly once.

### Four identities

| Identity | Made of | The same for | Used for |
| --- | --- | --- | --- |
| Attempt | Run, node, number | One start | Which result counts |
| Step | Run, node | All attempts in one run: P2-7 | Everything inside FlowForge |
| **Operation**, new | **First run of the chain**, node | All attempts, and all [recovery runs](dead-letter-management.md#recovery-runs) | The key for a service that recognises repetitions |
| Business key | The data, such as the number of an order | Also a separate run for the same order | What only the business can know, such as "one invoice for each order" |

The third one is given to each handler as `task.operation`, such as `599bafdd-…/charge`, although no built-in node uses it. **It proves nothing**: a service
has to recognise it. The fourth can only come from the workflow, as a setting of a connector in
Phase 4. Example: a run fails after a payment with an unknown outcome, and a person continues it. The second payment has the same operation, so the
provider recognises it. If someone starts a *new* run for the same order instead, only the business key helps.

### After an uncertain attempt

| Kind of node | Example | Another attempt? | In 2C |
| --- | --- | --- | --- |
| **Harmless** | Calculates or reads | Yes | `repeatable`: yes |
| **With a key** | A payment service that recognises the operation | Yes, while the service remembers the key | Later. Counts as "no" until then. |
| **After asking** | A system that can be searched for the operation | Only when it says that nothing happened | Later. Counts as "no" until then. |
| **Never** | Neither key nor search, such as plain SMTP | No. A person decides. | `repeatable`: no |

Asking what happened will be done by the next attempt itself, before it does anything. So it needs no new state.

What people can do today about an unknown outcome is in [dead letters](dead-letter-management.md#what-a-person-does).

### What connectors will have to know

| | |
| --- | --- |
| Keys expire | Stripe may remove a key [after at least 24 hours](https://docs.stripe.com/api/idempotent_requests), and then the same key makes a new request. A recovery run can be later than that. |
| Errors are remembered, too | Stripe's first API saves the answer to the first request with a key, **also an error 500**, and returns it again. [Such an error has an unknown outcome](https://docs.stripe.com/error-low-level). Its [second API](https://docs.stripe.com/api-v2-overview) executes failed requests again. So each connector has to know its service. |
| There is no common standard yet | The header [`Idempotency-Key`](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/) is a draft of the IETF |
| Some methods are repeatable by definition | [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2): `GET`, `PUT` and `DELETE` are, `POST` isn't |
| Services say when to come back | `Retry-After` has a [time or a number of seconds](https://www.rfc-editor.org/rfc/rfc9110.html#section-10.2.3), and may come with [429](https://www.rfc-editor.org/rfc/rfc6585.html#section-4). The rule for the delay already accepts "not before", but a handler can't pass it yet. That comes with the first connector: the random time is added to it, and if it is later than the time that is left, the step fails. |

| Later integration | What can protect it | When the outcome is unknown |
| --- | --- | --- |
| Payments | Key of the service and business key | Ask for the payment. Never pay again without a key or an answer. |
| Email | Some services accept a key. SMTP has nothing. | A person decides, or the workflow's author in advance |
| CRM | Searching for an own number, then creating or changing. "Set to 5" can be repeated, "add 5" can't. | Search again |
| Other APIs | Method and documentation | As the documentation says, otherwise a person |

None of these is built in 2C.

## JSON Schema

`RetryPolicy` in the generated [schema of format 2](workflow-definition.v2.schema.json), without its titles. The two rules between fields can't be
expressed there. Only the code checks them.

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["max_retries"],
  "properties": {
    "max_retries": { "type": "integer", "minimum": 1, "maximum": 10 },
    "initial_delay_seconds": { "type": "integer", "minimum": 1, "maximum": 86400, "default": 5 },
    "max_delay_seconds": { "type": "integer", "minimum": 1, "maximum": 86400, "default": 300 },
    "multiplier": { "type": "integer", "minimum": 1, "maximum": 10, "default": 2 },
    "jitter": { "type": "string", "enum": ["full", "none"], "default": "full" },
    "give_up_after_seconds": { "type": "integer", "minimum": 1, "maximum": 604800, "default": 3600 },
    "on": {
      "type": "array",
      "minItems": 1,
      "maxItems": 20,
      "uniqueItems": true,
      "items": { "type": "string", "pattern": "^[a-z][a-z0-9_]{0,63}$" },
      "default": ["dependency_unavailable", "rate_limited", "service_failed", "timeout"]
    }
  }
}
```
