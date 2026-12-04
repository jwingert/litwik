"""Lab members of this computer's published server: one token each, and the gate that lets only them in.

The members file (`~/.litwik/members.toml`) holds one table per member, `[members.<name>]`, with the sha256 of the
member's token (`hash`) and the day it was made (`added`). The token itself is printed once, by `add`, and is never
stored here. Writers take `<file>.lock` (made with O_CREAT|O_EXCL, so it holds across processes), write the new file
beside the old one and move it into place, and leave it readable by this account only (0600).

MembersOnly is the ASGI gate in front of the published server. A request from outside the lab networks, a method or
framing the server does not take, or a token that is unknown or revoked is refused before the app sees it. The
members file is read again on every request, so a removed token is refused from its next request.

  litwik members add NAME      (prints the new member's token, once)
  litwik members remove NAME
  litwik members list
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import tempfile
import tomllib
from datetime import date
from pathlib import Path

from . import config

NAME = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
HASH = re.compile(r"^[0-9a-f]{64}$")
METHODS = ("GET", "HEAD", "POST", "DELETE")
MAX_BODY = 1_000_000


def default_file() -> Path:
    return config.home() / "members.toml"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _read(path: Path) -> dict[str, dict]:
    """The members in the file ({} when there is none). A file that is not TOML, or not of members, raises ValueError."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ValueError(f"cannot read the members file {path}: {exc}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"the members file {path} is not TOML ({exc}); fix or remove it") from exc
    members = data.get("members", {})
    if not isinstance(members, dict) or not all(isinstance(entry, dict) for entry in members.values()):
        raise ValueError(f"the members file {path} does not hold [members.<name>] tables; fix or remove it")
    return members


def _text(members: dict[str, dict]) -> str:
    lines = ["# litwik's lab members: the sha256 of each member's token, never the token (`litwik members`)."]
    for name in sorted(members):
        entry = members[name]
        lines += ["", f"[members.{name}]", f"hash = {json.dumps(str(entry.get('hash', '')))}",
                  f"added = {json.dumps(str(entry.get('added', '')))}"]
    return "\n".join(lines) + "\n"


def _change(path: Path, edit) -> object:
    """Run `edit(members)` on the file's members under its lock, and write what it leaves; returns what edit returns."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError("members file is being changed; try again") from None
    try:
        os.close(fd)
        members = _read(path)
        result = edit(members)
        handle, temp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
                out.write(_text(members))
            os.chmod(temp, 0o600)
            os.replace(temp, path)
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise
        os.chmod(path, 0o600)
        return result
    finally:
        os.unlink(lock)


def add(name: str, path: Path | None = None) -> str:
    """Add a member and return their new token (stored only as its sha256)."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError(f"a member name is a lowercase letter, then 1 to 30 lowercase letters, digits or '-': {name!r}")
    token = secrets.token_urlsafe(32)

    def edit(members: dict) -> None:
        if name in members:
            raise ValueError(f"member {name} exists; remove it first")
        members[name] = {"hash": _hash(token), "added": date.today().isoformat()}

    _change(path or default_file(), edit)
    return token


def remove(name: str, path: Path | None = None) -> None:
    """Remove a member: their token is refused from its next request."""
    def edit(members: dict) -> None:
        if name not in members:
            raise ValueError(f"no member {name}")
        del members[name]

    _change(path or default_file(), edit)


def who(token: str, path: Path) -> str | None:
    """The member whose token this is, or None. The file is read on every call; a file that is missing, unreadable or
    malformed, or that has an entry without a 64-hex hash, lets no one in (and says so on stderr)."""
    try:
        if not path.is_file():
            raise ValueError(f"there is no members file {path}")
        members = _read(path)
        for name, entry in members.items():
            if not isinstance(entry.get("hash"), str) or not HASH.fullmatch(entry["hash"]):
                raise ValueError(f"member {name} in {path} has no 64-hex hash; fix or remove the entry")
    except (ValueError, OSError) as exc:  # OSError: is_file() on a folder this account cannot enter
        print(f"litwik members: every token refused: {exc}", file=sys.stderr, flush=True)
        return None
    want = _hash(token).encode("ascii")
    found = None
    for name, entry in members.items():  # every entry is compared, so the time taken does not say which one matched
        if hmac.compare_digest(entry["hash"].encode("ascii"), want):
            found = name
    return found


class MembersOnly:
    """ASGI gate: lab networks only, read-only framing, a known member's token, at most `limit` requests at once each."""

    def __init__(self, app, networks: list[str], members_file: Path, limit: int = 8):
        self.app = app
        self.networks = [ipaddress.ip_network(net, strict=False) for net in networks]
        self.members_file = Path(members_file)
        self.limit = limit
        self._in_flight: dict[str, int] = {}  # changed only between awaits, so one event loop needs no lock

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind == "lifespan":
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if kind != "http":
            return
        refused = self._refusal(scope)
        if refused is not None:
            await self._answer(send, *refused)
            return
        name = self._member(scope)
        if name is None:
            await self._answer(send, 401, "unknown or revoked member token")
            return
        if self._in_flight.get(name, 0) >= self.limit:
            await self._answer(send, 429, "too many requests at once")
            return
        self._in_flight[name] = self._in_flight.get(name, 0) + 1
        try:
            scope.setdefault("state", {})["member"] = name
            await self.app(scope, receive, send)
        finally:
            left = self._in_flight.get(name, 1) - 1
            if left > 0:
                self._in_flight[name] = left
            else:
                self._in_flight.pop(name, None)

    def _allowed(self, client) -> bool:
        if not client:
            return False
        try:
            address = ipaddress.ip_address(client[0])
        except (TypeError, ValueError, IndexError):
            return False
        return any(address.version == net.version and address in net for net in self.networks)

    def _refusal(self, scope) -> tuple[int, str] | None:
        """(status, message) of the first check the request fails, before its token is looked at; None when it passes."""
        if not self._allowed(scope.get("client")):
            return 403, "this server answers the lab network only"
        method = scope.get("method", "")
        if method not in METHODS:
            return 405, "this server takes GET, HEAD, POST and DELETE only"
        headers = [(k.lower(), v) for k, v in scope.get("headers", [])]
        if any(k == b"transfer-encoding" for k, _ in headers):
            return 411, "send the body with a content-length, not a transfer-encoding"
        lengths = [v.decode("latin-1").strip() for k, v in headers if k == b"content-length"]
        if method == "POST" and not lengths:
            return 411, "a POST needs a content-length"
        if len(lengths) > 1 or (lengths and not re.fullmatch(r"[0-9]+", lengths[0])):
            return 400, "the content-length is not one non-negative integer"
        # leading zeros dropped and compared as digits first: int() of a very long digit string raises
        # (Python's 4300-digit limit)
        digits = lengths[0].lstrip("0") or "0" if lengths else ""
        if lengths and (len(digits) > len(str(MAX_BODY)) or int(digits) > MAX_BODY):
            return 413, f"a request body is at most {MAX_BODY} bytes"
        if method == "POST":
            types = [v.decode("latin-1") for k, v in headers if k == b"content-type"]
            media = types[0].split(";", 1)[0].strip().lower() if types else ""
            if media != "application/json":
                return 403, "a POST takes application/json only"
        return None

    def _member(self, scope) -> str | None:
        values = [v.decode("latin-1") for k, v in scope.get("headers", []) if k.lower() == b"authorization"]
        if len(values) != 1:
            return None
        scheme, _, token = values[0].strip().partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token:
            return None
        return who(token, self.members_file)

    @staticmethod
    async def _answer(send, status: int, message: str) -> None:
        body = json.dumps({"error": message}).encode("utf-8")
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode("ascii"))]})
        await send({"type": "http.response.body", "body": body})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik members", description=(
        "The lab members of this computer's published server (`litwik serve`). Each member gets one token, printed "
        f"once by `add`; the server keeps only its sha256, in {default_file()}."))
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("add", help="add a member and print their token (once)").add_argument("name")
    sub.add_parser("remove", help="remove a member: their token is refused from its next request").add_argument("name")
    sub.add_parser("list", help="the members and the day each was added")
    args = parser.parse_args(argv)
    try:
        if args.action == "add":
            print(add(args.name))
        elif args.action == "remove":
            remove(args.name)
            print(f"removed {args.name}", file=sys.stderr)
        else:
            members = _read(default_file())
            if not members:
                print("no members")
            width = max(map(len, members), default=0)
            for name in sorted(members):
                print(f"{name.ljust(width)}  {members[name].get('added', '')}")
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
