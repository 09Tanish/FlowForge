# Build from the root of the repository: the image needs the shared packages too.
FROM python:3.13.18-slim AS build
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so that a code change does not reinstall them.
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/
COPY packages/core/pyproject.toml packages/core/
COPY packages/shared/pyproject.toml packages/shared/
# Not installed, but uv checks that the workspace is complete.
COPY services/engine/pyproject.toml services/engine/
COPY services/scheduler/pyproject.toml services/scheduler/
RUN uv sync --locked --no-dev --package flowforge-api --no-install-workspace
COPY packages packages
COPY apps apps
RUN uv sync --locked --no-dev --package flowforge-api --no-editable

FROM python:3.13.18-slim
# pip isn't needed any more, and brings libraries with known vulnerabilities.
RUN python -m pip uninstall -y pip && rm -rf /usr/local/lib/python3.13/ensurepip
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin flowforge
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 API_HOST=0.0.0.0 API_PORT=8000
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY apps/api/alembic.ini ./
COPY apps/api/migrations ./migrations
USER flowforge
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --start-interval=1s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2)"]
CMD ["python", "-m", "flowforge_api"]
