# FlowForge: instructions for Claude Code

## Objective

A production-grade, distributed workflow automation platform, inspired by n8n, with its own
orchestration and execution engine. It is built in phases: see `docs/ROADMAP.md`.

## Current phase: none (Phase 1 accepted, Phase 2 not approved)

Phase 1, the core workflow execution engine, was accepted with the merge of PR 8: see `docs/acceptance/phase-1-acceptance.md`.
Its architecture is in `docs/decisions/0002` to `0008`. `docs/architecture/phase-2-readiness.md` contains proposals for
Phase 2, not decisions. Don't implement any of them before the owner approves the phase.

**Phase approval policy**

- Work only on the current phase. Never start the next one without the owner's explicit approval.
- Branches are named `phase-N-<topic>`. A phase may have several pull requests to `main`, if the owner
  agreed to the split.
- Never merge a pull request. The owner does that.
- On approval of a new phase, update this section, `docs/ROADMAP.md` and `docs/PROJECT_STATUS.md`.

## Stack

- Web: Next.js App Router, strict TypeScript, Tailwind CSS 4, Lucide. React Flow from Phase 3.
- API: Python 3.13, FastAPI, Pydantic, async SQLAlchemy with asyncpg, Alembic.
- Data: PostgreSQL 17, Redis 8 (Streams).
- Tooling: uv, npm, Ruff, mypy, ESLint, Prettier, Pytest, Vitest, Playwright, Docker Compose, GitHub
  Actions.

## Architecture constraints

Don't change these silently. A change needs the owner's agreement and a record in `docs/decisions/`.

1. PostgreSQL is the only source of truth. Losing everything in Redis must never lose a run.
2. Redis Streams only delivers tasks, from Phase 2. In Phase 1 PostgreSQL hands them out. Delivery is at least once, so every handler is idempotent.
3. A run always uses an immutable, published workflow version.
4. State is saved to PostgreSQL before a task is acknowledged, so runs survive a worker crash.
5. API, orchestrator, scheduler and workers have separate jobs: see
   `docs/architecture/service-responsibilities.md`.
6. Business rules live in `packages/core`, without FastAPI, SQLAlchemy, Redis or any input and output.
7. No Kubernetes, no paid external services, no extra microservices.

## Order of work

Findings with a deadline, from `docs/TECHNICAL_DEBT.md`:

- F-17, explicit Redis retries: before Redis carries any work.
- A policy for retention, sensitive data and credentials, approved by the owner: before several people use FlowForge.

## Layout

- `packages/shared`: settings, logging and database access for every Python process. `tables.py` has the tables,
  and `runs.py` saves what the core decided about a run. It may import the core, never the other way round.
- `packages/core`: the workflow format, node contracts, validation, state machines and planning. No input,
  output, clock or random values. `docs/architecture/execution-planning.md` says what the engine must do.
  A change of the format needs a new `schema_version`: see `docs/architecture/workflow-versioning.md`.
- `apps/api/flowforge_api`: the API. `apps/api/migrations`: Alembic. A new table needs a migration and a class in
  `tables.py`. A test compares them.
- `apps/web`: `app/` routes, `components/`, `lib/api.ts` (the only place that calls the API).
- `services/engine`: executes runs. `orchestrator.py` and `worker.py` never call each other. `handlers.py` has what the
  nodes do. Read `docs/architecture/execution-engine.md` before changing it.
- `services/scheduler`, `infrastructure/*`: descriptions only until their phase.
- `tests/demos` and `tests/benchmarks`: scripts that need Docker. `tests/integration` (Docker required) and `tests/e2e` (running stack required).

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
- Contents of workflows, inputs and outputs are never logged.
- Never change the state of a run or step except through `save_event`, `cancel_run` or `recover_run`: see
  `docs/architecture/transaction-boundaries.md`.
- Never execute a node inside a transaction, or before its `StepStarted` is committed. Lock the run before its steps and
  attempts. Change a run only together with an event, because the engine recognises changes by the last event.
- Cancelling must work without the definition and without an engine. Don't make it depend on a plan.
- A handler can't be interrupted. Start it only with `Worker._run_in_thread`, which limits their number.
- A node handler raises `NodeError` with a stable code and no data in the message, and says honestly whether it is
  `repeatable`.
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
