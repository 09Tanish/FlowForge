# Build from the root of the repository: the image needs the shared packages too.
FROM python:3.13.18-slim AS build
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so that a code change does not reinstall them.
COPY pyproject.toml uv.lock ./
COPY services/scheduler/pyproject.toml services/scheduler/
COPY packages/core/pyproject.toml packages/core/
COPY packages/shared/pyproject.toml packages/shared/
# Not installed, but uv checks that the workspace is complete.
COPY apps/api/pyproject.toml apps/api/
COPY services/engine/pyproject.toml services/engine/
RUN uv sync --locked --no-dev --package flowforge-scheduler --no-install-workspace
COPY packages packages
COPY services services
RUN uv sync --locked --no-dev --package flowforge-scheduler --no-editable

FROM python:3.13.18-slim
# pip isn't needed any more, and brings libraries with known vulnerabilities.
RUN python -m pip uninstall -y pip && rm -rf /usr/local/lib/python3.13/ensurepip
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin flowforge \
  && install --directory --owner=flowforge /run/flowforge
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 SCHEDULER_HEALTH_DIRECTORY=/run/flowforge
WORKDIR /app
COPY --from=build /app/.venv ./.venv
USER flowforge
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --start-interval=1s --retries=3 \
  CMD ["python", "-m", "flowforge_scheduler.healthcheck"]
CMD ["python", "-m", "flowforge_scheduler"]
