"""`litwik stop`: stop the litwik service running on this computer, the way the app's Stop button does.

The service refuses while work is running (a step, an update, a chat answering) and says what; --force stops it anyway
(running steps are stopped, as when the service is stopped with Ctrl+C). The token goes only to a service that has shown
it holds it (servicetoken.request).
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import time

from . import servicetoken

DEFAULT_PORT = servicetoken.DEFAULT_PORT

STOP_WAIT = 20.0  # seconds for the service to exit after it said yes


def stop(port: int = DEFAULT_PORT, force: bool = False, wait: float = STOP_WAIT, step: float = 0.25) -> tuple[int, str]:
    """(exit code, message): 0 stopped (or nothing was running); 1 refused, still running, or could not ask."""
    token = servicetoken.read()
    if not token:
        return 0, f"no litwik service to stop (no token yet in {servicetoken.path()})"
    try:
        status, body = servicetoken.request(port, "POST", "/api/service/stop", body=json.dumps({"force": force}).encode(),
                                            headers={"Content-Type": "application/json"}, token=token)
    except servicetoken.NotOwner:
        return 1, servicetoken.describe("other", port)
    except (OSError, http.client.HTTPException):
        return 0, f"no litwik service answers on port {port}: nothing to stop"
    try:
        data = json.loads(body)
    except ValueError:
        data = {}
    if status == 409:
        busy = "\n".join(f"  - {b}" for b in data.get("busy", []))
        return 1, f"not stopped: still running\n{busy}\nWait for it, or stop it anyway: litwik stop --force"
    if status != 200:
        return 1, f"the service on port {port} answered HTTP {status}: {data.get('error') or body[:200]!r}"
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if servicetoken.probe(port, token) == "down":
            cut = data.get("stopped") or []
            return 0, "litwik stopped" + (f" (stopped: {'; '.join(cut)})" if cut else "")
        time.sleep(step)
    return 1, f"the service on port {port} said it would stop but still answers after {wait:.0f} s"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik stop", description=(
        "Stop the litwik service running on this computer. While work is running it is not stopped, and what is "
        "running is listed; --force stops it anyway."))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"the service's port (default {DEFAULT_PORT})")
    parser.add_argument("--force", action="store_true", help="stop it even while work is running (that work is stopped)")
    args = parser.parse_args(argv)
    code, message = stop(args.port, args.force)
    print(message, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
