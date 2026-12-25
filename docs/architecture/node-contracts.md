# Node contracts

A contract describes one version of a node type: its settings, its ports, and what may be connected to
them. Validation needs nothing else. The code is in `contracts.py` and `builtin.py` in
`packages/core/flowforge_core`.

A contract doesn't execute anything. The engine has a handler for each: see [node execution](node-execution.md).

## Contents

| Part | Meaning |
| --- | --- |
| Name and version | Such as `core.condition`, version 1 |
| Settings | A strict Pydantic model. Unknown settings are refused. |
| Input ports | Name, data type, **required** or optional, and whether it accepts **multiple** connections |
| Output ports | Name and data type. Any number of connections can start at one. |
| **Repeatable** | Whether executing the step again is harmless: see [below](#repeatable) |
| **Failures** | The failure codes that its handler may report: see [below](#failures) |

A type without inputs **starts** a workflow. Every other node needs a connection that leads to it.

- **Required input:** it must be connected, and the step is skipped if nothing arrives there.
- **Multiple:** the step receives a list, in the order of the edges. Otherwise a second connection is an
  error, because it would be unclear which value counts.

## Data types

`any`, `object`, `array`, `string`, `number` and `boolean`. A connection is allowed if both types are equal
or one of them is `any`. Nothing is converted.

With `any`, only the data itself can show whether it fits. **The engine checks it when a step starts**,
and fails the step if it doesn't.

## Built-in types

All are version 1.

| Type | Inputs | Outputs | Settings | Behaviour |
| --- | --- | --- | --- | --- |
| `core.manual_start` | None | `main`: any | None | Passes on the input of the run |
| `core.constant` | `main`: any | `main`: any | `value` | Returns the value and ignores its input |
| `core.pass_through` | `main`: any | `main`: any | None | Returns its input |
| `core.map_fields` | `main`: object | `main`: object | `fields`: new name → old name | Chooses and renames fields |
| `core.condition` | `main`: object | `true`, `false`: object | `field`, `operator`, `value` | Passes its input to one of the outputs |
| `core.merge` | `main`: any, multiple | `main`: array | None | Returns a list of what arrived |

Operators: `exists`, `equals`, `not_equals`, `greater_than` and `less_than`. `exists` takes no value, and the
last two need a number. There are no expressions and no code, on purpose.

## Repeatable

**A type is repeatable if executing a step again does no harm**, even if an earlier attempt is still running or did half of its work. `repeatable` is
`False` unless the contract says something else. So whoever forgets it gets the safe behaviour.

- **This is the only place that decides it.** Until 2C.1 the handler in the engine had it. The engine reads the contract now, and a handler is only a
  function.
- **A workflow can't change it.** There is no field for it, and a retry policy that asks for more has no effect: `retry_without_effect`.
- A step that isn't repeatable is never started again after a loss or a [failure with an uncertain effect](failure-classification.md#the-matrix).
- All six built-in types are repeatable, because they only calculate from their input and have no effect outside.

## Failures

`failures` are the codes that the handler reports itself. FlowForge adds nine that can happen to every step, such as `timeout`,
`node_failed` or `lease_lost`: see `COMMON_FAILURES` in `contracts.py`. `retryable_failures` are those that a [retry policy](retry-policy.md) can have an
effect on. Validation warns if a policy names none of them.

| Type | Failures of its own | Which a policy can have an effect on |
| --- | --- | --- |
| `core.manual_start`, `core.constant` | `output_too_large` | `timeout`, `node_failed` |
| `core.pass_through` | None | `timeout`, `node_failed` |
| `core.map_fields` | `invalid_input_type`, `missing_input`, `output_too_large` | `timeout`, `node_failed` |
| `core.condition` | `invalid_input_type`, `missing_input` | `timeout`, `node_failed` |
| `core.merge` | `input_too_large`, `output_too_large` | `timeout`, `node_failed` |

No built-in type can have a temporary failure of a service, because none uses one. `demo.call` in `tests/demos/unreliable.py` does, and exists only for the
[demonstration](../demonstrations/phase-2c2.md).

## Adding or changing a type

Create a `NodeType` and add it to a `NodeRegistry`. The core has no global registry: every function gets the
registry as an argument.

A version that has been released never changes, because saved workflows rely on it. Register a new version
next to it. Workflows with the older one keep working and get a warning.
