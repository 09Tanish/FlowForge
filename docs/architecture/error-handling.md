# Error handling in the engine

## What is saved about a failure

In `step_attempts`, and shown by `GET /runs/{id}/steps` and in the web interface:

| | |
| --- | --- |
| Node, attempt, times | Which start of which step |
| `error_code` | One of the codes below. They don't change, so programs may depend on them. |
| `error_message` | A sentence for people. It names fields and ports, and **never contains data or the text of an exception**. |
| `error_reference` | A random ID. The log of the worker has it too, with the type and the places of an exception. |

## Codes

| Code | Meaning | Repeated? |
| --- | --- | --- |
| `invalid_configuration` | The settings don't fit the contract. Publishing normally prevents this. | No |
| `missing_input` | A required input or field is missing | No |
| `invalid_input_type` | Data of the wrong type | No |
| `input_too_large` | The inputs together exceed the limit | No |
| `invalid_output` | The node returned an unknown port, a wrong type, or something that isn't JSON | No |
| `output_too_large` | An output exceeds the limit | No |
| `unsupported_node` | No worker of the last day can execute the type. If one can, [the step waits for it](distributed-claiming.md#workers-that-differ). | No |
| `node_failed` | The handler ended with an unexpected error | No |
| `timeout` | It took too long | No |
| `lease_lost` | The worker disappeared. The attempt is lost, not the step. | Yes |
| `recovery_limit_exceeded` | Workers disappeared in every allowed attempt | No |
| `outcome_unknown` | The worker disappeared, and repeating could do harm | No |
| `internal_error` | The result or the inputs couldn't be saved or loaded | No |

Retrying failed steps after a delay comes with milestone 2C.2. The [rules](failure-classification.md) and four more codes for services exist in the
core already, but no node can report these codes, and PostgreSQL doesn't accept them yet.

## What follows a failure

The first failed step stops the run: nothing new starts, steps in progress may finish, then the run is `failed`. See
[branches, joins and failures](failure-semantics.md#failure).

## Problems that aren't the fault of a step

| Problem | Reaction |
| --- | --- |
| PostgreSQL doesn't answer | Wait and repeat, see [crash recovery](crash-recovery.md#postgresql-disappears) |
| A result can't be saved for another reason | The step fails with `internal_error`, so that the run ends with an explanation |
| One run can't be read | It is [set aside](execution-engine.md#a-run-that-cant-continue), the others continue |
| An unexpected error in a loop | Logged, then the loop continues after a pause |

## The log

One JSON object per line. IDs of runs, nodes, attempts and references are there. **Inputs, outputs and settings are
never logged**, and neither are the messages of exceptions, because they can contain both.
