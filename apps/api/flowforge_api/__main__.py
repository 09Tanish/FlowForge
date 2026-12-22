"""Run the API server: python -m flowforge_api"""

import uvicorn

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app
from flowforge_shared.config import load_settings
from flowforge_shared.logging import configure_logging


def main() -> None:
    configure_logging()
    settings = load_settings(ApiSettings)
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_config=None,
        access_log=False,  # RequestContextMiddleware logs requests with their ids.
        server_header=False,
        timeout_graceful_shutdown=settings.shutdown_timeout_seconds,
    )


if __name__ == "__main__":
    main()
