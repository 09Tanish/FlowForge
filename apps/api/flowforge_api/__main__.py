"""Run the API server: python -m flowforge_api

Create an administrator: python -m flowforge_api create-admin NAME
"""

import asyncio
import getpass
import sys

import uvicorn
from pydantic import TypeAdapter, ValidationError

from flowforge_api.config import ApiSettings
from flowforge_api.errors import ApiError
from flowforge_api.main import create_app
from flowforge_api.users import UserName, add_user
from flowforge_shared.config import load_settings
from flowforge_shared.database import create_engine, transaction
from flowforge_shared.logging import configure_logging
from flowforge_shared.passwords import hash_password, why_weak
from flowforge_shared.runs import close_database
from flowforge_shared.tables import AuditEntry, Role


def main() -> None:
    configure_logging()
    settings = load_settings(ApiSettings)
    if len(sys.argv) > 1:
        raise SystemExit(asyncio.run(create_admin(settings, sys.argv[1:])))
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_config=None,
        access_log=False,  # RequestContextMiddleware logs requests with their ids.
        server_header=False,
        timeout_graceful_shutdown=settings.shutdown_timeout_seconds,
    )


async def create_admin(settings: ApiSettings, arguments: list[str]) -> str | None:
    """Return what went wrong. Whoever may run commands here can read the database anyway."""
    match arguments:
        case ["create-admin", given]:
            pass
        case _:
            return "Usage: python -m flowforge_api create-admin NAME"
    try:
        name = TypeAdapter[str](UserName).validate_python(given)
    except ValidationError:
        return "A name has 2 to 64 of these characters: a-z 0-9 . _ @ + -"
    # Never as an argument, because every user of the machine can see those.
    interactive = sys.stdin.isatty()
    password = getpass.getpass() if interactive else sys.stdin.readline().rstrip("\r\n")
    if problem := why_weak(password, name):
        return problem
    engine = create_engine(settings, "flowforge-api")
    try:
        async with transaction(engine, settings.database_timeout_seconds) as session:
            user = await add_user(session, name, hash_password(password), Role.ADMIN)
            session.add(AuditEntry(action="create_admin", target_id=str(user.id)))
    except ApiError as error:
        return str(error.detail)
    finally:
        await close_database(engine)
    sys.stdout.write(f"{name} can sign in now, and has to choose a new password.\n")
    return None


if __name__ == "__main__":
    main()
