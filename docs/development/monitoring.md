# Monitoring

Every process can say how it is doing, as numbers for [Prometheus](https://prometheus.io). This is optional and switched off. The usual `docker compose up` measures nothing,
opens no port for it and starts no Prometheus. What each number means is in the [catalogue](../architecture/metrics-catalogue.md).

## Switch on

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up --build --wait
```

This starts the API, the orchestrator and the workers again, with port 9100 open inside the networks of the containers, Prometheus and Grafana. Data and running
workflows are kept, as with every restart. `--scale worker=4` works as usual: each worker is found within 10 seconds.

`METRICS_PORT` in `.env` has no effect on containers, with or without the second file. Only the second file switches them on.

To leave out both `-f` from every command, add this line to `.env`. On Windows, write `;` instead of `:`.

```bash
COMPOSE_FILE=docker-compose.yml:docker-compose.monitoring.yml
```

| | Value | Where |
| --- | --- | --- |
| Page of Prometheus | http://localhost:9090, only on your machine | `PROMETHEUS_PORT` in `.env` |
| Page of Grafana | http://localhost:3001, only on your machine | `GRAFANA_PORT` in `.env` |
| Asked every | 15 seconds, with a limit of 5 | `infrastructure/monitoring/prometheus.yml` |
| Kept for | 15 days, but about 2 GB at most, in the volume `prometheus-data` | the same file |
| Largest answer of a process | 5,000 series and 2 MB. Above that, Prometheus shows it as down. | the same file |

**Keep it at one or two readers and every 15 seconds.** The process that does the work also writes the answers. Compared with one reader every 15 seconds, five every second cost about 5 % more of the throughput, and twenty 15 %:
[measured](../benchmarks/phase-2d1.md#several-readers).

After a change of `prometheus.yml`, check it, then restart Prometheus:

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml run --rm --no-deps --entrypoint promtool prometheus check config /etc/prometheus/prometheus.yml
```

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml restart prometheus
```

## Check

1. http://localhost:9090/targets shows one line for each container of `api`, `orchestrator` and `worker`, all **UP**.
2. The numbers themselves, as text. Several workers answer in turn. The names `api` and `orchestrator` work too.

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml exec prometheus wget -qO- http://worker:9100/metrics
```

## Charts

http://localhost:3001 opens **1 Platform overview**, and has a link to each of the [nine dashboards](../architecture/operational-dashboards.md). Everybody who can open the page may look at everything, and nobody
can change anything there: there is no sign-in, no administrator, and the dashboards are files. "No data" is right for what never happened, such as failures by code before the first failure.

## Alerts

http://localhost:9090/alerts shows 22 rules, and which of them are active. **Nobody is told**: for that, connect an [Alertmanager](https://prometheus.io/docs/alerting/latest/alertmanager/), which FlowForge doesn't bring.
`severity: wake` means that somebody has to look now, `morning` that it can wait. Each rule says what to do. The limits are proposals: they were checked with made-up numbers, and with one healthy
platform under load, where none was active. Whether they are right for your load is something only your load can show.

### Check a change

This proves that every rule becomes active when it should, and not before:

```bash
docker run --rm --network none -v "$PWD/infrastructure/monitoring:/etc/prometheus:ro" --entrypoint promtool prom/prometheus:v3.17.0 test rules /etc/prometheus/alerts.test.yml
```

## Useful questions

Enter them on http://localhost:9090/query. The [plan for the dashboards](../architecture/operational-dashboards.md) has more, and says what to do about the answers.

| Question | Query |
| --- | --- |
| Which processes answer? | `sum by (job) (up)` |
| Is exactly one orchestrator active? | `sum(flowforge_leader)` |
| How many runs are waiting, running or parked? | `max by (state) (flowforge_runs)` |
| How busy are the workers? 1 is full. | `sum(flowforge_worker_places_used) / sum(flowforge_worker_places)` |
| Where does the time of a step go? P95 of each phase | `histogram_quantile(0.95, sum by (le, phase) (rate(flowforge_step_phase_seconds_bucket[5m])))` |

An empty answer to the last one means that no step was executed in the last five minutes.

## Switch off

Start as usual. `--remove-orphans` removes Prometheus and Grafana, and the other containers start again without the port. If you put `COMPOSE_FILE` in `.env`, remove it first.

```bash
docker compose up --build --wait --remove-orphans
```

The numbers that were collected stay in their volume. To delete them:

```bash
docker volume rm flowforge_prometheus-data
```

## Processes without containers

Set `METRICS_PORT` for each process, with **a port of its own**. In `.env` it would be the same for all, and only the first one would get it.

```bash
METRICS_PORT=9101 ENGINE_ROLE=worker uv run --env-file .env python -m flowforge_engine
```

```bash
curl http://127.0.0.1:9101/metrics
```

The Prometheus of the Compose file asks containers only.

## If something is wrong

| What you see | Reason and what to do |
| --- | --- |
| `Metrics are not available` in the log | Usually another process has the port. FlowForge works without metrics then. Choose another `METRICS_PORT` and start the process again. |
| Compose says that port 9090 or 3001 is in use | Set `PROMETHEUS_PORT` or `GRAFANA_PORT` in `.env`. |
| A target is **DOWN** with `connection refused` | The process is starting or stopped, or it runs without metrics: look at its log. |
| A target is **DOWN** with `sample limit exceeded` or `body size limit exceeded` | A process has far more series than [planned](../architecture/metrics-catalogue.md#how-many-series-that-is). That is a mistake in FlowForge. |
| A worker is missing on the page | Docker names running containers only, so one that is gone disappears within a minute. Compare `sum by (job) (up)` with the number you started. Only if none of a service is left, the last ones stay, as **DOWN**. |
| Numbers of the orchestrator are missing | Only the active one has those about all runs. Look at `sum(flowforge_leader)`. |

## Security

**Neither `/metrics` nor the pages of Prometheus and Grafana have a sign-in. Never publish any of them**, and keep `METRICS_HOST` at `127.0.0.1` outside containers. The numbers contain no names, IDs or contents, but they tell how
the installation is used. Whoever has to look from another machine uses a tunnel, such as `ssh -L 9090:127.0.0.1:9090 <server>`.

- Port 9100 isn't published. The other containers of the project can read it, also `web`, `postgres` and `redis`. On Linux, so can programs on the same machine, through the address of a container.
- Prometheus has a network of its own with the three services. It can't reach PostgreSQL or Redis.
- Prometheus runs without root, can't change its configuration, and can't be reconfigured or emptied through its page.

## Logs of the containers

Each container keeps at most 50 MB of logs, in five files. Older entries are deleted. This applies to the usual start too. Whoever needs them for longer has to copy them elsewhere.
