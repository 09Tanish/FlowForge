# Recovery safety

What [linked recovery](linked-recovery.md) guarantees about effects outside FlowForge, such as a payment or an email, and what it can't.

**A failed run doesn't mean that nothing happened.** A service may have done its work and then lost the connection. FlowForge can't know that, so it asks.

## Guaranteed

| | How |
| --- | --- |
| A step that succeeded is never executed again by a recovery | It is `reused`, and no event of the core makes it ready |
| A step in doubt is never executed again without a person | `409 confirmation_required`, before anything is saved |
| Each run is continued at most once | A unique index. So two people can't cause the same effect twice. |
| The old run stays as it is | Nothing writes to it. Whether it was continued is asked from the new run. |
| The identity of an operation stays the same in the whole chain | `{first run}/{node}`, for every attempt in every run |

## Not guaranteed

- **Not exactly once.** A service that ignores the [identity of the operation](retry-policy.md#four-identities) does its work twice if a person confirms a step whose effect did happen.
- **A confirmation proves nothing.** It is a decision to accept the risk, not knowledge.
- **An abandoned handler may still finish.** When a run is cancelled or its deadline passes, code that is just waiting for a service isn't undone. Its effect may come *after* the recovery has begun. Its
  result is ignored. That is one reason why interrupted steps need a confirmation.
- **Who confirmed isn't saved**, because there is no sign-in yet. Neither is what was confirmed.

## What needs a confirmation

```mermaid
flowchart TB
  start["A step that would be executed again"] --> ended{"How did it end?"}
  ended -->|"failed"| code{"Does its code say<br/>that nothing happened?"}
  ended -->|"cancelled while in progress:<br/>by a person or by the deadline"| rep
  ended -->|"cancelled before it was started"| free["No confirmation"]
  code -->|yes| free
  code -->|no| rep{"Is its type repeatable<br/>by contract?"}
  rep -->|yes| free
  rep -->|no| ask["<b>Confirmation</b>"]
```

- The [contract](node-contracts.md#repeatable) of the type decides, never the author of a workflow.
- The question is always about the run directly before. If it was confirmed there and the recovery refused clearly, there is no doubt left. If the new attempt is in doubt again, it is asked again.
- A confirmation holds for one start. If the worker crashes during it, the step fails with `outcome_unknown` and isn't started by itself. That needs another recovery with another confirmation.

| Answer | When |
| --- | --- |
| `409 confirmation_required` with the names | At least one step in doubt isn't named |
| `422 unprocessable_content` | A name doesn't exist or needs no confirmation. So nobody confirms something by habit or by mistake. |

No setting confirms automatically, and nothing starts a recovery by itself.

## If it did happen

Then **don't continue the run**. The steps after it need its result, for example the number of the payment, and FlowForge doesn't have it. It neither invents one nor skips the step. Finish the rest by
hand, and set the [review](../api/failures.md#reviews) of the failure to `resolved` with a note. Entering a result by hand [isn't built](connectors.md#what-a-crash-can-mean).

## Reused data may be out of date

A reused result is as old as the run it comes from. That matters for prices, exchange rates, stock, times, signed links and **tokens that expire**. FlowForge doesn't check it. If a later step depends on
fresh data, start a normal run, which repeats everything, or publish a new version.

Results are kept [as readable text](workflow-persistence.md), and now several runs depend on one of them. The [open rule about deleting data](../TECHNICAL_DEBT.md) has to treat a chain as one unit.

## Proof

| Claim | Where |
| --- | --- |
| Nothing is created or called without a confirmation | `test_an_unknown_effect_has_to_be_confirmed`, `test_a_step_that_was_interrupted`, [demonstration D](../demonstrations/phase-2c4.md#d-nobody-knows-whether-the-customer-was-charged) |
| A clear refusal, and a type without effects, need none | `test_a_refusal_needs_no_confirmation`, `test_a_step_that_was_interrupted` |
| A lost worker leaves a doubt | `test_a_worker_that_was_lost_leaves_a_doubt` |
| The doubt is about the run before | `test_a_doubt_is_asked_about_only_once` |
| A crash after a confirmation | `test_an_effect_that_was_confirmed_is_not_repeated_by_itself` |
| The identity stays the same | `test_a_chain_always_leads_to_the_run_with_the_result`, [demonstration F](../demonstrations/phase-2c4.md#f-the-first-recovery-fails-as-well) |
