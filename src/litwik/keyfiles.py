"""Which files are keys or credentials, by their names and the folders they sit in. The app's chat (agents.py), the
folders linked to a document (linked.py) and the agent harness's tools (worktools.py) never read them, wherever they
are. The chat and the harness add the key files their settings name, by any name; the linked folders cannot be the
folders where litwik and other programs keep those (linked.refused).

Tested in tests/test_security.py."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

# A key or a credential by its file name: litwik's own key files (<service>_key.txt) and the local service's token
# (service_token, servicetoken.py), certificates and private keys, environment files, and the sign-in files of common
# tools (git, npm, PyPI, PostgreSQL, netrc, Claude Code).
KEY_NAME = re.compile(
    r"_key(\.txt)*$|\.key$|\.pem$|\.p12$|\.pfx$|^\.env(\..*)?$|^\.?credentials(\.json)?$"
    r"|^id_(rsa|dsa|ecdsa|ed25519)|^\.git-credentials$|^[._]netrc$|^\.npmrc$|^\.pypirc$|^\.pgpass$|^\.claude\.json$"
    r"|(^|[_.-])token\.json$|^secrets?\.(json|ya?ml|toml)$|^service_token(\..*)?$", re.I)
# A name that says it holds an API key, unless it is code (api_keys.py: code that handles keys). A note or a text
# file so named may hold one, so it counts.
API_KEY = re.compile(r"api[_-]?key", re.I)
CODE = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".r", ".m", ".jl", ".java", ".go", ".rs", ".c", ".cpp", ".h",
        ".cs", ".rb", ".php", ".swift", ".kt"}
# Environment files that are templates, with no keys in them
TEMPLATE = re.compile(r"^\.env\.(example|sample|template|dist|defaults)$", re.I)
# Folders that hold keys: any file in them; and files that hold them by where they are (a repository's settings,
# where remote addresses carry tokens). (Claude Code's own folder is not one: its saved tool results are the chat's
# own reading. Its sign-in, .credentials.json, is a key by name; its user settings lie outside every folder the
# chat may read.)
SECRET_PARTS = (".ssh/", ".aws/", ".gnupg/", ".azure/", ".kube/", ".docker/", ".config/gcloud/", ".config/gh/", ".git/config")


def _anycase(glob: str) -> str:
    """A glob that matches its letters in either case ([kK][eE][yY]): ripgrep's exclusions match case as written."""
    return "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in glob)


# The same as globs, for tools that take globs: Claude Code turns a deny rule Read(**/<glob>) into an exclusion
# (ripgrep's --glob !...) in every Grep and Glob, wherever they look (agents.py). Every letter matches either case.
GLOBS = tuple(_anycase(g) for g in (
    "*_key", "*_key.txt", "*_key.txt.txt", "*.key", "*.pem", "*.p12", "*.pfx", ".env", ".env.*", "*api_key*", "*api-key*",
    "*apikey*", "credentials", ".credentials", "credentials.json", ".credentials.json", "id_rsa*", "id_dsa*", "id_ecdsa*",
    "id_ed25519*", ".git-credentials", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass", ".claude.json", "*token.json",
    "secret.json", "secrets.json", "secret.yaml", "secrets.yaml", "secret.yml", "secrets.yml", "secret.toml",
    "secrets.toml", "service_token", "service_token.*", *(part + ("**" if part.endswith("/") else "") for part in SECRET_PARTS)))


def secret(path: Path | str) -> bool:
    """Whether a file is a key or a credential by its name, or sits in a folder of them."""
    path = Path(path)
    name = path.name
    posix = "/" + path.as_posix().lower().strip("/") + "/"
    if any(f"/{part}" in posix if part.endswith("/") else f"/{part}/" in posix for part in SECRET_PARTS):
        return True
    if TEMPLATE.match(name):
        return False
    return bool(KEY_NAME.search(name)) or (bool(API_KEY.search(name)) and path.suffix.lower() not in CODE)


def write_private(path: Path | str, text: str, in_place: bool = True) -> Path:
    """Write a key (or another secret) to its file so that only its owner can read it, from the first byte.

    Writing the file and then chmod-ing it leaves a moment in which, on Linux, anyone on the machine may read the key,
    and a file that already exists keeps its loose permissions until the chmod. So the text goes to a new file in the
    same folder, made with mode 0o600 (mkstemp), which then replaces the old one in one step: a reader sees the old key
    or the new one, never half of either. litwik's own keys folder (~/.litwik/keys) is made 0o700 when it is made. On
    Windows the modes are mostly ignored and the file takes its folder's permissions, as any file there does; when
    Windows refuses the replace (another program holds the old file open), the old file is overwritten in place.
    `in_place` False: it is left whole instead, and the PermissionError is raised (a saved chat, chatlog.py)."""
    from . import config  # here, not at the top: keyfiles stays importable without a wiki's settings

    path = Path(path)
    folder = path.parent
    if not folder.is_dir():
        keys = config.home() / "keys"
        folder.mkdir(parents=True, exist_ok=True)
        if folder.resolve() == keys.resolve():
            try:
                folder.chmod(0o700)
            except OSError:
                pass
    data = text.encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=folder)  # 0o600, binary on Windows
    try:
        with os.fdopen(fd, "wb") as f:  # (all of it or an error: one os.write may write only a part on a full disk)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.replace(tmp, path)
            return path
        except PermissionError:
            if os.name != "nt" or not in_place:
                raise
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    # Windows only: another program holds the old file open, so write over it in place.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return path
