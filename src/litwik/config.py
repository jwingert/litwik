"""One wiki's settings: where its files are, where its knowledge base lives, which models it uses.

Standard library only. A wiki is a folder that holds wiki/, raw/, discovery/ and index.md. It is described by
a `wiki.toml`, normally at the top of that folder:

    name = "ac"                       # short name: the MCP server is "<name>-kb"
    title = "AC wiki"
    # root = "~/Wikis/ac"             # only when this file is kept outside the wiki folder

    [kb]                              # derived data, kept outside any synced folder
    dir = "~/.litwik/kb/ac"           # a relative dir (and hf_home) is relative to the wiki folder, not the current one
    db = "ac.sqlite"                  # relative to dir
    # hf_home = "~/.litwik/kb/ac/hf"  # model cache (default: <dir>/hf)

    [models]
    embed = "Qwen/Qwen3-Embedding-0.6B"
    rerank = "BAAI/bge-reranker-v2-m3"

    [files]                           # topic content, relative to the wiki folder (or absolute)
    scope = "config/scope.json"             # scope rules, discovery queries
    facets = "config/facets.json"           # decision-model questions, sets, tag map
    gold = "config/gold.jsonl"              # retrieval gold set
    pairs = "config/pairs.json"             # decision-model question for duplicate pairs
    calibration = "config/calibration.json" # statements the corpus covers and does not cover

    [keys]                            # key files, relative to kb.dir; a key itself never goes in a config
    openalex = "openalex_key.txt"     # a wiki with no key file of its own uses ~/.litwik/keys/<service>_key.txt
    typesafe = "typesafe_key.txt"

    # documents you write in the app: one folder for every wiki, ~/.litwik/settings.toml [documents] dir
    # (default: <your Documents folder>/litwik); a [writer] table here is no longer read

    [search]
    leave_out = ["review", "back"]    # passages that are read by their IDs and not searched (owntext.py): reviews,
                                      # replies and forms; back matter. [] searches everything. After a change:
                                      # litwik build --index-only

    [seats.decision]                  # the model that answers the screening and tagging questions (facets)
    provider = "typesafe"             # typesafe, decisions (a decision model through an agent's decisions route),
    model = "jev-1.14.0"              # or openai-compatible (a language model asked for JSON)
    # agent = "openrouter"            # decisions, openai-compatible: the agent in ~/.litwik/agents.toml that gives endpoint and key
    [seats.reading]                   # the wiki builder: the model that reads papers in full and writes and maintains
    agent = "claude"                  # the wiki's pages, one piece of work at a time (harness.py). `agent` is a
    # model = "sonnet"                # connection of ~/.litwik/agents.toml: Claude ("claude": your own sign-in; "claude-api": your API key), a keyed
                                      # endpoint such as OpenRouter, or a model on this computer. `model` is one of its models
    [seats.chat]                      # the agent the app's chat opens with (and, with `model`, its model)
    agent = "claude"

Every table is optional; the values above are the defaults, except that `dir` defaults to ~/.litwik/kb/<name>
and `db` to <name>.sqlite.

The active wiki is chosen by, in order:
  1. LITWIK_WIKI (set by `litwik --wiki ...`): a wiki.toml, a wiki folder, or a name listed under [wikis] in
     ~/.litwik/wikis.toml
  2. the nearest wiki.toml at or above the current folder
LITWIK_KB_DIR, LITWIK_DB, LITWIK_EMBED, LITWIK_RERANK and LITWIK_DOCUMENTS override the file, for tests and
experiments.
LITWIK_HOME moves ~/.litwik.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import threading
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "wiki.toml"
DEFAULT_EMBED = "Qwen/Qwen3-Embedding-0.6B"
DEFAULT_RERANK = "BAAI/bge-reranker-v2-m3"

# Embedding models: dimension and how queries are marked (prefix string, or a named prompt).
EMBED_MODELS = {
    "BAAI/bge-base-en-v1.5": (768, {"prefix": "Represent this sentence for searching relevant passages: "}),
    "BAAI/bge-large-en-v1.5": (1024, {"prefix": "Represent this sentence for searching relevant passages: "}),
    "Qwen/Qwen3-Embedding-0.6B": (1024, {"prompt_name": "query"}),
}
# The Hugging Face commit each model is loaded at: the snapshot the AC wiki was built and measured with (2026-11-21).
# A model's files at a commit never change, so every install embeds and reranks alike, and a cached model is used
# without asking Hugging Face. A model not listed here is loaded at its newest commit.
MODEL_REVISIONS = {
    "Qwen/Qwen3-Embedding-0.6B": "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
    "BAAI/bge-reranker-v2-m3": "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
}
DEFAULT_SEATS = {"decision": {"provider": "typesafe", "model": "jev-1.14.0"}, "reading": {"agent": "claude"},
                 "chat": {"agent": "claude"}}
DEFAULT_FILES = {"scope": "config/scope.json", "facets": "config/facets.json", "gold": "config/gold.jsonl",
                 "pairs": "config/pairs.json", "calibration": "config/calibration.json"}


MARKED = ("review", "back")  # kinds of passages that are not the paper's own text, or not about its work (owntext.py)


# The resolved database paths of published wikis (wiki.toml `mode = "published"`): dbio.connect opens these
# read-only. Kept here, not in common: common reads the active wiki at import, so config must not import common.
READ_ONLY: set[str] = set()


class ConfigError(SystemExit):
    """No wiki could be resolved, or its wiki.toml is unusable. Exits with the message when uncaught."""


@dataclass(frozen=True)
class Wiki:
    name: str
    title: str
    root: Path  # the wiki folder: wiki/, raw/, discovery/, index.md
    config_path: Path
    kb_dir: Path
    db_path: Path
    hf_home: Path
    embed_model: str
    rerank_model: str
    documents_dir: Path  # where documents written in the app are kept (documents.py)
    files: dict[str, Path] = field(default_factory=dict)
    keys: dict[str, Path] = field(default_factory=dict)
    seats: dict[str, dict] = field(default_factory=dict)  # which model or agent does each job: [seats.<job>]
    layers: dict[str, object] = field(default_factory=dict)  # which layers this wiki builds: [layers] in wiki.toml
    left_out: tuple[str, ...] = MARKED  # kinds of passages this wiki's search leaves out: [search] leave_out
    read_only: bool = False  # a published wiki (`mode = "published"`): its database is opened read-only

    def searched(self, column: str = "kind") -> str:
        """The SQL condition that a passage is one this wiki searches."""
        return f"{column} NOT IN ({', '.join(repr(k) for k in self.left_out)})" if self.left_out else "1"

    def builds_wiki(self) -> bool:
        """Whether this wiki builds the wiki layer (a source page per paper, topic pages) on top of the search, or
        is search only: `[layers] wiki = true | false` in wiki.toml. A wiki.toml that does not say is read from the
        folder: a wiki that has pages builds them."""
        chosen = self.layers.get("wiki")
        if isinstance(chosen, bool):
            return chosen
        return any(True for sub in ("sources", "concepts", "circuits", "methods", "debates", "syntheses", "hubs")
                   for _ in (self.root / "wiki" / sub).glob("*.md"))

    @property
    def fulltext_dir(self) -> Path:
        """Where full text fetched ahead of the wiki is kept (ahead.py): beside the database, outside the wiki's
        folder. It is the publishers' XML, which can be fetched again, and thousands of files of it do not belong
        in a synced folder. raw/ holds the files of the papers the wiki has read."""
        return self.kb_dir / "fulltext"

    def seat(self, job: str) -> dict:
        """The model or agent in a seat (decision, reading, chat), with the defaults for what wiki.toml leaves out.
        The reading seat is the wiki builder (harness.py)."""
        return DEFAULT_SEATS.get(job, {}) | {k: v for k, v in self.seats.get(job, {}).items() if v not in ("", None)}

    def file(self, kind: str) -> Path:
        """Where this wiki keeps one kind of topic content (scope, facets, gold, pairs, calibration)."""
        if kind not in self.files:
            raise ConfigError(f"{self.config_path}: no '{kind}' file is known; kinds: {', '.join(sorted(self.files))}")
        return self.files[kind]

    def key_file(self, service: str) -> Path:
        """The file holding this machine's key for an outside service: the one this wiki names or keeps in its
        knowledge-base folder, or, when it has neither, the one every wiki on this machine shares
        (~/.litwik/keys/<service>_key.txt). The key is never part of a config."""
        own = self.keys.get(service, self.kb_dir / f"{service}_key.txt")
        shared = shared_key_file(service)
        if service not in self.keys and not own.exists() and not own.with_name(own.name + ".txt").exists() and shared.exists():
            return shared
        return own


def documents_folder() -> Path:
    """The user's Documents folder: the one Windows names, which may sit under OneDrive."""
    if os.name == "nt":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:  # 5: My Documents
                return Path(buf.value)
        except (OSError, AttributeError):
            pass
    return Path.home() / "Documents"


def home() -> Path:
    return Path(os.environ.get("LITWIK_HOME") or Path.home() / ".litwik")


def settings_file() -> Path:
    """litwik's own settings, shared by every wiki on this computer: ~/.litwik/settings.toml."""
    return home() / "settings.toml"


def _read_settings() -> tuple[str, dict]:
    """The settings file's text and what it reads as ("" and {} when there is none). A file that is not TOML raises."""
    path = settings_file()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        if os.path.lexists(path):  # a link to a file that cannot be reached (a mount that is away) is not "no settings"
            raise ConfigError(f"{path}: not readable ({exc})")
        return "", {}
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: not readable ({exc})")
    try:
        return text, tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: not valid TOML: {exc}")


def _dir_setting(data: dict, table: str) -> Path | None:
    """`[<table>] dir` of the settings, expanded; None when it is not set. A setting that is not a full path raises."""
    section = data.get(table, {})
    if not isinstance(section, dict):
        raise ConfigError(f"{settings_file()}: [{table}] is a table")
    if "dir" not in section:
        return None
    value = section["dir"]
    try:
        folder = _expand(value) if isinstance(value, str) else None
    except RuntimeError:  # "~someone" for a user this computer does not know
        folder = None
    if folder is None or not folder.is_absolute():
        raise ConfigError(f"{settings_file()}: [{table}] dir is a full path, not {value!r}")
    return folder


def _documents_setting(data: dict) -> Path | None:
    """`[documents] dir` of the settings, expanded; None when it is not set. A setting that is not a full path raises."""
    return _dir_setting(data, "documents")


def documents_root() -> Path:
    """The one folder that holds the documents written in the app, for every wiki: LITWIK_DOCUMENTS when it is set;
    else `[documents] dir` of ~/.litwik/settings.toml; else <Documents>/litwik."""
    if os.environ.get("LITWIK_DOCUMENTS"):
        return Path(os.environ["LITWIK_DOCUMENTS"])
    return _documents_setting(_read_settings()[1]) or documents_folder() / "litwik"


_SETTINGS_LOCK = threading.Lock()


def _set_dir(table: str, folder: str) -> None:
    """Set `[<table>] dir` in ~/.litwik/settings.toml (an empty `folder` removes it). The file is replaced whole,
    through a temp file beside it; a file that cannot be read is left as it is and the change is refused, and so is
    one whose [<table>] _dir_setting would refuse."""
    from . import tomlfile

    folder = folder.strip()
    refusal = ConfigError(f"give the {table} folder's full path, or leave it empty for the default")
    try:
        if folder and not Path(folder).expanduser().is_absolute():
            raise refusal
    except RuntimeError:  # "~someone" for a user this computer does not know
        raise refusal from None
    with _SETTINGS_LOCK:
        text, data = _read_settings()
        _dir_setting(data, table)  # settings that do not read as the reader reads them are refused and left as they are
        if data.get(table, {}).get("dir") == (folder or None):
            return  # already set as asked: the file is not written
        # set_values edits a [<table>] table only: a dotted key or an inline table stays as it was, or would be
        # declared twice, and a "[<table>]" line inside a multiline string is taken for the table. The whole file
        # must read back as before with only [<table>] dir changed; otherwise the change is refused, the file left
        # as it is.
        want = {**data, table: {k: v for k, v in data.get(table, {}).items() if k != "dir"}}
        if folder:
            want[table]["dir"] = folder
        elif table not in data:
            del want[table]
        try:
            new = tomlfile.set_values(text, [(table, "dir", folder or None)])
            after = tomllib.loads(new)
        except (tomlfile.TomlEditError, tomllib.TOMLDecodeError):
            after = None
        if after != want:
            raise ConfigError(f"{settings_file()}: write [{table}] as a table (a [{table}] line, then dir = ...) "
                              "to change it here, or edit the file by hand")
        home().mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".settings.", suffix=".tmp", dir=home())
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(new)
            os.replace(temp, settings_file())
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temp)
            raise


def set_documents_root(folder: str) -> Path:
    """Set the documents folder in ~/.litwik/settings.toml (an empty `folder` goes back to the default) and return the
    folder litwik now uses. The file is replaced whole, through a temp file beside it; a file that cannot be read is
    left as it is and the change is refused, and so is one whose [documents] documents_root would refuse."""
    _set_dir("documents", folder)
    return documents_root()


def models_root() -> Path | None:
    """The computer-wide folder new wikis keep their downloaded models in: `[models] dir` of ~/.litwik/settings.toml;
    None when it is not set (there is no default folder: an existing wiki keeps its own hf_home)."""
    return _dir_setting(_read_settings()[1], "models")


def set_models_root(folder: str) -> Path | None:
    """Set the models folder in ~/.litwik/settings.toml (an empty `folder` removes it) and return models_root()."""
    _set_dir("models", folder)
    return models_root()


def shared_key_file(service: str) -> Path:
    """Where a key that every wiki on this machine may use is kept: one file per service, one line."""
    return home() / "keys" / f"{service}_key.txt"


def registry() -> dict[str, Path]:
    """Wikis this machine knows by name: [wikis] in ~/.litwik/wikis.toml, name -> wiki.toml or wiki folder."""
    path = home() / "wikis.toml"
    if not path.exists():
        return {}
    with path.open("rb") as f:
        return {name: _expand(value) for name, value in tomllib.load(f).get("wikis", {}).items()}


REMOTE_NAME = re.compile(r"^[a-z][a-z0-9-]{1,30}$")  # a lab server wiki's alias here, and its name on the server


def remote_url_problem(url: object) -> str:
    """Why `url` cannot be a lab server's address ("" when it can): http or https, a host, no user info, no path,
    query or fragment, and a port that parses (absent or 1-65535)."""
    import urllib.parse

    if not isinstance(url, str):
        return "the address is not text"
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return "the address's port is not a number from 1 to 65535"
    if parts.scheme not in ("http", "https"):
        return "the address must start with http:// or https://"
    if "@" in parts.netloc:
        return "the address may not hold a user name or password"
    if not parts.hostname:
        return "the address names no host"
    if parts.path != "" or parts.query or parts.fragment or "?" in url or "#" in url:
        return "the address is the server only, such as http://hyena:8766 (no path, query or fragment)"
    if port is not None and not 1 <= port <= 65535:
        return "the address's port is not a number from 1 to 65535"
    return ""


def remotes() -> dict[str, dict]:
    """Lab server wikis this litwik relays to (`litwik connect`): [remotes.<alias>] in ~/.litwik/wikis.toml, alias ->
    {"url", "wiki"}. A record that is not valid is skipped with one line on stderr."""
    import sys

    path = home() / "wikis.toml"
    if not path.exists():
        return {}
    with path.open("rb") as f:
        tables = tomllib.load(f).get("remotes", {})
    out: dict[str, dict] = {}
    if not isinstance(tables, dict):
        print(f"{path}: [remotes] is not a table of lab server wikis; skipped", file=sys.stderr)
        return out
    for alias, record in tables.items():
        url = record.get("url") if isinstance(record, dict) else None
        wiki = record.get("wiki") if isinstance(record, dict) else None
        why = ("its name is not a lowercase letter then 1 to 30 lowercase letters, digits or '-'"
               if not REMOTE_NAME.fullmatch(alias) else
               "its wiki is not a lowercase letter then 1 to 30 lowercase letters, digits or '-'"
               if not isinstance(wiki, str) or not REMOTE_NAME.fullmatch(wiki) else remote_url_problem(url))
        if why:
            print(f"{path}: lab server wiki [remotes.{alias}] skipped: {why}", file=sys.stderr)
            continue
        out[alias] = {"url": url, "wiki": wiki}
    return out


def _expand(value: str, base: Path | None = None) -> Path:
    path = Path(os.path.expandvars(value)).expanduser()
    return path if path.is_absolute() or base is None else base / path


POSIX = os.name != "nt"
WINDOWS_PATH = re.compile(r"^([A-Za-z]:[\\/]|\\\\)")


def _place(value: str, base: Path, setting: str, config_path: Path) -> Path:
    """_expand for a wiki.toml setting, refusing a Windows drive or UNC path on Linux and macOS. There such a path is
    not absolute, so it would be joined under the wiki folder: a wiki made on Windows and copied to a Linux builder
    would put its database, model cache and key files inside the (synced, shared) wiki folder without a word."""
    if POSIX and WINDOWS_PATH.match(os.path.expandvars(value)):
        raise ConfigError(f"{config_path}: {setting} = {value!r} is a Windows path, and this computer is not Windows. "
                          f"Change it to a ~ path (such as \"~/.litwik/kb/<name>\") or a full path on this computer.")
    return _expand(value, base)


def _config_file(path: Path) -> Path | None:
    if path.is_file():
        return path
    if (path / CONFIG_NAME).is_file():
        return path / CONFIG_NAME
    return None


def find(spec: str | None = None, start: Path | None = None) -> Path:
    """The wiki.toml that `spec` (a file, a folder or a registered name) names, or the nearest one above `start`."""
    if spec:
        found = _config_file(Path(spec).expanduser())
        if found is None and spec in (known := registry()):
            found = _config_file(known[spec])
            if found is None:
                raise ConfigError(f"wiki '{spec}' is registered at {known[spec]}, but no {CONFIG_NAME} is there")
        if found is None:
            names = ", ".join(sorted(registry())) or "none"
            raise ConfigError(f"no wiki '{spec}': not a {CONFIG_NAME}, not a folder holding one, and not a name in "
                              f"{home() / 'wikis.toml'} (registered: {names})")
        return found.resolve()
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / CONFIG_NAME).is_file():
            return folder / CONFIG_NAME
    raise ConfigError(f"no wiki: no {CONFIG_NAME} at or above {here}. Run from inside a wiki folder, or name one "
                      f"with `litwik --wiki <name or path>` (or LITWIK_WIKI).")


def load(config_path: Path) -> Wiki:
    try:
        with config_path.open("rb") as f:
            cfg = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{config_path}: not valid TOML ({exc})")
    root = _place(cfg["root"], config_path.parent, "root", config_path) if "root" in cfg else config_path.parent
    name = cfg.get("name") or root.name.lower().replace(" ", "-")
    kb, models = cfg.get("kb", {}), cfg.get("models", {})
    env = os.environ.get
    # A relative [kb] dir or hf_home is relative to the wiki folder (root), like [files]: relative to
    # the current folder it would name a different database for every folder litwik is started from.
    kb_dir = Path(env("LITWIK_KB_DIR") or (_place(kb["dir"], root, "[kb] dir", config_path) if kb.get("dir") else home() / "kb" / name))
    db_path = Path(env("LITWIK_DB") or _place(kb.get("db") or f"{name}.sqlite", kb_dir, "[kb] db", config_path))
    hf_home = _place(kb["hf_home"], root, "[kb] hf_home", config_path) if kb.get("hf_home") else kb_dir / "hf"
    files = {kind: _place(value, root, f"[files] {kind}", config_path) for kind, value in (DEFAULT_FILES | cfg.get("files", {})).items()}
    keys = {service: _place(value, kb_dir, f"[keys] {service}", config_path) for service, value in cfg.get("keys", {}).items()}
    search = cfg["search"] if isinstance(cfg.get("search"), dict) else {}
    left_out = search.get("leave_out", list(MARKED))
    if not isinstance(left_out, list) or any(k not in MARKED for k in left_out):
        raise ConfigError(f"{config_path}: [search] leave_out is a list that may hold {' and '.join(MARKED)}, not {left_out!r}")
    mode = cfg.get("mode", "builder")
    if mode not in ("builder", "published"):
        raise ConfigError(f"{config_path}: mode = {mode!r} is \"builder\" or \"published\"")
    read_only = mode == "published"
    if read_only:
        READ_ONLY.add(str(db_path.resolve()))
    documents_dir = documents_root()  # one folder for every wiki (settings.toml); wiki.toml's old [writer] dir is not read
    return Wiki(name=name, title=cfg.get("title") or name, root=root, config_path=config_path, kb_dir=kb_dir,
                db_path=db_path, hf_home=hf_home, embed_model=env("LITWIK_EMBED") or models.get("embed") or DEFAULT_EMBED,
                rerank_model=env("LITWIK_RERANK") or models.get("rerank") or DEFAULT_RERANK, documents_dir=documents_dir,
                files=files, keys=keys,
                seats={job: dict(v) for job, v in cfg.get("seats", {}).items() if isinstance(v, dict)},
                layers=dict(cfg["layers"]) if isinstance(cfg.get("layers"), dict) else {}, left_out=tuple(left_out),
                read_only=read_only)


def wiki_named(name: str, served: Mapping[str, Wiki] | None = None) -> Wiki | None:
    """The wiki whose name is `name` (exact): one of `served` (the wikis the app serves), else one registered in
    ~/.litwik/wikis.toml whose wiki.toml loads; None when this computer has none of that name."""
    for wiki in (served or {}).values():
        if wiki.name == name:
            return wiki
    for path in registry().values():
        found = _config_file(path)
        if found is None:
            continue
        try:
            wiki = load(found)
        except ConfigError:
            continue
        if wiki.name == name:
            return wiki
    return None


def active() -> Wiki:
    """The wiki this process works on. Modules read it once, when they are imported."""
    return load(find(os.environ.get("LITWIK_WIKI")))
