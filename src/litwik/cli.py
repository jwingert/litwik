"""`litwik [--wiki NAME_OR_PATH] <tool> [arguments]`: run one of the tools on a wiki. Standard library only.

Each tool is a module of this package and keeps its own arguments (`litwik <tool> --help`). The wiki is the one
named with --wiki (a wiki.toml, a wiki folder, or a name from ~/.litwik/wikis.toml), else the one the current
folder is inside. `python -m litwik ...` is the same command.
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

from . import config

TOOLS = {
    "lint": "structural check of the wiki pages",
    "fetch_paper": "fetch a paper's PDF, XML and figures into raw/",
    "pdfs": "the papers whose PDF is still needed, most cited first (the browser extension saves them)",
    "status": "where every work stands: in scope, full text on disk, searchable, in the wiki (sync writes it to the database)",
    "workmap": "the map of the works in scope: lay them out by closeness of title and abstract (the Library's Map)",
    "removal": "take a paper out of the wiki after a full-text exclusion: plan, check, apply, undo, status",
    "figures": "name a paper's figure images by their labels; --list prints a Figures section",
    "figures_paths": "store figure image paths relative to raw/assets (once, for an older database; --apply writes)",
    "figures_link": "link figure images filed after a paper's last build to its empty legends (--apply writes)",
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
    "release": "publish a read-only snapshot of a wiki for `litwik serve` (--to DIR, --no-pdfs)",
    "serve": "serve a release to lab members (--release DIR --allow CIDR)",
    "connect": "add a lab server's wiki to this litwik (URL --as NAME [--wiki W]; asks for the token)",
    "disconnect": "remove a lab server wiki (NAME)",
    "usage": "lab server use: a day's calls and the most-requested works not yet ingested (--day, --queue N)",
    "members": "lab members of this computer's published server: add NAME (prints the token once), remove NAME, list",
    "service": "local HTTP service for the app and agents: every wiki, models kept loaded",
    "stop": "stop the running service (it says what is still running first; --force stops it anyway)",
    "desktop": "put litwik in the desktop menu (Linux): one click starts the service if needed and opens the app",
    "discover": "harvest, prefilter, batch and import literature candidates",
    "snowball": "rank and sample the citation-snowball pool",
    "facets": "decision-model questions about each candidate: verdict and tags",
    "tag_audit": "check the decision model's tags against blind readers",
    "dedupe": "group the records of one work and keep one",
    "batch": "ingest batches for the weekly run: select (queue, new papers, then the rest by priority), meta, keys, fetch, read-args, drafts, "
             "build, repair, merge, checklist, cost",
    "pages": "read papers into the wiki, under the weekly cap (run, status), and what is read next (ahead)",
    "runs": "the scheduled weekly run: its limits, the ingest queue, and what each run recorded (show, record, queue)",
    "flows": "workflow scripts run by litwik: every agent with no shell or web, held to the files it is given (run, list, check)",
    "request_openalex_key": "request your own OpenAlex key (interactive)",
    "get_models": "download the search models into litwik's models folder (--dir DIR saves it; --no-download)",
    "get_xpdf": "install Xpdf 4's pdftotext, which reads PDF supplements, into litwik's own folder (--force: again)",
    "get_tesseract": "install Tesseract 5.5.5, which reads scanned PDFs, into litwik's own folder (--force: again)",
    "get_pandoc": "install Pandoc 3.14, which sets citation styles in an export, into litwik's own folder (--force: again)",
    "doctor": "check that this install works: Python, SQLite, PyTorch, the app, the models, outside programs; a small test build",
}


def usage() -> str:
    width = max(map(len, TOOLS))
    lines = ["usage: litwik [--wiki NAME_OR_PATH] <tool> [arguments]", "",
             "  new".ljust(width + 4) + "make a new wiki from a title and what it is about (`litwik new --help`)",
             "  wiki".ljust(width + 4) + "show the active wiki's settings",
             "  wikis".ljust(width + 4) + "list the wikis registered on this machine",
             "  open".ljust(width + 4) + "open the running service's app in the browser, which is given its token (--print: the address)", ""]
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
    print(f"  workflows {Path(__file__).resolve().parent / 'workflows'}  (the agents' workflows and their README)")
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


def new(argv: list[str]) -> int:
    """`litwik new`: make a wiki's folder with its manual, empty pages and starting setup, and register it by name."""
    import argparse

    from . import builder

    parser = argparse.ArgumentParser(prog="litwik new", description=(
        "Make a new wiki: a folder with its manual, empty pages and a starting setup, added to this machine's list. "
        "What is left out is asked for. Afterwards, `litwik service --open` shows it: its Build page drafts the scope "
        "rules, searches and tags in one run and then builds it, on one press of Build."))
    parser.add_argument("title", nargs="?", help='its title, such as "Sleep and memory"')
    parser.add_argument("--about", help="what it is about, in a sentence or two")
    parser.add_argument("--coverage", help="its goal, and what to cover and leave out, in your own words (optional)")
    parser.add_argument("--name", help="short lowercase name used in addresses and commands (default: from the title)")
    parser.add_argument("--folder", default="", help=f"where to make it (default: {builder.default_root()}{os.sep}<name>)")
    parser.add_argument("--kb-dir", default="", help="folder for its knowledge base (default: litwik's own folder)")
    parser.add_argument("--search-only", action="store_true", help="find and index the papers, and write no pages about them")
    args = parser.parse_args(argv)
    asks = sys.stdin.isatty()

    def given(value: str | None, prompt: str) -> str:
        if value is not None or not asks:
            return (value or "").strip()
        try:
            return input(prompt).strip()
        except EOFError:  # nothing to read from after all (on Windows the null device says it is a terminal)
            print()
            return ""

    title = given(args.title, "Title: ")
    about = given(args.about, "What it is about, in a sentence or two: ")
    coverage = given(args.coverage, "Its goal, and what to cover and leave out (optional, Enter to skip): ")
    if not title or not about:
        print("a wiki needs a title and a sentence on what it is about: litwik new \"Title\" --about \"...\"", file=sys.stderr)
        return 2
    try:
        wiki = builder.create(args.name or builder.slug(title), title, args.folder, about, args.kb_dir,
                              wiki_layer=not args.search_only, brief=coverage)
    except builder.BuilderError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"Made \"{wiki.title}\" [{wiki.name}] in {wiki.root}")
    print(f"  knowledge base  {wiki.kb_dir}")
    print("Next: `litwik service --open`. Its scope rules, searches and tags are a first draft: the wiki's Build page "
          "drafts them in one run and then builds it, on one press of Build.")
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if argv[:1] == ["--wiki"]:
        if len(argv) < 2:
            print("--wiki needs a name or a path", file=sys.stderr)
            return 2
        os.environ["LITWIK_WIKI"] = argv[1]
        argv = argv[2:]
    if not argv and os.environ.get("PYAPP") == "1":  # litwik's own download, started with nothing to do: open the app
        argv = ["service", "--open"]
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(usage())
        return 0
    name, rest = argv[0].replace("-", "_"), argv[1:]
    if name == "new":
        return new(rest)
    if name == "wiki":
        return show()
    if name == "wikis":
        return wikis()
    if name == "open":  # (not a module of its own: a module named open would hide the built-in inside the package)
        from . import servicetoken

        return servicetoken.main(rest)
    if name == "self":  # what other programs built like litwik's download call their own upkeep; litwik's has none
        print("litwik does not update or remove itself. A newer release is a newer file to download and run; an installation is "
              "taken away by deleting its folder (`litwik doctor` shows where its Python is).", file=sys.stderr)
        return 2
    if name == "serve":  # (service.py holds it: the published service is the same app, read routes only)
        from . import service

        return service.serve_main(rest)
    if name in ("connect", "disconnect"):  # (remote.py holds both: a lab server's wiki in this litwik)
        from . import remote

        return remote.main(name, rest)
    if name not in TOOLS:
        print(f"unknown tool '{argv[0]}'\n\n{usage()}", file=sys.stderr)
        return 2
    sys.argv = [f"litwik {name}", *rest]
    runpy.run_module(f"litwik.{name}", run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
