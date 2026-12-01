"""Request a free OpenAlex API key for yourself and save it where litwik discover reads it.

Run it yourself in a terminal:  litwik request_openalex_key
It asks for your email address, sends it only to OpenAlex's key endpoint, and saves the
returned key to <kb dir>/openalex_key.txt. OpenAlex then emails you an activation link;
the key works ($1 a day free) once you click it. Your address is not stored anywhere here.
"""

import json
import sys
import urllib.error
import urllib.request

from .config import active
from .keyfiles import write_private


def main() -> int:
    key_file = active().key_file("openalex")
    email = input("Email address for your OpenAlex key: ").strip()
    req = urllib.request.Request(
        "https://api.openalex.org/api-keys", data=json.dumps({"email": email}).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "litwik/0.1 (personal research wiki)"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"OpenAlex refused the request (HTTP {exc.code}): {exc.read()[:300].decode('utf-8', 'replace')}")
    key = resp.get("api_key")
    if not key:
        raise SystemExit(f"OpenAlex returned no key: {resp.get('message', resp)}")
    write_private(key_file, key)  # readable by you alone from the first byte
    print(f"Saved the key to {key_file}.")
    print(resp.get("message", "Check your inbox for the activation link."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
