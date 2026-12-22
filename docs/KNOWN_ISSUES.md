# Known issues and limitations

- **No sign-in.** Anyone who can reach the ports can use the API. Compose publishes them on `127.0.0.1`
  only. Don't expose FlowForge to a network before Phase 5.
- **Runs aren't executed yet.** They stay `pending` until Phase 1C.2.
- **Workflows and inputs are stored as readable text.** FlowForge can't recognise a password in them. A
  published version can't be changed or deleted, so a secret in it stays there.
- **Nothing deletes runs**, and an archived workflow can't be reactivated through the API.
- **Undoing migration `0002` deletes all workflows and runs.** Make a backup first.
- **ESLint 9 is out of support.** The React plugin used by the Next.js lint configuration doesn't accept
  ESLint 10 yet. ESLint isn't part of the running app. Upgrade when the plugin does.
- **TypeScript stays at 6.0.** `typescript-eslint` doesn't accept 6.1 or newer yet.
- **The API address is compiled into the web image**, so each address needs its own build.
- **No Content-Security-Policy yet.** Other basic security headers are set. Planned for Phase 5.
- **A Redis command to a hung server is retried ten times**, the client's default, so it can take many
  times `DEPENDENCY_TIMEOUT_SECONDS`. Readiness has its own limit. Decide on retries when Phase 1 or 2
  first sends commands.
- **Compose uses plain HTTP and one database user.** It is for development, not production.
- **Image tags are exact versions but not digests**, so a rebuilt tag could differ slightly.
- **The sidebar's collapsed state isn't remembered** after a reload.
