"""Tests for stopping the service: POST /api/service/stop (the app's Stop litwik button) and `litwik stop` (stop.py).

Run:  litwik's Python:  python tests/test_stop_service.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME, with the service token)
and one small wiki `a`. Each service runs in a thread of this process (uvicorn.Server, as service.main runs it); no
model is loaded and nothing goes over the network. A chat is "answering" by its busy flag. Exit code 0 when every
check passes.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_stop_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)

root = T / "wikis" / "a"
root.mkdir(parents=True)
(root / "wiki.toml").write_text(f'name = "a"\ntitle = "A"\n\n[kb]\ndir = "{(T / "kb" / "a").as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(root / "wiki.toml")

import uvicorn  # noqa: E402

from litwik import agents, config, service, servicetoken, stop  # noqa: E402

OPENED: list[agents.Session] = []  # every chat the service opens, so a test can mark one as answering
_open = agents.Sessions.open


def _recording_open(self, *args, **kwargs):
    session = _open(self, *args, **kwargs)
    OPENED.append(session)
    return session


agents.Sessions.open = _recording_open

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(first_run: bool = False) -> tuple[int, threading.Thread]:
    """A service on a free port in a thread, registered as the one stop_soon asks to exit (service.SERVER)."""
    port = free_port()
    app = (service.LocalOnly(service.FirstRun(port, False), port) if first_run
           else service.create_app({"a": config.load(root / "wiki.toml")}, port))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=5))
    service.SERVER[:] = [server]
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 60
    while time.time() < deadline and servicetoken.probe(port, servicetoken.ensure()) != "ok":
        time.sleep(0.2)
    return port, thread


def call(port: int, method: str, path: str, body: dict | None = None, token: bool = True) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json", "X-Litwik": "1", **(servicetoken.header() if token else {})}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:
        return status, {"error": raw.decode("utf-8", "replace")}


def ended(thread: threading.Thread, port: int, wait: float = 20.0) -> bool:
    thread.join(wait)
    return not thread.is_alive() and servicetoken.probe(port, servicetoken.read()) == "down"


def test_refused_while_answering_then_stopped() -> None:
    print("test_refused_while_answering_then_stopped")
    port, thread = start()
    status, got = call(port, "POST", "/api/service/stop", {}, token=False)
    check(status == 401, f"without the token: 401 ({status})")
    status, opened = call(port, "POST", "/api/wikis/a/agent/sessions", {"agent": "ollama", "model": "m"})
    check(status == 200 and OPENED, f"a chat opens ({status}, {opened})")
    OPENED[-1]._turning = True  # a tab turn runs (Session.busy)
    status, got = call(port, "POST", "/api/service/stop", {})
    check(status == 409 and got.get("busy") == ["a chat answering in 'a'"], f"while a chat answers: 409 naming it ({status}, {got})")
    status, got = call(port, "POST", "/api/service/stop", {"force": "yes"})
    check(status == 409, f"force must be true itself, not a truthy string ({status})")
    code, message = stop.stop(port)
    check(code == 1 and "not stopped" in message and "a chat answering in 'a'" in message and "--force" in message,
          f"`litwik stop` refuses and names the chat and --force ({code}, {message!r})")
    check(servicetoken.probe(port, servicetoken.read()) == "ok", "the service still answers after a refusal")
    OPENED[-1]._turning = False
    code, message = stop.stop(port)
    check(code == 0 and message == "litwik stopped", f"`litwik stop` with nothing running: 0, 'litwik stopped' ({code}, {message!r})")
    check(ended(thread, port), "the server thread ended and nothing answers on the port")


def test_force_stops_while_answering() -> None:
    print("test_force_stops_while_answering")
    port, thread = start()
    call(port, "POST", "/api/wikis/a/agent/sessions", {"agent": "ollama", "model": "m"})
    OPENED[-1]._turning = True  # a tab turn runs (Session.busy)
    code, message = stop.stop(port, force=True)
    check(code == 0 and "stopped: a chat answering in 'a'" in message, f"--force stops it and says what it cut off ({code}, {message!r})")
    check(ended(thread, port), "the server thread ended")


def test_route_answers_then_stops() -> None:
    print("test_route_answers_then_stops")
    port, thread = start()
    status, got = call(port, "POST", "/api/service/stop", {})
    check(status == 200 and got == {"ok": True, "stopped": []}, f"the app's request: 200 before it exits ({status}, {got})")
    check(ended(thread, port), "then the service exits")


def test_first_run_stops() -> None:
    print("test_first_run_stops")
    port, thread = start(first_run=True)
    status, got = call(port, "POST", "/api/service/stop", {})
    check(status == 200 and got.get("ok") is True, f"a service with no wiki yet stops too ({status}, {got})")
    check(ended(thread, port), "and exits")


def test_nothing_to_stop() -> None:
    print("test_nothing_to_stop")
    port = free_port()
    code, message = stop.stop(port)
    check(code == 0 and "nothing to stop" in message, f"no service on the port: 0, nothing to stop ({code}, {message!r})")


def main() -> int:
    for test in (test_refused_while_answering_then_stopped, test_force_stops_while_answering, test_route_answers_then_stops,
                 test_first_run_stops, test_nothing_to_stop):
        test()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
