"""Which files are keys or credentials, by their names and the folders they sit in. The app's chat (agents.py), the
folders linked to a document (linked.py) and the agent harness's tools (worktools.py) never read them, wherever they
are; each adds the key files its own settings name.

Tested in tests/test_security.py."""

from __future__ import annotations

import re
from pathlib import Path

# A key or a credential by its file name: litwik's own key files (<service>_key.txt), certificates and private keys,
# environment files, and the sign-in files of common tools (git, npm, PyPI, PostgreSQL, netrc, Claude Code).
KEY_NAME = re.compile(
    r"_key(\.txt)*$|\.key$|\.pem$|\.p12$|\.pfx$|^\.env(\..*)?$|api[_-]?key|^\.?credentials(\.json)?$"
    r"|^id_(rsa|dsa|ecdsa|ed25519)|^\.git-credentials$|^[._]netrc$|^\.npmrc$|^\.pypirc$|^\.pgpass$|^\.claude\.json$"
    r"|(^|[_.-])token\.json$|^secrets?\.(json|ya?ml|toml)$", re.I)
# Folders that hold keys: any file in them. (Claude Code's own folder is not one: its saved tool results are the
# chat's own reading. Its sign-in, .credentials.json, is a key by name; its user settings lie outside every folder the
# chat may read.)
SECRET_PARTS = (".ssh/", ".aws/", ".gnupg/", ".azure/", ".kube/", ".docker/", ".config/gcloud/", ".config/gh/")


# The same as globs, for tools that take globs: Claude Code turns a deny rule Read(**/<glob>) into an exclusion
# (ripgrep's --glob !...) in every Grep and Glob, wherever they look (agents.py). Globs match letter case as written:
# the usual spellings are listed; a Read is checked by `secret`, which ignores case.
GLOBS = ("*_key", "*_key.txt", "*_key.txt.txt", "*_KEY", "*_KEY.txt", "*.key", "*.pem", "*.p12", "*.pfx", ".env", ".env.*",
         "*api_key*", "*api-key*", "*apikey*", "*API_KEY*", "*Api_Key*", "*ApiKey*", "*apiKey*", "credentials",
         ".credentials", "credentials.json", ".credentials.json", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
         ".git-credentials", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass", ".claude.json", "*token.json",
         "secret.json", "secrets.json", "secret.yaml", "secrets.yaml", "secret.yml", "secrets.yml", "secret.toml",
         "secrets.toml", ".git/config", *(f"{part}**" for part in SECRET_PARTS))


def secret(path: Path | str) -> bool:
    """Whether a file is a key or a credential by its name, or sits in a folder of them."""
    path = Path(path)
    posix = "/" + path.as_posix().lower().strip("/") + "/"
    return bool(KEY_NAME.search(path.name)) or any(
        f"/{part}" in posix if part.endswith("/") else f"/{part}/" in posix for part in SECRET_PARTS)
