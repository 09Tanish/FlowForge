# Adding a connector

The [connectors](../architecture/connectors.md) that exist, and their rules.

A connector is a node type whose handler talks to something outside. It is code of FlowForge: there is no
runtime for code of users, and no marketplace.

1. **Contract** in the core (`connectors.py`): settings with strict limits, ports, `repeatable`, the failures that
   it reports. No input or output. `repeatable=True` only if doing it twice does no harm, even at the same time.
2. **Handler** in the engine, added to `BUILTIN_HANDLERS`. Raise `NodeError` with a code and no data in the message:
   no URL with a query, no header, body or secret. Report `dependency_unavailable`, `rate_limited` or
   `authentication_failed` only if nothing happened outside: those let a step repeat that must not repeat.
3. **End by itself.** A handler runs in a thread that nothing can stop. Every wait needs a limit below
   `task.context.max_seconds`, also for a service that answers byte by byte, and it has to end when
   `task.context.stop` is set. `network.request` does all of this. A client library that can't promise it can't be
   used in a thread: it needs the [child process](../architecture/phase-2-readiness.md#isolation-of-connectors-and-foreign-code),
   which isn't built.
4. **Network** only through `network.request`, which checks where it goes. A new protocol needs the same checks.
5. **Secrets** only through `task.context.credential`. Never save, log or return one.
6. **Identity:** send `task.operation` as the idempotency key, if the service has such a thing.

## Contract tests

Every connector needs, against a server of the test (`tests/integration/service.py`), never a real service:

- Success, and the settings and inputs that are refused.
- Every status or error to its code, and for a type that isn't repeatable which of them leave a doubt.
- A service that is slow to answer, one that writes slowly, and one that sends too much.
- A request that is ended by `stop`.
- A secret that the service sends back, and a host that the credential doesn't list.

`services/engine/tests/test_connectors.py` has these for HTTP. A new type also changes the
[number of series](../architecture/metrics-catalogue.md): `uv run python packages/shared/tools/count_series.py`.
