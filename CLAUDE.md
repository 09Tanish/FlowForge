# FlowForge: instructions for Claude Code

## Objective

A production-grade, distributed workflow automation platform, inspired by n8n, with its own
orchestration and execution engine. It is built in phases: see `docs/ROADMAP.md`.

## Current phase: none active

Phase 0 is accepted and merged: see `docs/acceptance/phase-0-acceptance.md`. The architecture
of Phase 1 is decided in `docs/decisions/0002` to `0005`, but the owner hasn't approved its start. Don't
write Phase 1 code before then.

**Phase approval policy**

- Work only on the current phase. Never start the next one without the owner's explicit approval.
- Each phase has its own branch, `phase-N-<topic>`, and one pull request to `main`.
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

- F-09, a lock for concurrent migrations: before the first application table.
- F-15, safe logging of failed background work: before the first background task or thread.
- F-17, explicit Redis retries: before Redis carries any work.

## Layout

- `apps/api/flowforge_api`: the API. `apps/api/migrations`: Alembic.
- `apps/web`: `app/` routes, `components/`, `lib/api.ts` (the only place that calls the API).
- `services/*`, `packages/*`, `infrastructure/*`: descriptions only until their phase.
- `tests/integration` (Docker required) and `tests/e2e` (running stack required).

## Coding standards

- Write the smallest complete change. Add an abstraction when a second user of it exists.
- Python is fully typed (`mypy --strict`). TypeScript is strict, without `any`.
- All settings go through `Settings` in `config.py`. Add new ones to `.env.example` and, for
  containers, `docker-compose.yml`.
- Errors use the shape in `errors.py`. Never put a secret, stack trace or exception message in a
  response or log. Logs carry the exception's type and the places in our code it
  passed through. Log with `logger.exception`, and the formatter does the rest.
- API routes live under `/api/v1`. A breaking change needs a new version.
- Every schema change is a migration with a working downgrade. Never edit a merged migration.
- The interface never shows invented data, and says so when something isn't built.
- Status is never shown by colour alone. Everything works by keyboard and at 360 px wide.
- Never commit secrets. Commit `uv.lock` and `package-lock.json` with dependency changes.

## Testing requirements

- New behaviour and bug fixes come with a test that fails without them.
- Don't replace PostgreSQL or Redis with mocks in integration tests.
- Never skip, weaken or disable a failing check to get a green build. Report failures as they are.

## Commands

From `apps/api`:

```bash
uv sync
uv run ruff check ../.. && uv run ruff format --check ../..
uv run mypy flowforge_api migrations tests
uv run pytest
uv run pytest -c pyproject.toml ../../tests/integration
```

From `apps/web`:

```bash
npm ci
npm run lint && npm run format:check && npm run typecheck && npm test
```

From the root, then `tests/e2e`:

```bash
docker compose up --build --wait
cd tests/e2e && npm ci && npx playwright install chromium && npm test
```

## Documentation rules

Update documents in the same pull request as the change:

- Behaviour, commands or settings: `README.md`, `docs/development/`, this file.
- Structure or data flow: `docs/architecture/`. Keep "implemented" and "planned" clearly apart.
- A decision that is costly to reverse: a new numbered file in `docs/decisions/`.
- Finished work: `docs/PROJECT_STATUS.md`. Limitations: `docs/KNOWN_ISSUES.md`.
- Open findings: `docs/TECHNICAL_DEBT.md`. Remove one only when it is corrected and proven.
- An accepted phase: a record in `docs/acceptance/`. Don't rewrite an accepted record.
