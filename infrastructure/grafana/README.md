# Grafana

Optional, and started by `docker-compose.monitoring.yml`: see `docs/development/monitoring.md`.

`build.py` writes the nine dashboards into `dashboards/`. Change the script, never the files. What each dashboard answers is
in `docs/architecture/operational-dashboards.md`.

```bash
uv run python infrastructure/grafana/build.py
```
