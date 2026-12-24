# Consumer groups

One stream, one group `workers`, one consumer for each worker process. Its name is the random ID of the process. The code is `services/engine/flowforge_engine/stream.py`.

## Life of a message

```mermaid
stateDiagram-v2
  [*] --> Waiting: XADD
  Waiting --> Delivered: XREADGROUP
  Delivered --> [*]: XACKDEL after claim or refusal
  Delivered --> Delivered: 10 s without an answer, another worker takes it over
  Delivered --> Waiting: XNACK by a worker that stops
  Waiting --> [*]: expired after 60 s
  Delivered --> [*]: expired after 60 s
```

## Commands

| Command | Used for |
| --- | --- |
| `XREADGROUP GROUP workers <id> COUNT <free> BLOCK 2000 CLAIM 10000 STREAMS <name> >` | Read new messages, and before them those that another consumer has left for 10 seconds. One command does both, and it also wakes up when a message becomes old enough. |
| `XACKDEL`, with `XLEN` | Acknowledge and remove in one step. Removing matters: an acknowledged message would otherwise stay in the stream. The length tells the worker when the dispatcher should [refill](backpressure.md#fairness). |
| `XNACK … SILENT` | A worker that stops gives back what it hasn't claimed. The next one gets it at once instead of after 10 seconds. |
| `XGROUP DELCONSUMER` | A worker that stops removes its name. Names of killed ones are removed after an hour, if they have nothing pending. |
| `XTRIM MINID … DELREF` | Remove expired messages, also from the lists of the consumers |
| `XGROUP CREATE … 0 MKSTREAM` | Create what is missing. From `0`, so that messages that are already there aren't skipped. |
| `XADD …:signal MAXLEN 1`, `XREAD BLOCK` | The [signal](distributed-workers.md#the-way-of-one-step) of a worker, and the dispatcher that waits for it. In a stream of its own, without a group. |

## When a message is acknowledged

| PostgreSQL says | Acknowledged | Executed |
| --- | --- | --- |
| The claim was saved | Yes, just after the execution began | Yes |
| The message is [out of date](message-contracts.md#why-the-attempt-number) | Yes | No |
| It can't be read, so PostgreSQL isn't asked | Yes | No |
| **Nothing**, or the connection breaks | **No.** The worker keeps the message and asks again. | No |
| The run can't be continued by this release | No. It expires, and the step is sent again after the run was set aside. | No |
| This worker doesn't know the type of node, [another one does](distributed-claiming.md#workers-that-differ) | No. After 10 seconds another worker gets it. | No |

**If the answer to a commit is lost**, the claim may or may not have been saved. The worker doesn't execute the step. It asks
again with the same message. If the claim wasn't saved, it succeeds now. If it was, the attempt exists already, the message is
refused as a `duplicate`, and the lease ends that attempt. The step is then repeated with the next number.

**The acknowledgement itself may fail.** Nothing depends on it. The message comes again and is refused. The execution doesn't wait for the
answer.

## Only as many as there are places

A worker asks for as many messages as it has free places, and for none if it has none. What it has received but not yet claimed waits in
its memory, and never exceeds the free places. If it is killed, Redis hands those to others after 10 seconds.

## Repair

| Missing | Who notices | What happens |
| --- | --- | --- |
| The group | The worker gets `NOGROUP` at once, even in the middle of a read | The dispatcher creates it from the oldest message. What was already delivered comes again and is refused. |
| The stream | The same, or `XADD NOMKSTREAM` adds nothing | [All ready steps are sent again](dispatch-reconciliation.md#loss-of-everything) |
| Redis | An error within the limit | Pauses of up to 5 seconds, then one of the two above |

Only the dispatcher creates anything, apart from the stream for signals. A worker that finds nothing wakes it up and waits.
