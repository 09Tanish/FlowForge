# FlowForge: instructions for Claude Code

## Objective

A production-grade, distributed workflow automation platform, inspired by n8n, with its own
orchestration and execution engine. It is built in phases: see `docs/ROADMAP.md`.

## Current phase: 2, distributed execution. 2A to 2D are accepted

`docs/decisions/0009-redis-delivery.md` has the accepted rules for the whole phase, P2-1 to P2-9, and `docs/ROADMAP.md` its five
milestones. 2A and 2B are accepted, and `docs/decisions/0010-distributed-workers.md` says how 2B is built.
The architecture of 2C is accepted: `docs/decisions/0011-retries-and-terminal-failures.md` and its pages, in four milestones. 2C.1, the rules
in the core, 2C.2, their execution, 2C.3, the list of failures with reviews, and 2C.4, recovery runs, are accepted, and so is 2C as a whole:
`docs/acceptance/phase-2c-acceptance.md`. The architecture of 2D is accepted, with O-1 to O-12:
`docs/decisions/0013-observability-and-reliability.md`. 2D as a whole is accepted with documented limitations: `docs/acceptance/phase-2d-acceptance.md`.
**On 2026-12-28 the owner authorized the local implementation of everything up to Phase 5 in one go**, on the branch `work/flowforge-complete`: `docs/MASTER_PROGRESS.md`,
`docs/REMAINING_WORK.md`, and the provisional choices in `docs/IMPLEMENTATION_DECISIONS.md`. Nothing of it is accepted by being built: 2E and Phases 3 to 5 aren't. It is in [PR 19](https://github.com/09Tanish/FlowForge/pull/19). Each push there starts GitHub Actions and uses the owner's quota.
`docs/decisions/0012-fairness-after-an-outage.md`, fairness between new runs and very many due retries, is built as 2C.5. Both are accepted. **`API_RETRIES_ENABLED` stays `false` by
default** until the owner approves opening it. The acceptance of 2C didn't do that. F-24 is corrected and accepted: `docs/reviews/f24-lock-starvation.md`.
Phase 1 was accepted with PR 8: see `docs/acceptance/phase-1-acceptance.md`.

**Phase approval policy**

- Work only on what the owner has approved. For the continuous run, that is everything up to Phase 5, locally.
- Branches are named `phase-N-<topic>`. A phase may have several pull requests to `main`, if the owner
  agreed to the split.
- Never merge a pull request. The owner does that.
- On approval of a new phase, update this section, `docs/ROADMAP.md` and `docs/PROJECT_STATUS.md`.

**Team workflow**, asked for by the owner for every milestone: `docs/development/team-workflow.md`. Independent work runs in parallel, in own worktrees, after the shared
contract is committed. Use as many developers as the work and the machine need, not more. Don't push while the owner says that the quota of GitHub Actions is used up.

## Stack

- Web: Next.js App Router, strict TypeScript, Tailwind CSS 4, Lucide. React Flow from Phase 3.
- API: Python 3.13, FastAPI, Pydantic, async SQLAlchemy with asyncpg, Alembic.
- Data: PostgreSQL 17, Redis 8 (Streams).
- Tooling: uv, npm, Ruff, mypy, ESLint, Prettier, Pytest, Vitest, Playwright, Docker Compose, GitHub
  Actions.

## Architecture constraints

Don't change these silently. A change needs the owner's agreement and a record in `docs/decisions/`.

1. PostgreSQL is the only source of truth. Losing everything in Redis must never lose a run.
2. Redis Streams only delivers hints about ready steps. Delivery is at least once, late and in any order. Nobody acts on a
   message before PostgreSQL has confirmed it.
3. A run always uses an immutable, published workflow version.
4. A message is acknowledged only after the claim is committed in PostgreSQL, or finally refused. From then on the lease
   protects the step.
5. API, orchestrator, scheduler and workers have separate jobs: see
   `docs/architecture/service-responsibilities.md`. One orchestrator is active, with its dispatcher. Any number of workers may run.
6. Business rules live in `packages/core`, without FastAPI, SQLAlchemy, Redis or any input and output.
7. No Kubernetes, no paid external services, no extra microservices.

## Order of work

Findings with a deadline: `docs/TECHNICAL_DEBT.md`.

## Layout

- `packages/shared`: settings, logging, database and Redis access for every Python process. `tables.py` has the tables,
  and `runs.py` saves what the core decided about a run. It may import the core, never the other way round.
- `packages/core`: the workflow format, node contracts, validation, state machines and planning. No input,
  output, clock or random values. `docs/architecture/execution-planning.md` says what the engine must do.
  A change of the format needs a new `schema_version`: see `docs/architecture/workflow-versioning.md`.
- `apps/api/flowforge_api`: the API. `apps/api/migrations`: Alembic. A new table needs a migration and a class in
  `tables.py`. A test compares them.
- `apps/web`: `app/` routes, `components/`, `lib/api.ts` (the only place that calls the API).
- `services/engine`: executes runs, as `orchestrator` or `worker` (`ENGINE_ROLE`). `orchestrator.py`, `dispatcher.py` and `worker.py` never call each
  other. `leadership.py` keeps one orchestrator active, and `registry.py` reports how a worker is doing. `handlers.py` has what the nodes do.
  `stream.py` has all commands to the stream. Read `docs/architecture/execution-engine.md`, `redis-delivery.md` and `distributed-workers.md`
  before changing it.
- `infrastructure/monitoring`: the optional Prometheus, used only with `docker-compose.monitoring.yml`. `infrastructure/backup`: the backup script.
  `infrastructure/grafana`: dashboards, made by `build.py`. `infrastructure/proxy` and `docker-compose.production.yml`: HTTPS on one server.
- `services/scheduler`: creates the runs of schedules and deletes old data, in a process of its own (`docker compose --profile scheduling up`).
- `tests/demos`, `tests/benchmarks` and `tests/reliability`: scripts that need Docker. `tests/integration` (Docker required) and `tests/e2e` (running stack required).

## Coding standards

- Write the smallest complete change. Add an abstraction when a second user of it exists.
- Python is fully typed (`mypy --strict`). TypeScript is strict, without `any`.
- Settings that every process needs are in `Settings` in `packages/shared`. A process adds its own in a
  subclass, such as `ApiSettings`. Add new ones to `.env.example` and, for
  containers, `docker-compose.yml`.
- Errors use the shape in `errors.py`. Never put a secret, stack trace or exception message in a
  response or log. Logs carry the exception's type and the places in our code it
  passed through. Log with `logger.exception`, and the formatter does the rest.
- API routes live under `/api/v1`. A breaking change needs a new version.
- A request uses one `transaction(request)` and answers after it. Lock the workflow or run before deciding about
  it. Read bodies with `read_json_object`, never without a limit.
- Contents of workflows, inputs and outputs are never logged. Notes of reviews neither.
- A review never changes a run, and nothing changes or creates a review except the API on request of a person: `failures.py`. There is no second place for failures:
  the list comes from `runs` and `step_attempts`.
- Never change the state of a run or step except through the functions of `runs.py` in `packages/shared` (`save_event`, `save_failure`, `cancel_run`,
  `expire_run`, `wake_runs`, `recover_run`, `correct_parked`, `create_recovery_run`): see
  `docs/architecture/transaction-boundaries.md`.
- Never execute a node inside a transaction, or before its `StepStarted` is committed. Lock the run before its steps and
  attempts. Change a run only together with an event, because the engine recognises changes by the last event.
- Only `wake_runs` and `retention.py` in `packages/shared` lock several runs in one transaction, and only with `SKIP LOCKED`. Nobody waits for a lock while holding another run.
- `runs.parked` says that a run only waits for a retry. Whatever makes a step waiting or ends the waiting saves it in the same statement.
- Whoever has to do something that is due queues for the run, with `lock_timeout` and holding nothing else, and looks again with the lock. `SKIP LOCKED` alone
  never reaches a busy run: see `docs/architecture/transaction-boundaries.md#when-a-run-is-always-in-use`.
- Only the dispatcher sends steps, and only it creates the stream or the group. Never send inside a transaction, or before the
  commit that made the step ready. Record `dispatched_at` only after Redis has confirmed, and only for the same attempt.
- Only a lease decides that an attempt is lost, never a heartbeat or the registry. The leadership saves work and isn't needed for correctness: whatever an
  orchestrator does has to be harmless if two of them do it.
- Whatever a process remembers about a run is compared with PostgreSQL under the lock, in every transaction, before anything is decided with it.
- Everything that waits while a process stops has a limit. Together they stay below `stop_grace_period`: see `docs/architecture/graceful-shutdown.md`.
- A process closes its pool with `close_database`, which first ends the counting of cancelled steps.
- A process has a fixed number of connections to PostgreSQL. Update the sum in `docs/architecture/distributed-workers.md` when it changes.
- Create Redis clients only with `create_redis`, which limits every command and repeats none. Wrap a pipeline in `bounded`.
- An uncertain answer never leads to an execution. Ask PostgreSQL again.
- Tests that stop or empty Redis use the fixture `own_redis`, never a shared or a developer's Redis. Tests of several processes use the fixture `cluster`.
- Cancelling must work without the definition, an orchestrator or a worker. Don't make it depend on a plan.
- A handler can't be interrupted. Start it only with `Worker._run_in_thread`, which limits their number.
- A node handler raises `NodeError` with a stable code and no data in the message. Its contract in the core says honestly whether it is `repeatable`,
  and lists the failures it reports. Neither the handler nor a workflow can say something else.
- What a failure means is decided in `FAILURE_RULES`, `decide_failure` and `decide_loss` only. The caller passes times and random numbers.
- A run that has ended never changes. It is continued by a new one, only through `create_recovery_run`, which lets the core decide: `docs/architecture/linked-recovery.md`. Never start a recovery
  or confirm a step without a person.
- The outputs of a `reused` step are in the run named by `reused_from_run_id`, always directly. Whoever reads `step_outputs` joins with `coalesce(steps.reused_from_run_id, steps.run_id)`.
- Runs are deleted and emptied only through `delete_chain` and `empty_chain`, always a whole chain: `docs/architecture/retention.md`. What isn't reviewed or hasn't ended is never deleted. `RETENTION_ENABLED`
  stays `false` by default. Whoever saves something about a run that has ended locks it with `FOR KEY SHARE`, so that it isn't deleted meanwhile.
- What a step does outside is identified by the first run of its chain: `task.operation`.
- A connector reaches the network only through `network.request`, ends by itself before its step does, and never saves, logs or returns a secret:
  `docs/development/connectors.md`.
- A new state, outcome, event, code or reason needs a migration: the tables check them. If older engines would misread it, they have to be refused, as migration `0007` does.
- The API saves, publishes and starts format 2 only through `check_format_allowed` and `_read_draft`, and continues runs only after `check_recovery_allowed`. They ask the switch and the registry.
- Format 1 must behave as in the accepted release: `packages/core/tests/compatibility.py` compares them.
- Metrics: `docs/architecture/metrics.md`. Only `metrics.py` knows Prometheus. The engine measures through the `Monitor`. Count what PostgreSQL saves only after the commit (`when_committed`). A label has a fixed
  list in `metric_catalogue.py`, never an ID, a name or a message. Nothing is decided by a metric, and nothing fails because of one. A new metric needs a row in the catalogue and a test.
- A new route or node type changes the number of series: `uv run python packages/shared/tools/count_series.py`.
- Name the operation of each `storage.transaction("claim")`, one of `OPERATIONS`.
- Every schema change is a migration with a working downgrade. Never edit a merged migration.
- The interface never shows invented data, and says so when something isn't built.
- Status is never shown by colour alone. Everything works by keyboard and at 360 px wide.
- Never commit secrets. Commit `uv.lock` and `package-lock.json` with dependency changes.

## Testing requirements

- New behaviour and bug fixes come with a test that fails without them.
- Don't replace PostgreSQL or Redis with mocks in integration tests.
- Never skip, weaken or disable a failing check to get a green build. Report failures as they are.

## Commands

Python, from the root:

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run pytest tests/integration
```

From `apps/web`:

```bash
npm ci
npm run lint
npm run format:check
npm run typecheck
npm test
```

From the root, then `tests/e2e`:

```bash
docker compose up --build --wait
cd tests/e2e
npm ci
npm run typecheck
npx playwright install chromium
npm test
```

## Documentation rules

Update documents in the same pull request as the change:

- Behaviour, commands or settings: `README.md`, `docs/development/`, this file.
- Endpoints: `docs/api/`.
- Structure or data flow: `docs/architecture/`. Keep "implemented" and "planned" clearly apart.
- A decision that is costly to reverse: a new numbered file in `docs/decisions/`.
- Finished work: `docs/PROJECT_STATUS.md`. Limitations: `docs/KNOWN_ISSUES.md`.
- Open findings: `docs/TECHNICAL_DEBT.md`. Remove one only when it is corrected and proven.
- An accepted phase: a record in `docs/acceptance/`. Don't rewrite an accepted record.
