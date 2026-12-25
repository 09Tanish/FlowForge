# Kinds of failures

What each failure means for another attempt. The rules exist since milestone 2C.1, in `failures.py` and `retries.py` in
`packages/core/flowforge_core`, and the engine follows them since 2C.2. **Without a policy every reported failure is final**, and only workflows in format 2
can have one, which are still [switched off](phase-2c-readiness.md#the-switch). See also [error handling](error-handling.md). The reasons are in [decision 0011](../decisions/0011-retries-and-terminal-failures.md), R-2, R-3 and
R-8.

## The matrix

`FAILURE_RULES` is the only place in the code that classifies failures. A test reads this table and compares it.

- **Policy:** may a [retry policy](retry-policy.md) name the code? `default`: yes, and it is in the list that is filled in. `on_request`: only if the
  workflow names it. `never`: the policy is refused.
- **Outside:** what may have happened outside FlowForge. "Nothing" is a **promise** of whoever reports the code. "Perhaps" means that nobody knows.
- The next two columns say what follows if the policy names the code and a retry is left. A node is **repeatable** if its
  [contract](node-contracts.md#repeatable) says so. "Investigate" means: no retry, reason `outcome_unknown`, and a person has to find out what happened.

| Code | Category | Policy | Outside | Repeatable node | Node with effects | Example |
| --- | --- | --- | --- | --- | --- | --- |
| `dependency_unavailable` | `temporary` | `default` | Nothing | Retry | Retry | The service can't be reached |
| `rate_limited` | `temporary` | `default` | Nothing | Retry | Retry | Refused because of too many requests |
| `service_failed` | `temporary` | `default` | Perhaps | Retry | Investigate | HTTP 500 or 503 |
| `timeout` | `timeout` | `default` | Perhaps | Retry | Investigate | No answer in time |
| `node_failed` | `unexpected` | `on_request` | Perhaps | Retry, if named | Investigate | An exception that the handler didn't expect |
| `authentication_failed` | `permanent` | `never` | Nothing | Fails | Fails | The credential was refused |
| `invalid_configuration` | `permanent` | `never` | Nothing | Fails | Fails | Settings don't fit |
| `unsupported_node` | `permanent` | `never` | Nothing | Fails | Fails | No worker knows the type |
| `internal_error` | `unexpected` | `never` | Perhaps | Fails | Investigate | The result couldn't be saved |
| `missing_input` | `invalid_input` | `never` | Nothing | Fails | Fails | A field is missing |
| `invalid_input_type` | `invalid_input` | `never` | Nothing | Fails | Fails | A text instead of an object |
| `input_too_large` | `invalid_input` | `never` | Nothing | Fails | Fails | More than the engine accepts |
| `invalid_output` | `invalid_output` | `never` | Perhaps | Fails | Investigate | The handler returned something else than its contract says |
| `output_too_large` | `invalid_output` | `never` | Perhaps | Fails | Investigate | More than the engine saves |
| `lease_lost` | `lost` | `never` | Perhaps | Starts again at once | Investigate | The worker disappeared. Nobody *reports* this. |
| `recovery_limit_exceeded` | `lost` | `never` | Perhaps | Fails | Investigate | Lost for the last time that is allowed |
| `outcome_unknown` | `unknown_outcome` | `never` | Perhaps | Investigate | Investigate | The node itself can't tell |

New are `dependency_unavailable`, `rate_limited`, `service_failed` and `authentication_failed`. No built-in node reports
them, because none calls a service. PostgreSQL accepts them since migration `0005`. A run has a code of its own, `deadline_exceeded`, because no step
causes it. It is in `runs.error_code`.

## Which questions are asked

Four different places know four different things, and none can overrule another:

| Question | Who answers | Where |
| --- | --- | --- |
| Could the failure go away by itself? | FlowForge, by the code | `FAILURE_RULES` |
| Is it harmless to do it again? | The contract of the node. **Never the workflow.** | `NodeType.repeatable` |
| Does the author want it? | The workflow | `retry` of the node |
| Is there a retry and time left? | The state of the step, and the clock of the caller | `next_retry` |

`decide_failure` asks them in a [fixed order](retry-policy.md#the-decision-step-by-step), and the first answer that excludes a retry is the **final
reason**. `decide_loss` does the same for a lost attempt.

## Everything that can end a step or a run

| What happened | Failure code | Final reason | Does a person have to investigate? |
| --- | --- | --- | --- |
| A failure that stays | As in the matrix, such as `missing_input` | `permanent` | No, but something has to be corrected |
| Nobody asked for a retry | Such as `timeout` | `not_in_policy` | No |
| All retries are used up | The last one | `retries_exhausted` | No |
| The time for retries is over | The last one | `time_exhausted` | No |
| Another step had failed for good | Its own | `run_already_failed` | No |
| Lost too often | `recovery_limit_exceeded` | `losses_exhausted` | No, but something ends the workers |
| An uncertain effect outside | What was observed, or `outcome_unknown` after a loss | `outcome_unknown` | **Yes** |
| Deadline of the run | `deadline_exceeded`, for the run | None. The steps are cancelled. | Only for [steps in doubt](dead-letter-management.md#steps-that-need-a-confirmation) |
| Someone cancelled the run | None | None. The steps are cancelled. | As above |

`FinalReason.needs_investigation` answers the last question.

## What a failure must not contain

A code and a reason are all that the core keeps. Neither inputs, outputs nor settings appear in a decision or in a message of an exception. `NodeError`
takes a message for people, and whoever writes a handler promises that it has no data in it.
