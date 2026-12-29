# Known issues and limitations

- **Not ready for several people.** Everybody has to [sign in](architecture/security.md), and there is an approved [policy for old and sensitive data](architecture/retention.md).
  But the usual Compose file has no HTTPS and publishes all ports on `127.0.0.1` only. Leave it so. The [production file](development/deployment.md) has HTTPS, but was never deployed.
- **Old data is only deleted if `RETENTION_ENABLED` is `true` and a scheduler runs.** Otherwise runs, events, occurrences of schedules and the audit log grow for good. Failed runs that nobody reviews always stay. See [deleting old data](architecture/retention.md).
- **One run executes at most about 145 steps per second** with 4 workers on the [measured machine](benchmarks/phase-2d3.md), because its steps wait for each other while they are
  saved. Many runs together get faster with more workers. See the [measurements](benchmarks/phase-2b.md).
- **PostgreSQL's default of 100 connections is enough for 11 workers** with the default settings: see
  [the limits](architecture/distributed-workers.md#limits-of-everything).
- **If a whole machine disappears, PostgreSQL keeps its connections for about two hours**, which is the default of Linux. They hold no locks, but count
  towards the limit of 100. `tcp_keepalives_idle` on the server shortens it. With Compose, everything runs on one machine.
- **After an update from milestone 2A, the old container `engine` keeps running** until `docker compose up --remove-orphans` removes it.
- **The orchestrator needs a direct connection to PostgreSQL.** Behind a proxy that shares connections between clients, such as PgBouncer with transaction
  pooling, none would stay active: see [dispatcher ownership](architecture/dispatcher-ownership.md#the-lock).
- **During an update, a step may wait 10 seconds or more** for a worker that knows its type of node: see
  [workers that differ](architecture/distributed-claiming.md#workers-that-differ).
- **After an outage of PostgreSQL, workers are shown as offline** until each has reported again, at most 5 seconds later.
- **Without Redis no new step starts.** Runs wait and nothing is lost: see
  [Redis delivery](architecture/redis-delivery.md#limits). In Phase 1 Redis wasn't needed.
- **A step may be sent to Redis several times** if all workers are busy for longer than `ENGINE_RECONCILE_SECONDS`. The copies are
  refused.
- **After a crash, an interrupted step waits for its lease**, up to 30 seconds, and for [a
  moment](architecture/crash-recovery.md#when-a-lost-attempt-is-noticed) until the orchestrator notices it. Others continue at once.
- **While somebody keeps a run locked and stands still, the recovery of other runs may come up to 2.5 seconds later** for each such run. PostgreSQL
  ends such a transaction of a FlowForge process after 10 seconds, but not that of a person with another program.
- **A node may be executed twice if its worker dies during it.** Its result counts once. Outside effects can't be
  undone, not by cancelling either.
- **A node that exceeds its time can't be stopped**, only ignored. It keeps its place until it returns. If such nodes
  hold every place, the worker restarts itself. The built-in nodes only calculate, so this isn't expected with them.
- **A run that this release can't read stays as it is** and is tried again every minute, until it is cancelled. The log
  names it. This needs a missing node type or damaged rows, not a crash.
- **Workflows and inputs are stored as readable text.** FlowForge can't recognise a password in them. A
  published version can't be changed or deleted, so a secret in it stays there.
- **[Connectors](architecture/connectors.md) were only tried against servers of the tests**, never a real provider. They use no proxy, have no
  OAuth, and their URL can't be built from the input. A secret that somebody writes into another setting than a credential isn't recognised.
- **A step with an outcome that is unknown can't be given its result by hand.** If the effect happened, finish the run by hand.
- **Nothing limits how often a [webhook](api/webhooks.md) is delivered**, apart from the signature.
- An archived workflow can't be reactivated through the API.
- **Automatic retries and deadlines are built, but switched off.** `API_RETRIES_ENABLED` stays `false` until the owner opens it. **Don't open it for
  data that you need**: from the first draft in format 2 on, there is no way back to an older release except a backup. See [the
  switch](architecture/phase-2c-readiness.md#the-switch).
- **Undoing migration `0005` refuses if anything of format 2 exists.** Otherwise it removes the reasons why steps failed for good, and nothing else.
- **Continuing a failed run is built, but switched off**, for every workflow. Until the switch is opened, a new run has to do everything again, also [effects outside
  FlowForge](architecture/execution-engine.md). After the first recovery run, only a backup leads back to an older release: see [going back](architecture/phase-2c-readiness.md#going-back).
- **Reused results may be out of date.** They are as old as the run they come from, also prices, times and access tokens: see [recovery
  safety](architecture/recovery-safety.md#reused-data-may-be-out-of-date).
- **A handler of a run that has ended may still finish its work outside** while a recovery is already executing the same step again. That is why interrupted steps need a confirmation.
- **Undoing migration `0007` refuses if there are recovery runs.**
- **Nobody knows who wrote a review**, and the last change replaces the one before without a trace. The interface warns if somebody else has changed it meanwhile, the API doesn't.
- **A page of failures is slow if it has many different, very large workflows**, because the names of the steps are only in the workflow: half a second with 20 different ones of 10,000
  steps each. See the [measurement](benchmarks/phase-2c3.md#names-of-steps).
- **Undoing migration `0006` refuses if there are reviews**, because it would delete them. The release before it works with these tables as they are.
- **After an outage of FlowForge, due retries wait for [places](architecture/retry-scheduling.md#places)** if more than 1,000 runs are active. The interface shows "waiting" with a time that has
  passed, and doesn't say why. It can only happen with the switch open.
- **A retry can repeat an effect outside FlowForge** if a node wrongly says that nothing has happened. A stable
  [operation](architecture/retry-policy.md#four-identities) is given to each node, but only the service can recognise a repetition.
- **Undoing migration `0002` deletes all workflows and runs.** Make a backup first.
- **Stop the orchestrator and all workers before you restore a backup.** They remember runs by the number of the last event. If one stays alive, it can't
  tell that the restored run has the same numbers but another history.
- **ESLint 9 is out of support.** The React plugin used by the Next.js lint configuration doesn't accept
  ESLint 10 yet. ESLint isn't part of the running app. Upgrade when the plugin does.
- **TypeScript stays at 6.0.** `typescript-eslint` doesn't accept 6.1 or newer yet.
- **The API address is compiled into the web image**, so each address needs its own build.
- **Compose uses plain HTTP and one database user.** It is for development, not production.
- **Image tags are exact versions but not digests**, so a rebuilt tag could differ slightly.
- **The sidebar's collapsed state isn't remembered** after a reload.
