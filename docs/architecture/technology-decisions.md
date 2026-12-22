# Technology decisions

The stack was set by the project owner. This page records why it fits, and the choices made within it.
The core architecture decision has its own record:
[0001](../decisions/0001-postgres-truth-redis-delivery.md).

| Choice | Reason |
| --- | --- |
| PostgreSQL | Transactions and unique constraints give reliable run state and idempotency. |
| Redis Streams | Consumer groups, acknowledgements and redelivery, without a separate broker. |
| FastAPI and Pydantic | Typed validation, and OpenAPI from the same types. |
| Next.js App Router | Static pages with client-side status, in a small standalone server. |
| Docker Compose | Enough for this scale. Kubernetes is excluded on purpose. |

## Choices made in Phase 0

- **asyncpg** for the API and migrations. Psycopg's async mode doesn't work with the default event loop
  on Windows, which would break running the API there without Docker.
- **Separate connection settings**, not one URL. A password can then hold any character, because
  SQLAlchemy does the escaping.
- **Migrations run in their own container**, not when the API starts. Several API copies then can't
  race, and a failed migration stops the release.
- **An empty baseline migration.** It proves the tooling without guessing at Phase 1 tables.
- **No stack traces or exception messages in logs**, because they can carry credentials. An error is
  logged as its type and the places in FlowForge code it passed through, with the same for its causes.
  This also covers startup, shutdown and migrations.
- **The browser calls the API directly.** The address is compiled into the web image, so changing it
  needs a rebuild.
- **The font is an npm package**, so a build doesn't depend on a font service.
- **Redis writes to an append-only file.** That shortens recovery, but nothing may rely on it.
- **uv and npm lockfiles, and exact image tags**, for repeatable builds.
- **TypeScript 6 and ESLint 9**, not the newest majors, because the Next.js lint configuration doesn't
  support those yet. See [known issues](../KNOWN_ISSUES.md).
