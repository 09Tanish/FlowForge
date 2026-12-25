# Phase 2C acceptance

**Status: awaiting owner approval.** Milestones 2C.1, 2C.2 and 2C.3 are accepted. This record is about 2C.4 and 2C as a whole. It was written on 2026-12-25 in the pull request of 2C.4, so it can't
contain its own commit or its CI run.

> **Limit on independence.** The same AI session designed, wrote and tested all of 2C. No other person or separate session has reviewed it.

## What the owner is asked

| Question | Recommendation |
| --- | --- |
| Is 2C.4 accepted, with its [additions](../reviews/phase-2c4-verification.md#what-is-more-than-the-design)? | **Yes** |
| Is 2C accepted as a whole? | **Yes, as built and switched off** |
| Is [decision 0012](../decisions/0012-fairness-after-an-outage.md) accepted, and built as 2C.5 before 2D? | **Yes** |
| Is the switch `API_RETRIES_ENABLED` opened? | **Not yet.** After 2C.5, and with a tested backup. No built-in node has temporary failures, so before the connectors of Phase 4 only recovery runs would gain from it. |

## What was required and what exists

| Requirement | State | Evidence |
| --- | --- | --- |
| Policies, classification and format 2 | Accepted | [2C.1](../reviews/phase-2c1-verification.md) |
| Waiting, waking, deadlines, limits for lost attempts | Accepted | [2C.2](../reviews/phase-2c2-verification.md) |
| List of failures and reviews | Accepted | [2C.3](../reviews/phase-2c3-verification.md) |
| Recovery runs, with confirmations | Built | [2C.4](../reviews/phase-2c4-verification.md), [ten demonstrations](../demonstrations/phase-2c4.md) |
| Format 1 behaves as before | PASS | T-16, and 2B's own data in the [update](../reviews/phase-2c4-verification.md#the-update-from-2b) |
| Way back, as long as nothing new was used | PASS | [Update](../reviews/phase-2c4-verification.md#the-update-from-2b), section 5 |
| Backup and restoration | PASS, with throwaway data | [Update](../reviews/phase-2c4-verification.md#the-update-from-2b), section 9 |
| Off by default | PASS | T-22, `.env.example`, `docker-compose.yml` |

## T-1 to T-28

All of them ran again on 2026-12-25 with the code of this branch, with real PostgreSQL and Redis. The scenarios are described in the [plan](../architecture/phase-2c-readiness.md#test-plan). A number
in brackets says how many cases a test has.

@@MATRIX@@

## Goals for the speed

All were measured again: [benchmark](../benchmarks/phase-2c4.md#the-benchmarks-of-2c-once-more).

| Goal | Result |
| --- | --- |
| Nine goals for waiting steps, waking, the dispatcher, cancelling, failures and idle processes | PASS. A single one of 300 requests for the first page of failures took 95 ms instead of 50. |
| At most 5 % fewer steps per second than 2B | **PASS over all twelve rounds, 1.6 to 4.2 % fewer. FAIL in the first of three series, 5 to 13 % fewer.** |
| Small new runs beside 10,000 due retries | No goal. **30 seconds in the middle, up to a minute.** [Decision 0012](../decisions/0012-fairness-after-an-outage.md) |
| Continuing a run | No goal. 21 ms with 10 steps, **0.8 s with 10,000, in one transaction** |

## What is guaranteed

- A step has one accepted outcome in its run, and a reused step is never executed again.
- A run that has ended never changes. It is continued by at most one other run, however many people ask at once.
- What may have happened outside is only repeated if its node is declared harmless to repeat, or if a person confirmed exactly this step.
- Waiting, deadlines and links are in PostgreSQL. They survive the loss of Redis and of every process.

**Not guaranteed:** that something outside happens exactly once. That the reused data is still current. That a run can be continued if its missing result can't be produced again.

## What stays open

- [Decision 0012](../decisions/0012-fairness-after-an-outage.md): very many retries at once make new runs wait.
- [Technical debt](../TECHNICAL_DEBT.md) and [known issues](../KNOWN_ISSUES.md). None is about the correctness of execution.
- The policy for retention, sensitive data and credentials, before several people use FlowForge.

## Ready for 2D?

**Yes, technically.** 2D, metrics and dashboards, needs nothing that is missing. The recommendation is to build 2C.5 first, so that the dashboards show an order that stays. 2D needs an approval of its own.
