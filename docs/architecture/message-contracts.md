# Message contracts

The code is `services/engine/flowforge_engine/messages.py`. A message is an entry in a Redis stream with exactly these fields:

| Field | Example | Meaning |
| --- | --- | --- |
| `v` | `1` | Version of this contract |
| `run_id` | `6f1e8d0a-6f43-4d0b-9f0e-0f6f7a1f2b3c` | The run, lower case with hyphens |
| `node_id` | `check_order` | The node. [Identifier rules](workflow-definition.md) apply. |
| `attempt` | `1` | The number that the next attempt will get: attempts so far, plus one |

**Never in a message:** workflow definitions, credentials, inputs, outputs, errors, or a state. Whoever can read Redis learns the IDs
of runs and nodes, and nothing else. **Nobody may act on a message** before PostgreSQL has confirmed it.

## Why the attempt number

It says which moment in the life of a step is meant. A step becomes ready again only after an attempt was lost, and
then the next number is higher. So every message about an earlier moment is recognisable, and a separate counter for sending
isn't needed. Two messages with the same number mean the same thing, and only one of them can be claimed.

| What PostgreSQL says | Reason of the refusal |
| --- | --- |
| The run isn't `running`, or doesn't exist | `run_not_running` |
| The run has no such step | `unknown_step` |
| The number is the current attempt | `duplicate` |
| The number is lower | `outdated` |
| The number is higher than the next one, such as after restoring a backup | `unknown_attempt` |
| It is the next one, but the step isn't ready | `step_not_ready` |

All of these are final: none can become right again. If a step with this name is ready nevertheless, the reconciliation sends a correct
message. That is why refused messages are acknowledged.

## Invalid messages

Only the exact form is accepted. Extra or missing fields, other spellings of a number or an ID, and bytes that aren't text
are `malformed`. Another `v` is `unsupported_version`, whatever else the message contains. Both are counted, logged with the ID of the
entry **but never with its contents**, acknowledged and removed. There is no place for broken messages: a step can't get lost
with them, because it is still ready in PostgreSQL.

## Changing the contract

1. A new version gets a new `v`. Fields of an existing version never change their meaning.
2. **Workers first**: they have to read the old and the new version before the dispatcher sends the new one. See
   [updating](distributed-workers.md#updating-to-a-new-version).
3. If the order was wrong, old workers refuse the new messages, and the step waits until a worker that understands them gets the
   next one. Nothing is lost, only delayed.

## Names

| What | Name |
| --- | --- |
| Stream | `ENGINE_STREAM`, by default `flowforge:steps` |
| Consumer group | `workers` |
| Consumer | The random ID of the worker process, which is also the `lease_owner` of its attempts and its `id` in the [registry](worker-registry.md) |
| Stream for signals | The name of the stream with `:signal` at the end |
