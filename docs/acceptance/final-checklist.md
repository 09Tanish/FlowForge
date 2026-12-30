# Checklist for the acceptance of the whole project

The phases are [accepted](phases-2e-to-5-acceptance.md). This list is for the owner, to try each journey on their own machine. Start as in the [README](../../README.md#run-it), with schedules. For credentials and webhooks, first set [`CREDENTIALS_KEY`](../api/credentials.md#the-key).
"Test" names what checks the same thing automatically: end-to-end tests are in `tests/e2e`, the others in `tests/integration`.

| | Journey | Try it | Test |
| --- | --- | --- | --- |
| ☐ 1 | Install and start | `docker compose --profile scheduling up --build --wait`, then http://localhost:3000 | `starts and shows live health from the API`, `test_stack.py` |
| ☐ 2 | Sign in | `create-admin`, sign in, choose a new password | `requires a new password before anything else` |
| ☐ 3 | Create a workflow visually | **Workflows**, new workflow, add nodes | `builds the order review visually, and runs both branches` |
| ☐ 4 | Configure and connect nodes | Drag from port to port, or choose the connection in the panel | The same, and `moves and undoes a node with the keyboard` |
| ☐ 5 | Validate and publish | **Check** with a mistake, correct it, **Publish** | The same |
| ☐ 6 | Execute by hand | **Run** with an input such as `{"total": 1250}` | The same |
| ☐ 7 | Schedule | **Schedules**, every minute, wait | `creates a schedule that fires, and shows its run` |
| ☐ 8 | Webhook | **Webhooks**, new webhook, copy the example with the secret into a terminal | `starts a run with a signed request to a new webhook` |
| ☐ 9 | Integrations | A workflow with *HTTP request: read* to a service of yours | `builds a workflow with HTTP and data nodes, and runs it`, `test_integrations.py`. **Real services: NOT RUN.** |
| ☐ 10 | History | **Executions**, with filters | `shows a real run from the list to the data of a step` |
| ☐ 11 | Find the failed step | Run with a missing field, open **Failures** | `explains why a run failed`, `reviews a failed run, only with the keyboard` |
| ☐ 12 | Timeline | Open a run: where its time went | `test_run_timeline.py` |
| ☐ 13 | Health of the system | **Dashboard**, then `docker compose stop worker` | `lists a real worker on the dashboard`. The warnings: unit tests only. |
| ☐ 14 | Versions | Change, publish again, open **Versions**. The old run still shows its own version. | `builds the order review visually…`, `test_workflows.py` |
| ☐ 15 | Continue after a crash | `docker compose kill worker` during a run, then `up -d` | `test_distributed_recovery.py`, [R1](../benchmarks/phase-2d4.md#results) |
| ☐ 15 | Continue a failed run | Only with `API_RETRIES_ENABLED=true`, which **stays off** without your separate approval | `continues a cancelled run, only with the keyboard` |
| ☐ 16 | Users and credentials | **Users**, **Credentials**, **Audit log** | `creates and disables a user, and notes it in the audit log`, `stores a credential, replaces its secret and disables it` |
| ☐ 17 | Back up and restore | The commands of the [guide](../architecture/backup-restoration.md#the-script) | `test_backup.py` |
| ☐ 18 | Remove the data of a run | As an administrator, open a run that has ended: **Remove the data** | `test_retention.py`, a unit test of the page |

Only Chromium was tested. Not tested: other browsers, screen readers, real external services, a real server.
