"""The builder: what the app's Build screens read and write.

  wikis      the wikis this machine knows, a new wiki made from a topic, an existing folder registered
  settings   one wiki's wiki.toml: title, models, where things are kept, the model in each seat
  scope      the scope file: the rules screeners apply, the queries each source runs
  facets     the decision model's questions, the named sets of them, and the tags their answers assign

Everything here is plain files: wiki.toml keeps its comments (tomlfile.py), and a JSON file is written back with
the keys this module does not know left as they were. The version of a file that a save replaces is kept beside
it: the questions file as facets-<its version>.json (the convention the tools already follow), the scope file in
config/history/.

A key for an outside service is never read here: only whether its file is there.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from . import config, keyfiles, tomlfile
from .config import Wiki

NAME = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
QUESTION = re.compile(r"^[a-z][a-z0-9_]{0,60}$")
QUERY = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
TAG = re.compile(r"^[a-z][a-z0-9-]*/[a-z0-9][a-z0-9-]*$")
TEMPLATES = Path(__file__).parent / "templates"
SEATS = {
    "embed": "Embeddings: turns passages and abstracts into vectors for search and for the related-works lists.",
    "rerank": "Reranker: reorders the first search hits by how well each passage answers the query.",
    "decision": "Decision model: answers the screening and tagging questions about each candidate's title and abstract.",
    "reading": "Wiki builder: reads papers in full, extracts claims, writes and maintains the wiki's pages, one piece of work at a time. "
               "Claude (on your own sign-in or your own API key), another model reached with a key, or a model on this computer.",
    "chat": "Chat: the agent the chat pane opens with.",
}
SEAT_NAMES = {"decision": "Decision model", "reading": "Wiki builder", "chat": "Chat"}  # what the app calls each seat
KEYS = {
    "openalex": ("OpenAlex", "bibliographic records, discovery queries and citation links", "OPENALEX_API_KEY"),
    "typesafe": ("TypeSafe (Jev)", "the decision model: titles, abstracts, journal names and publication types are sent", "TYPESAFE_API_KEY"),
}
# where candidates can be searched for; each source finds identifiers, and OpenAlex supplies the record (sources.py)
SOURCES = {
    "openalex": {"label": "OpenAlex", "syntax": 'Boolean search of titles and abstracts: "memory consolidation" AND (sleep OR replay)',
                 "note": "The reference index: every candidate's record comes from here, whatever source found it."},
    "pubmed": {"label": "PubMed", "syntax": 'PubMed query: "memory consolidation"[tiab] AND (sleep[tiab] OR replay[tiab])',
               "note": "NCBI E-utilities. Biomedical journals; MeSH terms and field tags work."},
    "europepmc": {"label": "Europe PMC", "syntax": 'Europe PMC query: (TITLE:"memory consolidation" OR ABSTRACT:"memory consolidation") AND sleep',
                  "note": "Europe PMC REST search. Covers PubMed plus preprints and full-text search."},
    "crossref": {"label": "Crossref", "syntax": "Free text, matched against titles, authors and journals: memory consolidation sleep",
                 "note": "Crossref REST API. Broadest coverage, loosest matching: keep the limit low."},
    "arxiv": {"label": "arXiv", "syntax": 'arXiv query: all:"memory consolidation" AND (all:sleep OR all:replay)',
              "note": "arXiv API. Physics, computer science, quantitative biology preprints."},
    "biorxiv": {"label": "bioRxiv and medRxiv", "syntax": 'Europe PMC query, limited to these two servers: "memory consolidation" AND sleep',
                "note": "Searched through Europe PMC's preprint index, because bioRxiv's own API has no keyword search."},
}


UA = {"User-Agent": "litwik-builder/0.1 (personal research wiki; Python urllib)"}
KEY_MAX = 400  # longer than any key these services issue
_last_try: dict[str, float] = {}  # per source, when the last trial search was sent


class BuilderError(Exception):
    """Something the person can act on: a bad name, a folder that is not empty, a question with no wording."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def qhash(q: dict) -> str:
    """Identity of one question's exact wording (the same hash facets.py stores answers under)."""
    return hashlib.sha1(json.dumps(q, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def _read_json(path: Path) -> tuple[dict, int]:
    """A JSON file and the indent it is written with."""
    if not path.is_file():
        return {}, 1
    text = path.read_text(encoding="utf-8")
    m = re.search(r"\n( +)\S", text)
    try:
        return json.loads(text), len(m.group(1)) if m else 1
    except ValueError as exc:
        raise BuilderError(f"{path} is not valid JSON ({exc}); correct it in the file itself", 500)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def _write_json(path: Path, data: dict, indent: int) -> None:
    _write(path, json.dumps(data, indent=indent, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------------------------------ what a wiki holds
_KEPT: dict[tuple[str, str], tuple] = {}  # (what, database) -> (the database's state when read, the value, when)
KEEP_WHILE_CHANGING = 20.0  # seconds a value is reused while the database is being written (a step is running)


def _db_state(wiki: Wiki) -> tuple:
    out = []
    for path in (wiki.db_path, wiki.db_path.with_name(wiki.db_path.name + "-wal")):
        try:
            st = path.stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _kept(what: str, wiki: Wiki, read):
    """A value read from the knowledge base, read again only when the database has changed. On a large base the
    counts take seconds, and the Updates page asks for them every few seconds."""
    key, state, now = (what, str(wiki.db_path)), _db_state(wiki), time.time()
    hit = _KEPT.get(key)
    if hit and (hit[0] == state or now - hit[2] < KEEP_WHILE_CHANGING):
        return hit[1]
    value = read()
    _KEPT[key] = (state, value, now)
    return value


def forget_counts(db_path) -> None:
    """Drop what is kept for one knowledge base: a step that wrote to it has ended."""
    for key in [k for k in _KEPT if k[1] == str(db_path)]:
        _KEPT.pop(key, None)


def one_count(wiki: Wiki, sql: str) -> int:
    """One number from the wiki's database; 0 when there is no database, or the table or column is not there yet."""
    if not wiki.db_path.is_file():
        return 0
    conn = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        return int(conn.execute(sql).fetchone()[0] or 0)
    except sqlite3.OperationalError:
        return 0
    finally:
        conn.close()


def counts(wiki: Wiki) -> dict:
    """Sizes read straight from the knowledge base, without loading anything: {} when there is none yet."""
    return copy.deepcopy(_kept("counts", wiki, lambda: _counts(wiki)))


def _counts(wiki: Wiki) -> dict:
    if not wiki.db_path.is_file():
        return {}
    out: dict = {}
    try:
        conn = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return {}
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

        def one(sql: str) -> int:
            return conn.execute(sql).fetchone()[0] or 0

        if "papers" in tables:
            out["papers"] = one("SELECT count(*) FROM papers")
        if "passages" in tables:
            out["passages"] = one(f"SELECT count(*) FROM passages WHERE {wiki.searched()}")
        if "candidates" in tables:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(candidates)")}
            out["candidates"] = one("SELECT count(*) FROM candidates")
            out["by_status"] = dict(conn.execute("SELECT coalesce(status, ''), count(*) FROM candidates GROUP BY 1").fetchall())
            out["by_decision"] = dict(conn.execute("SELECT coalesce(decision, 'undecided'), count(*) FROM candidates GROUP BY 1").fetchall())
            out["no_abstract"] = one("SELECT count(*) FROM candidates WHERE coalesce(abstract, '') = ''")
            kept = "decision = 'include'" + (" AND duplicate_of IS NULL" if "duplicate_of" in cols else "")
            out["included"] = one(f"SELECT count(*) FROM candidates WHERE {kept}")
            out["ingested"] = one(f"SELECT count(*) FROM candidates WHERE {kept} AND coalesce(citekey, '') != ''") if "citekey" in cols else 0
            out["by_source"] = {}
            for (via,) in conn.execute("SELECT found_via FROM candidates WHERE found_via IS NOT NULL"):
                for part in {p.split(":", 1)[0] for p in via.split(";") if p}:
                    out["by_source"][part] = out["by_source"].get(part, 0) + 1
            out["duplicates"] = one("SELECT count(*) FROM candidates WHERE duplicate_of IS NOT NULL") if "duplicate_of" in cols else 0
            if "calib" in tables:
                out["calib"] = one("SELECT count(*) FROM calib")
                out["calib_twice"] = one("SELECT count(*) FROM calib WHERE d1 IS NOT NULL AND d2 IS NOT NULL")
                out["calib_decided"] = one("SELECT count(*) FROM calib c JOIN candidates k USING (openalex) WHERE k.decision IN ('include', 'exclude')")
        if "cand_emb" in tables:
            out["embedded"] = one("SELECT count(*) FROM cand_emb")
        if "cite_edges" in tables:
            out["citation_edges"] = one("SELECT count(*) FROM cite_edges")
        if "facet_qa" in tables:
            out["answers"] = one("SELECT count(*) FROM facet_qa")
            out["papers_answered"] = one("SELECT count(DISTINCT openalex) FROM facet_qa")
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return out


def describe(wiki: Wiki) -> dict:
    pages = sum(1 for _ in (wiki.root / "wiki").rglob("*.md")) if (wiki.root / "wiki").is_dir() else 0
    return {"name": wiki.name, "title": wiki.title, "root": str(wiki.root), "config": str(wiki.config_path), "kb_dir": str(wiki.kb_dir),
            "has_kb": wiki.db_path.is_file(), "pages": pages, "counts": counts(wiki)}


def overview(serving: dict[str, Wiki]) -> list[dict]:
    """Every wiki this machine knows by name, including one whose folder has gone missing, and what each holds."""
    rows, seen = [], set()
    for name, path in sorted(config.registry().items()):
        row = {"name": name, "path": str(path), "registered": True, "served": name in serving}
        try:
            wiki = config.load(config.find(str(path)))
            row |= describe(wiki) | {"name": name}
            seen.add(wiki.config_path)
        except SystemExit as exc:
            row["error"] = str(exc)
        rows.append(row)
    listed = {row["name"] for row in rows}
    for name, wiki in serving.items():
        if wiki.config_path not in seen and name not in listed:  # served from the folder the service started in, not from the list
            rows.append(describe(wiki) | {"name": name, "path": str(wiki.root), "registered": False, "served": True})
    return rows


# ------------------------------------------------------------------------------------------ making and registering wikis
def _registry_file() -> Path:
    return config.home() / "wikis.toml"


def _register(name: str, target: Path) -> None:
    path = _registry_file()
    text = path.read_text(encoding="utf-8") if path.is_file() else (
        "# Wikis this machine knows by name: `litwik --wiki <name> ...`. Each value is a wiki.toml or a wiki folder.\n[wikis]\n")
    _write(path, tomlfile.set_value(text, "wikis", name, target.as_posix()))


def register(path: str, name: str = "") -> Wiki:
    """Add a folder that already holds a wiki.toml to this machine's list of wikis."""
    target = Path(path.strip().strip('"')).expanduser()
    if not path.strip() or not target.is_absolute():
        raise BuilderError("give the wiki folder's full path")
    try:
        wiki = config.load(config.find(str(target)))
    except SystemExit as exc:
        raise BuilderError(str(exc))
    name = (name or wiki.name).strip().lower()
    if not NAME.match(name):
        raise BuilderError("a wiki's name is 2 to 31 lowercase letters, digits or hyphens, starting with a letter")
    if name in config.remotes():
        raise BuilderError(f"a lab server wiki is already connected as '{name}'", 409)
    known = config.registry()
    if name in known and config._config_file(known[name]) != wiki.config_path:
        raise BuilderError(f"another wiki is already registered as '{name}' ({known[name]})", 409)
    _register(name, wiki.root if wiki.config_path.parent == wiki.root else wiki.config_path)
    return wiki


def forget(name: str) -> None:
    """Take a wiki off this machine's list. Its folder and its knowledge base are not touched."""
    path = _registry_file()
    if name not in config.registry():
        raise BuilderError(f"no wiki is registered as '{name}'", 404)
    _write(path, tomlfile.set_value(path.read_text(encoding="utf-8"), "wikis", name, None))


def _model_cache(root: Path | None) -> str:
    """A line for a new wiki's [kb] table that points it at the models folder: litwik's own (`root`, the `[models] dir`
    of ~/.litwik/settings.toml) when it is set; else the models another wiki on this machine has already downloaded,
    so making a wiki does not fetch the embedding and reranking models a second time. "" when neither is there."""
    if root is not None:
        return f"hf_home = {tomlfile.fmt(root.as_posix())}   # litwik's models folder ([models] dir in ~/.litwik/settings.toml)\n"
    for path in config.registry().values():
        try:
            other = config.load(config.find(str(path)))
        except SystemExit:
            continue
        if other.hf_home.is_dir() and any(other.hf_home.iterdir()):
            return f"hf_home = {tomlfile.fmt(other.hf_home.as_posix())}   # the models already downloaded for '{other.name}'\n"
    return ""


MADE_QUESTION = "Does this paper belong in a knowledge base on the following topic, under the rules given in the criteria? Topic: "


def screen_question(topic: str, rules: str) -> dict:
    """The single in-scope verdict a decision model gives each candidate, worded from the wiki's own scope."""
    inside, _, outside = rules.partition("OUT OF SCOPE")
    return {"type": "noul",
            "instructions": f"{MADE_QUESTION}{topic.strip()}",
            "criteria": {"true": inside.strip() or f"IN SCOPE: the paper is about {topic.strip()}",
                         "false": ("OUT OF SCOPE" + outside).strip() if outside else "OUT OF SCOPE: the paper is not about this topic, or touches it only in passing."}}


def slug(title: str) -> str:
    """A wiki's short name from its title: "Sleep and memory (2026)" gives "sleep-and-memory-2026"."""
    import unicodedata

    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii").lower()
    name = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:30].strip("-")
    return name if NAME.match(name) else ("wiki-" + name)[:30].strip("-") if name else ""


def default_root() -> Path:
    """Where a new wiki's folder is made when none is given: Wikis in the person's home folder."""
    return Path.home() / "Wikis"


def first_rules(topic: str, brief: str = "") -> str:
    """The scope rules a new wiki starts with: a first draft from the topic sentence and the person's own brief."""
    covers = f" What the person said it should cover: {brief.strip()}" if brief.strip() else ""
    return (f"IN SCOPE: primary papers, reviews and methods papers about: {topic}.{covers} "
            "OUT OF SCOPE: papers that touch this topic only in passing; editorials, corrections and meeting notices with no findings.")


def create(name: str, title: str, folder: str, topic: str, kb_dir: str = "", wiki_layer: bool = True, brief: str = "") -> Wiki:
    """A new wiki from a topic: the folder with its manual, empty pages and starting config, registered by name.
    `wiki_layer` False makes it search only: the papers are found, screened and indexed, and no pages are written
    about them. It can be turned on later (Build). `brief` is the person's own account of the goal and
    of what to cover and leave out; it is kept in the scope file, for the rules, searches and tags to be
    drafted from. With no `folder`, the wiki is made in Wikis/<name> in the home folder."""
    title, topic, brief = title.strip(), " ".join(topic.split()), " ".join(brief.split())
    name = name.strip().lower() or slug(title)  # the short name follows the title unless one is given
    if not NAME.match(name):
        raise BuilderError("a wiki's name is 2 to 31 lowercase letters, digits or hyphens, starting with a letter")
    if name in config.registry():
        raise BuilderError(f"a wiki is already registered as '{name}'", 409)
    if name in config.remotes():
        raise BuilderError(f"a lab server wiki is already connected as '{name}'", 409)
    if len(topic) < 15:
        raise BuilderError("say in a sentence what the wiki is about: the scope rules and the first screening question start from it")
    try:
        models = config.models_root()  # read before any folder is made: a setting that does not read writes nothing
    except config.ConfigError as exc:
        raise BuilderError(str(exc))
    root = Path(folder.strip().strip('"')).expanduser() if folder.strip() else default_root() / name
    if not root.is_absolute():
        raise BuilderError("give the full path of the folder to make the wiki in, or leave it empty for the usual place")
    if root.is_file() or (root.is_dir() and any(root.iterdir())):
        raise BuilderError(f"{root} already has files in it: choose a new or empty folder (to add a folder that is already a wiki, register it)", 409)
    title = title or name
    given = kb_dir.strip().strip('"').replace("\\", "/")
    if given and not Path(given).expanduser().is_absolute():
        raise BuilderError("give the full path of the folder for the knowledge base, or leave it empty for the usual place")
    kb = given or (config.home() / "kb" / name).as_posix()  # where it is kept; written to wiki.toml only when chosen
    today = time.strftime("%Y-%m-%d")
    for sub in ("raw/inbox", "raw/papers", "raw/notes", "raw/assets", "wiki/sources", "wiki/concepts", "wiki/methods", "wiki/debates",
                "wiki/syntheses", "discovery", "config"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    _write(root / "wiki.toml", f"""# Settings for this wiki, read by the litwik tools. See CLAUDE.md section 1.
name = {tomlfile.fmt(name)}
title = {tomlfile.fmt(title)}

[kb]                       # derived data: local, rebuildable from this folder with `litwik build`
{"dir = " + tomlfile.fmt(kb) if given else "# dir = ...              (when left out: <litwik's own folder>/kb/" + name + ")"}
db = {tomlfile.fmt(name + ".sqlite")}
{_model_cache(models)}
[models]
embed = {tomlfile.fmt(config.DEFAULT_EMBED)}
rerank = {tomlfile.fmt(config.DEFAULT_RERANK)}

[layers]                   # what is built on the works in scope: the search always; the wiki's pages when true
wiki = {tomlfile.fmt(bool(wiki_layer))}

[files]                    # topic content, relative to this folder
scope = "config/scope.json"
facets = "config/facets.json"
gold = "config/gold.jsonl"
pairs = "config/pairs.json"
calibration = "config/calibration.json"
""")
    manual = (TEMPLATES / "CLAUDE.md").read_text(encoding="utf-8")
    for key, value in {"title": title, "topic": topic, "name": name, "date": today, "folder": root.name, "kb_dir": kb}.items():
        manual = manual.replace("{{" + key + "}}", value)
    _write(root / "CLAUDE.md", manual)
    front = "---\ntype: {kind}\ntitle: {title}\ncreated: {today}\nupdated: {today}\ntags: []\nsources: []\n---\n\n"
    _write(root / "wiki" / "overview.md", front.format(kind="overview", title=f"{title}: overview", today=today)
           + f"# {title}: overview\n\n**Topic:** {topic}\n\nNo sources have been ingested yet.\n")
    _write(root / "wiki" / "reading-queue.md", front.format(kind="meta", title="Reading queue", today=today)
           + "# Reading queue\n\nCandidate sources not yet ingested. Discovery fills this in.\n")
    _write(root / "wiki" / "pdf-checklist.md", front.format(kind="meta", title="PDF checklist", today=today)
           + "# PDF checklist\n\nIngested sources still missing a local PDF or figure images.\n")
    _write(root / "index.md", f"# {title}: index\n\n## Overview\n- [[overview]]: the big picture\n- [[reading-queue]]: works screened into scope and not yet read\n"
                              "- [[pdf-checklist]]: ingested sources still missing a local PDF or figure images\n\n## Debates\n\n## Concepts\n\n## Methods\n\n"
                              "## Syntheses\n\n## Sources\n")
    _write(root / "log.md", f"# Log\n\n## [{today}] setup | wiki created\n- Created by litwik's builder. Topic: {topic}\n")
    rules = first_rules(topic, brief)
    _write_json(root / "config" / "scope.json", {
        "_doc": "Scope for discovery. 'topic' is the one sentence screening agents are told the knowledge base is about; "
                "'brief' is the person's own account of the goal and coverage, which the rest is drafted from; "
                "'rules' is the text screeners apply; 'queries' are OpenAlex title/abstract searches; 'source_queries' are searches of "
                "the other sources, by source. Change it through the app's chat or here, then refresh the database.",
        "changelog": {today: "Created with the wiki. The rules are a first draft from the topic sentence: make them specific."},
        "topic": topic, **({"brief": brief} if brief else {}), "rules": rules, "queries": {}, "source_queries": {}}, 2)
    _write_json(root / "config" / "facets.json", {
        "_doc": "Questions about one candidate (title and abstract), answered with probabilities by the decision model. Answers are stored "
                "per question and per exact wording, so rewording a question means asking it again. 'sets' name the questions a run asks; "
                "'tag_map' gives each tag the answers that assign it ('question' for a yes/no question, 'question=option' for a choice).",
        "version": f"v1-{today}", "changes": "v1: the in-scope verdict, worded from the topic.",
        "sets": {"screen": ["holistic_in_scope"], "facets": [], "scope": ["holistic_in_scope"], "tags": []},
        "tag_map": {}, "thresholds": {}, "questions": {"holistic_in_scope": screen_question(topic, rules)}}, 1)
    _write(root / "config" / "gold.jsonl", "")
    _write_json(root / "config" / "calibration.json", {"covered": [], "not_covered": []}, 1)
    shutil.copyfile(TEMPLATES / "pairs.json", root / "config" / "pairs.json")
    _write_json(root / ".mcp.json", {"mcpServers": {f"{name}-kb": {"command": Path(sys.executable).as_posix(),
                                                                    # -P: the wiki's folder (Claude Code starts the server there) stays off the import path
                                                                    "args": ["-P", "-m", "litwik", "--wiki", str(root), "server"]}}}, 2)
    _register(name, root)
    wiki = config.load(root / "wiki.toml")
    wiki.kb_dir.mkdir(parents=True, exist_ok=True)  # the tools open the database there
    return wiki


# ------------------------------------------------------------------------------------------ settings (wiki.toml)
def _key_state(wiki: Wiki, service: str) -> dict:
    label, use, env = KEYS[service]
    file = wiki.key_file(service)
    present = any(p.is_file() and p.stat().st_size > 0 for p in (file, file.with_name(file.name + ".txt")))
    return {"service": service, "label": label, "used_for": use, "file": str(file), "present": present, "in_environment": bool(os.environ.get(env)),
            "env": env, "shared": str(config.shared_key_file(service))}


def _wiki_builder(wiki: Wiki) -> dict:
    """The wiki builder's seat as it resolves on this computer: connection, model, which of the three routes it is and
    what its dollars are. Nothing is asked of a service here, so it does not say whether the seat can work right now."""
    from . import harness

    return harness.describe(wiki)


def settings(wiki: Wiki) -> dict:
    return {"name": wiki.name, "title": wiki.title, "root": str(wiki.root), "config": str(wiki.config_path), "kb_dir": str(wiki.kb_dir),
            "db": str(wiki.db_path), "has_kb": wiki.db_path.is_file(), "documents_dir": str(wiki.documents_dir),
            "models": {"embed": wiki.embed_model, "rerank": wiki.rerank_model},
            # whether the wiki layer is built on top of the search, and whether wiki.toml says so or the folder does
            "layers": {"wiki": wiki.builds_wiki(), "chosen": isinstance(wiki.layers.get("wiki"), bool)},
            "seats": {"decision": wiki.seat("decision"), "reading": wiki.seat("reading"), "chat": wiki.seat("chat")},
            "seat_notes": SEATS, "seat_names": SEAT_NAMES, "builder": _wiki_builder(wiki),
            "files": {kind: {"path": str(path), "exists": path.is_file()} for kind, path in sorted(wiki.files.items())},
            "keys": [_key_state(wiki, s) for s in KEYS]}


def save_settings(wiki: Wiki, changes: dict) -> Wiki:
    """Write changed settings into wiki.toml and return the wiki as it now reads. Unknown keys are refused. The
    documents folder is litwik's, not the wiki's: it goes into ~/.litwik/settings.toml (config.set_documents_root),
    once every other key is valid."""
    edits: list[tuple[str, str, object]] = []
    folder: str | None = None
    for key, value in changes.items():
        if key == "title":
            if not str(value).strip():
                raise BuilderError("a wiki needs a title")
            edits.append(("", "title", str(value).strip()))
        elif key in ("embed", "rerank"):
            if not re.match(r"^[\w.-]+/[\w.-]+$", str(value).strip()):
                raise BuilderError(f"the {key} model is named as on Hugging Face: organisation/model")
            edits.append(("models", key, str(value).strip()))
        elif key == "wiki_layer":
            if not isinstance(value, bool):
                raise BuilderError("the wiki layer is on or off: true or false")
            edits.append(("layers", "wiki", value))
        elif key == "documents_dir":
            folder = str(value).strip()
            if folder and not Path(folder).expanduser().is_absolute():
                raise BuilderError("give the documents folder's full path, or leave it empty for the default")
        elif key == "seats":
            for seat, fields in dict(value).items():
                if seat not in ("decision", "reading", "chat"):
                    raise BuilderError(f"there is no '{seat}' seat")
                for field, v in dict(fields).items():
                    if field not in ("provider", "model", "agent"):
                        raise BuilderError(f"a seat has a provider, a model and an agent, not '{field}'")
                    if field == "provider" and str(v) not in ("typesafe", "decisions", "openai-compatible", ""):
                        raise BuilderError("the decision model's provider is typesafe, decisions or openai-compatible")
                    if field == "provider" and seat != "decision" and str(v).strip():
                        raise BuilderError(f"the {SEAT_NAMES[seat].lower()} has a connection and a model, not a provider")
                    if field == "agent" and seat != "decision" and str(v).strip():
                        from . import agents

                        if str(v).strip() not in agents.agents():
                            raise BuilderError(f"the {SEAT_NAMES[seat].lower()} is given to a connection of this computer (Agents): "
                                               f"{', '.join(agents.agents())}; there is no '{str(v).strip()}'")
                    edits.append((f"seats.{seat}", field, str(v).strip() or None))
        else:
            raise BuilderError(f"'{key}' is not a setting that can be changed here")
    text = None
    if edits:
        try:
            text = tomlfile.set_values(wiki.config_path.read_text(encoding="utf-8"), edits)
        except tomlfile.TomlEditError as exc:
            raise BuilderError(str(exc))
    if folder is not None:
        try:
            config.set_documents_root(folder)
        except config.ConfigError as exc:  # the settings file is left as it is
            raise BuilderError(str(exc)) from None
    if text is not None:
        _write(wiki.config_path, text)
    return config.load(wiki.config_path)


# ------------------------------------------------------------------------------------------ outside services
def http(url: str, *, headers: dict | None = None, data: bytes | None = None, timeout: float = 20.0) -> tuple[int, bytes]:
    """One request to an outside service, named honestly: (status, body). A refusal (4xx, 5xx) is returned, not
    raised, because the caller reads it. BuilderError only when the service cannot be reached. The address is never
    put in a message, since it can carry a key."""
    host = urllib.parse.urlsplit(url).netloc
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=UA | (headers or {})), timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()[:2000]
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise BuilderError(f"{host} could not be reached ({type(reason).__name__ if not str(reason) else str(reason)[:120]})", 502) from None


def _fetch_trial(url: str) -> bytes:
    """`fetch` for a trial search: one polite retry when the source is busy, and its own words when it refuses."""
    host = urllib.parse.urlsplit(url).netloc
    for attempt in range(2):
        status, body = HTTP[0](url)
        if status == 200:
            return body
        if status in (429, 500, 502, 503, 504) and attempt == 0:
            time.sleep(2.5)
            continue
        said = " ".join(re.sub(r"<[^>]+>", " ", body.decode("utf-8", "replace")).split())[:240]
        if status in (401, 403):  # in our words: what a service says when it refuses is written for its own users
            why = " The OpenAlex key on file is not accepted: paste another in under Build." if "openalex" in host and "api_key=" in url else ""
            raise BuilderError(f"{host} refused the request (HTTP {status}).{why}", 502)
        if status == 429:
            raise BuilderError(f"{host} is asking for fewer requests just now (HTTP 429). Try again in a minute.", 502)
        if status >= 500:
            raise BuilderError(f"{host} is not answering properly just now (HTTP {status}). Try again in a minute.", 502)
        raise BuilderError(f"{host} could not read this search (HTTP {status}). {said}", 400)
    raise BuilderError(f"{host} did not answer", 502)


def read_key(path: Path) -> str:
    """The key in a key file, or "" (Notepad may have added a second .txt)."""
    for candidate in (path, path.with_name(path.name + ".txt")):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8-sig").strip()
    return ""


def try_search(wiki: Wiki, source: str, query: str, n: int = 5) -> dict:
    """What one search would find in one source, without taking anything or saving the search."""
    from . import sources  # here, not at import: sources is plain network code the rest of the builder does not need

    query = " ".join(str(query).split())
    if source not in SOURCES:
        raise BuilderError(f"there is no source '{source}'")
    if not query:
        raise BuilderError("type the search first")
    if len(query) > 2000:
        raise BuilderError("this search is too long to try (over 2,000 characters)")
    wait = sources.PAUSE.get(source, 0.2) - (time.time() - _last_try.get(source, 0.0))
    if wait > 0:  # each source's terms ask for a gap between requests
        time.sleep(wait)
    key = read_key(wiki.key_file("openalex")) or os.environ.get(KEYS["openalex"][2], "") if source == "openalex" else ""
    try:
        found = sources.preview(source, query, FETCH_TRIAL[0], n, key)
    except ValueError as exc:
        raise BuilderError(str(exc)) from None
    except (json.JSONDecodeError, ET.ParseError, KeyError, TypeError):
        raise BuilderError(f"{SOURCES[source]['label']} answered in a form that could not be read. Try again in a minute.", 502) from None
    finally:
        _last_try[source] = time.time()
    data, _ = _read_json(wiki.file("scope"))
    limit = int(dict(data.get("source_limits", {})).get(source, 20000 if source == "openalex" else sources.DEFAULT_LIMIT[source]))
    total = found["total"]
    note = ""
    if source == "openalex" and not key and (total or 0) > 200:
        limit = min(limit, 200)
        note = "Without an OpenAlex key a search stops at its first 200 hits. Add a key under Build to take them all."
    elif source == "crossref":
        note = "Crossref matches free text loosely, so the count is large; only the most relevant hits up to the limit are taken."
    return {"source": source, "label": SOURCES[source]["label"], "query": query, "total": total, "items": found["items"],
            "read_as": found.get("read_as", ""), "limit": limit, "would_take": None if total is None else min(total, limit), "note": note}


FETCH_TRIAL = [_fetch_trial]  # a list so a test can stand in for the network


def key_slots(wiki: Wiki | None) -> list[dict]:
    """Every key litwik can use for this wiki: the two services' and each chat agent's. Says where each is kept and
    whether one is there. Never a key. With no wiki (a member who reads lab server wikis only), the chat agents' only:
    the services' keys are for building a wiki."""
    from . import agents

    out = []
    for service in KEYS if wiki is not None else ():
        state = _key_state(wiki, service)
        default = wiki.kb_dir / f"{service}_key.txt"  # where a wiki's own key sits when wiki.toml names no other place
        own = service in wiki.keys or default.is_file() or default.with_name(default.name + ".txt").is_file()
        out.append(state | {"id": service, "own_file": own, "can_be_shared": True, "check": CHECKS[service]})
    for name, spec in agents.agents().items():
        if not (spec.get("needs_key") or spec.get("key_file")):  # (Claude on the user's own sign-in takes no key)
            continue
        file = config.home() / spec.get("key_file", f"keys/{name}_key.txt")
        env = spec.get("key_env") or ""
        claude = agents.on_key(spec)
        out.append({"id": f"agent:{name}", "service": name, "label": spec.get("label", name),
                    "used_for": "Claude, billed to your own Anthropic account by use" if claude else f"the models reached through {spec.get('label', name)}",
                    "file": str(file), "shared": str(file), "present": bool(read_key(file)), "in_environment": bool(env and os.environ.get(env)), "env": env,
                    "own_file": False, "can_be_shared": False,
                    "check": f"It asks {'Anthropic' if claude else 'the endpoint'} for its list of models. Nothing is billed."})
    return out


CHECKS = {"openalex": "It asks OpenAlex for one record in the way only a key allows. Nothing is billed.",
          "typesafe": "It sends the service an empty request, which it turns down unread when the key is good. Nothing is billed."}


def _key_file(wiki: Wiki | None, slot_id: str, where: str) -> Path:
    slot = next((k for k in key_slots(wiki) if k["id"] == slot_id), None)
    if slot is None:
        raise BuilderError(f"there is no key '{slot_id}'", 404)
    if where == "shared" and slot["can_be_shared"]:
        return Path(slot["shared"])
    if where not in ("shared", "wiki"):
        raise BuilderError("a key is kept for every wiki ('shared') or for this wiki only ('wiki')")
    return Path(slot["file"]) if slot["own_file"] or not slot["can_be_shared"] else wiki.kb_dir / f"{slot['service']}_key.txt"


def save_key(wiki: Wiki | None, slot_id: str, key: str, where: str = "shared") -> dict:
    """Write a pasted key to its file (one line). The key is never returned, logged or shown again."""
    key = str(key).strip()
    if not key:
        raise BuilderError("paste the key first")
    if len(key) > KEY_MAX or any(ch.isspace() or not ch.isprintable() for ch in key):
        raise BuilderError("that does not look like a key: it has spaces, line breaks or is too long. Paste only the key itself.")
    path = _key_file(wiki, slot_id, where)
    keyfiles.write_private(path, key + "\n")  # 0o600 from the first byte, its folder made as needed
    used = Path(next(k for k in key_slots(wiki) if k["id"] == slot_id)["file"])
    return {"id": slot_id, "saved_to": str(path), "in_use": used == path,
            "note": "" if used == path else f"Saved, but this wiki reads its own key file instead: {used}"}


def check_key(wiki: Wiki | None, slot_id: str) -> dict:
    """Ask the service whether it accepts the key on file: {"ok": True, False or None (could not tell), "detail"}."""
    from . import agents

    slot = next((k for k in key_slots(wiki) if k["id"] == slot_id), None)
    if slot is None:
        raise BuilderError(f"there is no key '{slot_id}'", 404)
    key = read_key(Path(slot["file"])) or (os.environ.get(slot["env"], "") if slot["env"] else "")
    if not key:
        return {"id": slot_id, "ok": False, "detail": "No key is kept yet."}
    if slot_id == "openalex":
        status, body = HTTP[0](f"{CHECK_URLS['openalex']}?{urllib.parse.urlencode({'filter': 'title_and_abstract.search:thalamus', 'select': 'id', 'per-page': 1, 'cursor': '*', 'api_key': key}, safe=':*')}")
        if status == 200:
            return {"id": slot_id, "ok": True, "detail": "OpenAlex accepts this key."}
        if status in (401, 403):
            return {"id": slot_id, "ok": False, "detail": f"OpenAlex refused this key (HTTP {status}). If it is new, click the activation link OpenAlex emailed you."}
        return {"id": slot_id, "ok": None, "detail": f"OpenAlex answered HTTP {status}, which says nothing about the key. Try again in a minute."}
    if slot_id == "typesafe":
        status, body = HTTP[0](CHECK_URLS["typesafe"], headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, data=b"{}")
        if status in (401, 403):
            return {"id": slot_id, "ok": False, "detail": f"The service refused this key (HTTP {status})."}
        if status in (200, 400, 422):
            return {"id": slot_id, "ok": True, "detail": "The service accepts this key." + ("" if status == 200 else " It turned down the empty test request, as it should.")}
        return {"id": slot_id, "ok": None, "detail": f"The service answered HTTP {status}, which says nothing about the key. Try again in a minute."}
    spec = agents.agents().get(slot["service"], {})
    if agents.on_key(spec):  # Anthropic's own API: the key in its own header, and the list of models, which costs nothing
        status, body = HTTP[0](CHECK_URLS["anthropic"], headers={"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=10)
        if status == 200:
            return {"id": slot_id, "ok": True, "detail": "Anthropic accepts this key."}
        if status in (401, 403):
            return {"id": slot_id, "ok": False, "detail": f"Anthropic refused this key (HTTP {status})."}
        return {"id": slot_id, "ok": None, "detail": f"Anthropic answered HTTP {status}, which says nothing about the key. Try again in a minute."}
    base = str(spec.get("base_url", "")).rstrip("/")
    path = "/key" if "openrouter.ai" in base else "/models"  # OpenRouter lists models to anyone; /key answers only to a key
    status, body = HTTP[0](base + path, headers={"Authorization": f"Bearer {key}"}, timeout=10)
    if status == 200:
        return {"id": slot_id, "ok": True, "detail": "The endpoint accepts this key." if path == "/key" else "The endpoint answered with this key."}
    if status in (401, 403):
        return {"id": slot_id, "ok": False, "detail": f"The endpoint refused this key (HTTP {status})."}
    return {"id": slot_id, "ok": None, "detail": f"The endpoint answered HTTP {status}, which says nothing about the key."}


CHECK_URLS = {"openalex": "https://api.openalex.org/works", "typesafe": "https://api.typesafe.ai/v1/systemone",
              "anthropic": "https://api.anthropic.com/v1/models?limit=1"}
HTTP = [http]  # a list so a test can stand in for the network


# ------------------------------------------------------------------------------------------ setup checklist
def _models_cached(wiki: Wiki, model: str) -> bool:
    from . import install

    return install.cached(model, wiki.hf_home)


def setup(wiki: Wiki, loaded: dict | None = None) -> dict:
    """What this computer has of what litwik uses, piece by piece: {"items": [{id, group, label, state, detail,
    used_for, fix}]}. state is "ok", "missing" (something will not work), "optional" (missing, and only one feature
    needs it) or "unknown". Nothing here downloads, installs or sends anything."""
    import importlib.util
    import shutil

    from . import agents, documents, install

    items: list[dict] = []

    def add(group: str, ident: str, label: str, state: str, detail: str, used_for: str, fix: str = "") -> None:
        items.append({"id": ident, "group": group, "label": label, "state": state, "detail": detail, "used_for": used_for,
                      "fix": "" if state == "ok" else fix})

    # search
    try:
        import torch

        gpu = torch.cuda.is_available()
        unusable = gpu and install.card_unusable(torch)
        add("Search", "gpu", "Graphics card for the search models", "ok" if gpu and not unusable else "optional",
            f"{torch.cuda.get_device_name(0)}: PyTorch {torch.__version__} is a CUDA build that cannot use it; the models run on the "
            "processor, slowly." if unusable else torch.cuda.get_device_name(0) if gpu else
            "PyTorch does not see a CUDA graphics card; the models run on the processor, slowly.",
            "embedding and reranking passages", "" if gpu and not unusable else install.gpu_fix(torch))
    except Exception as exc:  # noqa: BLE001  (a broken install must show as a line, not take the page down)
        add("Search", "gpu", "PyTorch", "missing", f"PyTorch could not be loaded ({type(exc).__name__}).", "the search models",
            "Install PyTorch in litwik's Python (pytorch.org, Get Started).")
    for kind, model in (("embed", wiki.embed_model), ("rerank", wiki.rerank_model)):
        here = _models_cached(wiki, model)
        state = (loaded or {}).get(model, "")
        add("Search", f"model-{kind}", f"{'Embedding' if kind == 'embed' else 'Reranking'} model", "ok" if here or state == "loaded" else "missing",
            f"{model}: {'loaded' if state == 'loaded' else state if state.startswith('downloading') else 'downloaded' if here else 'not downloaded yet'} ({wiki.hf_home})",
            "search, similar works and the citation check",
            "The app downloads a missing model from Hugging Face (1 to 2 GB) when it starts, and keeps it: restart it if this one is "
            "still missing. A wiki can also use another wiki's model folder (hf_home in its wiki.toml).")
    add("Search", "kb", "This wiki's knowledge base", "ok" if wiki.db_path.is_file() else "optional",
        str(wiki.db_path) if wiki.db_path.is_file() else "Not built yet.", "search and the reader",
        "It is made when the wiki is built (Build).")
    on_disk = sum(1 for _ in (wiki.root / "wiki").rglob("*.md")) if (wiki.root / "wiki").is_dir() else 0
    indexed = 0
    if wiki.db_path.is_file():
        try:
            conn = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=5)
            try:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'wiki_pages'").fetchone():
                    indexed = conn.execute("SELECT count(*) FROM wiki_pages").fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error:
            pass
    add("Search", "wiki-layer", "The wiki's own pages in the search", "ok" if on_disk and indexed >= on_disk else "optional",
        f"{indexed} of {on_disk} pages indexed." if on_disk else "The wiki has no pages yet.",
        "the chat's \"The wiki\" choice, and searches that cover the wiki beside the papers",
        "A library update (Manage, Run now) does it, whenever pages were added or changed.")
    # keys
    for slot in key_slots(wiki):
        have = slot["present"] or slot["in_environment"]
        seat = wiki.seat("decision")
        seat_needs_it = (slot["id"] == "typesafe" and (seat.get("provider") or "typesafe") == "typesafe"
                         or slot["id"] == f"agent:{seat.get('agent')}" and seat.get("provider") in ("decisions", "openai-compatible"))
        works_here = [SEAT_NAMES[s].lower() for s in ("chat", "reading") if slot["id"] == f"agent:{wiki.seat(s).get('agent')}"
                      and (s == "chat" or wiki.builds_wiki())]  # the chat or the wiki builder is given to this connection
        fix = {"openalex": "Paste it in above. Without it a discovery search stops at its first 200 hits. A key is free at openalex.org.",
               "typesafe": "Paste it in under Agents. Without it new papers cannot be screened or tagged. The decision seat can also be given to a "
                           "model reached through OpenRouter or another endpoint (Build)."}.get(
            slot["id"], "Paste it in under Agents." + (" The decision seat is given to a model of this service." if seat_needs_it else
                                                       f" This wiki's {' and '.join(works_here)} is given to it." if works_here else
                                                       " It is only needed to use this service."))
        add("Keys", f"key-{slot['id']}", f"Key: {slot['label']}", "ok" if have else ("missing" if seat_needs_it or works_here else "optional"),
            (f"Kept in {slot['file']}" if slot["present"] else f"Set in the environment ({slot['env']})") if have else "No key yet.",
            slot["used_for"], fix)
    # screening: a wiki needs a decision model (there is no prefilter to fall back on)
    from . import updates

    ready, why = updates.decision_ready(wiki)
    seat = wiki.seat("decision")
    named = seat.get("model") or ("jev-1.14.0" if (seat.get("provider") or "typesafe") == "typesafe" else "no model named")
    add("Screening", "decision-model", "Decision model", "ok" if ready else "missing",
        f"{named}: ready to be asked." if ready else f"{named}: {why}.", "screening every new candidate and tagging the works in scope",
        "Choose a decision model under Build, and paste its key in there or under Agents. A model on this computer needs no key "
        "(how well one screens is untested).")
    # agents
    for agent in agents.describe():
        add("Chat agents", f"agent-{agent['id']}", agent["label"], "ok" if agent["available"] else "optional",
            f"Ready. It sends to {agent['sends_to']}." if agent["available"] else "Not ready.",
            "the chat pane and the stages an agent does (screening, ingest)", agent["note"] and agent["note"] + " See Agents.")
    # writing
    pandoc = documents.pandoc()
    add("Writing", "pandoc", "Pandoc", "ok" if pandoc else "optional", pandoc or "Not found.", "formatting citations and the reference list in an export",
        "Run `litwik get-pandoc` (or install Pandoc from pandoc.org). Without it an export keeps author-year citations and has no formatted reference list.")
    word = os.name == "nt" and bool(shutil.which("winword") or _word_installed())
    add("Writing", "word", "Microsoft Word", "ok" if word else "optional", "Found." if word else "Not found on this computer.",
        "PDF export, and sending a revision as tracked changes", "Word files are written and read without it; only PDF export and tracked-change revisions need Word itself.")
    # reading papers
    from . import install, programs

    poppler_fix = ("Install Poppler: `winget install oschwartz10612.Poppler` on Windows, `sudo apt install poppler-utils` on Debian "
                   "or Ubuntu. Papers with a PubMed Central copy do not need it.")
    for tool, what in (("pdfimages", "taking figure images out of a PDF that has no PubMed Central copy"), ("pdftotext", "reading supplements that are PDFs")):
        found = programs.tool(tool)
        add("Reading papers", tool, f"Poppler ({tool})", "ok" if found else "optional", found or "Not found.", what, poppler_fix)
    # the app
    built = install.app_dir()
    add("The app", "web", "The app's pages", "ok" if built else "missing",
        f"Built {time.strftime('%Y-%m-%d %H:%M', time.localtime((built / 'index.html').stat().st_mtime))}." if built else "Not built.",
        "everything you see here", "In litwik's web folder run `npm ci` and `npm run build` (needs Node.js); a downloaded litwik has it built.")
    add("The app", "mcp", "MCP library", "ok" if importlib.util.find_spec("mcp") else "optional",
        "Installed." if importlib.util.find_spec("mcp") else "Not installed.", "agents reading the knowledge base", "pip install mcp in litwik's Python.")
    counts_ = {state: sum(1 for i in items if i["state"] == state) for state in ("ok", "missing", "optional", "unknown")}
    return {"items": items, "counts": counts_, "keys": key_slots(wiki), "python": sys.version.split()[0], "home": str(config.home())}


def _word_installed() -> bool:
    """Whether Word is registered on this Windows computer (its automation class is in the registry)."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Word.Application"):
            return True
    except (ImportError, OSError):
        return False


# ------------------------------------------------------------------------------------------ scope and sources
def scope(wiki: Wiki) -> dict:
    data, _ = _read_json(wiki.file("scope"))
    per_source = {"openalex": dict(data.get("queries", {}))} | {s: dict(q) for s, q in data.get("source_queries", {}).items()}
    return {"path": str(wiki.file("scope")), "exists": wiki.file("scope").is_file(), "topic": data.get("topic", ""),
            "brief": data.get("brief", ""), "rules": data.get("rules", ""),
            "limits": dict(data.get("source_limits", {})),
            "sources": [{"id": s, **info, "queries": per_source.get(s, {})} for s, info in SOURCES.items()],
            "changelog": data.get("changelog", {})}


def save_scope(wiki: Wiki, data: dict, note: str = "", check_only: bool = False) -> dict:
    """Write the scope file: topic, rules and each source's queries. `data` may hold any of 'topic' (one sentence:
    what the knowledge base is about), 'brief' (the person's own account of goal and coverage), 'rules', 'queries'
    ({source: {name: query}}) and 'limits' ({source: most hits to take per query}). A scope file written before
    2026-11-24 may hold 'probes' (statements for `litwik discover prefilter`, which the app no longer runs): they
    are left in the file as they are.

    The in-scope question a new wiki starts with is worded from its topic and rules. While that question is still
    the one made that way and no paper has an answer to it, a change of topic or rules words it again. With
    'reword' true (the app's Build page, where the person edits the scope and rebuilds) it is worded again even when
    papers have answers to it: those answers stay stored under the old wording, and the papers are asked again."""
    path = wiki.file("scope")
    current, indent = _read_json(path)
    new = dict(current)
    if "brief" in data:
        brief = " ".join(str(data["brief"]).split())
        if brief:
            new["brief"] = brief
        else:
            new.pop("brief", None)
    if "topic" in data:
        topic = " ".join(str(data["topic"]).split()).rstrip(".")
        if topic:
            new["topic"] = topic
        else:
            new.pop("topic", None)
    if "rules" in data:
        if not str(data["rules"]).strip():
            raise BuilderError("the scope rules cannot be empty: screeners apply them to every candidate")
        new["rules"] = str(data["rules"]).strip()
    if "queries" in data:
        for source, queries in dict(data["queries"]).items():
            if source not in SOURCES:
                raise BuilderError(f"there is no source '{source}'")
            clean = {}
            for qname, q in dict(queries).items():
                if not QUERY.match(str(qname)):
                    raise BuilderError(f"a query's name is lowercase letters, digits and hyphens: '{qname}'")
                if not str(q).strip():
                    raise BuilderError(f"the query '{qname}' is empty")
                clean[str(qname)] = " ".join(str(q).split())
            if source == "openalex":
                new["queries"] = clean
            else:
                new.setdefault("source_queries", {})
                new["source_queries"] = {**new["source_queries"], source: clean}
                if not clean:
                    new["source_queries"].pop(source)
    if "limits" in data:
        limits = {}
        for source, n in dict(data["limits"]).items():
            if source not in SOURCES or not str(n).isdigit() or not 1 <= int(n) <= 20000:
                raise BuilderError("a source's limit is a number of hits per query, from 1 to 20000")
            limits[source] = int(n)
        new["source_limits"] = limits
    if check_only:  # every check above has passed; nothing is written
        return scope(wiki)
    if new != current:
        if path.is_file():
            (path.parent / "history").mkdir(exist_ok=True)
            shutil.copyfile(path, path.parent / "history" / f"{path.stem}-{stamp()}{path.suffix}")
        if note.strip():
            today = time.strftime("%Y-%m-%d")
            log = dict(new.get("changelog", {}))
            log[today] = (log[today] + " " if log.get(today) else "") + note.strip()
            new["changelog"] = log
        _write_json(path, new, indent)
        _follow_rules(wiki, current, new, even_if_answered=data.get("reword") is True)
    return scope(wiki)


def focus(wiki: Wiki) -> dict:
    """The wiki's focus as the app shows it: the core topic's name, the tags that make a work core, and the number of
    ties any other work needs (0: no focus applies). What else defines the core (screening questions, a pattern on
    titles) and the papers kept by hand are counted, not shown: they are set in the scope file (ties.py)."""
    data, _ = _read_json(wiki.file("scope"))
    f = data.get("focus") if isinstance(data.get("focus"), dict) else {}
    try:
        ties = max(int(f.get("ties") or 0), 0)
    except (TypeError, ValueError):
        ties = 0
    return {"on": ties > 0, "core": str(f.get("core") or ""), "tags": [str(t) for t in f.get("tags") or []], "ties": ties,
            "questions": len(f.get("questions") or []), "words": bool(f.get("words")), "keep": len(f.get("keep") or [])}


def save_focus(wiki: Wiki, data: dict) -> dict:
    """Write the focus's name ('core'), its core tags ('tags') and its number of ties ('ties': 0 turns the focus off
    and keeps its definition). Everything else under "focus" in the scope file is left as it is: the screening
    questions, the pattern on titles, and above all the papers a person kept. Nothing is run: the next update
    collects the ties and applies the focus (updates.py)."""
    path = wiki.file("scope")
    current, indent = _read_json(path)
    f = dict(current["focus"]) if isinstance(current.get("focus"), dict) else {}
    if "core" in data:
        core = " ".join(str(data["core"]).split())[:80]
        if core:
            f["core"] = core
        else:
            f.pop("core", None)
    if "tags" in data:
        tags = data["tags"]
        if not isinstance(tags, list) or not all(isinstance(t, str) and TAG.match(t) for t in tags):
            raise BuilderError("the core's tags are tags of this wiki, as group/name")
        f["tags"] = list(dict.fromkeys(tags))
    if "ties" in data:
        ties = data["ties"]
        if isinstance(ties, bool) or not isinstance(ties, int) or not 0 <= ties <= 1000:
            raise BuilderError("the number of ties is a whole number from 0 (no focus) to 1000")
        f["ties"] = ties
    if f.get("ties") and not (f.get("tags") or f.get("questions") or f.get("words")):
        raise BuilderError("a focus needs its core: choose the tags that make a work core")
    new = dict(current)
    if f:
        new["focus"] = f
    else:
        new.pop("focus", None)
    if new != current:
        if path.is_file():
            (path.parent / "history").mkdir(exist_ok=True)
            shutil.copyfile(path, path.parent / "history" / f"{path.stem}-{stamp()}{path.suffix}")
        today = time.strftime("%Y-%m-%d")
        log = dict(new.get("changelog", {}))
        said = f"The focus set in the app: {f.get('core') or 'core'}, {f.get('ties', 0)} ties." if f.get("ties") else "The focus turned off in the app."
        log[today] = (log[today] + " " if log.get(today) else "") + said
        new["changelog"] = log
        _write_json(path, new, indent)
    return focus(wiki)


def focus_report(wiki: Wiki, at: list[int]) -> dict:
    """What the saved focus keeps at its own number of ties and at others, as `python -m litwik.ties report --json`
    counts it: {focus, core_name, ties, works, core, wiki, wiki_core, at: {"8": {works, wiki}}}, or {focus: false}.
    It reads the saved setting and changes nothing."""
    import subprocess

    if not wiki.db_path.is_file():
        return {"focus": False}
    numbers = [str(n) for n in at if isinstance(n, int) and 0 < n <= 1000][:8] or ["3", "5", "8", "10", "20"]
    env = {k: v for k, v in os.environ.items() if k != "LITWIK_WIKI"} | {"LITWIK_WIKI": str(wiki.config_path), "PYTHONIOENCODING": "utf-8"}
    try:
        done = subprocess.run([sys.executable, "-m", "litwik.ties", "report", "--json", "--at", *numbers], capture_output=True, text=True, encoding="utf-8",
                              env=env, cwd=str(wiki.root), timeout=180, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        raise BuilderError(f"the focus could not be counted ({type(exc).__name__})", 502)
    for line in reversed(done.stdout.splitlines()):
        if line.strip().startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    last = (done.stderr or done.stdout).strip().splitlines()
    raise BuilderError(f"the focus could not be counted: {last[-1] if last else 'the tool said nothing'}", 502)


def _follow_rules(wiki: Wiki, before: dict, after: dict, even_if_answered: bool = False) -> bool:
    """Word the in-scope question again from a changed topic or rules, when it is still the question made from the
    earlier ones and nothing has been answered under it. A question someone worded is left; one with answers is left
    too, unless the person asked for the rebuild (`even_if_answered`). In a rebuild a question still counts as made
    from the rules when it has the made question's opening words, whichever version of the rules it was made from: an
    earlier change of the rules may have left it as it was."""
    was = (str(before.get("topic", "")), str(before.get("rules", "")))
    now = (str(after.get("topic", "")), str(after.get("rules", "")))
    if was == now or not all(was) or not all(now) or "facets" not in wiki.files or not wiki.file("facets").is_file():
        return False
    data, _ = _read_json(wiki.file("facets"))
    made = screen_question(*was)
    def made_from_rules(q) -> bool:
        return q == made or (even_if_answered and isinstance(q, dict) and str(q.get("instructions", "")).startswith(MADE_QUESTION))

    names = [n for n in data.get("sets", {}).get("screen", []) if made_from_rules(data.get("questions", {}).get(n))]
    if not names or (not even_if_answered and any(_asked(wiki).get((n, qhash(made)), 0) for n in names)):
        return False
    save_facets(wiki, {"questions": data["questions"] | {n: screen_question(*now) for n in names}},
                "the in-scope question worded again from the changed scope rules")
    return True


# ------------------------------------------------------------------------------------------ questions and tags
def _asked(wiki: Wiki) -> dict[tuple[str, str], int]:
    """How many papers each question has an answer for, per wording."""
    return _kept("asked", wiki, lambda: _read_asked(wiki))


def _read_asked(wiki: Wiki) -> dict[tuple[str, str], int]:
    if not wiki.db_path.is_file():
        return {}
    try:
        conn = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=5)
        try:
            # counted per model from the index alone (quick on a large base); the papers answered are those of the
            # model that answered most, which is all of them unless two models were asked the same wording
            out: dict[tuple[str, str], int] = {}
            for question, wording, _model, n in conn.execute("SELECT question, qhash, model, count(*) FROM facet_qa GROUP BY 1, 2, 3"):
                out[(question, wording)] = max(n, out.get((question, wording), 0))
            return out
        finally:
            conn.close()
    except sqlite3.Error:
        return {}


def facets(wiki: Wiki) -> dict:
    data, _ = _read_json(wiki.file("facets"))
    asked = _asked(wiki)
    questions = {name: {"type": q.get("type", "noul"), "instructions": q.get("instructions", ""), "criteria": q.get("criteria", {}),
                        "answered": asked.get((name, qhash(q)), 0)} for name, q in data.get("questions", {}).items()}
    tags: dict[str, list[str]] = data.get("tag_map", {})
    return {"path": str(wiki.file("facets")), "exists": wiki.file("facets").is_file(), "version": data.get("version", ""),
            "changes": data.get("changes", ""), "questions": questions, "sets": data.get("sets", {}), "tag_map": tags,
            "thresholds": data.get("thresholds", {}), "groups": sorted({t.split("/", 1)[0] for t in tags})}


def _check_question(name: str, q: dict) -> dict:
    if not QUESTION.match(name):
        raise BuilderError(f"a question's name is lowercase letters, digits and underscores, starting with a letter: '{name}'")
    kind = q.get("type")
    if kind not in ("noul", "choice"):
        raise BuilderError(f"'{name}': a question is yes/no (noul) or a choice among named options")
    text = " ".join(str(q.get("instructions", "")).split())
    if len(text) < 10:
        raise BuilderError(f"'{name}' needs its wording: the question the model is asked")
    criteria = {str(k).strip(): " ".join(str(v).split()) for k, v in dict(q.get("criteria", {})).items()}
    if kind == "noul":
        if set(criteria) != {"true", "false"} or not all(criteria.values()):
            raise BuilderError(f"'{name}': a yes/no question says what counts as yes and what counts as no")
        criteria = {"true": criteria["true"], "false": criteria["false"]}
    elif len(criteria) < 2 or not all(criteria) or not all(criteria.values()) or not all(re.match(r"^[a-z0-9_]+$", k) for k in criteria):
        raise BuilderError(f"'{name}': a choice needs at least two options, each with a description and a short name of lowercase letters, "
                           "digits and underscores (non_mammalian, not non-mammalian or Non mammalian)")
    return {"type": kind, "instructions": text, "criteria": criteria}


def save_facets(wiki: Wiki, data: dict, note: str = "", version: str = "", check_only: bool = False) -> dict:
    """Write the questions file. `data` may hold 'questions' ({name: {type, instructions, criteria}}: the whole set),
    'sets', 'tag_map' and 'thresholds'. A question whose wording is unchanged keeps its stored answers; a reworded
    one is asked again the next time its set runs. The file being replaced is kept as facets-<its version>.json."""
    path = wiki.file("facets")
    current, indent = _read_json(path)
    new = dict(current)
    if "questions" in data:
        old = current.get("questions", {})
        checked = {}
        for name, q in dict(data["questions"]).items():
            clean = _check_question(str(name), dict(q))
            # an untouched question is written back exactly as it was, so that its stored answers stay attached
            checked[str(name)] = old[name] if name in old and qhash(old[name]) == qhash(clean) else clean
        new["questions"] = checked
    names = set(new.get("questions", {}))
    if "sets" in data:
        sets = {}
        for sname, members in dict(data["sets"]).items():
            if not QUERY.match(str(sname)):
                raise BuilderError(f"a set's name is lowercase letters, digits and hyphens: '{sname}'")
            sets[str(sname)] = [str(m) for m in members]
        new["sets"] = sets
    for sname, members in new.get("sets", {}).items():
        missing = [m for m in members if m not in names]
        if missing:
            raise BuilderError(f"the set '{sname}' names a question that does not exist: {', '.join(missing)}")
    if "tag_map" in data:
        tags = {}
        for tag, sources in dict(data["tag_map"]).items():
            if not TAG.match(str(tag)):
                raise BuilderError(f"a tag is group/name in lowercase, such as method/fmri: '{tag}'")
            tags[str(tag)] = [str(s) for s in sources]
        new["tag_map"] = dict(sorted(tags.items()))
    questions = new.get("questions", {})
    for tag, sources in new.get("tag_map", {}).items():
        for source in sources:
            qname, _, option = source.partition("=")
            q = questions.get(qname)
            if q is None:
                raise BuilderError(f"the tag '{tag}' is assigned from a question that does not exist: {qname}")
            if option and (q["type"] != "choice" or option not in q["criteria"]):
                raise BuilderError(f"the tag '{tag}' is assigned from '{source}', but '{qname}' has no option '{option}'")
            if not option and q["type"] != "noul":
                raise BuilderError(f"the tag '{tag}' needs an option of the choice question '{qname}': write {qname}=option")
    if "thresholds" in data:
        cuts = {}
        for qname, cut in dict(data["thresholds"]).items():
            try:
                cuts[str(qname)] = float(cut)
            except (TypeError, ValueError):
                raise BuilderError(f"the cut for '{qname}' is a probability between 0 and 1")
            if not 0 < cuts[str(qname)] < 1 or qname not in questions:
                raise BuilderError(f"the cut for '{qname}' is a probability between 0 and 1, for a question that exists")
        new["thresholds"] = cuts
    if check_only:  # every check above has passed; nothing is written
        return facets(wiki)
    if new != current:
        was = str(current.get("version", "")).strip()
        if path.is_file() and was:
            kept = path.with_name(f"{path.stem}-{was}{path.suffix}")
            if not kept.exists():
                shutil.copyfile(path, kept)
        today = time.strftime("%Y-%m-%d")
        if not version.strip():
            m = re.match(r"v(\d+)", was)
            version = f"v{int(m.group(1)) + 1 if m else 1}-{today}"
        new["version"] = version.strip()
        if note.strip():
            new["changes"] = f"{new['version'].split('-')[0]} ({today}): {note.strip()} " + str(current.get("changes", ""))
        _write_json(path, new, indent)
    return facets(wiki)
