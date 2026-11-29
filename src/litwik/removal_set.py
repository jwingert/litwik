"""Take a set of ingested papers out of the wiki together, each page edited once (a wiki's CLAUDE.md, section 6).

`litwik.removal` takes out one paper and edits every page that cites it. When many papers leave for one reason (the AC
wiki, 2026-11-24: 75 papers out of focus, cited on the same pages up to 27 times over), the pages are edited once for
all of them instead. The order is removal.py's, and so are its functions: everything that rests on the papers leaves
first, and their records are excluded last, so that a run which stops half way leaves works that are still included
and visibly incomplete.
  1 pages   the pages that cite any of them, edited without them and checked, replace the wiki's
  2 links   their topic memberships and finding links (either side) are dropped, and the evidence tables compiled
  3 rows    their claims, general findings and index rows are dropped (build.py), paper by paper
  4 source  their source pages are archived, and their rows leave wiki/pdf-checklist.md
  5 finish  the hubs, index.md and the search index follow, and every place a trace could be left is looked at
The candidates table and raw/ are never touched.

Usage, from inside the wiki (or with --wiki <name or path> before the command):
  python -m litwik.removal_set plan <name> (--out-of-focus [--within FILE] | --keys FILE) --reason TEXT
        (--within: only those papers out of focus that the file lists, as the human approved them; the others wait)
        the set (with --out-of-focus: the wiki's papers that ties.judge puts out of focus), the pages that cite any
        of them, and per page the places and the evidence rows that go; the pages that lose nearly all their rows
  python -m litwik.removal_set check <name> [--pages P ...]     the edited pages: without the papers, nothing else lost
  python -m litwik.removal_set apply <name> [--dry-run] [--force]   archive everything, then steps 1-5
  python -m litwik.removal_set undo <name> [--dry-run] [--force | --keep-changed] [--no-build]   put it all back
  python -m litwik.removal_set status [<name> ...]

Sequence: `plan`; the workflow workflows/remove-papers-by-page.js with <kb dir>/removal/sets/<name>/args.json (per page
an editor, a blind checker and one revision); `check`; `apply`, with the human's OK; then the exclusions, which `apply`
writes as ONE decisions file for `litwik discover import`.

Files, under <kb dir>/removal/sets/<name>/ (nothing else is written before `apply`):
  plan.json, args.json   the plan, and the workflow's arguments
  in/<page>.md, .json    each page as it was planned, and what on it cites the papers
  out/<page>.md          the page without them, written by an editor agent
  review/<page>.json     the blind checker's verdict. `apply` needs {"approve": true} for every edited page, in a file
                         that is not older than the page: a page without one is refused, as a disapproved one is
  diff/<page>.txt        what changed, sentence by sentence (written by `check`)
  <stamp>/               one per apply: files/ (every file it changes, as it was), new/ (the pages it writes), rows.json
                         (every database row it deletes, by paper), manifest.json, progress.json, decision-exclude.jsonl

A run that stops goes on where it stopped when `apply` is run again. `undo` restores the pages, the source pages, the
checklist rows and the rows from the latest archive; the index rows (passages, references, embeddings) are made again
from raw/ by `litwik build <citekey>`, which `undo` runs for each paper. A plan goes stale when a page, a source page
or a row it rests on changes, or when a paper of an --out-of-focus set is in focus again: `apply` then refuses, and
`plan` is run again (an edited page whose own text and leaving papers did not change is kept).
"""
from __future__ import annotations

import argparse
import collections
import difflib
import functools
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

if __name__ == "__main__" and sys.argv[1:2] == ["--wiki"] and len(sys.argv) > 2:
    os.environ["LITWIK_WIKI"] = sys.argv[2]  # before common is imported: it reads the wiki then
    del sys.argv[1:3]

from . import build, paperindex, ties, topics  # noqa: E402
from . import removal as R  # noqa: E402
from .common import DB_PATH, KB_DIR, SOURCES, VAULT, WIKI, short_cite  # noqa: E402

WORK = R.WORK / "sets"
NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
NEARLY = 0.5  # a page that loses this share of its evidence rows is named: whether it is retired is the human's to say
STEPS = ("pages", "links", "rows", "source", "finish")
WHAT = {"pages": "the pages that cite them, edited, replace the wiki's", "links": "their topic memberships and finding links are dropped, the evidence tables compiled",
        "rows": "their claims, general findings and index rows are dropped", "source": "their source pages are archived, their PDF-checklist rows removed",
        "finish": "hubs, index.md and search brought up to date, and what is left looked at"}
count, short, rel, sha, now, load = R.count, R.short, R.rel, R.sha, R.now, R.load


def some(names, n: int = 8) -> str:
    names = sorted(names)
    return ", ".join(names[:n]) + (f" and {len(names) - n} more" if len(names) > n else "")


# ------------------------------------------------------------------------------------------------------- several papers
class Several:
    """Finds any of several papers in a text, as removal.Finder finds one."""

    target = staticmethod(R.Finder.target)

    def __init__(self, finders: list[R.Finder]):
        self.finders, self.seen = finders, {}

    def who(self, text: str) -> dict[str, set[str]]:
        """The papers a text holds, each with how (link, figure, citekey, name)."""
        if text not in self.seen:  # (a check asks about each line many times over)
            self.seen[text] = {f.citekey: how for f in self.finders if (how := f.hits(text))}
        return self.seen[text]

    def hits(self, text: str) -> set[str]:
        return set().union(*self.who(text).values())

    def by_surname(self, text: str) -> bool:
        return any(f.by_surname(text) for f in self.finders)

    def within(self, text: str) -> Several:
        """The same, for the papers that this text can hold at all."""
        return Several([f for f in self.finders if f.citekey in text or (f.name and f.name.search(text))])


def finder(naming: dict[str, dict]) -> Several:
    sources = R.source_names()
    return Several([R.Finder(k, sources, naming[k]) for k in sorted(naming)])


def evidence_rows(page: R.Page, keys: set[str]) -> tuple[int, int]:
    """A topic page's evidence table: how many of its rows are these papers', and how many rows it has."""
    going = total = 0
    for name, text in page.regions:
        for line in text.split("\n") if name == "findings" else []:
            m = R.LINK.search(line) if line.lstrip().startswith("|") else None
            if m:  # (a row begins with the link to its paper; the heading row has none)
                total += 1
                going += R.Finder.target(m.group(2)) in keys
    return going, total


def survey(keys: list[str]) -> dict:
    """Where the wiki names the papers, as removal.survey says it for one: `pages` to edit (topic pages that cite or name
    any of them, other pages that link to one), pages that list some in `sources` alone, pages whose `generated` regions
    hold some, other pages where one is only `named`, and each topic page's `evidence` rows that go."""
    leaving = set(keys)
    files = {p.stem: p for p in sorted(topics.WIKI_DIR.rglob("*.md"))}
    files.setdefault("index", topics.INDEX)
    files = {n: p for n, p in files.items() if p.is_file() and n not in leaving and p != R.CHECKLIST}
    data = {n: p.read_bytes() for n, p in files.items()}
    raw = {n: b.decode("utf-8").replace("\r\n", "\n") for n, b in data.items()}
    for k in keys:
        raw[k] = (SOURCES / f"{k}.md").read_bytes().decode("utf-8").replace("\r\n", "\n")
    sources, known = R.source_names(), R.names_known(raw)
    naming = {k: R.names_of(k, raw, known) for k in keys}
    everyone = finder(naming)
    out: dict = {"naming": naming, "pages": [], "sources_only": [], "generated": {}, "named": [], "evidence": {}}
    for name, path in files.items():
        find = everyone.within(raw[name])
        if not find.finders:
            continue
        page = R.Page(data[name])
        kind = "topic" if page.fm.get("type") in topics.TOPIC_TYPES else "other"
        boxes, pieces, found = R.callouts(page), R.units(page), []
        for u in pieces:
            who = find.who(u["text"])
            if who:
                box = next((c["what"] for c in boxes if c["line"] <= u["line"] <= c["end"]), None)
                found.append({"line": u["line"], "section": page.section(u["at"]), "kind": u["kind"], "papers": sorted(who),
                              "how": sorted(set().union(*who.values())), "text": u["text"],
                              "others": [k for k in topics.cited(u["text"], sources) if k not in leaving]} | ({"callout": box} if box else {}))
        listed = [k for k in R.items(page.fm.get("sources", "")) if k in leaving]
        entry = {"page": name, "path": rel(path), "type": page.fm.get("type", "") or name, "kind": kind, "signature": page.signature,
                 "human_reviewed": page.reviewed, "in_sources": listed}
        # on a page of claims a paper's name goes too; on another page only links break when the source page goes
        cites = {"link", "figure", "citekey", "name"} if page.fm.get("type") in R.CLAIM_TYPES else {"link", "figure"}
        if any(set(f["how"]) & cites for f in found):
            entry["mentions"] = found
            entry["papers"] = {k: sum(k in f["papers"] for f in found) for k in sorted({k for f in found for k in f["papers"]})}
            entry["by_surname"] = [{"line": u["line"], "text": u["text"]} for u in pieces if not find.hits(u["text"]) and find.by_surname(u["text"])]
            entry["beside"] = [{"line": u["line"], "text": u["text"]} for u in R.uncited_beside(page, find)]
            entry["callouts"] = [c | {"papers": sorted(find.who(c["text"]))} for c in boxes if find.hits(c["text"])]
            entry["counts"] = {k: sum(f["kind"] == k for f in found) for k in ("sentence", "row", "callout", "heading", "code")}
            entry["words"] = len(page.doc.prose().split())
            out["pages"].append(entry)
        else:
            if listed:
                out["sources_only"].append(entry)
            if path == topics.INDEX:  # a line that is a page's own summary follows that page (regenerate)
                found = [f for f in found if not R.own_summary(f["text"], files)]
            if found:
                out["named"].append({"page": name, "lines": [f["line"] for f in found]})
        held = [n for n, text in page.regions if find.hits(text) & {"link", "figure", "citekey"}]
        if held:
            out["generated"][name] = held
        if kind == "topic":
            going, total = evidence_rows(page, leaving)
            if going:
                out["evidence"][name] = {"going": going, "total": total}
    out["pages"].sort(key=lambda e: (e["kind"] != "topic", e["page"]))
    return out


# ------------------------------------------------------------------------------------------------------------- the set
def keys_from(path: Path) -> dict[str, dict]:
    """The citekeys a file lists: one to a line, or JSON (a list of citekeys, or of objects with a "citekey", also under
    "remove", as the files of approved removals have them)."""
    text = path.read_text(encoding="utf-8-sig")
    try:
        value = json.loads(text)
    except ValueError:
        value = [line.split("#", 1)[0].strip() for line in text.splitlines()]
    if isinstance(value, dict):
        value = value.get("remove", value.get("keys", []))
    keys = [x["citekey"] if isinstance(x, dict) else str(x) for x in value]
    return {k: {} for k in keys if k}


def out_of_focus(conn) -> dict[str, dict]:
    """The wiki's papers that are out of focus (ties.py), each with its citation ties to core works."""
    cfg = ties.settings()
    if not cfg:
        raise R.Stopped("the wiki's scope file has no \"focus\", so no paper is out of focus")
    pages = R.source_names()
    return {x["citekey"]: {"ties": x["ties"], "needed": cfg["ties"]} for x in ties.judge(conn, cfg).values()
            if not x["focus"] and (x["citekey"] or "") in pages}


def read_plan(name: str) -> dict | None:
    path = WORK / name / "plan.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def review_of(name: str, page: str) -> bool | None:
    """The blind checker's verdict on an edited page as it stands: True, False, or None when there is none."""
    review, edited = WORK / name / "review" / f"{page}.json", WORK / name / "out" / f"{page}.md"
    if not (review.is_file() and edited.is_file() and review.stat().st_mtime >= edited.stat().st_mtime):
        return None
    try:
        verdict = json.loads(review.read_text(encoding="utf-8-sig"))
    except ValueError:
        return None
    return verdict.get("approve") if isinstance(verdict, dict) and isinstance(verdict.get("approve"), bool) else None


def command() -> str:
    """This tool as a command line that works in Bash and PowerShell, from any folder."""
    python = Path(sys.executable).as_posix()
    quoted = f'"{python}"' if " " in python else python
    return f'{quoted} -X utf8 -m litwik.removal_set --wiki "{WIKI.config_path.as_posix()}"'


def cmd_plan(name: str, reason: str = "", focus: bool = False, keys_file: str = "", nearly: float = NEARLY, within: str = "") -> int:
    if not DB_PATH.is_file():
        print(f"{name}: no database at {DB_PATH}")
        return 1
    half = unfinished(name)
    if half:
        print(f"{name}: a removal is under way (stopped after {half.last()}, {half.folder}). Run apply again to go on, or undo it, before planning again.")
        return 1
    old = read_plan(name) or {}
    conn = R.read_only()
    if within and not focus:
        print(f"{name}: --within goes with --out-of-focus (a --keys file is a list of its own)")
        conn.close()
        return 1
    try:
        wanted = out_of_focus(conn) if focus else keys_from(Path(keys_file))
        allowed = keys_from(Path(within)) if within else None
    except (R.Stopped, OSError) as exc:
        print(f"{name}: {exc}")
        conn.close()
        return 1
    # --within: the human approved a list; a paper out of focus that it does not hold waits for them, and one it holds
    # that is no longer out of focus (or no longer in the wiki) stays out of the set
    waiting = sorted(k for k in wanted if allowed is not None and k not in allowed)
    not_out = sorted(k for k in allowed if k not in wanted) if allowed is not None else []
    if allowed is not None:
        wanted = {k: v for k, v in wanted.items() if k in allowed}
    have = R.source_names()
    keys, absent = sorted(k for k in wanted if k in have), sorted(k for k in wanted if k not in have)
    busy = [k for k in keys if R.unfinished(k)]
    if busy or not keys:
        print(f"{name}: " + (f"a removal of its own is under way for {some(busy)} (litwik.removal status): finish or undo it first" if busy
                             else "none of these papers has a source page; nothing to take out"))
        conn.close()
        return 1
    root, reason = WORK / name, reason or old.get("reason", "")
    s = survey(keys)
    text = load(R.CHECKLIST).text if R.CHECKLIST.is_file() else ""
    papers, rows = {}, {}
    for k in keys:
        rows[k] = R.rows_of(conn, k)
        page, source = load(SOURCES / f"{k}.md"), SOURCES / f"{k}.md"
        _, listed, linked = R.checklist_without(text, k)
        papers[k] = {"title": page.fm.get("title", "").strip('"'), "cite": short_cite(page.fm.get("authors", ""), page.fm.get("year", "")),
                     "doi": page.fm.get("doi", ""), "human_reviewed": page.reviewed, "naming": s["naming"][k], "record": R.record_of(conn, k),
                     "source": {"path": rel(source), "sha": sha(source.read_bytes())},
                     "rows": {t: len(r) for t, r in rows[k].items()} | {"embeddings": R.vectors(conn, [r["id"] for r in rows[k].get("passages", [])])},
                     "digests": {t: R.digest(rows[k].get(t, [])) for t in R.CONTENT}, "checklist": {"rows": listed, "lines": [a for a, _ in linked]},
                     "gold": R.gold_items(k)} | wanted[k]
    conn.close()
    tables = sorted({r["page"] for k in keys for r in rows[k].get("topic_members", [])} | {n for n, held in s["generated"].items() if "findings" in held})
    emptied = sorted((n for n, e in s["evidence"].items() if e["total"] and e["going"] >= nearly * e["total"]),
                     key=lambda n: -s["evidence"][n]["going"] / s["evidence"][n]["total"])
    plan = {"name": name, "made": now(), "reason": reason, "chosen": "out-of-focus" if focus else f"keys in {keys_file}", "keys": keys, "absent": absent,
            "papers": papers, "pages": s["pages"], "sources_only": s["sources_only"], "tables": tables, "generated": s["generated"], "named": s["named"],
            "evidence": s["evidence"], "nearly_emptied": emptied, "nearly": nearly, "within": within or None, "waiting": waiting, "not_out_of_focus": not_out}
    for sub in ("in", "out", "review", "diff"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (R.WORK / "scratch").mkdir(parents=True, exist_ok=True)  # agents' helper scripts, one name prefix per set and page
    # An edited page stays while its own text and its leaving papers are as they were planned; another is set aside.
    entries = {e["page"]: e for e in s["pages"]}
    before = {e["page"]: sorted(e.get("papers", {})) for e in old.get("pages", [])}
    aside, moved = root / "superseded" / time.strftime("%Y%m%d-%H%M%S"), []
    for out in sorted((root / "out").glob("*.md")):
        snap, e = root / "in" / out.name, entries.get(out.stem)
        if e and snap.is_file() and load(snap).signature == e["signature"] and before.get(out.stem) == sorted(e["papers"]):
            continue
        moved.append(out.stem)
        for f in (out, root / "review" / f"{out.stem}.json", root / "diff" / f"{out.stem}.txt"):
            if f.is_file():
                aside.mkdir(parents=True, exist_ok=True)
                os.replace(f, aside / f.name)
    for f in sorted((root / "in").iterdir()):
        if f.stem not in entries:
            f.unlink()
    statements = {(k, r["gid"]): r["statement"] for k in keys for r in rows[k].get("general_findings", [])}
    for e in s["pages"]:
        snap = root / "in" / f"{e['page']}.md"
        if (root / "out" / f"{e['page']}.md").is_file():
            continue  # (an edited page is compared with the copy it was made from)
        shutil.copyfile(VAULT / e["path"], snap)
        doc, ev = load(snap).doc, s["evidence"].get(e["page"], {"going": 0, "total": 0})
        R.write_json(root / "in" / f"{e['page']}.json", {
            "page": e["page"], "type": e["type"], "reason": reason,
            "papers": [{"citekey": k, "cite": papers[k]["cite"], "title": papers[k]["title"], "named_as": papers[k]["naming"]["aliases"], "cited_at": n,
                        "its_findings_on_this_page": [{"gid": r["gid"], "statement": statements.get((k, r["gid"]), ""), "note": r["note"]}
                                                      for r in rows[k].get("topic_members", []) if r["page"] == e["page"]]}
                       for k, n in e["papers"].items()],
            "cited_at": e["mentions"], "uncited_beside_them": e["beside"], "surname_without_a_year_at": e["by_surname"],
            "callouts_that_cite_them": e["callouts"], "in_sources": e["in_sources"],
            "evidence_table_rows": {"of_the_leaving_papers": ev["going"], "in_all": ev["total"]},
            "generated_regions": [{"name": n, "lines": [doc.offset + a + 1, doc.offset + b]} for a, b, n in doc.regions]})
    R.write_json(root / "plan.json", plan)
    todo = [e for e in s["pages"] if review_of(name, e["page"]) is not True]
    args = {"name": name, "reason": reason, "papers": len(keys), "root": root.as_posix(), "scratch": (R.WORK / "scratch").as_posix(), "sources": SOURCES.as_posix(),
            "texts": (KB_DIR / "claims" / "input").as_posix(), "command": command(), "date": time.strftime("%Y-%m-%d"),
            "pages": [{"page": e["page"], "type": e["type"], "kind": e["kind"], "mentions": len(e["mentions"]), "papers": len(e["papers"]),
                       "edited": not check_page(plan, e)["problems"]} for e in todo]}
    R.write_json(root / "args.json", args)
    print_plan(plan)
    if absent:
        print(f"  not in the wiki (no source page), so not in the set: {some(absent, 20)}")
    if waiting:
        print(f"  out of focus but not in {within}, so not in the set (they wait for the human): {some(waiting, 20)}")
    if not_out:
        print(f"  in {within} but not out of focus now, or not in the wiki, so not in the set: {some(not_out, 20)}")
    if moved:
        print(f"  set aside, because the page or its leaving papers changed since it was edited: {', '.join(moved)} (in {aside})")
    for what, which in (("edited and approved already", set(entries) - {x["page"] for x in args["pages"]}),
                        ("edited already, to be checked by a blind agent", {x["page"] for x in args["pages"] if x["edited"]})):
        if which:
            print(f"  {what}: {', '.join(sorted(which))}")
    print(f"wrote {root / 'plan.json'}" + (f"; the remove-papers-by-page workflow's args are in {root / 'args.json'} (add \"only\": [\"<page>\", ...] to run "
                                            "it on some pages)" if todo else ""))
    print("Next: the workflow, then check, then apply." if todo else "Next: check, then apply." if s["pages"] else "No page has to be edited. Next: apply.")
    return 0


def totals(plan: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for p in plan["papers"].values():
        for t, n in p["rows"].items():
            out[t] = out.get(t, 0) + n
    return out


def print_plan(plan: dict) -> None:
    papers, n = plan["papers"], totals(plan)
    print(f"{plan['name']}: {count(len(papers), 'paper')} ({plan['chosen']}). Reason: {plan['reason'] or '(none given)'}")
    for k, p in papers.items():
        ties_ = f", {p['ties']} ties" if "ties" in p else ""
        print(f"    {k} ({p['cite']}{ties_}){' human-reviewed' if p['human_reviewed'] else ''}{'' if p['record'] else ' NO RECORD'}: {short(p['title'], 80)}")
    g = lambda t: n.get(t, 0)  # noqa: E731
    print(f"  rows: {count(g('claims'), 'claim')}, {count(g('general_findings'), 'general finding')}, {count(g('finding_links'), 'finding link')} (one between "
          f"two of them is counted twice), {count(g('topic_members'), 'topic membership')} on {count(len(plan['tables']), 'evidence table')}, "
          f"{count(g('passages'), 'passage')} ({g('embeddings'):,} with an embedding), {count(g('refs_to_it'), 'citation edge')} from other papers")
    words = {"sentence": "sentence", "row": "table row", "callout": "callout sentence", "heading": "heading", "code": "code line"}
    for kind, title in (("topic", "topic pages that cite them"), ("other", "other pages that link to them")):
        mine = [e for e in plan["pages"] if e["kind"] == kind]
        places = sum(len(e["mentions"]) for e in mine)
        print(f"  {title} ({len(mine)}; {count(places, 'place')})" + (", to be edited:" if mine else ""))
        for e in mine:
            parts = [count(e["counts"][k], w) for k, w in words.items() if e["counts"][k]]
            for what in ("Contradiction callout", "open question"):
                k = sum(c["what"] == what for c in e["callouts"])
                parts += [count(k, what)] if k else []
            ev = plan["evidence"].get(e["page"])
            rows = f"; evidence rows {ev['going']} of {ev['total']} go" if ev else ""
            print(f"    {e['page']} ({e['type']}, {e['words']:,} words): {count(len(e['papers']), 'paper')} in {', '.join(parts)}{rows}"
                  f"{'; human-reviewed' if e['human_reviewed'] else ''}")
    only_rows = sorted(set(plan["evidence"]) - {e["page"] for e in plan["pages"]})
    if only_rows:
        print("  pages that lose evidence rows and need no edit: " + "; ".join(f"{p} {plan['evidence'][p]['going']} of {plan['evidence'][p]['total']}" for p in only_rows))
    if plan["nearly_emptied"]:
        print(f"  PAGES THAT LOSE {plan['nearly']:.0%} OR MORE OF THEIR EVIDENCE ROWS (whether such a page is retired is the human's to say): "
              + "; ".join(f"{p} {plan['evidence'][p]['going']} of {plan['evidence'][p]['total']}" for p in plan["nearly_emptied"]))
    if plan["sources_only"]:
        print(f"  listed in `sources` alone (taken out by apply): {', '.join(e['page'] for e in plan['sources_only'])}")
    lists = sorted(name for name, held in plan["generated"].items() if "findings" not in held)
    if lists:
        print(f"  generated lists that hold them (made again by apply): {', '.join(lists)}")
    if plan["named"]:
        print("  named without a link (left as they are; look at them): " + "; ".join(f"{x['page']} L{', L'.join(map(str, x['lines'][:5]))}" for x in plan["named"]))
    listed = sum(len(p["checklist"]["rows"]) for p in papers.values())
    if listed:
        print(f"  {rel(R.CHECKLIST)}: {count(listed, 'row')} to remove")
    gold = sum(p["gold"] for p in papers.values())
    if gold:
        print(f"  the retrieval gold set has {count(gold, 'question')} on them, which will miss once they are gone (litwik eval)")


# ---------------------------------------------------------------------------------------------------------------- check
def lost_citations(before: R.Page, out: R.Page, find: Several, staying: set[str]) -> tuple[list[str], list[str], list[str]]:
    """Citations of staying papers that an edit lost, change by change (as removal.changes lists them). One lost from a
    sentence that names no leaving paper and still stands is a problem: a claim that stays keeps its citations. When such
    a sentence went whole, it is for the checker to judge, as is one lost where a leaving paper was named (the sentence
    went with it, or was reworded): a sentence can rest on a leaving paper without naming it (a comparison with one, a
    "*Wiki note:*" on one, a "This ..." that goes on with its result), and the editor is told to take those out. Returns
    the problems, the sentences that went though they name no leaving paper, and the papers cited less often."""
    a, b = R.units(before), R.units(out)

    def cites(pieces: list[dict]) -> collections.Counter:
        return collections.Counter(k for u in pieces for m in R.LINK.finditer(u["text"]) if not m.group(1) and (k := find.target(m.group(2))) in staying)

    def alike(u: dict, x: dict) -> float:
        return difflib.SequenceMatcher(None, u["key"].split(), x["key"].split(), autojunk=False).ratio()

    problems, went, fewer = [], [], collections.Counter()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [u["key"] for u in a], [u["key"] for u in b], autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        lost = cites(a[i1:i2]) - cites(b[j1:j2])
        for u in a[i1:i2]:
            had = cites([u])
            if not had or find.hits(u["text"]):
                continue
            now_ = max(b[j1:j2], key=lambda x: alike(u, x), default=None)  # the sentence as it reads now, if it is still there
            stands = now_ is not None and alike(u, now_) >= 0.5
            gone = had - (cites([now_]) if stands else collections.Counter())
            if not gone:
                continue
            if stands:
                problems.append(f"L{u['line']} names no leaving paper, and its citation of {', '.join(sorted(gone))} is lost: {short(u['text'])}")
            else:
                went.append(f"L{u['line']} went though it names no leaving paper, with its citation of {', '.join(sorted(gone))} "
                            f"(rightly only if it rested on a leaving paper): {short(u['text'])}")
            lost -= gone
        fewer += lost
    return problems, went, [f"{k} ({n} fewer)" for k, n in sorted(fewer.items())]


def check_page(plan: dict, entry: dict) -> dict:
    """One edited page against the page it was made from: {"page", "problems", "notes", "diff"}. No problems means that the
    papers are gone from it and that nothing else that can be counted is."""
    name, root, leaving = entry["page"], WORK / plan["name"], set(plan["keys"])
    r: dict = {"page": name, "problems": [], "notes": [], "diff": ""}
    bad, note = r["problems"].append, r["notes"].append
    path, snap, edited = VAULT / entry["path"], root / "in" / f"{name}.md", root / "out" / f"{name}.md"
    if not path.is_file() or not snap.is_file():
        bad("the page (or its copy under in/) is gone: run plan again")
        return r
    if not R.signature(path) == load(snap).signature == entry["signature"]:
        bad("the page changed since the plan: run plan again")
    if not edited.is_file():
        bad(f"no out/{name}.md, and the page still {'cites' if entry['kind'] == 'topic' else 'links to'} leaving papers")
        return r
    try:
        out = load(edited)
    except UnicodeDecodeError as exc:
        bad(f"out/{name}.md is not UTF-8 text ({exc.reason})")
        return r
    before = load(snap)
    find = finder({k: p["naming"] for k, p in plan["papers"].items()}).within(before.text + "\n" + out.text)
    left = find.who(out.doc.prose())
    R.compare(r, before, out, find, leaving, entry["type"] in R.CLAIM_TYPES)
    if left and r["problems"]:
        note(f"leaving papers still on the edited page: {some(left, 12)}")
    # no other citation lost, except in the sentences that named a leaving paper (they went, or were reworded) and in those
    # that went whole, which the checker judges
    lost, went, fewer = lost_citations(before, out, find, R.source_names() - leaving)
    r["problems"] += lost
    for x in went:
        note(x)
    if fewer:
        note(f"cited less often, where a leaving paper was named (went with it, or stands without it?): {some(fewer, 30)}")
    return r


def check_all(plan: dict, only: list[str] | None = None, write: bool = True) -> list[dict]:
    """Every edited page checked; with write, what changed on each goes to diff/<page>.txt."""
    out = [check_page(plan, e) for e in plan["pages"] if not only or e["page"] in only]
    for r in out:
        if write and r["diff"]:
            path = WORK / plan["name"] / "diff" / f"{r['page']}.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(r["diff"], encoding="utf-8", newline="\n")
    return out


def rows_changed(plan: dict, conn) -> list[str]:
    changed = sorted(k for k, p in plan["papers"].items() if any(R.digest(R.rows_of(conn, k).get(t, [])) != p["digests"].get(t) for t in R.CONTENT))
    return [f"rows changed since the plan for {some(changed)}: run plan again"] if changed else []


def cmd_check(name: str, only: list[str] | None = None) -> int:
    plan = read_plan(name)
    unknown = sorted(set(only or []) - {e["page"] for e in plan["pages"]}) if plan else []
    if plan is None or unknown:
        print(f"{name}: " + ("no plan (run plan first)" if plan is None else f"not in the plan: {', '.join(unknown)}"))
        return 1
    results = check_all(plan, only)
    for r in results:
        print(f"{r['page']}: {count(len(r['problems']), 'problem') if r['problems'] else 'passes'}")
        for x in r["problems"]:
            print(f"  - {x}")
        for x in r["notes"]:
            print(f"  note: {x}")
    failed = sum(bool(r["problems"]) for r in results)
    if not only:
        conn = R.read_only()
        stale = rows_changed(plan, conn)
        conn.close()
        for x in stale:
            print(f"- {x}")
        failed += len(stale)
    print(f"check: {count(len(results), 'page')}, {'NOT passed' if failed else 'all pass'}"
          + (f"; what changed on each is in {WORK / name / 'diff'} (lines as on the page before, unless said otherwise)" if results else ""))
    said = "" if only else R.blind_checks(plan, WORK / name, lambda page: review_of(name, page), lambda names: some(names, 40))
    if said:
        print(said)
    return 1 if failed else 0


# ----------------------------------------------------------------------------------------------------- a run on the disk
class Run(R.Run):
    """One removal of a set: its archive folder, its manifest and its progress. removal.py's steps that go by the pages
    alone (step_pages, compile_tables, restore_checklist) take it as it is."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        self.progress = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
        self.name, self.keys, self.citekey = self.manifest["name"], self.manifest["keys"], ""

    @functools.cached_property
    def rows(self) -> dict:  # by paper, then by table
        return R.Run.rows.fget(self)

    def passages(self, key: str) -> list[int]:
        return self.progress.get("passage_ids", {}).get(key, self.manifest["passage_ids"][key])

    def one(self, key: str, rows: dict | None = None) -> One:
        return One(self, key, self.rows[key] if rows is None else rows)


class One:
    """One paper of a set's run, as removal.py's functions for a single paper's run read it (restore_rows)."""

    def __init__(self, run: Run, key: str, rows: dict):
        self.citekey, self.folder, self.rows, self.passage_ids = key, run.folder, rows, run.passages(key)
        self.manifest = {"other_findings": run.manifest["other_findings"], "reason": run.manifest["reason"]}


def runs(name: str) -> list[Run]:
    root = WORK / name
    return [Run(p.parent) for p in sorted(root.glob("*/progress.json"))] if root.is_dir() else []


def unfinished(name: str) -> Run | None:
    return next((r for r in reversed(runs(name)) if not r.progress.get("finished") and not r.progress.get("undone")), None)


# ---------------------------------------------------------------------------------------------------------------- apply
def refusals(plan: dict, conn, force: bool) -> list[str]:
    """Why the removal can't be carried out as planned. `force` lets a human-reviewed page, a page the blind checker did
    not approve or never ruled on, an integration not yet published and a work without a record pass; never a failed
    check or a stale plan."""
    name, root, keys, out = plan["name"], WORK / plan["name"], plan["keys"], []
    gone = [k for k in keys if not (SOURCES / f"{k}.md").is_file()]
    if gone:
        return [f"source pages are gone already: {some(gone)}: run plan again"]
    changed = [k for k in keys if sha((SOURCES / f"{k}.md").read_bytes()) != plan["papers"][k]["source"]["sha"]]
    if changed:
        out.append(f"source pages changed since the plan: {some(changed)}: run plan again")
    busy = [k for k in keys if R.unfinished(k)]
    if busy:
        out.append(f"a removal of its own is under way for {some(busy)}: finish or undo it, then plan again")
    if plan["chosen"] == "out-of-focus":
        back = sorted(set(keys) - set(out_of_focus(conn)))
        if back:
            out.append(f"in focus now, so no longer to be taken out: {some(back)}: run plan again")
    s = survey(keys)
    for key, what in (("pages", "cite or link to them"), ("sources_only", "list them in `sources` alone")):
        old, new = ({e["page"]: e["signature"] for e in p[key]} for p in (plan, s))
        if set(old) != set(new):
            out.append(f"the pages that {what} are not the planned ones (now also: {', '.join(sorted(set(new) - set(old))) or 'none'}; no longer: "
                       f"{', '.join(sorted(set(old) - set(new))) or 'none'}): run plan again")
        elif key == "sources_only" and old != new:
            out.append(f"changed since the plan: {', '.join(sorted(p for p in old if old[p] != new[p]))}: run plan again")
    out += rows_changed(plan, conn)
    linked = [e["page"] for e in plan["pages"] if e["kind"] == "other" and not (root / "out" / f"{e['page']}.md").is_file()]
    if linked:
        out.append(f"other wiki pages still link to them, and have no edited version in out/: {some(linked)}")
    for r in check_all(plan, write=False):
        out += [f"{r['page']}: {x}" for x in r["problems"]] if r["page"] not in linked else []
    if force:
        return out
    bare = [k for k in keys if R.record_of(conn, k) is None]
    if bare:
        out.append(f"no candidates row carries the citekey of {some(bare)}, so the exclusion could not be recorded afterwards: litwik status sync first "
                   "(--force goes on without it)")
    seen = [k for k in keys if load(SOURCES / f"{k}.md").reviewed]
    if seen:
        out.append(f"a human has reviewed the source pages of {some(seen)} (human_reviewed: true; --force takes them out all the same)")
    reviewed = [e["page"] for e in plan["pages"] if e["human_reviewed"]]
    if reviewed:
        out.append(f"a human has reviewed pages that would be edited: {', '.join(reviewed)} (--force edits them all the same)")
    out += [f"{e['page']}: the blind checker did not approve the edited page ({root / 'review' / e['page']}.json): fix it and have it checked again "
            "(--force passes over it)" for e in plan["pages"] if review_of(name, e["page"]) is False]
    unseen = R.unchecked(plan, root, lambda page: review_of(name, page))
    if unseen:
        out.append(R.not_checked(some(unseen, 40), root, "remove-papers-by-page"))
    waiting = R.unpublished(sorted({e["page"] for e in plan["pages"] if e["kind"] == "topic"} | set(plan["tables"])))
    if waiting:
        out.append(f"an integration of {', '.join(waiting)} has not been published ({topics.WORK / 'out'}): publish it or set it aside, then plan "
                   "again (--force archives it)")
    return out


def archive(plan: dict, conn) -> Run:
    """Everything the removal will replace or delete, kept as it is, before anything changes."""
    name, keys, date, made = plan["name"], plan["keys"], time.strftime("%Y-%m-%d"), []
    for e in plan["pages"] + plan["sources_only"]:  # (first, so that nothing is kept when a page can't be made)
        current, edited = load(VAULT / e["path"]), e in plan["pages"]
        new = load(WORK / name / "out" / f"{e['page']}.md") if edited else current
        for k in [] if edited else keys:
            new = new.without_source(k)
        made.append((e, edited, R.composed(new, current, date)))
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    folder = WORK / name / stamp
    while folder.exists():
        n += 1
        folder = WORK / name / f"{stamp}-{n}"
    rows, allp, entries = {k: R.rows_of(conn, k) for k in keys}, topics.pages(), []

    def keep(path: Path) -> R.Page:
        dest = folder / "files" / rel(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        return load(dest)

    for e, edited, data in made:
        dest = folder / "new" / e["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        entries.append({"page": e["page"], "path": e["path"], "how": "edited" if edited else "sources", "before": keep(VAULT / e["path"]).signature,
                        "after": R.Page(data).signature, "summary": topics._summary(allp[e["page"]]) if e["kind"] == "topic" else ""})
    touched = {e["page"] for e in entries}
    for page in sorted({n for n in plan["tables"] if n in allp} | {n for n, p in allp.items() if p["type"] == "hub"}):
        if page not in touched:  # (only their generated regions change)
            same = keep(allp[page]["path"]).signature
            entries.append({"page": page, "path": rel(allp[page]["path"]), "how": "hub" if allp[page]["type"] == "hub" else "compiled",
                            "before": same, "after": same, "summary": ""})
    for path in (*(SOURCES / f"{k}.md" for k in keys), R.CHECKLIST, topics.INDEX):
        if path.is_file():
            keep(path)
    others = {(r["citekey_b"], r["gid_b"]) if r["citekey_a"] == k else (r["citekey_a"], r["gid_a"]) for k in keys for r in rows[k].get("finding_links", [])}
    statements = {f"{k} {g}": r[0] for k, g in sorted(others) for r in conn.execute(
        "SELECT statement FROM general_findings WHERE citekey = ? AND gid = ?", (k, g))}
    R.write_json(folder / "rows.json", rows)
    R.write_json(folder / "manifest.json", {
        "name": name, "keys": keys, "reason": plan["reason"], "chosen": plan["chosen"], "wiki": WIKI.name, "papers": plan["papers"], "pages": entries,
        "tables": plan["tables"], "sources": {k: {"path": plan["papers"][k]["source"]["path"], "sha": sha((SOURCES / f"{k}.md").read_bytes())} for k in keys},
        "rows": {k: {t: len(r) for t, r in rows[k].items()} for k in keys},
        "passage_ids": {k: [r["id"] for r in rows[k].get("passages", [])] for k in keys},
        "unapproved": [e["page"] for e in plan["pages"] if review_of(name, e["page"]) is not True],  # (only --force lets one through)
        "index_rows": "made again from raw/ by `litwik build <citekey>` (undo runs it for each paper): passages, references, embeddings, full-text "
                      "entries. rows.json keeps their text for the record; embeddings are not kept",
        "other_findings": statements})
    R.write_json(folder / "progress.json", {"name": name, "steps": {"archive": now()}, "finished": "", "undone": ""})  # last: now it is a run
    return Run(folder)


def still_as_archived(run: Run, conn) -> list[str]:
    """Why a run that stopped can't go on: something it has still to change is neither as it was archived nor as the run
    left it."""
    out = []
    for e in run.edits():
        state = run.state(e)
        if state in ("changed", "gone") and not (VAULT / e["path"] == topics.INDEX and run.done("source")):  # (finish may have begun on index.md)
            out.append(f"{e['path']} {'is gone' if state == 'gone' else 'changed'} since the run was archived")
        elif state == "before" and run.done("pages"):
            out.append(f"{e['path']} is as it was before the run, which had replaced it")
    kept = run.rows
    for k in run.keys:
        source = VAULT / run.manifest["sources"][k]["path"]
        if source.is_file() and sha(source.read_bytes()) != run.manifest["sources"][k]["sha"]:
            out.append(f"{rel(source)} changed since the run was archived")
        rows = R.rows_of(conn, k)
        out += [f"{t} holds rows of {k} that the archive does not" for t in R.CONTENT if R.other_rows(rows.get(t, []), kept[k].get(t, []), R.RECHECKED.get(t, ()))]
    return out


def step_links(run: Run, conn) -> str:
    members = links = 0
    with conn:
        for k in run.keys:
            members += conn.execute("DELETE FROM topic_members WHERE citekey = ?", (k,)).rowcount
            links += conn.execute("DELETE FROM finding_links WHERE citekey_a = ? OR citekey_b = ?", (k, k)).rowcount
    n = R.compile_tables(run, conn)
    # The pages' earlier integration output predates the removal: published again, it would bring the papers back.
    out, names = topics.WORK / "out", {e["page"] for e in run.manifest["pages"] if e["how"] != "hub"}
    for f in sorted(out.iterdir()) if out.is_dir() else []:
        if f.is_file() and f.name.split(".", 1)[0] in names:
            (run.folder / "topics-out").mkdir(exist_ok=True)
            shutil.move(str(f), str(run.folder / "topics-out" / f.name))
    return f"{count(members, 'topic membership')} and {count(links, 'finding link')} dropped; {count(n, 'evidence table')} compiled"


def step_rows(run: Run, conn, stop_at: int = 0) -> str:
    """Paper by paper; each one done is recorded, so a run that stops among them goes on with the next. stop_at (tests):
    stop, as a run that was cut short would, once that many are done."""
    indexed, edges = set(R.INDEX_ROWS) <= R.tables(conn), 0
    done, ids = list(run.progress.get("rows_done", [])), dict(run.progress.get("passage_ids", run.manifest["passage_ids"]))
    for k in run.keys:
        if k in done:
            continue
        if stop_at and len(done) >= stop_at:
            raise KeyboardInterrupt
        if indexed:
            ids[k] = sorted(set(ids.get(k, [])) | {r[0] for r in conn.execute("SELECT id FROM passages WHERE citekey = ?", (k,))})
            run.mark(passage_ids=ids)
            row = conn.execute("SELECT version FROM papers WHERE citekey = ?", (k,)).fetchone()
            edges += conn.execute("UPDATE refs SET target = NULL WHERE target = ? AND citekey != ?", (k, k)).rowcount
            build.remove_paper(conn, k, (row["version"] if row else "") or "published", "taken out of the wiki")  # (commits the edges with it)
        else:  # (nothing has been indexed in this wiki yet)
            with conn:
                build.drop_claims(conn, k)
        done.append(k)
        run.mark(rows_done=done)
    return f"{count(len(done), 'paper')} dropped from the knowledge base; {count(edges, 'citation edge')} from other papers cleared"


def checklist_without(text: str, keys: list[str]) -> tuple[str, list[str], list[list[str]]]:
    """removal.checklist_without for several papers: the text, the rows taken out, and each other line changed, as it was
    and as it is in the end."""
    rows, chain = [], {}
    for k in keys:
        text, gone, unlinked = R.checklist_without(text, k)
        rows += gone
        for a, b in unlinked:
            first = next((x for x, y in chain.items() if y == a), a)
            chain[first] = b
    return text, rows, [[a, b] for a, b in chain.items()]


def step_source(run: Run, conn) -> str:
    n = 0
    for k in run.keys:
        source = VAULT / run.manifest["sources"][k]["path"]
        if source.is_file():
            if sha(source.read_bytes()) != run.manifest["sources"][k]["sha"]:
                raise R.Stopped(f"{rel(source)} changed while the removal ran")
            source.unlink()
            n += 1
    said = f"{count(n, 'source page')} archived"
    if R.CHECKLIST.is_file():
        data = R.CHECKLIST.read_bytes()
        page = R.Page(data)
        text, rows, unlinked = checklist_without(page.text, run.keys)
        if text != page.text:
            run.was(rel(R.CHECKLIST)).write_bytes(data)  # as it is now: others may have changed it since the archive
            new = R.Page(page.encode(text)).with_field("updated", time.strftime("%Y-%m-%d"))
            run.mark(checklist={"rows": rows, "unlinked": unlinked, "sha": sha(new.encode(new.text))})
            R.CHECKLIST.write_bytes(new.encode(new.text))
            said += f"; {count(len(rows), 'row')} out of {rel(R.CHECKLIST)}" + (f", {count(len(unlinked), 'other line')} unlinked" if unlinked else "")
    return said


def changed_pages(run: Run) -> set[str]:
    return {e["page"] for e in run.manifest["pages"] if e["how"] != "hub"} | ({R.CHECKLIST.stem} if run.progress.get("checklist") else set())


def linked_in_search(run: Run, conn) -> set[str]:
    """The other wiki pages whose sections in the wiki's search index link to one of the papers."""
    out: set[str] = set()
    for k in run.keys if "wiki_sections" in R.tables(conn) else []:
        out |= R.linked_in_search(k, conn)
    return out - set(run.keys)


def step_finish(run: Run, conn) -> str:
    R.compile_tables(run, conn)
    R.regenerate(conn, {e["page"]: e["summary"] for e in run.edits() if e["summary"]})
    run.mark(index=sha(topics.INDEX.read_bytes()) if topics.INDEX.is_file() else "")
    topics.reindex(list(run.keys))  # alone: pages that are gone are dropped from the search without a model
    topics.reindex(sorted((changed_pages(run) | linked_in_search(run, conn)) - {"index"} - set(run.keys)))
    behind = linked_in_search(run, conn)
    return f"hubs and index.md made again; the wiki's search index {'still links to them (run litwik wikiindex)' if behind else 'is up to date'}"


DO = {"pages": R.step_pages, "links": step_links, "rows": step_rows, "source": step_source, "finish": step_finish}


def leftovers(run: Run, conn) -> list[tuple[str, str]]:
    """Every place a trace of the papers could be left, read only: (place, what is there; '' when nothing)."""
    keys, out, have = run.keys, [], R.tables(conn)
    n = lambda sql, *args: conn.execute(sql, args).fetchone()[0]  # noqa: E731
    add = lambda place, found: out.append((place, found))  # noqa: E731
    find = finder({k: {} for k in keys})
    files = [p for p in [*sorted(topics.WIKI_DIR.rglob("*.md")), topics.INDEX] if p.is_file()]
    text = {p: p.read_bytes().decode("utf-8", "replace") for p in files}
    add("source pages", some(k for k in keys if (SOURCES / f"{k}.md").exists()))
    add("links on wiki pages and in index.md", some(rel(p) for p in files if find.within(text[p]).hits(text[p]) & {"link", "figure"}))
    add("`sources` lists", some(rel(p) for p in files if any(k in text[p] for k in keys) and set(keys) & set(R.items(load(p).fm.get("sources", "")))))
    for table in sorted(have - R.KEPT_TABLES):
        for col in ("citekey", "citekey_a", "citekey_b"):
            if col in R.columns(conn, table):
                held = [k for k in keys if n(f'SELECT count(*) FROM "{table}" WHERE "{col}" = ?', k)]
                add(table if col == "citekey" else f"{table} ({col[-1]})", some(held))
    if "refs" in have:
        add("citation edges to them", some(k for k in keys if n("SELECT count(*) FROM refs WHERE target = ?", k)))
    if {"claim_relations", "claims"} <= have:
        k = sum(n("SELECT count(*) FROM claim_relations WHERE (claim_a = ?1 OR claim_b = ?1) AND NOT EXISTS (SELECT 1 FROM claims WHERE id = ?1)", r["id"])
                for key in keys for r in run.rows[key].get("claims", []))
        add("claim_relations", count(k, "row") if k else "")
    ids = [i for key in keys for i in run.passages(key) if not n("SELECT count(*) FROM passages WHERE id = ?", i)]  # (an id may be another paper's by now)
    k = R.vectors(conn, ids)
    add("embeddings of their passages", count(k, "vector") if k else "")
    if "passages_fts_docsize" in have:
        k = sum(n("SELECT count(*) FROM passages_fts_docsize WHERE id = ?", i) for i in ids)
        add("full-text entries of their passages", count(k, "entry", "entries") if k else "")
    if "wiki_sections" in have:
        held = [key for key in keys if n("SELECT count(*) FROM wiki_sections WHERE page = ?", key) + n("SELECT count(*) FROM wiki_pages WHERE page = ?", key)]
        add("their pages in the wiki's search index", f"{some(held)} (litwik wikiindex)" if held else "")
        linked = sorted(linked_in_search(run, conn))
        add("links in the wiki's search index", f"{some(linked)} (litwik wikiindex)" if linked else "")
    return out


def decision_file(run: Run, conn, decision: str) -> Path | None:
    """ONE decisions file for `litwik discover import` that records the works' exclusion, or their inclusion again.
    `screened_by` begins with "fulltext": these works carry a citekey, and no other decision changes such a work."""
    lines = []
    for k in run.keys:
        record, p = R.record_of(conn, k), run.manifest["papers"][k]
        if record is None:
            continue
        why = run.manifest["reason"] + (f" ({p['ties']} ties, of {p['needed']})" if "ties" in p else "")
        why = why if decision == "exclude" else f"put back in the wiki. It had been taken out for this reason: {why}"
        lines.append(R.dumps({"openalex": record["openalex"], "decision": decision, "reason": why,
                              "screened_by": "fulltext-focus" if run.manifest["chosen"] == "out-of-focus" else "fulltext"}))
    if not lines:
        return None
    path = run.folder / f"decision-{decision}.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


def cmd_apply(name: str, dry_run: bool = False, force: bool = False, stop_after: str = "", stop_at: int = 0) -> int:
    """stop_after (tests): stop once this step is done, as a run that was cut short would; stop_at: see step_rows."""
    run, plan = unfinished(name), read_plan(name)
    if run is None and (plan is None or not plan["reason"].strip()):
        print(f"{name}: " + ("no plan (run plan first)" if plan is None else "the plan gives no reason (plan again with --reason): it is recorded with the exclusions"))
        return 1
    conn = R.read_only() if dry_run else R.writable()
    try:
        problems = still_as_archived(run, conn) if run else refusals(plan, conn, force)
        if problems:
            print(f"{name}: apply refused, nothing changed ({count(len(problems), 'problem')}):")
            for x in problems:
                print(f"  - {x}")
            if run:
                print(f"  The run {run.folder} had stopped after {run.last()}. Undo it, then plan again.")
            return 1
        if dry_run:
            print(f"{name}: dry run, nothing written. " + (f"It would go on with the run {run.folder.name}, which stopped after {run.last()}:" if run else
                                                           "It would archive all that follows, then:"))
            for i, step in enumerate(STEPS, 1):
                if not (run and run.done(step)):
                    print(f"  {i} {step}: {WHAT[step]}")
            if not run:
                print_plan(plan)
            return 0
        passed = [e["page"] for e in plan["pages"] if review_of(name, e["page"]) is not True] if not run else []
        if passed:  # (refused above, unless forced)
            print(f"{name}: note: --force: no blind check has approved {some(passed, 40)}")
        if run:
            print(f"{name}: going on with the run {run.folder.name}, which stopped after {run.last()}")
        else:
            run = archive(plan, conn)
            print(f"{name}: archived in {run.folder} ({count(sum(p.is_file() for p in (run.folder / 'files').rglob('*')), 'file')}, "
                  f"{count(sum(len(r) for rows in run.rows.values() for r in rows.values()), 'row')} of {count(len(run.keys), 'paper')})")
            if stop_after == "archive":
                return 2
        for i, step in enumerate(STEPS, 1):
            if not run.done(step):
                said = step_rows(run, conn, stop_at) if step == "rows" else DO[step](run, conn)
                run.mark(step)
                print(f"  {i}/{len(STEPS)} {step}: {said}")
            if stop_after == step:
                return 2
        return conclude(run, conn)
    except R.Stopped as exc:
        print(f"{name}: stopped after {run.last()}: {exc}. Undo the run, then plan again." if run else f"{name}: refused: {exc}")
        return 1
    except Exception as exc:
        if run is not None:
            print(f"{name}: stopped by an error after {run.last()} ({exc.__class__.__name__}: {exc}). Run apply again to go on, or undo.")
        raise
    finally:
        conn.close()


def conclude(run: Run, conn) -> int:
    """Look for what is left of the papers, and say what remains to be done by others."""
    places = leftovers(run, conn)
    left = [f"{where}: {what}" for where, what in places if what]
    print(f"Looked for what is left of them in {len(places)} places ({'; '.join(where for where, _ in places)}): {'STILL THERE:' if left else 'nothing found.'}")
    for x in left:
        print(f"  - {x}")
    run.mark(finished=now(), left=left)
    path = decision_file(run, conn, "exclude")
    print("Left to do:")
    print(f"  1. the exclusions (the records are included until then): litwik discover import \"{path}\"" if path else
          "  1. the exclusions: no candidates row carries these citekeys, so there is no record to exclude (litwik status sync, or discover seed)")
    print("  2. litwik dedupe apply, litwik status sync, then litwik lint")
    print("  3. the log entry and the digest: the reason, the papers, the pages changed, and the archive")
    print(f"To put it all back: {command()} undo {run.name}")
    return 1 if left else 0


# ----------------------------------------------------------------------------------------------------------------- undo
def restore_rows(run: Run, conn) -> list[str]:
    """removal.restore_rows for each paper, in two rounds: every paper's claims and general findings first, so that a
    finding link between two papers of the set finds both ends, then the links, memberships and citation edges."""
    said: dict[str, int] = {}
    more: list[str] = []

    def tell(lines: list[str]) -> None:
        for x in lines:
            m = re.match(r"([\d,]+) (.+?)s?$", x)
            if m:
                said[m.group(2)] = said.get(m.group(2), 0) + int(m.group(1).replace(",", ""))
            else:
                more.append(x)

    first = ("claims", "general_findings", "claim_relations")
    for k in run.keys:
        tell(R.restore_rows(run.one(k, {t: r for t, r in run.rows[k].items() if t in first}), conn))
    for k in run.keys:
        present = R.rows_of(conn, k)
        rest = {t: r for t, r in run.rows[k].items() if t not in first} | {t: present.get(t, []) for t in first[:2]}
        tell(R.restore_rows(run.one(k, rest), conn))
    return [count(n, word) for word, n in said.items()] + more


def cmd_undo(name: str, dry_run: bool = False, force: bool = False, keep_changed: bool = False, no_build: bool = False) -> int:
    run = next((r for r in reversed(runs(name)) if not r.progress.get("undone")), None)
    if run is None:
        print(f"{name}: no removal to undo")
        return 1
    conn = R.read_only() if dry_run else R.writable()
    try:
        kept = {k: run.was(run.manifest["sources"][k]["path"]).read_bytes() for k in run.keys}
        where = {k: VAULT / run.manifest["sources"][k]["path"] for k in run.keys}
        changed, problems = [e for e in run.edits() if run.state(e) in ("changed", "gone")], []
        back_another_way = [k for k in run.keys if where[k].is_file() and where[k].read_bytes() != kept[k]]
        if back_another_way:
            problems.append(f"source pages are there, and are not the pages that were archived: {some(back_another_way)}: these papers have come back another way")
        read_again = sorted({k for k in run.keys for t, but in R.RECHECKED.items() if R.other_rows(R.rows_of(conn, k).get(t, []), run.rows[k].get(t, []), but)})
        if read_again:
            problems.append(f"the knowledge base holds rows of {some(read_again)} that are not the archived ones: they have been read again")
        if changed and not (force or keep_changed):
            problems.append(f"pages changed since the removal: {', '.join(e['page'] for e in changed)}. --keep-changed leaves them as they are and restores "
                            "the rest; --force puts the archived pages back over them (the present ones are kept in the archive)")
        if problems:
            print(f"{name}: undo refused, nothing changed ({count(len(problems), 'problem')}):")
            for x in problems:
                print(f"  - {x}")
            return 1
        if dry_run:
            print(f"{name}: dry run, nothing written. It would undo the run {run.folder.name}, whose last step was {run.last()}"
                  + (f", and leave as they are: {', '.join(e['page'] for e in changed)}" if changed and keep_changed else ""))
            return 0
        print(f"{name}: undoing the run {run.folder.name}, whose last step was {run.last()}")
        allp = topics.pages()
        summaries = {e["page"]: topics._summary(allp[e["page"]]) for e in run.edits() if e["summary"] and e["page"] in allp}  # as they are now
        whole_index = topics.INDEX.is_file() and sha(topics.INDEX.read_bytes()) == run.progress.get("index")
        sources_back = 0
        for k in run.keys:
            if not where[k].is_file():
                where[k].parent.mkdir(parents=True, exist_ok=True)
                where[k].write_bytes(kept[k])
                sources_back += 1
        back, safe = 0, run.folder / f"before-undo-{time.strftime('%Y%m%d-%H%M%S')}"
        for e in run.edits():  # (a page whose tables alone the run changed is compiled, or listed, again below)
            path, state = VAULT / e["path"], run.state(e)
            if state in ("changed", "gone"):
                if keep_changed:
                    continue
                if state == "gone" and e["page"] in allp:
                    print(f"  {e['path']} is not put back: another page of that name is at {rel(allp[e['page']]['path'])} now")
                    continue
                if state == "changed":
                    (safe / e["path"]).parent.mkdir(parents=True, exist_ok=True)
                    (safe / e["path"]).write_bytes(path.read_bytes())
            data = R.as_archived(run.was(e["path"]).read_bytes(), path)
            if not path.is_file() or path.read_bytes() != data:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                back += 1
        print(f"  {count(sources_back, 'source page')}, and {count(back, 'page')} edited without them, are as they were"
              + (f"; the changed ones are in {safe}" if safe.is_dir() else ""))
        if whole_index:
            topics.INDEX.write_bytes(run.was(rel(topics.INDEX)).read_bytes())
        held = run.folder / "topics-out"
        for f in sorted(held.iterdir()) if held.is_dir() else []:
            if not (topics.WORK / "out" / f.name).exists():
                shutil.move(str(f), str(topics.WORK / "out" / f.name))
        for x in R.restore_checklist(run):
            print(f"  {x}")
        built, failed = [], []
        missing = [k for k in run.keys if run.manifest["rows"][k].get("papers") and not conn.execute("SELECT 1 FROM papers WHERE citekey = ?", (k,)).fetchone()]
        if missing and no_build:
            print(f"  not indexed: run litwik build {' '.join(missing)}")
        for k in [] if no_build else missing:  # before the claims are back: build checks a paper's claims again, by the rules of today
            ok, said = R.rebuild(k)
            (built if ok else failed).append(k)
            print(f"  index rows {'made again' if ok else 'NOT made again'} by litwik build {k}: {said}")
        for x in restore_rows(run, conn):
            print(f"  back: {x}" if x[0].isdigit() else f"  {x}")
        R.compile_tables(run, conn)
        R.regenerate(conn, {} if whole_index else summaries)
        if topics.INDEX.is_file() and run.was(rel(topics.INDEX)).is_file():  # made again, index.md differs from the archived one by the
            was, dated = run.was(rel(topics.INDEX)).read_bytes(), re.compile(rb"(?m)^Stats [(][^)]*[)]")  # date of its Stats line at most:
            if dated.sub(b"Stats", topics.INDEX.read_bytes()) == dated.sub(b"Stats", was):  # then the archived one goes back
                topics.INDEX.write_bytes(was)
        topics.reindex(list(run.keys))
        topics.reindex(sorted((changed_pages(run) | linked_in_search(run, conn)) - {"index"} - set(run.keys)))
        paperindex.refresh(built)  # litwik build ran before the findings were back: the paper index has none of them yet
        if failed:
            print(f"  All but the index is back. Run litwik build {' '.join(failed)}, then undo again.")
            return 1
        run.mark(undone=now())
        if changed and keep_changed:
            print(f"  left as they are: {', '.join(e['page'] for e in changed)}. What they said of the papers is on the archived pages ({run.folder / 'files'})")
        excluded = [k for k in run.keys if (R.record_of(conn, k) or {}).get("decision") == "exclude"]
        if excluded:
            print(f"Left to do: {count(len(excluded), 'record')} excluded. litwik discover import \"{decision_file(run, conn, 'include')}\", then litwik status sync.")
        else:
            print("Left to do: litwik status sync, then litwik lint.")
        return 0
    finally:
        conn.close()


# --------------------------------------------------------------------------------------------------------------- status
def cmd_status(names: list[str]) -> int:
    """One line per set. Exit code 1 while a removal is half done."""
    names = names or (sorted(p.name for p in WORK.iterdir() if p.is_dir()) if WORK.is_dir() else [])
    half = 0
    for name in names:
        plan, mine = read_plan(name), runs(name)
        last = mine[-1] if mine else None
        undone = last.progress["undone"] if last else ""
        if last and not undone and last.progress["finished"]:
            state = (f"{count(len(last.keys), 'paper')} removed {last.progress['finished']}"
                     + (f"; left behind: {'; '.join(last.progress['left'])}" if last.progress.get("left") else "") + f"; archive {last.folder}")
        elif last and not undone:
            half += 1
            todo = next((s for s in STEPS if not last.done(s)), "finish")
            among = f" ({len(last.progress.get('rows_done', []))} of {len(last.keys)} papers dropped)" if todo == "rows" else ""
            state = f"HALF DONE: stopped after {last.last()}, before {todo}{among} ({WHAT[todo]}). Run apply again to go on, or undo; archive {last.folder}"
        elif plan:
            edited = sum((WORK / name / "out" / f"{e['page']}.md").is_file() for e in plan["pages"])
            approved = sum(review_of(name, e["page"]) is True for e in plan["pages"])
            state = (f"planned {plan['made']}: {count(len(plan['keys']), 'paper')}; {edited} of {count(len(plan['pages']), 'page')} edited, {approved} approved"
                     + (f"; an earlier removal was undone {undone}" if undone else ""))
        else:
            state = "not planned"
        print(f"{name}: {state}")
    if not names:
        print("no set has been planned")
    return 1 if half else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik removal_set", description="Take a set of ingested papers out of the wiki together, each page edited once.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="the set, the pages that cite it, and the workflow's args (writes under <kb dir>/removal/sets only)")
    p.add_argument("name", help="a name for the set, lowercase with hyphens")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--out-of-focus", action="store_true", help="the wiki's papers that are out of focus (python -m litwik.ties report)")
    g.add_argument("--keys", metavar="FILE", help="a file of citekeys: one to a line, or JSON")
    p.add_argument("--reason", default="", help="why they leave: the editors see it, and it is recorded with the exclusions")
    p.add_argument("--nearly", type=float, default=NEARLY, help=f"name the pages that lose this share of their evidence rows (default {NEARLY})")
    p.add_argument("--within", metavar="FILE", help="with --out-of-focus: only those of them that this file lists (the human's approval); "
                                                    "the others out of focus are named, and wait")
    p = sub.add_parser("check", help="the edited pages: the papers are gone from them, and nothing else is")
    p.add_argument("name")
    p.add_argument("--pages", nargs="+", help="these pages only")
    p = sub.add_parser("apply", help="archive everything, then take the papers out of the wiki (goes on with a run that stopped)")
    p.add_argument("name")
    p.add_argument("--dry-run", action="store_true", help="say what would happen, and write nothing")
    p.add_argument("--force", action="store_true", help="pass over a human-reviewed page, a page no blind check approved, an unpublished integration or a "
                                                        "work without a candidates record")
    p = sub.add_parser("undo", help="put the papers back from the latest archive")
    p.add_argument("name")
    p.add_argument("--dry-run", action="store_true", help="say what would happen, and write nothing")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--force", action="store_true", help="put archived pages back over pages that changed since (the present ones are kept in the archive)")
    g.add_argument("--keep-changed", action="store_true", help="leave pages that changed since as they are")
    p.add_argument("--no-build", action="store_true", help="leave the index rows to a later `litwik build <citekey> ...`")
    p = sub.add_parser("status", help="sets planned, half done, carried out or undone")
    p.add_argument("names", nargs="*")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for name in args.names if args.cmd == "status" else [args.name]:
        if not NAME.fullmatch(name):
            print(f"'{name}' is not a name for a set (lowercase letters, digits and hyphens)")
            return 2
    if args.cmd == "plan":
        return cmd_plan(args.name, args.reason.strip(), args.out_of_focus, args.keys or "", args.nearly, args.within or "")
    if args.cmd == "check":
        return cmd_check(args.name, args.pages)
    if args.cmd == "apply":
        return cmd_apply(args.name, args.dry_run, args.force)
    if args.cmd == "undo":
        return cmd_undo(args.name, args.dry_run, args.force, args.keep_changed, args.no_build)
    return cmd_status(args.names)


if __name__ == "__main__":
    sys.exit(main())
