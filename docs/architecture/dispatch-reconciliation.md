# Dispatch and reconciliation

The dispatcher, `services/engine/flowforge_engine/dispatcher.py`, is the only place that sends steps. It runs in the orchestrator's process, and
[one is active](dispatcher-ownership.md) at a time. There is **one** way for new steps,
for steps whose message got lost, and for those that an outage held up. So the way that helps in an emergency is the one
that is used all the time.

## One pass

```mermaid
flowchart TD
  start(["Woken up, or 0.5 s are over"]) --> find["Transaction: find what has to be sent"]
  find --> any{"Something found?"}
  any -->|no| inspect["XINFO GROUPS: are stream and group there?"]
  any -->|yes| send["XADD NOMKSTREAM, one batch"]
  inspect -->|yes| clean
  inspect -->|"only the group is missing"| create["XGROUP CREATE from the oldest message"]
  inspect -->|"the stream is missing"| forget["Transaction: no ready step counts as sent"] --> create
  send -->|added| record["Transaction: save dispatched_at"] --> clean["Every 30 s: remove expired messages<br/>and names of old consumers"]
  send -->|"stream is missing"| inspect
  send -->|"error, or no answer"| wait["Nothing is saved. Again after a pause."]
  create --> start
  clean --> start
```

**A step has to be sent** if it is `ready`, its run is `running` and not set aside, and either

- `dispatched_at` is empty: it was never sent, or it became ready again, or Redis lost everything, or
- `dispatched_at` is older than `ENGINE_RECONCILE_SECONDS`: nobody has claimed it since.

The pass starts at once when a run was started or an attempt given up in the same process, and when a worker sends a
[signal](distributed-workers.md#the-way-of-one-step): after a result that made steps ready, or when half of the backlog was claimed. If a pass filled all the
room that there was, the next one follows at once. Otherwise it starts every `ENGINE_POLL_SECONDS`. The wake-up only saves time. Without it everything
still works.

## Uncertain sending

If Redis doesn't answer, nobody knows whether the message arrived. **Then nothing is recorded**, and it is sent again. The worst
result is a message too many, which is refused. The opposite, recording something that never arrived, would make a step wait for
nothing. The same happens if PostgreSQL disappears after the message was sent.

Therefore the order is fixed: first commit that the step is ready, then send, then record.

## Late bookkeeping

Saving `dispatched_at` can be late: by then the step may have been claimed, lost and made ready again. The update changes a step only if it is
`ready` **and** has the attempt number that was sent. So it can never mark a newer attempt as sent, and it never changes a state.

It skips rows that are locked at that moment, instead of waiting. A dispatcher that waits for one step while holding others could end in a
deadlock with a result that is being saved. A skipped step is usually being claimed. If not, it is sent once more.

## Loss of everything

When the stream is missing, everything that was sent is gone. Waiting for the interval would be safe but slow. So the
dispatcher first empties `dispatched_at` of all ready steps, **then** creates the stream. If it dies between the two, the stream is still
missing and the next pass starts again. After that all ready steps are sent within a few milliseconds.

`XADD` is always sent with `NOMKSTREAM`. Without it, the first message after a loss would create a new stream, and nobody would notice
that the others are gone.

## Which steps first

Each step gets a rank: the number of steps of the same run that come before it, **including those that were sent and are still
waiting**. The lowest rank goes first, and among equals the run that has waited longest for a claim. So every run gets one turn
before any gets a second, and a run with 10,000 ready steps gets no more places than one with three. See
[backpressure](backpressure.md).

**Retries and everything else take turns**, since [2C.5](../decisions/0012-fairness-after-an-outage.md). Runs whose next step is tried again (`retries > 0`) and all other runs are ranked separately,
and one of each kind is sent in turn. If only one kind is waiting, it gets every turn. The dispatcher remembers which kind it sent last, so this is also true with a single free place at a time.

*Next step* means the one with the smallest node ID among those that can be sent. A run with retries and other steps belongs to one kind at a time. The alternative was tried: to look for a retry among
all ready steps of each run took 83 ms in each pass with 40 runs of 1,000 ready steps, instead of 5.

**There are two queries, and the one with turns is used only while there are retries.** Without any, it would search all active runs for one in each pass: 4.0 ms instead of 2.5 with 1,000 of them. So the
orchestrator tells the dispatcher, which runs in the same process, when it has woken a step, and the dispatcher uses that query until it finds no more retries. If it is ever wrong about that, for example after a retry was lost with its worker, the
step takes part in the normal order. A new orchestrator assumes that there are some.

## Cost

| Data | The query and its transaction, median of 11 | Longest |
| --- | --- | --- |
| One run with 10,000 ready steps | 3.7 ms | 27 ms |
| The same, and 10,000 runs with 3 ready steps each | 4.4 ms | 7 ms |
| The same, but those 10,000 runs have nothing ready | 14.3 ms | 25 ms |

It looks only at as many runs as it needs, and uses `ix_steps_ready`, `ix_steps_claim` and `ix_runs_claim`. In each series the backlog
filled up from 0 to 20. With a full backlog, the query ends before it looks at any run. The third row is the worst case: running runs
that have waited longest, but only have steps in progress.

Runs that [only wait for a retry](retry-scheduling.md#parked-runs) aren't looked at. Beside 100,000 of them a pass takes [as long as
without](../benchmarks/phase-2c2.md#waiting-steps).

Shortly after very many steps became ready at once, the statistics of PostgreSQL still say "hardly any". It then chose ways that are only good for hardly any, and
read all ready steps for each run that it looked at. Two changes of 2C.2 take these choices away:

- For each run the query asks for **one** ready step and stops there (`LATERAL … LIMIT 1`). Before, it said `EXISTS`, which means the same: 80 ms instead of 4 with
  10,000 ready steps.
- `ix_steps_ready` contains only the ready steps **that were sent**. With all of them, PostgreSQL sometimes used it instead of `ix_steps_claim`, if it made its plan
  while a few hundred were ready, and kept that plan: 44 ms instead of 3.

A test makes the plan at 20 moments while 2,000 steps become ready, and counts the rows that are read later.
