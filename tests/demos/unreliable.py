"""A service that fails as it is told, and processes of FlowForge with a node that calls it.

The built-in nodes need no service, so none of them can fail temporarily. compose.retries.yml starts
this in the containers of the API and the engine instead of their own commands. The product has no
such node. Everything else is the released code: unreliable.py service|api|engine
"""

import asyncio
import json
import logging
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from flowforge_core import builtin
from flowforge_core.contracts import NodeRegistry, NodeSettings, NodeType
from flowforge_core.failures import FailureCode, NodeError
from flowforge_shared.logging import configure_logging

CODES = {429: FailureCode.RATE_LIMITED, 503: FailureCode.SERVICE_FAILED}
CALLS: Counter[str] = Counter()  # Of the service, for each operation.


class Call(NodeSettings):
    refusals: int = 0  # How often the service refuses before it answers.
    silences: int = 0  # How often it does its work, and then hangs up without an answer.
    seconds: float = 0


FAILURES = frozenset({FailureCode.DEPENDENCY_UNAVAILABLE, *CODES.values()})
TYPES = [
    NodeType("demo.call", 1, "Calls a service", settings=Call, repeatable=True, failures=FAILURES),
    # The same call. But this one has an effect that must not happen twice.
    NodeType("demo.charge", 1, "Charges a customer", settings=Call, failures=FAILURES),
]


class Service(BaseHTTPRequestHandler):
    """It only knows what arrives here. GET shows how often each operation arrived."""

    def do_GET(self) -> None:
        self._answer(200, CALLS)

    def do_POST(self) -> None:
        settings = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        operation = self.headers["X-Operation"]
        CALLS[operation] += 1
        number = CALLS[operation]
        time.sleep(settings["seconds"])
        if number <= settings["silences"]:
            return
        self._answer(429 if number <= settings["refusals"] else 200, {"calls": number})

    def _answer(self, status: int, body: object) -> None:
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())


def call(task: Any) -> Mapping[str, Any]:
    logging.getLogger("demo").info("Service called")
    request = urllib.request.Request(
        "http://service:9000",
        json.dumps(task.settings.model_dump()).encode(),
        {"X-Operation": task.operation},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:  # noqa: S310
            return {"main": json.load(reply)}
    except urllib.error.HTTPError as refused:
        raise NodeError(CODES[refused.code], "The service refused the request.") from None
    except urllib.error.URLError:
        code = FailureCode.DEPENDENCY_UNAVAILABLE
        raise NodeError(code, "The service can't be reached.") from None
    except ConnectionError:
        raise NodeError(FailureCode.SERVICE_FAILED, "The service hung up.") from None


def main(role: str) -> None:
    if role == "service":
        ThreadingHTTPServer(("", 9000), Service).serve_forever()
    known = builtin.BUILTIN_TYPES
    # Before anything else imports it.
    builtin.BUILTIN_TYPES = NodeRegistry([*map(known.latest, known.names), *TYPES])
    if role == "api":
        from flowforge_api.__main__ import main as serve  # noqa: PLC0415

        serve()
    else:
        from flowforge_engine.config import EngineSettings  # noqa: PLC0415
        from flowforge_engine.handlers import BUILTIN_HANDLERS  # noqa: PLC0415
        from flowforge_engine.main import run_until_signal  # noqa: PLC0415

        configure_logging()
        handlers = {**BUILTIN_HANDLERS, **{(kind.name, 1): call for kind in TYPES}}
        asyncio.run(run_until_signal(EngineSettings(), handlers))


if __name__ == "__main__":
    main(sys.argv.pop(1))  # The API would take it as a command of its own.
