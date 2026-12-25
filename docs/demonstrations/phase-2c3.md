# Demonstration, milestone 2C.3

Three runs that fail in different ways, and what a person can do about them. Carried out on 2026-12-25 in a Compose project of its own, whose data was deleted afterwards.
**Everything between the lines was printed by the script**, from the public API. Nothing was edited.

```bash
uv run python tests/demos/retry.py H
```

It uses the stack of the [demonstrations of retries](phase-2c2.md), with a service that refuses requests and an open
[switch](../architecture/phase-2c-readiness.md#the-switch). Only the first and the third run need them. The list of failures works without. CI repeats it for every change, and stops if one line
isn't true. With `--keep` the stack stays, and the page is on http://localhost:13000/failures.

---

Everything goes through http://localhost:18100/api/v1. The lease is 5 seconds.

## H. Three failed runs, and what a person does about them

| | Step that failed | Attempts | Code | Why no other attempt | Review |
| --- | --- | --- | --- | --- | --- |
| The service refuses for good | Send the order | 3 | rate_limited | retries_exhausted | open |
| The input is wrong | Above 1000? | 1 | invalid_input_type | permanent | open |
| The deadline passes | None | - | - | deadline_exceeded | open |

- PASS: all three attempts are kept, newest first
- PASS: the filters find it
The review that was saved:

```json
{
  "status": "investigating",
  "note": "The shop has a new limit. Asked them to raise it.",
  "updated_at": "2026-12-25T19:43:41.002240Z"
}
```

- PASS: it isn't open any more
- PASS: it is among those that somebody looks at
- PASS: no run was changed by it

---

## The same in the web interface

The list, a few seconds later:

![Three failed runs with their steps, reasons and reviews](images/failures.png)

The first of them, with all its attempts and the review:

![A failure with three attempts and a review that says who was asked](images/failure-review.png)

On a screen 360 pixels wide:

![The same list on a phone, with one block for each failure](images/phone-failures.png)
