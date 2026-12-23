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

## Adding or changing a type

Create a `NodeType` and add it to a `NodeRegistry`. The core has no global registry: every function gets the
registry as an argument.

A version that has been released never changes, because saved workflows rely on it. Register a new version
next to it. Workflows with the older one keep working and get a warning.
