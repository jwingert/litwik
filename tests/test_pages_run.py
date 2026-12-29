"""Tests for `litwik pages run` (pages.py): a batch of papers read into the wiki under the week's cap.

Run:  litwik's Python:  python tests/test_pages_run.py

Everything happens in a temp folder, with a small wiki made anew for each test, and litwik's own folder (LITWIK_HOME).
No wiki of this machine is read or written, no model is asked and no network is used: litwik's tools and the workflows
are stand-ins that note each call and write the files the real ones write. test_real_commands_exist holds the commands
against the real tools' own help. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_pages_test_")))
ROOT, KB = T / "wiki-folder", T / "kb"
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["LITWIK_WIKI"] = str(ROOT)  # topics.py works on the active wiki, read once at import: every test uses this folder
os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH", "")]))
os.environ.setdefault("HF_HUB_OFFLINE", "1")

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def topic_page(name: str) -> Path:
    return ROOT / "wiki" / "concepts" / f"{name}.md"


def make_wiki(pages: tuple[str, ...] = ("sleep",), cap: int = 100):
    """The wiki, made anew: topic pages with topic_tags, a log.md, no papers."""
    shutil.rmtree(ROOT, ignore_errors=True)
    shutil.rmtree(KB, ignore_errors=True)
    for folder in (ROOT / "wiki" / "sources", ROOT / "wiki" / "concepts", ROOT / "config", ROOT / "raw", ROOT / "discovery", KB):
        folder.mkdir(parents=True)
    (ROOT / "wiki.toml").write_text(f'name = "pagestest"\ntitle = "Pages test"\n\n[kb]\ndir = "{KB.as_posix()}"\ndb = "kb.sqlite"\n\n'
                                    f'[layers]\nwiki = true\n\n[schedule]\npages_cap_usd = {cap}\n', encoding="utf-8")
    (ROOT / "config" / "scope.json").write_text(json.dumps({"topic": "sleep", "queries": {"all": "sleep"}}), encoding="utf-8")
    (ROOT / "index.md").write_text("# Index\n", encoding="utf-8")
    (ROOT / "log.md").write_bytes(b"# Log\r\n\r\n## [2026-12-01] ingest | an earlier one\r\n")
    for name in pages:
        topic_page(name).write_text(f"---\ntype: concept\ntitle: {name}\ntopic_tags: [state/sleep]\n---\n\n# {name}\n\n## Evidence\n\nOld text.\n", encoding="utf-8")
    from litwik import config
    return config.load(ROOT / "wiki.toml")


def put(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def spend(usd: float) -> None:
    """The wiki's agents have cost this much, just now."""
    path = KB / "builder" / "pieces.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "usd": usd}) + "\n")


def index(*keys: str) -> None:
    """The papers are in the knowledge base."""
    with contextlib.closing(sqlite3.connect(KB / "kb.sqlite")) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS papers (citekey TEXT PRIMARY KEY)")
        conn.executemany("INSERT OR IGNORE INTO papers (citekey) VALUES (?)", [(k,) for k in keys])


def indexed() -> set[str]:
    index()
    with contextlib.closing(sqlite3.connect(KB / "kb.sqlite")) as conn:
        return {k for k, in conn.execute("SELECT citekey FROM papers")}


class Stand:
    """The tools and the workflows, stood in for. `papers`: what `batch select` picks. `routed`: topic page -> the papers
    routed to it. The other settings say what goes wrong."""

    def __init__(self, papers=(), routed=None, out=(), flagged=(), incomplete=(), capped=False, fails=None, bad=None, not_fixed=(), costs=None, unread=None, refuse=None, each=None, badpage=None, pairless=(), second=None):
        self.papers, self.routed, self.out, self.flagged = list(papers), dict(routed or {}), out, flagged
        self.incomplete, self.capped, self.fails, self.bad = set(incomplete), capped, dict(fails or {}), dict(bad or {})
        self.not_fixed, self.costs = not_fixed, dict(costs or {})
        self.each = dict(each or {})       # workflow -> what each of its papers or pages costs
        self.refuse = dict(refuse or {})   # paper -> which of its `claims import` calls is refused, 1 for the first
        self.badpage = dict(badpage or {})  # paper -> what its agents leave as its page, None for no page
        self.pairless = pairless           # papers without candidate pairs
        self.sent: list[tuple[str, list[str]]] = []  # each workflow started, with its papers or pages
        self.unread = dict(unread or {})   # paper -> what kept it from being read: "text", "answer", "review" or "second"
        self.second = dict(second or {})   # paper with unread "second" -> its verdict in the second reading
        self.calls: list[list[str]] = []   # tools as their arguments, workflows as ["flow", name]
        self.args: dict[str, dict] = {}    # workflow -> the args it was last given

    def named(self, *head: str) -> list[list[str]]:
        return [c for c in self.calls if c[:len(head)] == list(head)]

    def tool(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        name = " ".join(argv[:2])
        if name in self.fails:
            code, text = self.fails[name]
            return code, f"working\n{text}\n\n"
        if argv[0] == "batch":
            b = KB / "ingest" / argv[2]
            if argv[1] == "select":
                put(b / "selected.json", [{"openalex": f"W{i}"} for i, _ in enumerate(self.papers)])
            elif argv[1] == "meta":
                put(b / "meta.json", [{"openalex_candidate": f"W{i}", "title": f"Title of {k}"} for i, k in enumerate(self.papers)])
            elif argv[1] == "keys":
                put(b / "keys.tsv", "".join(f"{k}\t10.1/{k}\tPMC{i}\n" for i, k in enumerate(self.papers)))
            elif argv[1] == "fetch":
                put(b / "fetch.json", {k: {"text": False, "note": ["no open copy"]} if self.unread.get(k) == "text" else {"text": True, "note": []}
                                       for k in self.papers})
            elif argv[1] == "read-args":
                put(b / "read-args.json", {"papers": [{"citekey": k} for k in self.papers if self.unread.get(k) != "text"]})
            elif argv[1] == "drafts":
                answered = {r["citekey"]: r for r in read(Path(argv[3]))["results"]}
                again = b / "rejudge-results.json"
                verdicts = {r["citekey"]: r["verdict"] for r in read(again)["results"]} if again.is_file() else {}
                inside = [k for k in answered if answered[k]["in_scope"] and (k not in self.unread or verdicts.get(k) == "in")]
                put(b / "keys-in.txt", "\n".join(inside) + "\n")
                for k in inside:
                    if not (page := ROOT / "wiki" / "sources" / f"{k}.md").exists():
                        put(page, f"---\ntype: source\ncitekey: {k}\n---\n\n# Title of {k}\n")
                gone = [{"openalex": f"W{i}", "decision": "exclude", "reason": "Full text: about fish"}
                        for i, k in enumerate(self.papers) if k in answered and not answered[k]["in_scope"]]
                gone += [{"openalex": f"W{i}", "decision": "include", "reason": "Full text: in scope, and a review, so not read into the wiki"}
                         for i, k in enumerate(self.papers) if self.unread.get(k) == "review"]
                if second := [k for k in self.papers if self.unread.get(k) == "second" and k not in verdicts]:
                    put(b / "rejudge-args.json", {"papers": second})
                if gone:
                    put(KB / "decisions" / f"fulltext-{argv[2]}.jsonl", "".join(json.dumps(g) + "\n" for g in gone))
            elif argv[1] == "repair":
                papers = [{"citekey": k} for k in argv[argv.index("--keys") + 1:] if k in self.flagged]
                put(b / "repair-r2.json", papers)
                put(b / "repair-r2-args.json", {"from": "repair", "papers": papers})
            elif argv[1] == "build":
                index(*(b / "keys-in.txt").read_text(encoding="utf-8").split())
        elif name == "claims import" and len(self.named("claims", "import", argv[2])) == self.refuse.get(argv[2]):
            return 1, f"  {argv[2]}: NOT imported: line 3 is not JSON\n"
        elif name == "claims prepare":
            if gone := [k for k in argv[2:] if k not in indexed()]:
                return 1, f"not in the knowledge base (build them first: litwik build <citekey>): {', '.join(gone)}\n"
            put(KB / "claims" / "args.json", {"papers": [{"citekey": k} for k in argv[2:]]})
        elif name == "findings candidates":
            put(KB / "findings" / "args.json", {"papers": [{"citekey": k, "pairs": 0 if k in self.pairless else 3} for k in argv[2:]]})
        elif name == "topics route":
            only = argv[argv.index("--pages") + 1:] if "--pages" in argv else None
            keys = argv[2:argv.index("--pages")] if only else argv[2:]
            if gone := [p for p in only or [] if not topic_page(p).is_file()]:
                return 1, f"not topic pages: {', '.join(gone)}\n"
            items = []
            for page, theirs in self.routed.items():
                mine = [k for k in theirs if k in keys]
                if mine and (only is None or page in only):
                    put(KB / "topics" / "input" / f"{page}.json", {"page": page, "candidates": [{"citekey": k, "gid": "G1"} for k in mine]})
                    items.append({"page": page, "input": str(KB / "topics" / "input" / f"{page}.json"), "candidates": len(mine)})
            put(KB / "topics" / "args.json", {"topicsRoot": str(KB / "topics"), "pages": items})
        elif name == "topics check" and argv[2] in self.bad:
            return 1, f"{argv[2]}: {self.bad[argv[2]]}\n"
        elif name == "topics publish":
            topic_page(argv[2]).write_text("rewritten", encoding="utf-8")
        elif argv[0] == "eval":
            return 0, "all n=2\n\n|  | top1 |\n|---|---|\n| all (n=2) | 0.900 |\n"
        return 0, f"{name}: done\n"

    def flow(self, name: str, args: dict, max_usd: float) -> tuple[object, dict]:
        self.calls.append(["flow", name])
        self.args[name] = args | {"max_usd": max_usd}
        items = [p if isinstance(p, str) else p.get("citekey") or p.get("page") for p in args.get("papers") or args.get("pages") or []]
        self.sent.append((name, items))
        spend(self.each[name] * len(items) if name in self.each else self.costs.get(name, 0.5))
        summary = {"capped": False, "paused": None}
        if name == "read-scope":
            keys = [p["citekey"] for p in args["papers"]]
            left = [k for k in keys if self.unread.get(k) == "answer"]
            return {"results": [{"citekey": k, "in_scope": k not in self.out} for k in keys if k not in left], "missing": left}, summary | {"capped": self.capped}
        if name == "lean-ingest":
            keys = [p["citekey"] for p in args["papers"]]
            left = [k for k in keys if k in self.incomplete]
            for k in keys:
                (KB / "claims" / "out" / f"{k}.page.md").unlink(missing_ok=True)
                if (text := self.badpage.get(k, f"---\ntype: source\ncitekey: {k}\n---\n\n# {k}\n")) is not None:
                    put(KB / "claims" / "out" / f"{k}.page.md", text)
            return {"results": [{"citekey": k, "written": {}, "reviewed": {}} for k in keys if k not in left], "incomplete": left}, summary | {"capped": self.capped}
        if name == "integrate-topics":
            return {"results": [{"page": p["page"], "written": {}, "reviewed": {"problems": 2 if p["page"] in self.not_fixed else 0},
                                 "fixed": {"fixed": 1, "not_fixed": 1} if p["page"] in self.not_fixed else None} for p in args["pages"]],
                    "proposals": [{"title": "Naps", "tags": ["state/nap"], "why": "three papers"}], "incomplete": []}, summary
        if name == "rejudge-scope":
            return {"results": [{"citekey": k, "verdict": self.second[k]} for k in items if k in self.second]}, summary
        return {"results": [], "missing": []}, summary


def go(wiki, stand: Stand) -> dict:
    from litwik import pages
    with contextlib.redirect_stdout(io.StringIO()):
        return pages.run(wiki, stand.tool, stand.flow)


def goes_on_at(stage: str, **more) -> None:
    """The state file of a run of batch 1 that was cut off before this stage."""
    from litwik import pages
    put(KB / "pages" / "state.json", {"batch": 1, "state": "running", "done": list(pages.STAGES[:pages.STAGES.index(stage)])} | more)


def history() -> list[dict]:
    path = KB / "runs" / "history.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


M = ["--model", "claude-sonnet-5-5", "--verifier", "claude-sonnet-5-5"]


def whole(b: str = "1") -> list[list[str]]:
    """The commands and workflows of a run over papers a and b, routed to the page sleep, with a flagged claim in b."""
    results = str(KB / "ingest" / b / "read-results.json")
    return [["batch", "select", b, "--n", "12"], ["batch", "meta", b], ["batch", "keys", b], ["batch", "fetch", b],
            ["batch", "read-args", b], ["flow", "read-scope"], ["batch", "drafts", b, results],
            ["batch", "build", b], ["calibrate"], ["eval", "--md"],
            ["claims", "prepare", "a", "b"], ["flow", "lean-ingest"], ["claims", "import", "a", *M], ["claims", "publish", "a"],
            ["claims", "import", "b", *M], ["claims", "publish", "b"], ["status", "sync"], ["ahead", "tidy"],
            ["batch", "repair", b, "--round", "r2", "--keys", "a", "b"], ["flow", "lean-ingest"], ["batch", "merge", b, "--round", "r2"],
            ["claims", "import", "b", *M], ["claims", "publish", "b"], ["status", "sync"],
            ["findings", "candidates", "a", "b"], ["flow", "link-findings"], ["findings", "import", "a", "b"],
            ["topics", "route", "a", "b"], ["flow", "integrate-topics"], ["topics", "check", "sleep"], ["topics", "publish", "sleep"],
            ["topics", "import", "sleep"], ["topics", "compile", "sleep"], ["topics", "index"],
            ["lint"], ["batch", "checklist", b]]


def test_estimate_and_fit() -> None:
    from litwik.pages import estimate, fit
    check(estimate(1, 50) == 32 and estimate(3, 50) == 96, "a paper is $4 and seven topic pages at $4 each")
    check((fit(100, 50), fit(100, 0), fit(31, 50)) == (3, 25, 0), "the room is filled with whole papers, 25 at most")


def test_whole_run() -> None:
    from litwik import pages, runs
    w = make_wiki(cap=52)  # one topic page: 12 papers at $4 and the page
    s = Stand(["a", "b"], {"sleep": ["a", "b"]}, flagged=("b",))
    end = go(w, s)
    check(s.calls == whole(), "every command and workflow, in order")
    if s.calls != whole():
        print("\n".join(f"      {a}   {b}" for a, b in zip(s.calls, whole()) if a != b))
    check(end["state"] == "done" and end["why"] == "" and end["done"] == list(pages.STAGES) and pages.state(w) == end, "the state is done, on file as returned")
    check(set(end) >= {"id", "batch", "started", "ended", "state", "why", "done", "keys", "waiting", "left_pages", "to_publish", "notes", "usd"}
          and end["keys"] == ["a", "b"] and not end["waiting"] and not end["left_pages"] and not end["to_publish"] and end["usd"] == 2.5,
          "it holds its fields: both papers read, nothing waits, and what the agents cost")
    lines = history()
    digest = f"discovery/digest-{dt.date.today()}-batch1.md"
    check(len(lines) == 1 and lines[0]["papers_ingested"] == 2 and lines[0]["papers_excluded"] == 0 and lines[0]["by"] == "litwik"
          and lines[0]["state"] == "done" and lines[0]["cost_usd"] == 2.5 and lines[0]["digest"] == digest, "the history has the run, by litwik")
    check(runs.status(w)["latest"]["state"] == "done", "and it is the latest status")
    text = (ROOT / digest).read_text(encoding="utf-8")
    check("[[a]]: Title of a" in text and "[[b]]: Title of b" in text and "[[sleep]]" in text and "0.900" in text, "the digest names both papers, the page and the scores")
    check("topics suggest" not in text and end["notes"] == [], "the suggestions could be read, and nothing is noted")
    log = (ROOT / "log.md").read_bytes()
    check(b"\r\n- Cost: $2.50 (this run's agents).\r\n" in log and "$2.50 (this run's agents)" in text, "the log and the digest give the run's cost")
    check(log.endswith(f"- Digest: `{digest}`.\r\n".encode()) and f"\r\n\r\n## [{dt.date.today()}] ingest | 2 papers read by litwik's schedule\r\n".encode() in log
          and log.count(b"\n") == log.count(b"\r\n"), "one entry at the log's end, with the log's own line ends")
    check(json.loads((KB / "topics" / "proposals.jsonl").read_text(encoding="utf-8"))["title"] == "Naps", "the agents' proposals are kept")
    check(s.args["lean-ingest"]["from"] == "repair" and s.args["read-scope"]["max_usd"] == 52, "a workflow gets its args and the room at that moment")


def test_real_commands_exist() -> None:
    from litwik import cli
    make_wiki()
    helps: dict[tuple, tuple[int, str]] = {}
    wrong = []
    bare = ("calibrate", "lint")  # these two parse no arguments (`--help` would run them), and are given none
    check(all(name in cli.TOOLS and [name] in whole() for name in bare), "calibrate and lint are tools, and are run without arguments")
    for argv in [c for c in whole() if c[0] not in ("flow", *bare)] + [["topics", "route", "a", "--pages", "sleep"]]:
        head = tuple(argv[:1] if argv[0] in ("eval", "status") else argv[:2])
        if head not in helps:
            done = subprocess.run([sys.executable, "-m", "litwik", "--wiki", str(ROOT / "wiki.toml"), *head, "--help"], capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120)
            helps[head] = done.returncode, done.stdout + done.stderr
        code, text = helps[head]
        words = [a for a in argv if a.startswith("--")] + (["sync"] if head == ("status",) else [])
        if code or "usage:" not in text or not all(re.search(rf"{re.escape(w)}\b", text) for w in words):
            wrong.append((argv, code, text[-200:]))
    check(not wrong, f"{len(helps)} subcommands exist and list the options used {wrong or ''}")


def test_cap_leaves_rest() -> None:
    w = make_wiki()
    first = Stand(["a", "b"], incomplete=["b"], capped=True)
    end = go(w, first)
    check(first.named("claims", "import") == [["claims", "import", "a", *M]], "only the complete paper is imported")
    check(end["state"] == "done" and end["waiting"] == {"b": 1} and end["keys"] == ["a"], "the other waits, with one try")
    check("[[b]]: Title of b (tries: 1" in (ROOT / history()[-1]["digest"]).read_text(encoding="utf-8"), "the digest names it")
    second = Stand(["c"], incomplete=["b"])
    end = go(w, second)
    check(second.named("claims", "prepare") == [["claims", "prepare", "b", "c"]], "the next run prepares it, before its own paper")
    check(end["waiting"] == {} and any(n.startswith("b: ") for n in end["notes"]), "a second try in vain: given up, and named in the notes")


def test_groups_under_the_cap() -> None:
    papers = list("abcdefghij")
    for cap, groups in ((40, ["abcd", "efgh"]), (30, ["abcd", "e"])):
        w = make_wiki(cap=cap)
        index(*papers)
        goes_on_at("ingest", keys=papers)
        s = Stand(papers, each={"lean-ingest": 6})
        end = go(w, s)
        read = "".join(groups)
        check([ks for name, ks in s.sent if name == "lean-ingest"] == [list(g) for g in groups] and [c[2:] for c in s.named("claims", "prepare")] == [list(g) for g in groups],
              f"${cap} of room and $6 a paper: groups of {' and '.join(str(len(g)) for g in groups)}, then none")
        check([c[2] for c in s.named("claims", "publish")] == list(read) and end["keys"] == list(read) and history()[-1]["papers_ingested"] == len(read), "every paper read is published")
        check(end["state"] == "done" and end["waiting"] == {k: 0 for k in papers if k not in read}, "the others wait, with no try used")
    w = make_wiki()
    index(*papers)
    goes_on_at("ingest", keys=papers)
    first = Stand(papers, incomplete=["b"])
    tool, first.tool = first.tool, lambda argv: (1, "no disk") if argv[:3] == ["claims", "prepare", "e"] else tool(argv)
    end = go(w, first)
    check(end["state"] == "failed" and end["why"] == "ingest: no disk" and history()[-1]["papers_ingested"] == 3 and end["waiting"] == {"b": 1}, "a run cut off in its second group")
    second = Stand(papers)
    end = go(w, second)
    check([ks for name, ks in second.sent if name == "lean-ingest"] == [list("efgh"), list("ij")], "the next run does not read the first group again")
    check(end["keys"] == list("acdefghij") and end["waiting"] == {"b": 1} and end["state"] == "done", "and the batch holds the papers of both runs")


def test_not_started() -> None:
    """The room is used up by somebody else between the group's choice and the start of its workflow."""
    from litwik import pages
    w = make_wiki()
    index("a", "b")
    goes_on_at("ingest", keys=["b"], waiting={"a": 1})
    s = Stand(["b"])
    tool = s.tool

    def late(argv):
        if argv[:2] == ["claims", "prepare"]:
            spend(100)
        return tool(argv)
    s.tool = late
    end = go(w, s)
    check(s.sent == [] and end["state"] == "done" and end["waiting"] == {"a": 1, "b": 0} and end["read"] == {}, f"papers whose workflow was not started use no try ({end['waiting']})")
    w = make_wiki(("sleep", "wake"))
    index("a")
    goes_on_at("topics", keys=["a"], left_pages={"sleep": {"tries": 1, "keys": ["a"]}})
    s, group = Stand(["a"], {"sleep": ["a"], "wake": ["a"]}), pages.Run.group

    def used_up(self, *args):
        found = group(self, *args)
        spend(100)
        return found
    pages.Run.group = used_up
    try:
        end = go(w, s)
    finally:
        pages.Run.group = group
    check(s.sent == [] and end["left_pages"] == {"sleep": {"tries": 1, "keys": ["a"]}, "wake": {"tries": 0, "keys": ["a"]}}, f"nor do topic pages ({end['left_pages']})")


def test_refused_paper() -> None:
    w = make_wiki()
    s = Stand(["a", "b", "c"], refuse={"b": 1})
    end = go(w, s)
    check([c[2] for c in s.named("claims", "publish")] == ["a", "c"] and end["keys"] == ["a", "c"] and end["state"] == "done", "the other two are published in the same run")
    check(end["waiting"] == {"b": 1} and "b: NOT imported: line 3 is not JSON" in end["notes"], "the refused one waits with one try, and its line is noted")
    w = make_wiki()
    s = Stand(["a", "b"], flagged=("a", "b"), refuse={"a": 2})
    end = go(w, s)
    check([c[2] for c in s.named("claims", "publish")] == ["a", "b", "b"] and end["keys"] == ["a", "b"] and not end["waiting"]
          and "a: NOT imported: line 3 is not JSON" in end["notes"], "a paper refused after its repair keeps what was published, and is noted")


def test_number_taken() -> None:
    w = make_wiki()
    spend(98)
    end = go(w, Stand(["a"]))
    taken = [int(p.name) for p in (KB / "ingest").iterdir()]
    check(end["batch"] == 1 and taken == [1], "a run that ends with no money left has taken its number")
    (KB / "ingest" / str(max(taken) + 1)).mkdir()  # an outside session's batch
    (KB / "builder" / "pieces.jsonl").unlink()
    s = Stand(["a"])
    end = go(w, s)
    check(end["batch"] == 1 and s.named("batch", "select")[0][2] == "1" and not list((KB / "ingest" / "2").iterdir()), "the next run works in 1, not in the other's 2")


def test_gone_entries() -> None:
    w = make_wiki()
    index("here")
    put(KB / "pages" / "state.json", {"batch": 1, "state": "done", "waiting": {"gone": 1, "here": 0},
                                      "left_pages": {"renamed": {"tries": 1, "keys": ["here"]}, "sleep": {"tries": 0, "keys": ["here"]}}})
    s = Stand([], {"sleep": ["here"]})
    end = go(w, s)
    check(end["state"] == "done" and s.named("claims", "prepare") == [["claims", "prepare", "here"]] and s.sent[-1] == ("integrate-topics", ["sleep"]),
          f"what is still there is read, and the run ends done ({end['why']})")
    check(end["waiting"] == {} and end["left_pages"] == {} and any(n.startswith("gone: ") for n in end["notes"]) and any(n.startswith("renamed: ") for n in end["notes"]),
          "the paper and the page that are gone are dropped, each with a note")
    w = make_wiki()
    index("a", "b")
    goes_on_at("ingest", keys=["a", "gone", "b"], waiting={"gone": 1}, left_pages={"sleep": {"tries": 1, "keys": ["gone", "a"]}})
    s = Stand(["a", "gone", "b"], {"sleep": ["a", "gone"]})
    end = go(w, s)
    check(end["state"] == "done" and s.named("claims", "prepare") == [["claims", "prepare", "a", "b"]] and end["keys"] == ["a", "b"], f"the same for a paper of the batch itself ({end['why']})")
    check([n for n in end["notes"] if n.startswith("gone: ")] == ["gone: is no paper of the knowledge base any more"], "named once, though it stood in three lists")
    w = make_wiki()
    index("a")
    goes_on_at("topics", keys=["a"], to_publish=["renamed", "sleep"], left_pages={"sleep": {"tries": 1, "keys": ["a"]}, "renamed": {"tries": 1, "keys": ["a"]}})
    s = Stand(["a"])
    end = go(w, s)
    check(end["state"] == "done" and s.named("topics", "publish") == [["topics", "publish", "sleep"]] and len([n for n in end["notes"] if n.startswith("renamed: ")]) == 1,
          f"and for a page that was to be published ({end['why']})")
    w = make_wiki()
    index("a")
    goes_on_at("topics", left_pages={"sleep": {"tries": 1, "keys": ["gone"]}})
    s = Stand([])
    end = go(w, s)
    check(end["state"] == "done" and not s.named("topics", "route") and end["left_pages"] == {}, f"a left page none of whose papers is there any more is dropped ({end['why']})")
    w = make_wiki()
    index("a", "gone")
    goes_on_at("ingest", keys=["gone"], read={"gone": True})
    with contextlib.closing(sqlite3.connect(KB / "kb.sqlite")) as conn, conn:
        conn.execute("DELETE FROM papers WHERE citekey = 'gone'")
    s = Stand(["gone"])
    end = go(w, s)
    check(end["state"] == "done" and end["keys"] == [] and not s.named("batch", "repair") and not s.named("findings") and not s.named("topics", "route"),
          f"a published paper that is gone is not repaired, linked or routed ({end['why']})")


def test_scope_goes_on() -> None:
    w = make_wiki()
    first = Stand(["a", "b"], unread={"b": "second"})
    flow = first.flow
    first.flow = lambda name, args, usd: ({}, {"capped": False, "paused": {"type": "seven_day"}}) if name == "rejudge-scope" else flow(name, args, usd)
    end = go(w, first)
    check(end["state"] == "stopped" and end["why"] == "the plan's limit" and end["first_read"] is True and "scope" not in end["done"], "the second reading is paused, the first is kept")
    header = ROOT / "wiki" / "sources" / "a.md"
    check(header.is_file() and "citekey: a" in header.read_text(encoding="utf-8"), "drafts has written the header of the paper in scope")
    spend(98)
    spend(2)
    second = Stand(["a", "b"], unread={"b": "second"})
    end = go(w, second)
    check(second.sent == [] and not second.named("batch", "read-args") and second.calls[0][:2] == ["batch", "drafts"], "the next run, without room, starts no reading again")
    check(end["state"] == "done" and end["waiting"] == {"a": 0}, "and the paper in scope waits, with no try used")
    for left in (False, True):  # cut off after the second `drafts`, before the stage is done: without room for the next run, and with it
        w = make_wiki()
        settings = {"unread": {"b": "second", "c": "second"}}
        first = Stand(["a", "b", "c"], second={"b": "in"}, **settings)
        tool = first.tool

        def cut(argv):
            out = tool(argv)
            if len(first.named("batch", "drafts")) == 2:
                raise KeyboardInterrupt
            return out
        first.tool = cut
        end = go(w, first)
        check(end["state"] == "stopped" and "scope" not in end["done"] and (ROOT / "wiki" / "sources" / "b.md").is_file(), "cut off when the second reading's page is written")
        if not left:
            spend(100)
        second = Stand(["a", "b", "c"], second={"b": "out", "c": "in"}, **settings)
        end = go(w, second)
        if left:
            check([x for x in second.sent if x[0] == "rejudge-scope"] == [("rejudge-scope", ["c"])] and end["keys"] == ["a", "b", "c"],
                  "the next run asks only for the paper without a verdict, and adds it to the others")
        else:
            check(second.sent == [] and end["waiting"] == {"a": 0, "b": 0}, "the next run, without room, keeps the borderline paper that has its page")


def test_page_refused_before_import() -> None:
    w = make_wiki()
    s = Stand(["a", "b", "c", "d"], badpage={"b": None, "c": "---\ncitekey: other\n---\n"})
    put(ROOT / "wiki" / "sources" / "d.md", "---\ncitekey: d\nhuman_reviewed: true\n---\n")
    end = go(w, s)
    check(s.named("claims", "import") == [["claims", "import", "a", *M]] and [c[2] for c in s.named("claims", "publish")] == ["a"], "nothing is imported for a page that cannot be published")
    check(end["waiting"] == {"b": 1, "c": 1, "d": 1}, "the three wait, with one try")
    check([n for n in end["notes"] if "NOT published" in n] == ["b: NOT published: no b.page.md", "c: NOT published: its frontmatter does not name this citekey",
                                                                "d: NOT published: its current source page is human-reviewed (--force replaces it)"], "and the notes say why")


def test_history_counts_the_run() -> None:
    w = make_wiki()
    first = Stand(["a", "b", "c"], {"sleep": ["a"]}, out=("c",), fails={"topics route": (1, "no disk")})
    end = go(w, first)
    check(end["why"] == "topics: no disk" and (history()[-1]["papers_ingested"], history()[-1]["papers_excluded"]) == (2, 1), "the run that read them has them")
    end = go(w, Stand(["a", "b", "c"], {"sleep": ["a"]}, out=("c",)))
    check(end["state"] == "done" and len(history()) == 2 and (history()[-1]["papers_ingested"], history()[-1]["papers_excluded"]) == (0, 0), "the one that ends the batch has none")
    text = (ROOT / history()[-1]["digest"]).read_text(encoding="utf-8")
    check("[[a]]: Title of a" in text and "[[b]]: Title of b" in text and "c: Full text: about fish" in text, "its digest names the batch's papers")


def test_links_and_lint() -> None:
    w = make_wiki()
    lint = "x lint: 9 pages\n" + "".join(f"\nPROBLEM: kind {i} (1)\n  - wiki/page{i}.md\n" for i in range(7)) + "\nnote: (uncited) markers (1)\n  - z: 1"
    s = Stand(["a", "b"], pairless=("a",), fails={"lint": (1, lint)})
    end = go(w, s)
    check(s.named("findings", "import") == [["findings", "import", "b"]], "links are imported only for the paper that had pairs")
    check(end["notes"] == ["lint: " + "; ".join(f"PROBLEM: kind {i} (1)" for i in range(5)) + "; 2 more"], "lint's note is its first five problems, and how many more")
    s = Stand(["c"], pairless=("c",))
    go(w, s)
    check(not s.named("flow", "link-findings") and not s.named("findings", "import"), "without any pair nothing is linked")


def test_unreadable_input() -> None:
    w = make_wiki()
    s = Stand(["a"], {"sleep": ["a"]})
    tool = s.tool

    def broken(argv):
        out = tool(argv)
        if argv[:2] == ["topics", "route"]:
            put(KB / "topics" / "input" / "sleep.json", "{")
        return out
    s.tool = broken
    end = go(w, s)
    check(end["state"] == "failed" and end["why"].startswith("topics: sleep: ") and not s.named("flow", "integrate-topics"), "a page whose input cannot be read fails the stage before any agent")


def test_no_text_twice() -> None:
    w = make_wiki()
    none = {"batch fetch": (1, "0 of 2 with text")}
    end = go(w, Stand(["a", "b"], fails=none))
    check(end["state"] == "failed" and end["why"] == "fetch: 0 of 2 with text", "the first time, the run fails")
    s = Stand(["a", "b"], fails=none)
    end = go(w, s)
    check(end["state"] == "done" and end["batch"] == 1 and s.calls == [["batch", "fetch", "1"]], "the second time it goes on, and is done")
    check([n.split(":")[0] for n in end["notes"]] == ["a", "b"] and all("no text" in n for n in end["notes"]), "with the papers in the notes")
    w = make_wiki()
    index("w")
    goes_on_at("fetch", waiting={"w": 0}, fetch_tries=1)
    s = Stand(["a"], fails=none)
    end = go(w, s)
    check(end["state"] == "done" and end["keys"] == ["w"] and ["claims", "prepare", "w"] in s.calls, "with a paper waiting, that one is read")


def test_page_left_out() -> None:
    w = make_wiki(("sleep", "wake"))
    old = topic_page("wake").read_bytes()
    lost = {"wake": "heading lost: ## Evidence"}
    first = Stand(["a"], {"sleep": ["a"], "wake": ["a"]}, bad=lost)
    end = go(w, first)
    check(first.named("topics", "publish") == [["topics", "publish", "sleep"]] and topic_page("wake").read_bytes() == old, "only the other page is published; the old one is as it was")
    check(end["left_pages"] == {"wake": {"tries": 1, "keys": ["a"]}}, "the page waits, with its paper and one try")
    check("[[wake]]: heading lost: ## Evidence" in (ROOT / history()[-1]["digest"]).read_text(encoding="utf-8"), "the digest names what it lost")
    second = Stand([], {"sleep": ["a"], "wake": ["a"]}, bad=lost)
    end = go(w, second)
    check(second.named("topics", "route") == [["topics", "route", "a", "--pages", "wake"]] and not second.named("topics", "publish") and not second.named("batch", "checklist"),
          "the next run tries it again, and has no checklist without papers of its own")
    check(end["left_pages"] == {} and any("wake" in n and "heading lost" in n for n in end["notes"]) and topic_page("wake").read_bytes() == old,
          "after the second failure it is given up, and named in the notes")


def test_unfixed_review() -> None:
    w = make_wiki()
    s = Stand(["a"], {"sleep": ["a"]}, not_fixed=("sleep",))
    end = go(w, s)
    check(not s.named("topics", "publish") and end["left_pages"] == {"sleep": {"tries": 1, "keys": ["a"]}}, "a page whose review left a problem is not published, and waits")


def test_pages_past_the_room() -> None:
    names = tuple("pqrst")
    w = make_wiki(names)
    routed = {p: ["a", "b"] if p in "st" else ["a"] for p in names}
    first = Stand(["a", "b"], routed, costs={"read-scope": 88}, each={"integrate-topics": 4})  # $100, less 88 and two at 0.50: room for 2 pages
    end = go(w, first)
    check([p["page"] for p in first.args["integrate-topics"]["pages"]] == ["s", "t"], "two pages go to the agents, those with most candidates")
    check(end["left_pages"] == {p: {"tries": 0, "keys": ["a"]} for p in "pqr"}, "the other three wait, with no try used")
    (KB / "builder" / "pieces.jsonl").unlink()  # the next week
    second = Stand([], routed)
    end = go(w, second)
    check([p["page"] for p in second.args["integrate-topics"]["pages"]] == ["p", "q", "r"] and end["left_pages"] == {} and end["state"] == "done"
          and not second.named("claims"), "the next run, with no new paper, sends them")
    w = make_wiki(names)
    first = Stand(["a"], {p: ["a"] for p in names})
    go(w, first)
    check([ps for name, ps in first.sent if name == "integrate-topics"] == [list("pqrs"), ["t"]] and len(first.named("topics", "publish")) == 5, "with room for all, four go at a time")


def test_second_run_refused() -> None:
    from litwik import pages
    w = make_wiki()
    s, said = Stand(["a"]), io.StringIO()
    tool, flow, take = pages._tool, pages._flow, pages.SIGNALS.take
    pages._tool, pages._flow, pages.SIGNALS.take = lambda wiki: s.tool, lambda wiki: s.flow, lambda: None
    try:
        with pages._lock(w), contextlib.redirect_stdout(said):
            code = pages.main(["run"])
    finally:
        pages._tool, pages._flow = tool, flow
        pages.SIGNALS.take = take
    check(code == 1 and s.calls == [] and said.getvalue().strip() == "already reading papers", "exit 1, no command, and it says why")
    check(pages.state(w) is None and history() == [], "and nothing is written")


def test_unreadable_state() -> None:
    from litwik import pages
    w = make_wiki()
    path = KB / "pages" / "state.json"
    for text in ('{"batch": 3, "state": "failed", "waiting": {"a"', "[]"):
        put(path, text)
        before, s = len(history()), Stand(["b"])
        try:
            go(w, s)
            said = ""
        except pages.PagesError as exc:
            said = str(exc)
        check("state.json" in said and s.calls == [] and path.read_text(encoding="utf-8") == text, "a state file that cannot be read refuses the run, and stays as it is")
        check(len(history()) == before + 1 and history()[-1]["state"] == "failed" and history()[-1]["stopped_on"] == said, "and the refusal is recorded")
    check(not (KB / "ingest").exists(), "no batch number is taken")


def test_quick_starts() -> None:
    from litwik import runs
    w, now = make_wiki(), runs._now
    spend(98)
    first = now().replace(microsecond=1000)
    try:
        for more in (0, 1000):
            runs._now = lambda more=more: first + dt.timedelta(microseconds=more)
            go(w, Stand(["a"]))
    finally:
        runs._now = now
    check([h["state"] for h in history()] == ["stopped", "stopped"], "two runs started in the same second are two lines of the history")


def test_goes_on() -> None:
    w = make_wiki()
    first = Stand(["a"], fails={"claims prepare": (1, "  no room on the drive")})
    end = go(w, first)
    check(end["state"] == "failed" and end["why"] == "ingest: no room on the drive" and end["done"] == ["select", "fetch", "scope", "index"],
          "a tool that fails ends the run, with the stage and its last line")
    check(history()[-1]["state"] == "failed" and history()[-1]["stopped_on"] == end["why"] and history()[-1]["papers_ingested"] == 0, "and is recorded")
    second = Stand(["a"])
    again = go(w, second)
    check(again["batch"] == end["batch"] == 1 and again["id"] != end["id"] and not second.named("batch", "select") and second.calls[0] == ["claims", "prepare", "a"],
          "the next run goes on with the same batch, from the stage that failed")
    check(again["state"] == "done" and again["waiting"] == {}, "to its end, and the failure used no try")
    check(go(w, Stand(["b"]))["batch"] == 2, "a run after a finished one has the next number")
    w = make_wiki()
    check(go(w, Stand(["a"], fails={"batch meta": (1, "no answer")}))["state"] == "failed", "a run that ends before the papers are named")
    second = Stand(["a"], fails={"batch fetch": (2, "not fetched")})
    end = go(w, second)
    check(second.calls == [["batch", step, "1"] for step in ("meta", "keys", "fetch")] and end["why"] == "no room on the drive", "names them when it goes on")
    third = Stand(["a"])
    check(go(w, third)["state"] == "done" and third.calls[0] == ["batch", "fetch", "1"] and not third.named("batch", "keys"),
          "a run that goes on in the download keeps the names, which its filed papers already have")


def test_good_pages_first() -> None:
    w = make_wiki()
    index("a")
    goes_on_at("topics", keys=["a"], to_publish=["sleep"], left_pages={"sleep": {"tries": 1, "keys": ["a"]}})
    s = Stand(["a"])
    end = go(w, s)
    check(s.calls[:4] == [["topics", step, "sleep"] for step in ("publish", "import", "compile")] + [["topics", "route", "a"]]
          and not end["to_publish"] and not end["left_pages"], "a page found good by a run that was cut off is published before anything is routed")
    w = make_wiki(("sleep", "wake"))
    index("a")
    goes_on_at("topics", keys=["a"], pages={"sleep": ""})
    s = Stand(["a"], {"sleep": ["a"], "wake": ["a"]})
    end = go(w, s)
    check(s.sent == [("integrate-topics", ["wake"])] and end["pages"] == {"sleep": "", "wake": ""}, "a page this batch has updated is not rewritten again")


def test_out_of_scope_batch() -> None:
    w = make_wiki()
    s = Stand(["a", "b"], out=("a", "b"))
    end = go(w, s)
    check(not s.named("claims") and end["state"] == "done" and history()[-1]["papers_excluded"] == 2 and history()[-1]["papers_ingested"] == 0,
          "no claims command, done, two papers excluded")
    check("a: Full text: about fish" in (ROOT / history()[-1]["digest"]).read_text(encoding="utf-8"), "the digest gives the reason")


def test_unread_papers_named() -> None:
    w = make_wiki()
    end = go(w, Stand(list("abcdef"), out=("f",), unread={"b": "answer", "c": "text", "d": "review", "e": "second"}))
    notes = ["b: not read: no reader answered", "c: not read: no text (no open copy)",
             "d: not read: Full text: in scope, and a review, so not read into the wiki", "e: not read: its second reading is open"]
    check(end["keys"] == ["a"] and end["notes"] == notes, f"each paper that is neither read nor excluded is noted with its reason {end['notes'] if end['notes'] != notes else ''}")
    text = (ROOT / history()[-1]["digest"]).read_text(encoding="utf-8")
    check(all(f"- {n}\n" in text for n in notes), "and the digest names them")
    w = make_wiki()
    end = go(w, Stand(["a", "b"], unread={"a": "answer", "b": "answer"}, capped=True))
    notes = [f"{k}: not read: no reader answered (the week's cap was reached)" for k in "ab"]
    check(end["state"] == "done" and end["notes"] == notes and all(n in (ROOT / history()[-1]["digest"]).read_text(encoding="utf-8") for n in notes),
          "with no answer at all, the digest names every paper, and the cap")


def test_no_money() -> None:
    w = make_wiki()
    spend(98)
    s = Stand(["a"])
    end = go(w, s)
    check(s.calls == [] and end["state"] == "stopped" and end["why"] == "$2 left this week", "no command, stopped, and what is left")
    check(history()[-1]["state"] == "stopped" and history()[-1]["stopped_on"] == "$2 left this week", "and is recorded")


def test_paused_by_the_plan() -> None:
    w = make_wiki()
    s = Stand(["a"])
    flow = s.flow
    s.flow = lambda name, args, usd: (flow(name, args, usd)[0], {"capped": False, "paused": {"type": "seven_day"}})
    end = go(w, s)
    check(end["state"] == "stopped" and end["why"] == "the plan's limit" and end["done"] == ["select", "fetch"], "a workflow paused at the plan's limit stops the run, its stage not done")


def test_not_ready() -> None:
    from litwik import harness, pages
    w = make_wiki()
    s, real = Stand(["a"]), harness.harness_for

    def refuse(wiki):
        raise harness.NotReady("Claude is not signed in.")
    harness.harness_for = refuse
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            end = pages.run(w, s.tool)
    finally:
        harness.harness_for = real
    check(s.calls == [] and end["state"] == "failed" and end["why"] == "Claude is not signed in." and history()[-1]["state"] == "failed",
          "a wiki builder that cannot work fails the run before anything is picked")


DRIVER = '''
import asyncio, sys, time
from pathlib import Path
from litwik import flows, harness, pages
where, waits = Path(sys.argv[1]), sys.argv[2]
harness.harness_for = lambda wiki: None
nested = "import signal, time; signal.signal(signal.SIGTERM, lambda *a: (time.sleep(0.5), exit())); print(flush=True); time.sleep(600)"
child = f"""import os, subprocess, sys, time
from pathlib import Path
worker = subprocess.Popen([sys.executable, '-c', {nested!r}], stdout=subprocess.PIPE)
worker.stdout.readline()
Path(sys.argv[1]).write_text(f'{{os.getpid()}} {{worker.pid}}')
time.sleep(600)"""
pages._command = lambda wiki, argv: [sys.executable, "-c", child, str(where)] if waits == "tool" else [sys.executable, "-c", "pass"]
async def run_flow(*args, **more):
    where.write_text("0")
    try:
        await asyncio.sleep(600)
    finally:
        where.write_text("cancelled")
flows.run_flow = run_flow
sys.exit(pages.main(["run"]))
'''


def test_stopped_by_signal() -> None:
    if os.name == "nt":
        print("  skipped on Windows: Stop ends the process at once there, and the state stays running")
        return
    from litwik import pages
    for waits in ("tool", "flow"):
        w, seen = make_wiki(), T / f"seen-{waits}"
        index("a")
        if waits == "flow":  # a run to go on with, whose next stage starts a workflow
            put(KB / "pages" / "state.json", {"batch": 1, "state": "failed", "done": ["select", "fetch", "scope", "index"], "keys": ["a"]})
            put(KB / "claims" / "args.json", {"papers": [{"citekey": "a"}]})
        process = subprocess.Popen([sys.executable, "-c", DRIVER, str(seen), waits], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        until = time.time() + 60
        while time.time() < until and process.poll() is None and not (seen.is_file() and seen.read_text()):
            time.sleep(0.05)
        process.send_signal(signal.SIGTERM)
        try:
            out = process.communicate(timeout=30)[0]
        except subprocess.TimeoutExpired:
            process.kill()
            out = "did not exit\n" + process.communicate()[0]
        end = pages.state(w) or {}
        check(process.returncode == 0 and end.get("state") == "stopped" and end.get("why") == "stopped", f"SIGTERM while a {waits} is at work: exits 0, stopped {'' if process.returncode == 0 else out[-600:]}")
        check(len(history()) == 1 and history()[0]["state"] == "stopped", "the history has the run")
        if waits == "tool":
            alive = []
            for pid in map(int, seen.read_text().split()):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, 0)
                    alive.append(pid)
            check(len(seen.read_text().split()) == 2 and not alive, "the tool at work was ended with it, and the process that tool had started")
            for pid in alive:
                os.kill(pid, signal.SIGKILL)
        else:
            check(seen.read_text() == "cancelled" and end.get("done") == ["select", "fetch", "scope", "index"], "the workflow was cancelled, its stage not done")


def candidates(*rows: tuple) -> None:
    """The knowledge base with these candidates: (id, year, the day it was added)."""
    from litwik import build, claims, common
    with contextlib.closing(common.connect(KB / "kb.sqlite")) as conn:
        conn.executescript(build.SCHEMA)
        build.migrate_papers(conn)
        conn.executescript(common.CANDIDATES_DDL)
        common.migrate_candidates(conn)
        claims.migrate(conn)
        conn.executemany("INSERT INTO candidates (openalex, title, year, added, pmcid, type, decision, paper_kind, found_via, cited_by) "
                         "VALUES (?, 'Title of ' || ?1, ?, ?, substr(?1, 2), 'article', 'include', 'primary', '', 5)", rows)
        conn.commit()


def files() -> dict[str, tuple]:
    return {str(p): (p.stat().st_mtime_ns, p.read_bytes()) for folder in (ROOT, KB) for p in folder.rglob("*") if p.is_file()}


def six_papers():
    """A wiki with one requested paper, two new ones and three of the backlog; four sources carry a tag without a page."""
    w, year = make_wiki(), dt.date.today().year
    candidates(("W1", 2010, "2020-01-01"), ("W2", 2011, "2020-01-01"), ("W3", 2012, "2020-01-01"), ("W4", 2013, "2020-01-01"),
               ("W5", year, "2020-03-01"), ("W6", year, "2020-03-01"))
    put(KB / "runs" / "queue.jsonl", json.dumps({"op": "add", "openalex": "W1", "when": "2020-03-01"}) + "\n")
    with contextlib.closing(sqlite3.connect(KB / "kb.sqlite")) as conn, conn:
        for i in range(4):
            put(ROOT / "wiki" / "sources" / f"s{i}.md", f"---\ntype: source\ncitekey: s{i}\ntags: [state/nap]\n---\n")
            conn.executemany("INSERT INTO general_findings (citekey, gid, verified_evidence, verified_support) VALUES (?, ?, 1, 1)", [(f"s{i}", f"G{n}") for n in range(3)])
    return w


def test_ahead() -> None:
    from litwik import pages
    w = six_papers()
    before = files()
    done = subprocess.run([sys.executable, "-m", "litwik", "--wiki", str(w.config_path), "pages", "ahead", "--json", "--n", "4"],
                          capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120)
    got = json.loads(done.stdout) if done.returncode == 0 else {}
    check(done.returncode == 0 and [p["source"] for p in got["papers"]] == ["queue", "new", "new", "priority"] and got["total"] == 6,
          f"the first 4 of 6: one requested, two new, one of the backlog {done.stderr[-300:]}")
    check(got.get("papers", [{}])[0] == {"openalex": "W1", "title": "Title of W1", "year": 2010, "source": "queue"}, "each with its id, title, year and source")
    check(got.get("suggested") == [{"tag": "state/nap", "findings": 12, "papers": 4}], f"and the suggested topic page ({got.get('suggested')})")
    check(files() == before, "no file of the wiki changed")
    check(pages.ahead(w, 4) == got and len(pages.ahead(w)["papers"]) == 6, "pages.ahead gives the same, 8 papers when no number is given")
    refused = [subprocess.run([sys.executable, "-m", "litwik", "--wiki", str(w.config_path), "pages", "ahead", "--json", "--n", n], capture_output=True, timeout=120).returncode
               for n in ("0", "51", "x")]
    check(refused == [2, 2, 2], "a number outside 1 to 50 is refused")
    (KB / "kb.sqlite").unlink()
    before = files()
    check(pages.ahead(w) == {"papers": [], "total": 0, "suggested": []} and files() == before, "a wiki without a database: the empty answer, and none is made")
    with contextlib.closing(sqlite3.connect(KB / "kb.sqlite")) as conn, conn:
        conn.execute("CREATE TABLE candidates (openalex TEXT PRIMARY KEY, title TEXT, year INTEGER, pmcid TEXT, decision TEXT)")
        conn.execute("INSERT INTO candidates VALUES ('W9', 'Old', 2001, '9', 'include')")
    before = files()
    check(pages.ahead(w) == {"papers": [{"openalex": "W9", "title": "Old", "year": 2001, "source": "priority"}], "total": 1, "suggested": []} and files() == before,
          "one not yet migrated gives what it can, and stays as it is")


def test_ahead_kept() -> None:
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from litwik import config, pages, runs
    w, real, asked = six_papers(), subprocess.run, []

    def counted(command, *args, **more):
        asked.append(command)
        return real(command, *args, **more)
    pages.subprocess.run = counted
    try:
        wikis = {"pagestest": w}
        client = TestClient(Starlette(routes=runs.routes(wikis)))

        def get() -> dict:
            answer = client.get("/api/wikis/pagestest/runs/ahead")
            return answer.json() if answer.status_code == 200 else {"status": answer.status_code}
        first = get()
        check(first["total"] == 6 and get() == first and len(asked) == 1, f"two requests, {len(asked)} process")
        client.post("/api/wikis/pagestest/runs/queue/skip", json={"id": "W5"})
        after = get()
        check(len(asked) == 2 and after["total"] == 5 and "W5" not in [p["openalex"] for p in after["papers"]], f"a skip shows at once, by a second process ({len(asked)})")
        touched = {"the database": KB / "kb.sqlite", "queue-state.json": KB / "runs" / "queue-state.json", "the scope file": ROOT / "config" / "scope.json",
                   "the facet tags": ROOT / "discovery" / "facet-tags.jsonl", "the held papers": KB / "ingest" / "held.jsonl", "a page": topic_page("sleep")}
        pages.subprocess.run = lambda command, *a, **k: asked.append(command) or subprocess.CompletedProcess(command, 0, json.dumps(first), "")
        for path in touched.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            n = len(asked)
            with path.open("a", encoding="utf-8"):
                pass
            os.utime(path, ns=(1, path.stat().st_mtime_ns + 1_000_000))
            get(), get()
            check(len(asked) == n + 1, f"asked again, once, after a change of {path.name}")
        n, now = len(asked), runs._now
        runs._now = lambda: now() + dt.timedelta(days=1)
        get(), get()
        runs._now = now
        check(len(asked) == n + 1, "and on another day")
        for what, code, out, problem in (("a failing command", 1, "working\nno room\n\n", "no room"), ("output that is no answer", 0, "[]\n", "[]")):
            pages.subprocess.run = lambda command, *a, **k: asked.append(command) or subprocess.CompletedProcess(command, code, out, "")
            os.utime(KB / "kb.sqlite", ns=(1, time.time_ns()))
            n, bad = len(asked), get()
            check(bad == {"papers": [], "total": 0, "suggested": [], "problem": problem}, f"{what}: 200 with its last line ({bad})")
            get()
            check(len(asked) == n + 2, "and the next request asks again")
        (ROOT / "wiki.toml").write_text((ROOT / "wiki.toml").read_text(encoding="utf-8").replace("wiki = true", "wiki = false"), encoding="utf-8")
        wikis["pagestest"], n = config.load(ROOT / "wiki.toml"), len(asked)
        check(get() == {"papers": [], "total": 0, "suggested": []} and len(asked) == n, "a wiki that builds no pages: the empty answer, without a process")
        check(client.get("/api/wikis/nowhere/runs/ahead").status_code == 404, "a wiki not served is not found")
    finally:
        pages.subprocess.run = real


def test_pages_stage() -> None:
    from litwik import jobs, pages, updates
    w, s = make_wiki(cap=52), Stand(["a"], {"sleep": ["a"]})
    held: list[str] = []

    def seen(work):
        def call(*args):
            now = read(KB / "pages" / "state.json").get("stage")
            if now not in held[-1:]:
                held.append(now)
            return work(*args)
        return call
    with contextlib.redirect_stdout(io.StringIO()):
        end = pages.run(w, seen(s.tool), seen(s.flow))
    check(end["state"] == "done" and held == ["Choosing papers", "Reading", "Writing pages", "Checking"], f"the state file holds each part in its turn ({held})")
    check(list(pages.STAGE_NAMES) == list(pages.STAGES), "every stage has its name")

    tools = T / "stage-tools"
    tools.mkdir()
    put(tools / "waits_here.py", "import time\ntime.sleep(60)\n")
    path, step, js = os.environ["PYTHONPATH"], jobs.STEP["pages"], jobs.Jobs()
    os.environ["PYTHONPATH"] = os.pathsep.join([str(tools), path])
    jobs.STEP["pages"] = step | {"module": "waits_here", "argv": []}

    def shown() -> tuple[str, str]:
        own = updates.schedule(w, jobs=js, name="other-name")["pages"]
        return own["job"], own["stage"]
    try:
        check(shown() == ("", ""), "no job at work: neither a job nor a stage")
        job = js.start("other-name", w, "pages", confirmed=True)["id"]
        check(shown() == (job, ""), "a job started by hand is named; the state of the run before it gives no stage")
        put(KB / "pages" / "state.json", {"state": "running", "started": (dt.datetime.now().astimezone() + dt.timedelta(seconds=1)).isoformat(), "stage": "Reading"})
        check(shown() == (job, "Reading"), "its own state gives the stage")
        js.stop(job)
        check(shown() == ("", ""), "ended: neither, whatever the state file says")
    finally:
        js.stop_all()
        jobs.STEP["pages"] = step
        os.environ["PYTHONPATH"] = path


for test in (test_estimate_and_fit, test_whole_run, test_real_commands_exist, test_cap_leaves_rest, test_groups_under_the_cap,
             test_not_started, test_refused_paper, test_number_taken, test_gone_entries, test_scope_goes_on, test_page_refused_before_import,
             test_history_counts_the_run, test_links_and_lint, test_unreadable_input, test_no_text_twice, test_page_left_out, test_unfixed_review,
             test_pages_past_the_room, test_second_run_refused, test_unreadable_state, test_quick_starts, test_goes_on, test_good_pages_first, test_out_of_scope_batch, test_unread_papers_named, test_no_money, test_paused_by_the_plan,
             test_not_ready, test_stopped_by_signal, test_ahead, test_ahead_kept, test_pages_stage):
    print(f"\n== {test.__name__}")
    try:
        test()
    except Exception as exc:  # noqa: BLE001 - one broken test does not hide the others
        import traceback
        traceback.print_exc()
        check(False, f"{test.__name__} ran to its end ({type(exc).__name__}: {exc})")

shutil.rmtree(T, ignore_errors=True)
failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED:", m)
sys.exit(1 if failed else 0)
