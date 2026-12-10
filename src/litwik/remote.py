"""A lab server's wiki in a member's litwik: `litwik connect` saves it, and the member's service relays to it.

  litwik connect URL --as NAME [--wiki W]   (asks for the member token `litwik members add` printed on the server)
  litwik disconnect NAME

`connect` asks the server (`litwik serve`) for its wikis with the member's token, and saves the one chosen as
[remotes.<NAME>] in ~/.litwik/wikis.toml (its url and its name on the server). The token goes only to its own file,
~/.litwik/keys/remote-<NAME>.txt, readable by this account alone; wikis.toml never holds it.

The member's local service (service.create_app) wraps its app in `Relay`: reads, search and MCP of /api/wikis/<NAME>/
and /mcp/<NAME>/ go to the server with the token, anything that would write is refused here, and the app's own wiki
list adds each server wiki (`entries`), marked offline when its server does not answer. Every request to the server is
made with follow_redirects=False, so the token goes only to the address it was saved with.

A Claude chat on a lab server wiki runs on the member's computer in a copy of the release's pages (`mirror`: index.md
and wiki/**/*.md, one folder per release under ~/.litwik/remotes/<NAME>/), and reaches the server's MCP tools through
the relay. The other chat agents (OpenAI-compatible ones) run the server's tools through `call`.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import getpass
import io
import json
import os
import re
import shlex
import shutil
import sys
import tarfile
import tempfile
import threading
import tomllib
import urllib.parse
from pathlib import Path

import anyio
import httpx2 as httpx  # (the HTTP client mcp>=2.3 installs; the package `httpx` is not installed)

from . import config, keyfiles, tomlfile

MAX_BODY = 1_000_000  # bytes of a relayed request body; the server takes no more (members.MAX_BODY)
# request headers passed on to the server, besides the member's token and accept-encoding: identity
PASSED = ("range", "accept", "content-type", "mcp-session-id", "mcp-protocol-version", "last-event-id")
# response headers passed back
RETURNED = (b"content-type", b"content-length", b"content-range", b"accept-ranges", b"mcp-session-id")
POSTED = ("citations", "check-draft")  # the read routes a POST reaches, besides tools/<tool>
WORK_KEYS = ("included", "ingested", "with_embedding", "candidates")  # web/src/api.ts WorkCounts
RELEASE_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")  # release.RID (not imported: release.py reads the active wiki)


def token_file(alias: str) -> Path:
    return config.home() / "keys" / f"remote-{alias}.txt"


def _wikis_toml() -> Path:
    return config.home() / "wikis.toml"


def _token(alias: str) -> str:
    try:
        return token_file(alias).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""  # the server then refuses the request as it refuses any unknown token


def _check(url: str, alias: str) -> None:
    if not isinstance(alias, str) or not config.REMOTE_NAME.fullmatch(alias):
        raise ValueError(f"a lab server wiki's name is a lowercase letter, then 1 to 30 lowercase letters, digits or '-': {alias!r}")
    why = config.remote_url_problem(url)
    if why:
        raise ValueError(f"{url!r}: {why}")


@contextlib.contextmanager
def _locked():
    """wikis.toml's lock (`wikis.toml.lock`, made with O_CREAT|O_EXCL so it holds across processes)."""
    config.home().mkdir(parents=True, exist_ok=True)
    lock = _wikis_toml().with_name("wikis.toml.lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError(f"{_wikis_toml()} is being changed; try again") from None
    try:
        os.close(fd)
        yield
    finally:
        os.unlink(lock)


def _read() -> str:
    try:
        return _wikis_toml().read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _write(text: str) -> None:
    """wikis.toml replaced whole, through a temp file beside it."""
    path = _wikis_toml()
    fd, temp = tempfile.mkstemp(prefix=".wikis.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


def _without_table(text: str, table: str) -> str:
    """`text` without the table `[table]`: its header and every line up to the next table."""
    lines = text.split("\n")
    out: list[str] = []
    skipping = False
    for line in lines:
        header = tomlfile.HEADER.match(line.rstrip("\r"))
        if header:
            name = ".".join(p.strip().strip("\"'") for p in header.group(1).split("."))
            skipping = name == table
            if skipping:
                while out and not out[-1].strip():  # the blank lines before it go with it
                    out.pop()
                continue
        elif line.lstrip().startswith("["):
            skipping = False
        if not skipping:
            out.append(line)
    new = "\n".join(out)
    if new and not new.endswith("\n") and text.endswith("\n"):
        new += "\n"
    data = tomllib.loads(new)
    head, _, key = table.rpartition(".")
    if key in (data.get(head, {}) if head else data):
        raise ValueError(f"[{table}] could not be removed from {_wikis_toml()}; remove it by hand")
    return new


def _listing(response: httpx.Response) -> list[dict]:
    try:
        listed = response.json()
    except ValueError:
        listed = None
    if not isinstance(listed, list) or not all(isinstance(w, dict) and isinstance(w.get("name"), str) for w in listed):
        raise ValueError("the server's answer is not a litwik wiki list")
    return listed


def _error_of(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("error"), str):
        return data["error"]
    return response.text.strip()[:200]


def connect(url: str, alias: str, token: str, wiki: str | None = None) -> dict:
    """Save a lab server's wiki as `alias`: ask the server for its wikis with `token`, choose one, add [remotes.<alias>]
    to wikis.toml and write the token to its private file. Returns {"alias", "url", "wiki", "title"}."""
    _check(url, alias)
    if alias in config.registry() or alias in config.remotes():
        raise ValueError(f"the name {alias} is taken by a wiki of this litwik; choose another with --as")
    try:
        with httpx.Client(follow_redirects=False, timeout=10.0) as client:
            response = client.get(f"{url}/api/wikis", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:  # (a timeout or a connection error)
        raise ValueError(f"the server {url} did not answer") from None
    if response.status_code != 200:
        raise ValueError(f"the server answered HTTP {response.status_code}: {_error_of(response)}")
    listed = _listing(response)
    names = [w["name"] for w in listed]
    if len(listed) == 1:
        chosen = listed[0]
    elif wiki is not None and wiki in names:
        chosen = listed[names.index(wiki)]
    else:
        raise ValueError(f"choose the wiki with --wiki; the server has: {', '.join(names) or 'none'}")
    name = chosen["name"]
    if not config.REMOTE_NAME.fullmatch(name):
        raise ValueError(f"the server's wiki name {name!r} is not one litwik can save")
    table = f"remotes.{alias}"
    with _locked():
        text = _read()
        if alias in tomllib.loads(text).get("remotes", {}) or alias in tomllib.loads(text).get("wikis", {}):
            raise ValueError(f"the name {alias} is taken by a wiki of this litwik; choose another with --as")
        _write(tomlfile.set_values(text, [(table, "url", url), (table, "wiki", name)]))
        try:
            keyfiles.write_private(token_file(alias), token)
        except BaseException:
            _write(_without_table(_read(), table))
            raise
    return {"alias": alias, "url": url, "wiki": name, "title": str(chosen.get("title") or name)}


def disconnect(alias: str) -> None:
    """Remove a lab server wiki: its [remotes.<alias>] table, then its token file."""
    with _locked():
        text = _read()
        if not text or alias not in tomllib.loads(text).get("remotes", {}):
            raise ValueError(f"no lab server wiki {alias}")
        _write(_without_table(text, f"remotes.{alias}"))
        token_file(alias).unlink(missing_ok=True)


def env_name(alias: str) -> str:
    return "LITWIK_" + alias.upper().replace("-", "_") + "_TOKEN"


def mcp_entry(alias: str, record: dict | None = None) -> dict:
    """The .mcp.json entry for an outside MCP client: the server's MCP address, the token named by an environment
    variable (never the token itself). From `record` ({"url", "wiki"}) when given, else from config.remotes()."""
    if record is None:
        record = config.remotes().get(alias)
    if record is None:
        raise ValueError(f"no lab server wiki {alias}")
    return {"mcpServers": {alias: {"type": "http", "url": f"{record['url']}/mcp/{record['wiki']}/",
                                   "headers": {"Authorization": "Bearer ${" + env_name(alias) + "}"}}}}


@dataclasses.dataclass(frozen=True)
class RemoteContext:
    """A lab server wiki as a chat of this computer sees it: its record, its title, the release mirrored, and the
    folder that holds that release's pages."""
    alias: str
    url: str
    wiki: str
    title: str
    release: str
    pages: Path


def _credential(context: RemoteContext) -> str:
    """The member's token for the context's server, or "" when the alias no longer names that server (disconnected, or
    connected again to another server since the chat opened). The record is read before and after the token, and
    both reads must name the context's url and wiki, so a token saved for another server is never sent to this one."""
    def same() -> bool:
        record = config.remotes().get(context.alias)
        return record is not None and record["url"] == context.url and record["wiki"] == context.wiki

    if not same():
        return ""
    token = _token(context.alias)
    return token if token and same() else ""


def call(context: RemoteContext, name: str, arguments: dict) -> object:
    """One tool of a lab server wiki, run on its server (its tools route) with the member's token: the tool's result,
    or {"error": ...} when the server refuses it or does not answer. A chat whose alias no longer names its server
    (`_credential`) sends nothing."""
    token = _credential(context)
    if not token:
        return {"error": f"the lab server wiki {context.alias} is no longer connected to {context.url}; open a new chat"}
    try:
        with httpx.Client(follow_redirects=False, timeout=httpx.Timeout(10.0, read=120.0)) as client:
            response = client.post(f"{context.url}/api/wikis/{context.wiki}/tools/{name}",
                                   content=json.dumps(arguments, ensure_ascii=False).encode("utf-8"),
                                   headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    except httpx.HTTPError:  # (a timeout or a connection error)
        return {"error": f"the lab server {context.url} did not answer"}
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.status_code == 200 and isinstance(data, dict) and "result" in data:
        return data["result"]
    if isinstance(data, dict) and data.get("error") is not None:  # the body's error as it is (text or not)
        return {"error": data["error"]}
    return {"error": f"HTTP {response.status_code}"}


class Unreachable(Exception):
    """A lab server wiki that could not be read: no longer connected, not answering, or answering with an error."""


def context_of(alias: str) -> RemoteContext:
    """A lab server wiki as a member's documents read it: its record, with no release mirrored (no network)."""
    record = config.remotes().get(alias)
    if record is None:
        raise ValueError(f"no lab server wiki {alias}")
    return RemoteContext(alias=alias, url=record["url"], wiki=record["wiki"], title=alias, release="",
                         pages=config.home() / "remotes" / alias)


def _get(context: RemoteContext, rest: str, params: dict | None) -> httpx.Response | None:
    """One GET of a read route of the lab server wiki, with the member's token: its answer when 200, None when 404;
    anything else raises Unreachable. A context whose alias no longer names its server (`_credential`) sends nothing."""
    token = _credential(context)
    if not token:
        raise Unreachable(f"the lab server wiki {context.alias} is no longer connected to {context.url}")
    try:
        with httpx.Client(follow_redirects=False, timeout=httpx.Timeout(10.0, read=60.0)) as client:
            response = client.get(f"{context.url}/api/wikis/{context.wiki}/{rest}", params=params,
                                  headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:  # (a timeout or a connection error)
        raise Unreachable(f"the lab server {context.url} did not answer") from None
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise Unreachable(f"the lab server answered HTTP {response.status_code}: {_error_of(response)}")
    return response


def get_json(context: RemoteContext, rest: str, params: dict | None = None) -> object:
    """The JSON a read route of the lab server wiki answers (`rest` after /api/wikis/<wiki>/), or None when it answers
    404. A server that cannot be read raises Unreachable."""
    response = _get(context, rest, params)
    if response is None:
        return None
    try:
        return response.json()
    except ValueError:
        raise Unreachable("the lab server's answer is not JSON") from None


def get_bytes(context: RemoteContext, rest: str, params: dict | None = None) -> tuple[bytes, str] | None:
    """The bytes and content type a read route of the lab server wiki answers, or None when it answers 404. A server
    that cannot be read raises Unreachable."""
    response = _get(context, rest, params)
    if response is None:
        return None
    return response.content, response.headers.get("content-type", "")


_HELD: dict[str, int] = {}  # the mirror folders the open chats of this service are in (mirror holds one), with how many chats hold each
_HELD_LOCK = threading.Lock()


def let_go(pages: Path) -> None:
    """The chat that held `pages` has ended."""
    with _HELD_LOCK:
        key = str(pages)
        if _HELD.get(key, 0) <= 1:
            _HELD.pop(key, None)
        else:
            _HELD[key] -= 1


def _page_member(name: str) -> bool:
    """Whether a member of the server's page archive may be extracted: index.md, or a .md file under wiki/, named
    with no absolute part, no '..' (or '.') and no backslash; on Windows no colon (there it names a drive or a stream,
    and no page file can hold one)."""
    parts = name.split("/")
    if not name or name.startswith("/") or "\\" in name or any(p in ("", ".", "..") for p in parts):
        return False
    if os.name == "nt" and ":" in name:
        return False
    return name == "index.md" or (len(parts) >= 2 and parts[0] == "wiki" and name.endswith(".md"))


def _extract(archive: bytes, into: Path) -> None:
    """The server's page archive (tar.gz) into `into`; any member that is not a page raises ValueError."""
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                if not member.isreg() or not _page_member(member.name):
                    raise ValueError(f"the lab server's page archive holds {member.name}")
            for member in members:
                source = tar.extractfile(member)
                dest = into.joinpath(*member.name.split("/"))
                dest.parent.mkdir(parents=True, exist_ok=True)
                # "xb": on a filesystem that ignores case (Windows, macOS), wiki/A.md and wiki/a.md are one file; a
                # second write to it raises, so the mirror is discarded instead of keeping one page under another's name
                with source, open(dest, "xb") as out:
                    shutil.copyfileobj(source, out)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise ValueError(f"the lab server's page archive could not be read: {exc}") from None


def _place(archive: bytes, folder: Path, final: Path) -> None:
    """The archive extracted into a temp folder of `folder`, then renamed to the release folder `final` (another
    process got there first: its folder is used)."""
    temp = Path(tempfile.mkdtemp(dir=folder))
    try:
        _extract(archive, temp)
        try:
            os.rename(temp, final)
        except OSError:
            if not final.is_dir():
                raise
            shutil.rmtree(temp, ignore_errors=True)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def _retire(old: Path) -> None:
    """An older release's folder renamed out of the releases' names (.gone-*, deleted after), so a folder half deleted
    is never taken for a release. One that cannot be renamed stays whole, for a later mirror."""
    gone = old.with_name(f".gone-{old.name}-{os.urandom(4).hex()}")
    try:
        os.rename(old, gone)
    except OSError as exc:
        print(f"warning: could not retire {old}: {exc}", file=sys.stderr)


def mirror(alias: str) -> RemoteContext:
    """The pages of the release a lab server serves now, in a folder of their own on this computer:
    ~/.litwik/remotes/<alias>/<release>. A folder already made for that release is used as it is; folders of older
    releases are deleted when no chat of this service is in them (the rest go at a later mirror).
    The folder returned is held (`hold`): the caller passes it to the chat's Session, or lets it go (`let_go`)."""
    record = config.remotes().get(alias)
    if record is None:
        raise ValueError(f"no lab server wiki {alias}")
    url, wiki = record["url"], record["wiki"]
    headers = {"Authorization": f"Bearer {_token(alias)}"}
    try:
        with httpx.Client(follow_redirects=False, timeout=httpx.Timeout(10.0, read=120.0)) as client:
            response = client.get(f"{url}/api/wikis/{wiki}/mirror", headers=headers)
            if response.status_code == 200:
                listed = client.get(f"{url}/api/wikis", headers=headers)
    except httpx.HTTPError:  # (a timeout or a connection error)
        raise ValueError(f"the lab server {url} did not answer") from None
    if response.status_code != 200:
        raise ValueError(f"the lab server answered HTTP {response.status_code}: {_error_of(response)}")
    rid = response.headers.get("x-litwik-release", "")
    if not RELEASE_ID.fullmatch(rid):
        raise ValueError("the lab server's page archive names no release")
    try:
        entry = next((w for w in _listing(listed) if w["name"] == wiki), {}) if listed.status_code == 200 else {}
    except ValueError:
        entry = {}
    title = str(entry.get("title") or wiki)
    folder = config.home() / "remotes" / alias
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / rid
    with _HELD_LOCK:  # held before it is looked for or placed: from here on no other mirror retires it
        _HELD[str(final)] = _HELD.get(str(final), 0) + 1
    try:
        if not final.is_dir():
            _place(response.content, folder, final)
    except BaseException:
        let_go(final)
        raise
    with _HELD_LOCK:  # the older releases no chat of this service holds
        for old in folder.iterdir():
            if old.name != rid and RELEASE_ID.fullmatch(old.name) and str(old) not in _HELD:
                _retire(old)
    for old in [p for p in folder.iterdir() if p.name.startswith(".gone-")]:  # (this mirror's, and any left before)
        try:
            shutil.rmtree(old)
        except FileNotFoundError:  # (another mirror deleted it)
            pass
        except OSError as exc:  # it is out of the releases' names already: never taken for a release
            print(f"warning: could not delete {old}: {exc}", file=sys.stderr)
    return RemoteContext(alias=alias, url=url, wiki=wiki, title=title, release=rid, pages=final)


def _offline(alias: str, host: str) -> dict:
    return {"name": alias, "title": alias, "folder": "", "database": True, "embed_model": "", "rerank_model": "", "mcp": "",
            "documents_dir": "", "works": {k: 0 for k in WORK_KEYS}, "started": False, "has_wiki": False, "remote": True,
            "read_only": True, "server": host, "offline": True}


async def entries() -> list[dict]:
    """One wiki-list entry per lab server wiki: the server's own entry (asked for at once, 3 s each), or an offline one."""
    found = config.remotes()

    async def one(client: httpx.AsyncClient, alias: str, record: dict) -> dict:
        host = urllib.parse.urlsplit(record["url"]).hostname or ""
        try:
            response = await client.get(f"{record['url']}/api/wikis", headers={"Authorization": f"Bearer {_token(alias)}"})
            listed = _listing(response) if response.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            listed = []
        entry = next((w for w in listed if w.get("name") == record["wiki"]), None)
        if entry is None:
            return _offline(alias, host)
        return {**entry, "name": alias, "remote": True, "read_only": True, "server": host, "offline": False}

    if not found:
        return []
    async with httpx.AsyncClient(follow_redirects=False, timeout=3.0) as client:
        return list(await asyncio.gather(*(one(client, alias, record) for alias, record in found.items())))


async def _json(send, status: int, data: dict) -> None:
    body = json.dumps(data).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode("ascii"))]})
    await send({"type": "http.response.body", "body": body})


async def _drained(receive) -> bytes | None:
    """The request's body, read to its end; None when the client went away."""
    body, more = b"", True
    while more:
        message = await receive()
        if message["type"] != "http.request":
            return None
        body += message.get("body", b"")
        more = message.get("more_body", False)
    return body


class Relay:
    """ASGI wrapper of the member's local app: requests for a lab server wiki go to its server.

    /api/wikis/<alias>/agent/... stays here (chats run on this computer), and so does /api/wikis/<alias>/documents...
    (the member's documents, written in the member's own folder: labdocs.py). GET and HEAD under /api/wikis/<alias>/, POST
    to its tools/<tool>, citations and check-draft, and GET, POST and DELETE under /mcp/<alias>/ are forwarded with the
    member's token; anything else on a lab server wiki is refused (403). Every other path goes to `app`."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw = scope.get("raw_path") or urllib.parse.quote(scope.get("path", "")).encode("ascii")
        target = raw.decode("latin-1").split("?", 1)[0]
        if target == "/api/remotes" or target.startswith("/api/remotes/"):
            await self._remotes(scope, receive, send, target)
            return
        if target.startswith("/api/wikis/"):
            kind, alias, sep, rest = "api", *target[len("/api/wikis/"):].partition("/")
        elif target.startswith("/mcp/"):
            kind, alias, sep, rest = "mcp", *target[len("/mcp/"):].partition("/")
        else:
            await self.app(scope, receive, send)
            return
        if not sep or not config.REMOTE_NAME.fullmatch(alias):
            await self.app(scope, receive, send)
            return
        record = config.remotes().get(alias)
        local = kind == "api" and (rest.startswith("agent/") or rest == "documents" or rest.startswith("documents/"))
        if record is None or local:
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        tool = rest.split("/")
        if kind == "api":
            allowed = method in ("GET", "HEAD") or (method == "POST" and (
                rest in POSTED or (len(tool) == 2 and tool[0] == "tools" and tool[1] != "")))
        else:
            allowed = method in ("GET", "POST", "DELETE")
        if not allowed:
            await _json(send, 403, {"error": "a lab server wiki is read-only"})
            return
        await self._forward(scope, receive, send, record, kind, rest, method, alias)

    async def _remotes(self, scope, receive, send, target: str) -> None:
        """GET and POST /api/remotes, DELETE /api/remotes/<alias>: the lab server wikis listed, connected and
        disconnected. The token of a POST goes to `connect` only: never into an answer."""
        method = scope.get("method", "GET").upper()
        alias = target[len("/api/remotes/"):] if target != "/api/remotes" else None
        if alias is None:
            allowed = ("GET", "POST")
        elif config.REMOTE_NAME.fullmatch(alias):
            allowed = ("DELETE",)
        else:
            await _drained(receive)
            await _json(send, 404, {"error": "no such route"})
            return
        if method not in allowed:
            await _drained(receive)
            await _json(send, 405, {"error": "method not allowed"})
            return
        if method == "GET":
            await _drained(receive)
            found = config.remotes()
            await _json(send, 200, {"remotes": [
                {"alias": name, "url": found[name]["url"], "wiki": found[name]["wiki"],
                 "mcp": mcp_entry(name, found[name]), "export": export_line(name)} for name in sorted(found)]})
            return
        if method == "DELETE":
            await _drained(receive)
            try:
                await anyio.to_thread.run_sync(disconnect, alias)
            except ValueError as exc:
                await _json(send, 404, {"error": str(exc)})
                return
            await _json(send, 200, {"disconnected": alias})
            return
        body = await _drained(receive)
        if body is None:
            return  # the client went away
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            await _json(send, 400, {"error": "send a JSON object"})
            return
        url, name, token, wiki = data.get("url"), data.get("alias"), data.get("token"), data.get("wiki")
        if not all(isinstance(v, str) and v.strip() for v in (url, name, token)):
            await _json(send, 400, {"error": "url, alias and token are needed"})
            return
        if wiki is not None and not isinstance(wiki, str):
            await _json(send, 400, {"error": "wiki is a name"})
            return
        token = token.strip()  # (as `litwik connect` strips what is typed)
        if any(not ("!" <= c <= "~") for c in token):
            await _json(send, 400, {"error": "the token has characters a token cannot have"})
            return
        try:
            got = await anyio.to_thread.run_sync(connect, url, name, token, wiki or None)
        except ValueError as exc:
            await _json(send, 400, {"error": str(exc).replace(token, "[token]")})
            return
        await _json(send, 200, {**got, "mcp": mcp_entry(got["alias"], got), "export": export_line(got["alias"])})

    async def _forward(self, scope, receive, send, record: dict, kind: str, rest: str, method: str, alias: str) -> None:
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                return  # the client went away
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_BODY:
                await _json(send, 413, {"error": f"a request to a lab server wiki is at most {MAX_BODY} bytes"})
                return
        query = scope.get("query_string", b"").decode("latin-1")
        url = f"{record['url']}/{'api/wikis' if kind == 'api' else 'mcp'}/{record['wiki']}/{rest}" + (f"?{query}" if query else "")
        given = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        headers = {"Authorization": f"Bearer {_token(alias)}", "accept-encoding": "identity",
                   **{name: given[name] for name in PASSED if name in given}}
        async with httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(10.0, read=300.0)) as client:
            request = client.build_request(method, url, headers=headers, content=body if body or method == "POST" else None)
            try:
                upstream = await client.send(request, stream=True)
            except httpx.HTTPError:
                await _json(send, 502, {"error": f"the lab server {record['url']} did not answer"})
                return
            try:
                if upstream.status_code == 401:
                    await _json(send, 403, {"error": "the lab server refused this member token", "remote_auth": True})
                    return
                await send({"type": "http.response.start", "status": upstream.status_code,
                            "headers": [(k.lower(), v) for k, v in upstream.headers.raw if k.lower() in RETURNED]})

                async def pump() -> None:
                    async for chunk in upstream.aiter_raw():
                        if chunk:
                            await send({"type": "http.response.body", "body": chunk, "more_body": True})
                    await send({"type": "http.response.body", "body": b""})

                async def gone() -> None:  # the browser went away: the stream from the server stops too
                    while (await receive())["type"] != "http.disconnect":
                        pass

                pumping, watching = asyncio.create_task(pump()), asyncio.create_task(gone())
                try:
                    done, _ = await asyncio.wait({pumping, watching}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in (pumping, watching):
                        task.cancel()
                    for task in (pumping, watching):
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await task
                if pumping in done and not pumping.cancelled() and pumping.exception() is not None:
                    raise pumping.exception()
            finally:
                await upstream.aclose()


def _shown(path: Path) -> str:
    """A path as typed in a shell: ~ for the home folder."""
    with contextlib.suppress(ValueError):
        return "~/" + path.relative_to(Path.home()).as_posix()
    return str(path)


def export_line(alias: str) -> str:
    """The shell line that puts the token in the environment variable the MCP entry names: the token file's path
    as `_shown` writes it when it needs no quoting, else the whole path quoted for the shell."""
    path = token_file(alias)
    shown = _shown(path)
    rest = shown[2:] if shown.startswith("~/") else shown
    where = shown if shlex.quote(rest) == rest else shlex.quote(str(path))
    return f'export {env_name(alias)}="$(cat {where})"'


def main(tool: str, argv: list[str]) -> int:
    """`litwik connect` and `litwik disconnect`."""
    if tool == "disconnect":
        parser = argparse.ArgumentParser(prog="litwik disconnect", description="Remove a lab server wiki from this litwik.")
        parser.add_argument("name", help="the name it was connected as (--as)")
        args = parser.parse_args(argv)
        try:
            disconnect(args.name)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"disconnected {args.name}")
        return 0
    parser = argparse.ArgumentParser(prog="litwik connect", description=(
        "Add a lab server's wiki (`litwik serve`) to this litwik. It asks for the member token the server's owner gave "
        "you (`litwik members add`), and keeps it in a file only you can read."))
    parser.add_argument("url", help="the server, such as http://hyena:8766")
    parser.add_argument("--as", dest="alias", required=True, metavar="NAME", help="the name it has in this litwik")
    parser.add_argument("--wiki", help="the server's wiki, when it serves more than one")
    args = parser.parse_args(argv)
    token = getpass.getpass("member token: ").strip()
    if not token:
        print("no token given", file=sys.stderr)
        return 1
    try:
        got = connect(args.url, args.alias, token, args.wiki)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    alias = got["alias"]
    print(f'connected {got["title"]} as {alias}; it is listed under "Lab server"')
    print("for Claude Code, Codex or Cursor, add to .mcp.json:")
    print(json.dumps(mcp_entry(alias), indent=2))
    print(export_line(alias))
    return 0
