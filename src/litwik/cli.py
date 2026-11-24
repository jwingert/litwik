"""`litwik [--wiki NAME_OR_PATH] <tool> [arguments]`: run one of the tools on a wiki. Standard library only.

Each tool is a module of this package and keeps its own arguments (`litwik <tool> --help`). The wiki is the one
named with --wiki (a wiki.toml, a wiki folder, or a name from ~/.litwik/wikis.toml), else the one the current
folder is inside. `python -m litwik ...` is the same command.
"""

from __future__ import annotations

import os
import runpy
import sys

from . import config

TOOLS = {
    "lint": "structural check of the wiki pages",
    "fetch_paper": "fetch a paper's PDF, XML and figures into raw/",
    "pdfs": "the papers whose PDF is still needed, most cited first (the browser extension saves them)",
    "status": "where every work stands: in scope, full text on disk, searchable, in the wiki (sync writes it to the database)",
    "removal": "take a paper out of the wiki after a full-text exclusion: plan, check, apply, undo, status",
    "figures": "name a paper's figure images by their labels; --list prints a Figures section",
    "jats_text": "readable text from a paper's JATS XML",
    "parse": "show how a paper splits into passages",
    "build": "build or rebuild the knowledge base from the wiki",
    "ahead": "full text ahead of the wiki: fetch PMC's XML for works in scope and index it (plan, fetch, index, tidy, drop)",
    "claims": "each paper's claims with verbatim span anchors: prepare, check, import, show, report, publish",
    "findings": "links between general findings across papers: candidates, import, show",
    "topics": "topic pages, hubs and the root index: route, import, publish, compile, index",
    "wikiindex": "wiki pages in the knowledge-base search, by section: index what changed",
    "paperindex": "which papers a question is about, and the papers' tags: what the search's first stage, filters and boosts read",
    "search": "hybrid search over the knowledge base",
    "eval": "retrieval accuracy on the wiki's gold set",
    "calibrate": "set the cutoff for 'no close passage in the corpus'",
    "server": "MCP server (stdio) for agents",
    "service": "local HTTP service for the app and agents: every wiki, models kept loaded",
    "discover": "harvest, prefilter, batch and import literature candidates",
    "snowball": "rank and sample the citation-snowball pool",
    "facets": "decision-model questions about each candidate: verdict and tags",
    "tag_audit": "check the decision model's tags against blind readers",
    "dedupe": "group the records of one work and keep one",
    "batch": "ingest batches for the weekly run: select (queue, then priority), meta, keys, fetch, read-args, drafts, "
             "build, repair, merge, checklist, cost",
    "runs": "the scheduled weekly run: its limits, the ingest queue, and what each run recorded (show, record, queue)",
    "request_openalex_key": "request your own OpenAlex key (interactive)",
}


def usage() -> str:
    width = max(map(len, TOOLS))
    lines = ["usage: litwik [--wiki NAME_OR_PATH] <tool> [arguments]", "",
             "  wiki".ljust(width + 4) + "show the active wiki's settings",
             "  wikis".ljust(width + 4) + "list the wikis registered on this machine", ""]
    return "\n".join(lines + [f"  {name.ljust(width)}  {what}" for name, what in TOOLS.items()])


def show() -> int:
    wiki = config.active()
    def state(path) -> str:
        return "" if path.exists() else "  (missing)"
    print(f"{wiki.title}  [{wiki.name}]")
    print(f"  folder    {wiki.root}{state(wiki.root)}")
    print(f"  config    {wiki.config_path}")
    print(f"  kb dir    {wiki.kb_dir}{state(wiki.kb_dir)}")
    print(f"  database  {wiki.db_path}{state(wiki.db_path)}")
    print(f"  models    embed {wiki.embed_model}; rerank {wiki.rerank_model}; cache {wiki.hf_home}")
    for kind, path in sorted(wiki.files.items()):
        print(f"  {kind.ljust(11)} {path}{state(path)}")
    for service in sorted({"openalex", "typesafe", *wiki.keys}):  # presence only: a key is never printed
        path = wiki.key_file(service)
        present = path.exists() or path.with_name(path.name + ".txt").exists()
        print(f"  key: {service.ljust(9)} {'present' if present else 'none'}")
    return 0


def wikis() -> int:
    known = config.registry()
    if not known:
        print(f"no wikis registered: add them under [wikis] in {config.home() / 'wikis.toml'}")
        return 0
    for name, path in sorted(known.items()):
        print(f"{name.ljust(max(map(len, known)))}  {path}")
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if argv[:1] == ["--wiki"]:
        if len(argv) < 2:
            print("--wiki needs a name or a path", file=sys.stderr)
            return 2
        os.environ["LITWIK_WIKI"] = argv[1]
        argv = argv[2:]
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(usage())
        return 0
    name, rest = argv[0].replace("-", "_"), argv[1:]
    if name == "wiki":
        return show()
    if name == "wikis":
        return wikis()
    if name not in TOOLS:
        print(f"unknown tool '{argv[0]}'\n\n{usage()}", file=sys.stderr)
        return 2
    sys.argv = [f"litwik {name}", *rest]
    runpy.run_module(f"litwik.{name}", run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
