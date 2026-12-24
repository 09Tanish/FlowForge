# Known issues and limitations

- **No sign-in.** Anyone who can reach the ports can use the API. Compose publishes them on `127.0.0.1`
  only. Don't expose FlowForge to a network before Phase 5.
- **Workflows are created and started through the API only.** The interface shows them and can't change anything.
- **Only one engine process is supported.** It executes about 50 to 60 steps per
  second, however many places it has. Several on one large run are even slower. See the [measurements](benchmarks/phase-2a.md).
- **Without Redis no new step starts.** Runs wait and nothing is lost: see
  [Redis delivery](architecture/redis-delivery.md#limits). In Phase 1 Redis wasn't needed.
- **A step may be sent to Redis several times** if all workers are busy for longer than `ENGINE_RECONCILE_SECONDS`. The copies are
  refused.
- **After a crash, an interrupted step waits for its lease**, up to 30 seconds. Others continue at once.
- **A node may be executed twice if the engine dies during it.** Its result counts once. Outside effects can't be
  undone, not by cancelling either.
- **A node that exceeds its time can't be stopped**, only ignored. It keeps its place until it returns. If such nodes
  hold every place, the engine restarts itself. The built-in nodes only calculate, so this isn't expected with them.
- **A run that this release can't read stays as it is** and is tried again every minute, until it is cancelled. The log
  names it. This needs a missing node type or damaged rows, not a crash.
- **Workflows and inputs are stored as readable text.** FlowForge can't recognise a password in them. A
  published version can't be changed or deleted, so a secret in it stays there.
- **Nothing deletes runs**, and an archived workflow can't be reactivated through the API.
- **Undoing migration `0002` deletes all workflows and runs.** Make a backup first.
- **ESLint 9 is out of support.** The React plugin used by the Next.js lint configuration doesn't accept
  ESLint 10 yet. ESLint isn't part of the running app. Upgrade when the plugin does.
- **TypeScript stays at 6.0.** `typescript-eslint` doesn't accept 6.1 or newer yet.
- **The API address is compiled into the web image**, so each address needs its own build.
- **No Content-Security-Policy yet.** Other basic security headers are set. Planned for Phase 5.
- **Compose uses plain HTTP and one database user.** It is for development, not production.
- **Image tags are exact versions but not digests**, so a rebuilt tag could differ slightly.
- **The sidebar's collapsed state isn't remembered** after a reload.
