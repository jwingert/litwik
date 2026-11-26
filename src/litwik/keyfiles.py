"""Which files are keys or credentials, by their names and the folders they sit in. The app's chat (agents.py), the
folders linked to a document (linked.py) and the agent harness's tools (worktools.py) never read them, wherever they
are. The chat and the harness add the key files their settings name, by any name; the linked folders cannot be the
folders where litwik and other programs keep those (linked.refused).

Tested in tests/test_security.py."""

from __future__ import annotations

import re
from pathlib import Path

# A key or a credential by its file name: litwik's own key files (<service>_key.txt), certificates and private keys,
# environment files, and the sign-in files of common tools (git, npm, PyPI, PostgreSQL, netrc, Claude Code).
KEY_NAME = re.compile(
    r"_key(\.txt)*$|\.key$|\.pem$|\.p12$|\.pfx$|^\.env(\..*)?$|^\.?credentials(\.json)?$"
    r"|^id_(rsa|dsa|ecdsa|ed25519)|^\.git-credentials$|^[._]netrc$|^\.npmrc$|^\.pypirc$|^\.pgpass$|^\.claude\.json$"
    r"|(^|[_.-])token\.json$|^secrets?\.(json|ya?ml|toml)$", re.I)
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
    "secrets.toml", *(part + ("**" if part.endswith("/") else "") for part in SECRET_PARTS)))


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
