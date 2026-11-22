"""The builder: what the app's Build screens read and write.

  wikis      the wikis this machine knows, a new wiki made from a topic, an existing folder registered
  settings   one wiki's wiki.toml: title, models, where things are kept, the model in each seat
  scope      the scope file: the rules screeners apply, prefilter probes, the queries each source runs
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
from pathlib import Path

from . import config, tomlfile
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
    "reading": "Reading agent: reads full text at ingest, extracts claims, writes and maintains the wiki's pages.",
    "chat": "Chat: the agent the Ask pane opens with.",
}
KEYS = {
    "openalex": ("OpenAlex", "bibliographic records, discovery queries and citation links", "OPENALEX_API_KEY"),
    "typesafe": ("TypeSafe (Jev)", "the decision model: titles, abstracts, journal names and publication types are sent", "TYPESAFE_API_KEY"),
}
# where candidates can be searched for; each source finds identifiers, and OpenAlex supplies the record (sources.py)
SOURCES = {
    "openalex": {"label": "OpenAlex", "syntax": 'Boolean search of titles and abstracts: "auditory cortex" AND (locomotion OR arousal)',
                 "note": "The reference index: every candidate's record comes from here, whatever source found it."},
    "pubmed": {"label": "PubMed", "syntax": 'PubMed query: "auditory cortex"[tiab] AND (locomotion[tiab] OR arousal[tiab])',
               "note": "NCBI E-utilities. Biomedical journals; MeSH terms and field tags work."},
    "europepmc": {"label": "Europe PMC", "syntax": 'Europe PMC query: (TITLE:"auditory cortex" OR ABSTRACT:"auditory cortex") AND locomotion',
                  "note": "Europe PMC REST search. Covers PubMed plus preprints and full-text search."},
    "crossref": {"label": "Crossref", "syntax": "Free text, matched against titles, authors and journals: auditory cortex locomotion",
                 "note": "Crossref REST API. Broadest coverage, loosest matching: keep the limit low."},
    "arxiv": {"label": "arXiv", "syntax": 'arXiv query: all:"auditory cortex" AND (all:locomotion OR all:arousal)',
              "note": "arXiv API. Physics, computer science, quantitative biology preprints."},
    "biorxiv": {"label": "bioRxiv and medRxiv", "syntax": 'Europe PMC query, limited to these two servers: "auditory cortex" AND locomotion',
                "note": "Searched through Europe PMC's preprint index, because bioRxiv's own API has no keyword search."},
}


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
    counts take seconds, and the Pipeline screen asks for them every few seconds."""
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
            out["passages"] = one("SELECT count(*) FROM passages")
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


def _model_cache() -> str:
    """A line for a new wiki's [kb] table that points it at the models another wiki on this machine has already
    downloaded, so making a wiki does not fetch the embedding and reranking models a second time. "" when no wiki
    has a model cache yet."""
    for path in config.registry().values():
        try:
            other = config.load(config.find(str(path)))
        except SystemExit:
            continue
        if other.hf_home.is_dir() and any(other.hf_home.iterdir()):
            return f"hf_home = {tomlfile.fmt(other.hf_home.as_posix())}   # the models already downloaded for '{other.name}'\n"
    return ""


def screen_question(topic: str, rules: str) -> dict:
    """The single in-scope verdict a decision model gives each candidate, worded from the wiki's own scope."""
    inside, _, outside = rules.partition("OUT OF SCOPE")
    return {"type": "noul",
            "instructions": f"Does this paper belong in a knowledge base on the following topic, under the rules given in the criteria? Topic: {topic.strip()}",
            "criteria": {"true": inside.strip() or f"IN SCOPE: the paper is about {topic.strip()}",
                         "false": ("OUT OF SCOPE" + outside).strip() if outside else "OUT OF SCOPE: the paper is not about this topic, or touches it only in passing."}}


def create(name: str, title: str, folder: str, topic: str, kb_dir: str = "") -> Wiki:
    """A new wiki from a topic: the folder with its manual, empty pages and starting config, registered by name."""
    name, title, topic = name.strip().lower(), title.strip(), " ".join(topic.split())
    if not NAME.match(name):
        raise BuilderError("a wiki's name is 2 to 31 lowercase letters, digits or hyphens, starting with a letter")
    if name in config.registry():
        raise BuilderError(f"a wiki is already registered as '{name}'", 409)
    if len(topic) < 15:
        raise BuilderError("say in a sentence what the wiki is about: the scope rules and the first screening question start from it")
    root = Path(folder.strip().strip('"')).expanduser()
    if not folder.strip() or not root.is_absolute():
        raise BuilderError("give the full path of the folder to make the wiki in")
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
{_model_cache()}
[models]
embed = {tomlfile.fmt(config.DEFAULT_EMBED)}
rerank = {tomlfile.fmt(config.DEFAULT_RERANK)}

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
    rules = (f"IN SCOPE: primary papers, reviews and methods papers about: {topic}. "
             "OUT OF SCOPE: papers that touch this topic only in passing; editorials, corrections and meeting notices with no findings.")
    _write_json(root / "config" / "scope.json", {
        "_doc": "Scope for discovery. 'topic' is the one sentence screening agents are told the knowledge base is about; "
                "'rules' is the text screeners apply; 'probes' are statements the local embedding model scores abstracts "
                "against for the prefilter; 'queries' are OpenAlex title/abstract searches; 'source_queries' are searches of the other sources, "
                "by source. Edit in the app (Build, Scope and sources) or here, then run discovery again.",
        "changelog": {today: "Created with the wiki. The rules are a first draft from the topic sentence: make them specific."},
        "topic": topic, "rules": rules, "probes": [topic], "queries": {}, "source_queries": {}}, 2)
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
                                                                    "args": ["-m", "litwik", "--wiki", str(root), "server"]}}}, 2)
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


def settings(wiki: Wiki) -> dict:
    return {"name": wiki.name, "title": wiki.title, "root": str(wiki.root), "config": str(wiki.config_path), "kb_dir": str(wiki.kb_dir),
            "db": str(wiki.db_path), "has_kb": wiki.db_path.is_file(), "documents_dir": str(wiki.documents_dir),
            "models": {"embed": wiki.embed_model, "rerank": wiki.rerank_model},
            "seats": {"decision": wiki.seat("decision"), "reading": wiki.seat("reading"), "chat": wiki.seat("chat")},
            "seat_notes": SEATS,
            "files": {kind: {"path": str(path), "exists": path.is_file()} for kind, path in sorted(wiki.files.items())},
            "keys": [_key_state(wiki, s) for s in KEYS]}


def save_settings(wiki: Wiki, changes: dict) -> Wiki:
    """Write changed settings into wiki.toml and return the wiki as it now reads. Unknown keys are refused."""
    edits: list[tuple[str, str, object]] = []
    for key, value in changes.items():
        if key == "title":
            if not str(value).strip():
                raise BuilderError("a wiki needs a title")
            edits.append(("", "title", str(value).strip()))
        elif key in ("embed", "rerank"):
            if not re.match(r"^[\w.-]+/[\w.-]+$", str(value).strip()):
                raise BuilderError(f"the {key} model is named as on Hugging Face: organisation/model")
            edits.append(("models", key, str(value).strip()))
        elif key == "documents_dir":
            folder = str(value).strip()
            if folder and not Path(folder).expanduser().is_absolute():
                raise BuilderError("give the documents folder's full path, or leave it empty for the default")
            edits.append(("writer", "dir", folder.replace("\\", "/") or None))
        elif key == "seats":
            for seat, fields in dict(value).items():
                if seat not in ("decision", "reading", "chat"):
                    raise BuilderError(f"there is no '{seat}' seat")
                for field, v in dict(fields).items():
                    if field not in ("provider", "model", "agent"):
                        raise BuilderError(f"a seat has a provider, a model and an agent, not '{field}'")
                    if field == "provider" and str(v) not in ("typesafe", "openai-compatible", ""):
                        raise BuilderError("the decision model's provider is typesafe or openai-compatible")
                    edits.append((f"seats.{seat}", field, str(v).strip() or None))
        else:
            raise BuilderError(f"'{key}' is not a setting that can be changed here")
    if edits:
        try:
            _write(wiki.config_path, tomlfile.set_values(wiki.config_path.read_text(encoding="utf-8"), edits))
        except tomlfile.TomlEditError as exc:
            raise BuilderError(str(exc))
    return config.load(wiki.config_path)


# ------------------------------------------------------------------------------------------ scope and sources
def scope(wiki: Wiki) -> dict:
    data, _ = _read_json(wiki.file("scope"))
    per_source = {"openalex": dict(data.get("queries", {}))} | {s: dict(q) for s, q in data.get("source_queries", {}).items()}
    return {"path": str(wiki.file("scope")), "exists": wiki.file("scope").is_file(), "topic": data.get("topic", ""), "rules": data.get("rules", ""),
            "probes": list(data.get("probes", [])), "limits": dict(data.get("source_limits", {})),
            "sources": [{"id": s, **info, "queries": per_source.get(s, {})} for s, info in SOURCES.items()],
            "changelog": data.get("changelog", {})}


def save_scope(wiki: Wiki, data: dict, note: str = "") -> dict:
    """Write the scope file: topic, rules, probes and each source's queries. `data` may hold any of 'topic' (one
    sentence: what the knowledge base is about), 'rules', 'probes', 'queries' ({source: {name: query}}) and 'limits'
    ({source: most hits to take per query})."""
    path = wiki.file("scope")
    current, indent = _read_json(path)
    new = dict(current)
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
    if "probes" in data:
        probes = [" ".join(str(p).split()) for p in data["probes"] if str(p).strip()]
        if len(set(probes)) != len(probes):
            raise BuilderError("two probes are the same")
        new["probes"] = probes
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
    return scope(wiki)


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
        raise BuilderError(f"'{name}': a choice needs at least two options, each a short lowercase name with a description")
    return {"type": kind, "instructions": text, "criteria": criteria}


def save_facets(wiki: Wiki, data: dict, note: str = "", version: str = "") -> dict:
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
