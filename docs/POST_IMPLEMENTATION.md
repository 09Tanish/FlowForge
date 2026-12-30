# After the implementation

Optional ideas. None is needed for a phase, and none was built.

| Idea | Gain | Found in |
| --- | --- | --- |
| Restore a state of the database from any moment (point-in-time recovery) | Less is lost with a broken disk | [Backup](architecture/backup-restoration.md) |
| Test a credential from the interface | A mistake is seen before a run fails | Phase 4 |
| OAuth 2 for credentials | Services that offer nothing else | Phase 4 |
| Enter the result of a failed step by hand | A run goes on although its step can't be repeated | [Connectors](architecture/connectors.md) |
| Rename or delete a webhook in the interface | Today it can only be disabled there | Phase 4 |
| Metrics of the scheduler | Late occurrences are seen without looking at the log | 2E |
| Names instead of IDs in the audit log | Easier to read | Phase 5 |
| Search for workflows, and more than 200 in the list | Large installations | Phase 3 |
| Warn about unsaved changes when going back in the browser | Today only closing the page warns | Phase 3 |
| Rights for single workflows, a second factor, single sign-on | Larger teams | Phase 5 |
| One request that cancels many runs | [F-26](TECHNICAL_DEBT.md) | 2D.4 |
| OpenTelemetry | Follows a request through several systems. Postponed by O-4 | 2D |
