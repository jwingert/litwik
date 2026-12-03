"""A key the decision service refuses (HTTP 401 or 403) stops a run at once (facets.KeyRefused), not after 25 failures.

Run:  python tests/test_key_refused.py
No network: a local stand-in answers 401, 403 or 503. Needs an active wiki (run_portable makes one). Exit code 0 when
every check passes.
"""

from __future__ import annotations

import http.server
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from litwik import dedupe, facets  # noqa: E402

RESULTS: list[tuple[bool, str]] = []
SECRET = "sk-test-not-a-real-key-123456"


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


class Stand(http.server.BaseHTTPRequestHandler):
    code = 401
    hits = 0

    def do_POST(self):  # noqa: N802
        type(self).hits += 1
        self.rfile.read(int(self.headers.get("content-length", 0)))
        body = b'{"detail":{"error_type":"authentication_error","message":"Cannot authenticate"}}'
        self.send_response(type(self).code)
        self.send_header("content-type", "application/json")
        self.send_header("retry-after", "0")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stand)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_address[1]}/v1/systemone"

for code in (401, 403):
    Stand.code, Stand.hits = code, 0
    try:
        facets.post({"model": "x"}, SECRET, attempts=7, url=URL)
        got = None
    except facets.KeyRefused as e:
        got = str(e)
    check(got is not None and Stand.hits == 1, f"HTTP {code}: KeyRefused after one request, not retried ({Stand.hits} sent)")
    check(got and SECRET not in got and facets.key_where() in got and "Agents" in got,
          f"HTTP {code}: the message names where the key is read from and where to paste it, never the key")

Stand.code, Stand.hits = 503, 0
try:
    facets.post({"model": "x"}, SECRET, attempts=2, url=URL)
    other = None
except facets.KeyRefused:
    other = "refused"
except RuntimeError as e:
    other = str(e)
check(other and other.startswith("HTTP 503") and Stand.hits == 2, "an overloaded service (503) is still retried, and is not taken for a refused key")
check(issubclass(facets.KeyRefused, RuntimeError), "KeyRefused is a RuntimeError: callers that catch those still do")

ask_src = Path(facets.__file__).read_text(encoding="utf-8")
score_src = Path(dedupe.__file__).read_text(encoding="utf-8")
check("except KeyRefused as e:" in ask_src and 'sys.exit(f"ask: stopped: {e}")' in ask_src,
      "`facets ask` stops at the first refused key")
check("except facets.KeyRefused as e:" in score_src and 'sys.exit(f"score: stopped: {refused}")' in score_src,
      "`dedupe score` stops sending at the first refused key")
server.shutdown()

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)
