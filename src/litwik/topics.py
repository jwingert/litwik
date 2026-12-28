"""Topic pages, hubs and the root index (a wiki's CLAUDE.md, sections 4, 5 and 7; Ingest steps 8 and 9).

Topic pages (concept, circuit, method, debate) name the tags whose papers they cover in `topic_tags`; hubs name
theirs in `hub_tags`. This module writes only between `<!-- litwik:generated start: <name> -->` and
`<!-- litwik:generated end -->` markers, plus index.md; every other line of a page stays as written.
- `route` sends newly imported papers' verified general findings to the topic pages their tags name, and writes each
  affected page's input for the integrate-topics workflow (the page's members so far, the new candidates, and the
  links among them). A page listing both state and area tags gets only findings that match one of each (`offered`).
- `check` compares each page the workflow rewrote with the wiki's page, and reads its membership file, before either is
  used: it names what the rewrite lost, each line an import would refuse, and how many members an import would lose.
- `import` stores the workflow's membership decisions (the topic_members table).
- `publish` installs the pages the workflow rewrote, then compiles them.
- `compile` regenerates each topic page's evidence table from its verified members: one row per general finding.
- `index` regenerates each hub's topic list and paper table, and index.md as the root index (overview, hubs, debates,
  concepts, circuits, methods, syntheses), keeping the one-line summaries already written there.
- `suggest` lists the tags with enough verified findings for a topic page of their own that no topic page covers yet.
- `split` carries out a plan that splits an oversized topic page into child pages (CLAUDE.md section 6, "Decisions
  agents make": page splits; the plan comes from the split-plan workflow). Blocks move verbatim, the parent keeps a
  summary and a link for each child, a member moves to each child whose text cites its paper and whose topic_tags its
  finding fits, and nothing is written when a Contradiction callout, an open question or a cited paper would be lost.
  `blocks` lists what a plan may move.

Usage, from inside the wiki:
  litwik topics route <citekey> ...   affected pages' inputs and the integrate-topics workflow's args
  litwik topics check <page> ...      what each rewritten page lost against the wiki's page; exit 1 when any did
  litwik topics import [<page> ...]   store membership from <kb dir>/topics/out/<page>.members.jsonl
  litwik topics add <file>            add memberships decided outside an integration (JSON lines: page, citekey, gid, note,
                                      accept), such as findings first verified by a re-read; then compile those pages
  litwik topics publish <page> ...    install <kb dir>/topics/out/<page>.md in the wiki, then compile it
  litwik topics compile [<page> ...]  regenerate evidence tables (default: every topic page with members)
  litwik topics index                 regenerate the hubs' lists and the root index.md
  litwik topics suggest [--json]      tags that no topic page covers and that have the findings for one
  litwik topics blocks <page>         the blocks a split plan may move: exact text, words, cited papers
  litwik topics split <plan.json> [--dry-run]   split a topic page into child pages as the plan says
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

from .builder import scope
from .common import KB_DIR, SOURCES, VAULT, WIKI, connect, frontmatter, short_cite
from .findings import families

WORK = KB_DIR / "topics"
WIKI_DIR = VAULT / "wiki"
INDEX = VAULT / "index.md"
TOPIC_TYPES = ("concept", "circuit", "method", "debate")
INDEX_SECTIONS = [("Hubs", ("hub",)), ("Debates", ("debate",)), ("Concepts", ("concept",)), ("Circuits", ("circuit",)),
                  ("Methods", ("method",)), ("Syntheses", ("synthesis",))]
MEMBERS = ("CREATE TABLE IF NOT EXISTS topic_members (page TEXT, citekey TEXT, gid TEXT, note TEXT, created TEXT, "
           "UNIQUE(page, citekey, gid))")
START = "<!-- litwik:generated start: {} -->"
END = "<!-- litwik:generated end -->"
# `suggestions`: tags of these kinds get no topic page of their own; another tag needs this many findings and papers
NO_PAGE_TAGS = ("species/", "method/", "prep/", "status/")
SUGGEST_FINDINGS, SUGGEST_PAPERS = 8, 3
AREA_TAG_FAMILIES = {
    # the vocabulary has no auditory-brainstem tag; area/ic carries the subcortical auditory pathway below the MGB
    "a1": "auditory-cortex", "aud-secondary": "auditory-cortex", "mgb": "auditory-thalamus",
    "ic": ("inferior-colliculus", "auditory-brainstem"),
    "v1": "visual", "visual-higher": "visual", "lgn": "visual", "s1": "somatosensory",
    "somatosensory-thalamus": "somatosensory", "olfactory": "olfactory", "m2": "motor", "prefrontal": "prefrontal",
    "basal-forebrain": "neuromodulatory", "lc": "neuromodulatory", "brainwide": "brainwide"}
TEXT_TAGS = {
    "cell/pyramidal": r"pyramidal|excitatory", "cell/pv": r"\bpv\b|parvalbumin", "cell/sst": r"\bsst\b|\bsom\b|somatostatin",
    "cell/vip": r"\bvip\b", "cell/l1-ndnf": r"ndnf|layer 1\b|\bl1\b",
    "mod/acetylcholine": r"acetylcholin|cholinergic|\bach\b|\bchat\b", "mod/noradrenaline": r"noradren|norepinephr|coeruleus",
    "mod/dopamine": r"dopamin", "mod/serotonin": r"serotonin|5-ht"}


def migrate(conn) -> None:
    conn.execute(MEMBERS)
    conn.commit()


def reindex(names: list[str]) -> None:
    """Re-index these wiki pages for search (wikiindex, the app's module), when it is installed. LITWIK_NO_WIKIINDEX
    turns this off (the tests set it)."""
    import os
    if not names or os.environ.get("LITWIK_NO_WIKIINDEX"):
        return
    try:
        from . import wikiindex  # type: ignore[attr-defined]
    except ImportError:
        return
    try:
        print(f"  search index: {wikiindex.index(pages=names)}")
    except Exception as exc:  # noqa: BLE001 - the pages are written either way; search catches up next run
        print(f"  search index not updated ({exc.__class__.__name__}: {exc}); run litwik wikiindex")


def listfield(value: str) -> list[str]:
    """A frontmatter list written inline ('[a, b]') or as a single value."""
    value = (value or "").strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return [v.strip().strip("'\"") for v in value.split(",") if v.strip().strip("'\"")]


def pages() -> dict[str, dict]:
    """Every wiki page by name: path, type, title, tags, topic_tags, hub_tags and the raw frontmatter."""
    out = {}
    for path in sorted(WIKI_DIR.rglob("*.md")):
        fm = frontmatter(path)
        out[path.stem] = {"path": path, "type": fm.get("type", ""), "title": fm.get("title", path.stem),
                          "tags": listfield(fm.get("tags", "")), "topic_tags": listfield(fm.get("topic_tags", "")),
                          "hub_tags": listfield(fm.get("hub_tags", "")), "fm": fm}
    return out


def matches(tag: str, finding: dict, paper_tags: list[str]) -> bool:
    """Whether one topic tag fits one general finding: its state variable, its area, or its text for cell types and
    neuromodulators. Other tags (method, species, topic, and an area not in AREA_TAG_FAMILIES) fit every finding of a
    paper carrying the tag."""
    kind, _, value = tag.partition("/")
    if kind == "state":
        return value in [v.strip() for v in re.split(r"[;,]", finding["state_variable"] or "")]
    if kind == "area" and value in AREA_TAG_FAMILIES:
        fam = AREA_TAG_FAMILIES[value]
        fams = {fam} if isinstance(fam, str) else set(fam)
        return bool(fams & families(finding["area"] or ""))
    if tag in TEXT_TAGS:
        text = " ".join(str(finding.get(k) or "") for k in ("statement", "cell_type", "area", "other_states")).lower()
        return bool(re.search(TEXT_TAGS[tag], text))
    return tag in paper_tags


def _area_ok(areas: list[str], finding: dict, paper_tags: list[str]) -> bool:
    """Whether a finding is in one of these areas. A finding whose area names no known area (scalp EEG, MEG, a model)
    is placed by its paper's area tags, and is not held to an area when its paper has none."""
    if any(matches(t, finding, paper_tags) for t in areas):
        return True
    if families(finding["area"] or ""):
        return False
    mine = [t for t in paper_tags if t.startswith("area/")]
    return not mine or bool(set(mine) & set(areas))


def offered(tags: list[str], finding: dict, paper_tags: list[str]) -> bool:
    """Whether a verified general finding goes to a topic page with these topic_tags. A page listing state tags and tags
    of other kinds (area, species, cell type, neuromodulator, method) covers a state narrowed by them: it gets a finding
    only when the finding matches one of its state tags and one of its other tags. A page without state tags gets a
    finding that matches any one tag. (State and area adopted 2026-11-22, when state-only matching sent an auditory page
    every V1 or barrel-cortex finding of its state; extended to the other kinds the same day, after page splits made
    children such as learning + human that would otherwise be offered every human paper's findings.)"""
    states = [t for t in tags if t.startswith("state/")]
    others = [t for t in tags if t not in states]
    if not (states and others):
        return any(matches(t, finding, paper_tags) for t in tags)
    areas = [t for t in others if t.startswith("area/")]
    rest = [t for t in others if t not in areas]
    return (any(matches(t, finding, paper_tags) for t in states)
            and ((bool(areas) and _area_ok(areas, finding, paper_tags))
                 or any(matches(t, finding, paper_tags) for t in rest)))


def _brief(conn, r: dict, evidence: bool = True) -> dict:
    """A finding as the integration agents see it. Current members go without their evidence quotes (evidence=False):
    those were checked when they joined the page, and with quotes the largest pages' inputs outgrew an agent's context
    (2026-11-22: 584 KB for primary-auditory-cortex, where 410 KB already filled about 199k tokens)."""
    brief = {"citekey": r["citekey"], "gid": r["gid"], "statement": r["statement"], "species": r["species"],
             "area": r["area"], "layer": r["layer"], "cell_type": r["cell_type"], "state_variable": r["state_variable"],
             "direction": r["direction"], "figure": r["figure"], "other_states": r["other_states"]}
    if not evidence:
        return brief
    ev = {c["cid"]: dict(c) for c in conn.execute("SELECT cid, claim, span, pid, figure FROM verified_claims WHERE "
                                                  "citekey = ?", (r["citekey"],))}
    ids = [v.strip() for v in (r["evidence"] or "").split(";") if v.strip()]
    # the verbatim span is the ground truth; the claim's paraphrase passed the span check and is left out for size
    brief["evidence"] = [{"id": i, "span": ev[i]["span"], "pid": ev[i]["pid"], "figure": ev[i]["figure"]}
                         for i in ids if i in ev][:2]
    return brief


def cmd_route(conn, citekeys: list[str], only: list[str] | None = None, allow: set | None = None) -> int:
    """only: route to these topic pages alone, e.g. new pages filled from papers already in the wiki (the other
    pages would otherwise be offered again the candidates they rejected before)."""
    allp = pages()
    topics = {n: p for n, p in allp.items() if p["type"] in TOPIC_TYPES and (not only or n in only)}
    unknown = sorted(set(only or []) - set(topics))
    if unknown:
        print(f"not topic pages: {', '.join(unknown)}")
        return 1
    untagged = sorted(n for n, p in topics.items() if not p["topic_tags"])
    if untagged:
        print(f"note: {len(untagged)} topic pages have no topic_tags and get nothing routed: {', '.join(untagged[:8])}"
              + (" ..." if len(untagged) > 8 else ""))
    verified = {}
    for r in conn.execute("SELECT * FROM verified_findings"):
        verified[(r["citekey"], r["gid"])] = dict(r)
    members = {}
    for r in conn.execute("SELECT page, citekey, gid FROM topic_members"):
        members.setdefault(r["page"], set()).add((r["citekey"], r["gid"]))
    new: dict[str, list] = {}
    for key in citekeys:
        paper_tags = allp.get(key, {}).get("tags", [])
        if key not in allp:
            print(f"  {key}: no source page (publish it first); skipped")
            continue
        mine = [f for (c, _), f in verified.items() if c == key]
        if allow is not None:  # --findings: only these (e.g. newly verified ones; the rest were judged before)
            mine = [f for f in mine if (f["citekey"], f["gid"]) in allow]
        hit = 0
        for name, page in topics.items():
            if not set(page["topic_tags"]) & set(paper_tags):
                continue
            fs = [f for f in mine if offered(page["topic_tags"], f, paper_tags)
                  and (f["citekey"], f["gid"]) not in members.get(name, set())]
            if fs:
                new.setdefault(name, []).extend(fs)
                hit += 1
        print(f"  {key}: {len(mine)} verified general findings; routed to {hit} topic pages")
    # A page split off another (frontmatter `parent: <page>`, CLAUDE.md "Decisions agents make": page splits) takes its
    # findings from the parent: the parent is not offered what a child page is offered or already holds.
    children: dict[str, list[str]] = {}
    for name, page in allp.items():
        parent = str(page["fm"].get("parent", "") or "").strip()
        if parent and page["type"] in TOPIC_TYPES:
            children.setdefault(parent, []).append(name)
    for parent, kids in children.items():
        if parent in new:
            held = set()
            for kid in kids:
                held |= {(f["citekey"], f["gid"]) for f in new.get(kid, [])} | members.get(kid, set())
            new[parent] = [f for f in new[parent] if (f["citekey"], f["gid"]) not in held]
    new = {k: v for k, v in new.items() if v}
    (WORK / "input").mkdir(parents=True, exist_ok=True)
    (WORK / "out").mkdir(parents=True, exist_ok=True)
    (WORK / "scratch").mkdir(parents=True, exist_ok=True)  # agents' helper scripts, one name prefix per page
    items = []
    for name, fs in sorted(new.items()):
        cur = [verified[m] for m in sorted(members.get(name, set())) if m in verified]
        involved = {(f["citekey"], f["gid"]) for f in cur + fs}
        fresh = {(f["citekey"], f["gid"]) for f in fs}
        # links among current members were used when they joined; keep those that touch a new candidate
        links = [dict(r) for r in conn.execute("SELECT citekey_a, gid_a, citekey_b, gid_b, relation, confidence, note "
                                               "FROM finding_links WHERE relation != 'unrelated'")
                 if (r["citekey_a"], r["gid_a"]) in involved and (r["citekey_b"], r["gid_b"]) in involved
                 and ((r["citekey_a"], r["gid_a"]) in fresh or (r["citekey_b"], r["gid_b"]) in fresh)]
        page = topics[name]
        data = {"page": name, "path": str(page["path"]), "type": page["type"], "title": page["title"],
                "topic_tags": page["topic_tags"], "members": [_brief(conn, f, evidence=False) for f in cur],
                "candidates": [_brief(conn, f) for f in fs], "links": links}
        path = WORK / "input" / f"{name}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        items.append({"page": name, "input": str(path), "wikiPage": str(page["path"]),
                      "outPage": str(WORK / "out" / f"{name}.md"), "outMembers": str(WORK / "out" / f"{name}.members.jsonl"),
                      "review": str(WORK / "out" / f"{name}.review.json"), "members": len(cur), "candidates": len(fs)})
        print(f"    {name}: {len(cur)} members, {len(fs)} new candidates, {len(links)} links among them")
    args = {"pages": items, "claimsInput": str(KB_DIR / "claims" / "input"), "topicsRoot": str(WORK),
            "sources": str(SOURCES), "index": str(INDEX), "date": time.strftime("%Y-%m-%d")}
    if topic := scope(WIKI)["topic"]:  # the AC wiki has none, and keeps its own prompt
        args["topic"] = topic
    (WORK / "args.json").write_text(json.dumps(args, indent=1), encoding="utf-8")
    print(f"wrote {len(items)} page inputs under {WORK / 'input'}; workflow args in {WORK / 'args.json'}")
    return 0


def read_members(path: Path, known: set[tuple[str, str]]) -> tuple[list[tuple[str, str, str]], list[str]]:
    """A membership file's (citekey, gid, note) rows, and why each other line is refused. `known`: the verified general
    findings, as (citekey, gid). Raises ValueError on a line that is JSON but no object: such a file is no membership file,
    and an import must not replace a page's members from it."""
    rows, bad = [], []
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            bad.append(f"line {n}: not JSON")
            continue
        if not isinstance(d, dict):
            raise ValueError(f"{path.name} line {n}: not a JSON object")
        pair = (str(d.get("citekey", "")), str(d.get("gid", "")))
        if pair not in known:
            bad.append(f"line {n}: {pair[0]} {pair[1]} is not a verified general finding")
            continue
        rows.append((*pair, str(d.get("note", ""))[:300]))
    return rows, bad


def cmd_import(conn, names: list[str]) -> int:
    files = sorted((WORK / "out").glob("*.members.jsonl"))
    names = names or [f.name.split(".", 1)[0] for f in files]
    known = {(r[0], r[1]) for r in conn.execute("SELECT citekey, gid FROM verified_findings")}
    now = time.strftime("%Y-%m-%d %H:%M")
    code = 0
    for name in names:
        path = WORK / "out" / f"{name}.members.jsonl"
        if not path.exists():
            print(f"  {name}: no {path.name}")
            code = 1
            continue
        try:
            members, bad = read_members(path, known)
        except ValueError as e:
            print(f"  {name}: NOT imported, its members stay as they were: {e}")
            code = 1
            continue
        rows = [(name, *m, now) for m in members]
        with conn:
            conn.execute("DELETE FROM topic_members WHERE page = ?", (name,))
            conn.executemany("INSERT OR REPLACE INTO topic_members (page, citekey, gid, note, created) VALUES "
                             "(?,?,?,?,?)", rows)
        print(f"  {name}: {len(rows)} members" + (f"; {len(bad)} lines refused: {' | '.join(bad[:3])}" if bad else ""))
        code = code or (1 if bad else 0)
    return code


def cmd_add(conn, path: str) -> int:
    """Add memberships without rewriting a page or touching its other members. A line with accept: false is skipped; one
    that names no topic page, or no verified general finding, is refused; one already a member is left as it is."""
    known = {(r[0], r[1]) for r in conn.execute("SELECT citekey, gid FROM verified_findings")}
    topics = {name for name, page in pages().items() if page["type"] in TOPIC_TYPES}
    have = {tuple(r) for r in conn.execute("SELECT page, citekey, gid FROM topic_members")}
    now = time.strftime("%Y-%m-%d %H:%M")
    rows, refused, skipped, there = [], [], 0, 0
    for n, line in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            refused.append(f"line {n}: not JSON")
            continue
        if d.get("accept") is False:
            skipped += 1
            continue
        key = (str(d.get("page", "")), str(d.get("citekey", "")), str(d.get("gid", "")))
        if key[0] not in topics:
            refused.append(f"line {n}: {key[0]} is not a topic page")
        elif key[1:] not in known:
            refused.append(f"line {n}: {key[1]} {key[2]} is not a verified general finding")
        elif key in have:
            there += 1
        else:
            rows.append((*key, str(d.get("note", ""))[:300], now))
            have.add(key)
    with conn:
        conn.executemany("INSERT OR REPLACE INTO topic_members (page, citekey, gid, note, created) VALUES (?,?,?,?,?)", rows)
    touched = sorted({r[0] for r in rows})
    print(f"{len(rows)} memberships added on {len(touched)} pages; {skipped} rejected, {there} already there"
          + (f"; {len(refused)} lines refused: {' | '.join(refused[:3])}" if refused else ""))
    if touched:
        print(f"next: litwik topics compile {' '.join(touched)}")
    return 1 if refused else 0


def _cell(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).replace("|", "\\|").strip() or "–"


def cite(key: str, allp: dict) -> str:
    fm = allp.get(key, {}).get("fm", {})
    label = short_cite(fm.get("authors", ""), fm.get("year", "")) if fm.get("authors") else key
    return f"[[{key}\\|{label}]]"


def read_page(path: Path) -> tuple[str, str]:
    """A page's text with LF line ends, and the line ending the file itself has, for `write_page` to give it back. Read and
    written as text, a page took this system's line endings: a CRLF page came out LF on Linux, an LF page CRLF on
    Windows."""
    raw = path.read_bytes().decode("utf-8")
    return raw.replace("\r\n", "\n"), "\r\n" if raw.count("\r\n") * 2 > raw.count("\n") else "\n"


def write_page(path: Path, text: str, nl: str) -> None:
    path.write_bytes(text.replace("\r\n", "\n").replace("\n", nl).encode("utf-8"))


def put_region(text: str, name: str, body: str, heading: str, before: tuple[str, ...]) -> str:
    """Replace a generated region's body; when the page has none, add it under `heading`, before the first of the
    `before` headings that the page has (or at the end)."""
    start = START.format(name)
    block = f"{start}\n{body.rstrip()}\n{END}"
    if start in text:
        a = text.index(start)
        b = text.index(END, a) + len(END)
        return text[:a] + block + text[b:]
    for h in before:
        m = re.search(rf"^## {re.escape(h)}\b.*$", text, re.M)
        if m:
            return text[:m.start()] + f"{heading}\n{block}\n\n" + text[m.start():]
    return text.rstrip() + f"\n\n{heading}\n{block}\n"


def evidence_table(conn, name: str, allp: dict) -> tuple[str, int]:
    rows = [dict(r) for r in conn.execute(
        "SELECT f.*, m.note AS member_note FROM topic_members m JOIN verified_findings f ON f.citekey = m.citekey "
        "AND f.gid = m.gid WHERE m.page = ?", (name,))]
    year = lambda r: allp.get(r["citekey"], {}).get("fm", {}).get("year", "")  # noqa: E731
    rows.sort(key=lambda r: (str(year(r)), r["citekey"], int(re.sub(r"\D", "", r["gid"]) or 0)))
    if not rows:
        return "No verified general findings are assigned to this page yet.", 0
    lines = ["| Paper | Finding | Species | Area (layer, cells) | State variable | Direction | Other states |",
             "|---|---|---|---|---|---|---|"]
    for r in rows:
        where = ", ".join(x for x in (r["area"], r["layer"], r["cell_type"]) if x)
        lines.append(f"| {cite(r['citekey'], allp)} {r['gid']} | {_cell(r['statement'])} | {_cell(r['species'])} | "
                     f"{_cell(where)} | {_cell(r['state_variable'])} | {_cell(r['direction'])} | "
                     f"{_cell(r['other_states'])} |")
    return "\n".join(lines), len(rows)


def cmd_compile(conn, names: list[str], index: bool = True) -> int:
    """index=False leaves re-indexing the pages for search to the caller (split re-indexes every page it wrote)."""
    allp = pages()
    names = names or sorted({r[0] for r in conn.execute("SELECT DISTINCT page FROM topic_members")})
    changed: list[str] = []
    for name in names:
        page = allp.get(name)
        if not page or page["type"] not in TOPIC_TYPES:
            print(f"  {name}: not a topic page; skipped")
            continue
        body, n = evidence_table(conn, name, allp)
        text, nl = read_page(page["path"])
        new = put_region(text, "findings", body, "## Evidence table",
                         ("Mechanisms", "Contradictions and open questions", "Reconciliation hypotheses", "Related"))
        if new != text:
            write_page(page["path"], new, nl)
            changed.append(name)
        print(f"  {name}: evidence table with {n} rows" + ("" if new != text else " (unchanged)"))
    if index:
        reindex(changed)
    return 0


def cmd_publish(conn, names: list[str]) -> int:
    allp = pages()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    code = 0
    for name in names:
        src = WORK / "out" / f"{name}.md"
        page = allp.get(name)
        dest = page["path"] if page else None
        if not src.exists() or dest is None:
            print(f"  {name}: NOT published: {'no rewritten page' if not src.exists() else 'no such wiki page'}")
            code = 1
            continue
        fm = frontmatter(src)
        if fm.get("type") != page["type"]:
            print(f"  {name}: NOT published: the rewritten page's type is '{fm.get('type')}', not '{page['type']}'")
            code = 1
            continue
        archive = WORK / "archive" / stamp
        archive.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dest, archive / dest.name)
        shutil.copyfile(src, dest)
        print(f"  {name}: published (previous page in {archive})")
    done = [n for n in names if (WORK / "out" / f"{n}.md").exists() and n in allp]
    cmd_compile(conn, done)
    reindex(done)
    return code


def _headings(doc: _Doc) -> Counter:
    """How often each heading stands on a page, written as '## text'. Unlike _Doc.heads, which holds the lines a split may
    name, this takes every form of a Markdown heading: also indented up to three spaces, closed with #s, or underlined
    with = or -. The evidence table and code fences have none."""
    out: Counter = Counter()
    fence = ""
    para: list[str] | None = []  # the paragraph so far, which an underline makes a heading; None in a list, quote or table
    for i, line in enumerate(doc.lines):
        if doc.in_region(i):
            para = []
        elif fence:
            if re.fullmatch(rf"[ \t]*{re.escape(fence)}{fence[0]}*[ \t]*", line):
                fence = ""
        elif m := re.match(r"[ \t]*(`{3,}(?=[^`]*$)|~{3,})", line):
            fence, para = m.group(1), []
        elif m := re.match(r" {0,3}(#{1,6})[ \t]+(\S.*?)(?:[ \t]+#+)?[ \t]*$", line):
            out[f"{m.group(1)} {' '.join(m.group(2).split())}"] += 1
            para = []
        elif para and (m := re.match(r" {0,3}(=+|-+)[ \t]*$", line)):
            out[f"{'#' if m.group(1)[0] == '=' else '##'} {' '.join(' '.join(para).split())}"] += 1
            para = []
        elif not line.strip() or re.match(r" {0,3}([-*_])[ \t]*(?:\1[ \t]*){2,}$", line):  # blank, or a rule
            para = []
        elif re.match(r" {0,3}(?:[>|<]|(?:[-*+]|\d{1,9}[.)])[ \t])", line):
            para = None
        elif para or (para is not None and not re.match(r" {0,3}\t| {4}", line)):  # an indented first line is code
            para.append(line)
    return out


def worse(old: str, new: str) -> list[str]:
    """What a rewritten page lost against the page it replaces, one line per loss: another type, fewer words, fewer
    Contradiction callouts or Open question callouts, and each heading that is gone. The evidence table does not count:
    compile writes it from the members. Any other generated region does: its markers go, so that _Doc reads its text."""
    a, b = (_Doc(REGION.sub(lambda m: m.group(0) if m.group(1) == "findings" else "", t)) for t in (old, new))
    out = []
    was, now = (m.group(1).strip().strip('"') if (m := re.search(r"^type:(.*)$", d.fm, re.M)) else "" for d in (a, b))
    if was != now:
        out.append(f"the type is '{now}', not '{was}'")
    prose, rewritten = a.prose(), b.prose()
    for word, count in (("word", _words), ("Contradiction callout", lambda t: len(CONTRADICTION.findall(t))),
                        ("Open question callout", lambda t: len(OPEN_QUESTION.findall(t)))):
        if (lost := count(prose) - count(rewritten)) > 0:
            out.append(_n(lost, f"fewer {word}"))
    out += [f"heading lost: {h}" for h in (_headings(a) - _headings(b)).elements()]
    return out


def cmd_check(conn, names: list[str]) -> int:
    """Whether each rewritten page can take the place of the wiki's page: nothing lost (`worse`), and a membership file
    of which an import would refuse no line and that names no fewer findings than the page has members. Members whose
    finding is no longer verified do not count: `route` does not pass them on, and an import would refuse them."""
    allp = pages()
    known = {(r[0], r[1]) for r in conn.execute("SELECT citekey, gid FROM verified_findings")}
    held: dict[str, set] = {}
    for r in conn.execute("SELECT page, citekey, gid FROM topic_members"):
        if (r[1], r[2]) in known:
            held.setdefault(r[0], set()).add((r[1], r[2]))
    code = 0
    for name in names:
        page = allp.get(name)
        out, members = WORK / "out" / f"{name}.md", WORK / "out" / f"{name}.members.jsonl"
        if not page or page["type"] not in TOPIC_TYPES:
            problems = ["not a topic page"]
        elif not out.exists() or not (text := read_page(out)[0]).strip():
            problems = ["no rewritten page"]
        else:
            problems = worse(read_page(page["path"])[0], text)
            try:
                if members.exists():
                    rows, bad = read_members(members, known)
                    problems += bad
                    if (lost := len(held.get(name, ())) - len({row[:2] for row in rows})) > 0:
                        problems.append(_n(lost, "fewer member"))
                else:
                    problems.append(f"no {members.name}")
            except ValueError as e:
                problems.append(str(e))
        print(f"{name}: {'; '.join(problems) or 'ok'}")
        code = 1 if problems else code
    return code


def suggestions(conn) -> list[dict]:
    """Tags of source pages that no topic page has in its topic_tags, although enough papers carrying them have enough
    verified general findings for one. `papers` counts the papers that have such findings. Most findings first."""
    allp = pages()
    covered = {t for p in allp.values() if p["type"] in TOPIC_TYPES for t in p["topic_tags"]}
    counts = {r[0]: r[1] for r in conn.execute("SELECT citekey, count(*) FROM verified_findings GROUP BY citekey")}
    by_tag: dict[str, list[int]] = {}
    for key, page in allp.items():
        if page["type"] == "source" and counts.get(key):
            for tag in set(page["tags"]) - covered:
                if not tag.startswith(NO_PAGE_TAGS):
                    by_tag.setdefault(tag, []).append(counts[key])
    found = [{"tag": tag, "papers": len(ns), "findings": sum(ns)} for tag, ns in by_tag.items()
             if len(ns) >= SUGGEST_PAPERS and sum(ns) >= SUGGEST_FINDINGS]
    return sorted(found, key=lambda s: (-s["findings"], s["tag"]))


def cmd_suggest(conn, as_json: bool) -> int:
    found = suggestions(conn)
    if as_json:
        print(json.dumps(found, ensure_ascii=False, indent=1))
        return 0
    for s in found:
        print(f"{s['tag']}: {_n(s['findings'], 'finding')}, {_n(s['papers'], 'paper')}")
    if not found:
        print("no suggestions")
    return 0


def _summary(page: dict) -> str:
    text = page["path"].read_text(encoding="utf-8")
    m = re.search(r"\*\*(?:Summary|Scope|Current verdict|One-line takeaway):\*\*\s*(.+)", text)
    s = re.sub(r"\[\[([^\]|]+)(?:\\?\|([^\]]+))?\]\]", lambda x: x.group(2) or x.group(1), m.group(1)) if m else page["title"]
    s = s.strip()
    # Whole sentences (2026-11-22: a hub list cut at 220 characters ended mid-sentence): the first sentence always,
    # then as many more as fit in about 300 characters. Abbreviations such as "vs." and "et al." don't end a sentence.
    parts = re.split(r"(?<!\bvs\.)(?<!\bal\.)(?<!\bFig\.)(?<!\bFigs\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bcf\.)(?<!\bca\.)"
                     r"(?<=[.!?])\s+(?=[A-Z(\[*])", s)
    out = parts[0]
    for nxt in parts[1:]:
        if len(out) + 1 + len(nxt) > 300:
            break
        out += " " + nxt
    return out


def _keep(summary: str | None) -> str | None:
    """A summary already written in index.md, kept unless an earlier run cut it mid-sentence (it ends in ...)."""
    return None if not summary or summary.rstrip().endswith("...") else summary


def cmd_index(conn) -> int:
    allp = pages()
    hubs = {n: p for n, p in allp.items() if p["type"] == "hub"}
    sources = {n: p for n, p in allp.items() if p["type"] == "source"}
    counts = {r[0]: r[1] for r in conn.execute("SELECT citekey, count(*) FROM verified_findings GROUP BY citekey")}
    for name, hub in sorted(hubs.items()):
        ht = set(hub["hub_tags"])
        topics = sorted((n for n, p in allp.items() if p["type"] in TOPIC_TYPES and ht & set(p["topic_tags"] or p["tags"])),
                        key=lambda n: (allp[n]["type"], n))
        tlines = [f"- [[{n}]] ({allp[n]['type']}): {_summary(allp[n])}" for n in topics] or ["No topic pages yet."]
        papers = sorted((n for n, p in sources.items() if ht & set(p["tags"])),
                        key=lambda n: (str(sources[n]["fm"].get("year", "")), n))
        plines = ["| Paper | Year | Species | Areas | State variables | Verified findings |", "|---|---|---|---|---|---|"]
        for n in papers:
            fm = sources[n]["fm"]
            plines.append(f"| {cite(n, allp)} | {_cell(fm.get('year'))} | {_cell(', '.join(listfield(fm.get('species', ''))))}"
                          f" | {_cell('; '.join(listfield(fm.get('areas', '')))[:120])} | "
                          f"{_cell(', '.join(listfield(fm.get('state_variables', ''))))} | {counts.get(n, 0)} |")
        if not papers:
            plines = ["No source pages carry this hub's tags yet."]
        text, nl = read_page(hub["path"])
        text = put_region(text, "topics", "\n".join(tlines), "## Topic pages", ("Papers",))
        text = put_region(text, "papers", "\n".join(plines), "## Papers", ())
        write_page(hub["path"], text, nl)
        print(f"  hub {name}: {len(topics)} topic pages, {len(papers)} papers")
    reindex(sorted(hubs))
    old, nl = read_page(INDEX) if INDEX.exists() else ("# Index\n", os.linesep)  # a new index.md gets this system's line endings
    head = old.split("\n## ", 1)[0].rstrip()
    written = dict(re.findall(r"^- \[\[([^\]|]+)\]\]:\s*(.+)$", old, re.M))
    overview = re.search(r"^## Overview\n(.*?)(?=^## |\Z)", old, re.M | re.S)
    reviewed = sum(1 for p in sources.values() if p["fm"].get("human_reviewed", "").lower() == "true")
    by = {t: sum(1 for p in allp.values() if p["type"] == t) for t in ("source", "concept", "circuit", "method",
                                                                         "debate", "synthesis", "hub")}
    stats = (f"Stats ({time.strftime('%Y-%m-%d')}): {by['source']} sources · {by['hub']} hubs · {by['concept']} concepts"
             f" · {by['circuit']} circuits · {by['method']} methods · {by['debate']} debates · {by['synthesis']} "
             f"syntheses. Human-reviewed sources: {reviewed}/{by['source']}.")
    head = re.sub(r"^Stats \(.*$", stats, head, flags=re.M) if re.search(r"^Stats \(", head, re.M) else head + "\n\n" + stats
    out = [head, "", "## Overview", (overview.group(1).strip() if overview else "- [[overview]]")]
    for title, types in INDEX_SECTIONS:
        names = sorted(n for n, p in allp.items() if p["type"] in types)
        out += ["", f"## {title}"] + ([f"- [[{n}]]: {_keep(written.get(n)) or _summary(allp[n])}" for n in names] or ["None yet."])
    out += ["", "## Sources", f"{by['source']} source pages, one per paper, are listed in the hubs above."]
    write_page(INDEX, "\n".join(out).rstrip() + "\n", nl)
    print(f"  index.md: {sum(1 for p in allp.values() if p['type'] not in ('source',))} pages listed; "
          f"{by['source']} source pages left to the hubs")
    return 0


# --- Page splits ------------------------------------------------------------------------------------------------------
# A wiki's CLAUDE.md, section 6, "Decisions agents make" (adopted 2026-11-22): a topic page past about 10,000 words of
# prose or 150 evidence-table rows is split along its own sections into child pages, and the parent keeps a summary of
# each and a link. An agent writes the plan and a blind agent checks it (workflows/split-plan.js); `split` carries it
# out exactly, all or nothing.
FOLDERS = {"concept": "concepts", "circuit": "circuits", "method": "methods", "debate": "debates"}
FACETS = WIKI.file("facets")  # its tag_map holds the controlled tags of CLAUDE.md section 4, all but status/
STATUS_TAGS = {"status/stub", "status/needs-sources", "status/contested"}
VERDICTS = ("supported", "partially supported", "contradicted", "mixed", "insufficient evidence")
# Sections a split never moves; the page's head (title, Summary or Current verdict) is protected too.
PROTECTED = re.compile(r"(?i)^(summary|definitions?\s*(/|and)\s*scope|evidence tables?|contradictions and open "
                       r"questions|related)\b")
MAIN_EVIDENCE = re.compile(r"(?i)^evidence(\s+by\s+sub-?claims?)?$")  # blocks from it go under the child's ## Evidence
TABLE_HEADING = re.compile(r"(?i)^evidence tables?\b")
HEADING = re.compile(r"^(#{1,6})[ \t]+(\S.*?)[ \t]*$")
BOLD_LEAD = re.compile(r"^\*\*[^\s*]")
FENCE = re.compile(r"^[ \t]*(```|~~~)")
REGION = re.compile(r"<!-- litwik:generated start: (\S+) -->")
WIKILINK = re.compile(r"\[\[([^\]|#\\]+)\\?(?:#[^\]|]*)?(?:\\?\|[^\]]*)?\]\]")  # lint.py's: [[key\|alias]] in tables
CITEKEY = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*-\d{4}-[a-z0-9]+(?:-[a-z0-9]+)*$")
CONTRADICTION = re.compile(r"(?im)^[ \t]*>[ \t>]*\[!warning\][+-]?[ \t]*contradiction\b")
QUESTION = re.compile(r"(?im)^[ \t]*>[ \t>]*\[!question\]")
OPEN_QUESTION = re.compile(QUESTION.pattern + r"[+-]?[ \t]*open question\b")  # `worse`: that title only
NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class _Doc:
    """A page as a split sees it: its frontmatter and body lines (newlines normalized to LF; `nl` keeps the file's own),
    the body's headings, bold-lead paragraphs and generated regions, and its blocks. A heading block runs to the next
    heading of its level or higher; a bold-lead block (a paragraph that starts with **) runs to the next bold-lead
    paragraph or heading. Neither runs into a generated region. Lines in code fences are neither."""

    def __init__(self, raw: str):
        self.nl = "\r\n" if "\r\n" in raw else "\n"
        text = raw.replace("\r\n", "\n")
        m = re.match(r"---[ \t]*\n(.*?\n)---[ \t]*(?:\n|$)", text, re.S)
        self.fm, body = (m.group(1), text[m.end():]) if m else ("", text)
        self.offset = text[:m.end()].count("\n") if m else 0  # body line i is line offset + i + 1 of the file
        self.lines = lines = body.split("\n")
        self.heads: list[tuple[int, int, str]] = []  # (line, level, text)
        self.bolds: list[int] = []
        self.regions: list[tuple[int, int, str]] = []  # [start, end) and the region's name
        fence, opened = False, None
        for i, line in enumerate(lines):
            if opened is not None:
                if END in line:
                    self.regions.append((opened[0], i + 1, opened[1]))
                    opened = None
                continue
            r = REGION.search(line)
            if r and not fence:
                if END in line[r.end():]:
                    self.regions.append((i, i + 1, r.group(1)))
                else:
                    opened = (i, r.group(1))
                continue
            if FENCE.match(line):
                fence = not fence
                continue
            if fence:
                continue
            h = HEADING.match(line)
            if h:
                self.heads.append((i, len(h.group(1)), h.group(2)))
            elif BOLD_LEAD.match(line) and (i == 0 or not lines[i - 1].strip() or HEADING.match(lines[i - 1])):
                self.bolds.append(i)
        if opened is not None:
            self.regions.append((opened[0], len(lines), opened[1]))
        n = len(lines)
        starts = [a for a, _, _ in self.regions]
        after = lambda seq, i: next((j for j in seq if j > i), n)  # noqa: E731
        self.blocks: list[dict] = []
        for i, level, _ in self.heads:
            end = min(next((j for j, lv, _ in self.heads if j > i and lv <= level), n), after(starts, i))
            self.blocks.append({"kind": "heading", "start": i, "end": end, "level": level})
        for i in self.bolds:
            end = min(after([j for j, _, _ in self.heads], i), after(self.bolds, i), after(starts, i))
            self.blocks.append({"kind": "bold", "start": i, "end": end, "level": 0})
        self.blocks.sort(key=lambda b: b["start"])
        for b in self.blocks:
            above = [(lv, t) for j, lv, t in self.heads if j <= b["start"] and lv <= 2]
            lv, t = above[-1] if above else (1, "")
            b["line"] = lines[b["start"]].strip()
            b["section"] = t if lv == 2 else ""  # the ## section it sits in ("" for the page's head)
            b["protected"] = lv != 2 or bool(PROTECTED.match(t))
        table = [i for i, lv, t in self.heads if lv == 2 and TABLE_HEADING.match(t)]
        self.table = table[0] if table else next((a for a, _, nm in self.regions if nm == "findings"), None)

    def in_region(self, i: int) -> bool:
        return any(a <= i < e for a, e, _ in self.regions)

    def prose(self) -> str:
        """The body without its generated regions: what the counts and word totals are taken over."""
        return "\n".join(line for i, line in enumerate(self.lines) if not self.in_region(i))

    def text(self, b: dict) -> str:
        lines = self.lines[b["start"]:b["end"]]
        while lines and not lines[-1].strip():
            lines.pop()
        return "\n".join(lines)

    def find(self, spec: str) -> tuple[dict | None, str]:
        """The block a plan names: an exact heading line, or the first words of a bold-lead paragraph."""
        s = spec.strip()
        if s.startswith("#"):
            hit = lambda line: line.strip() == s  # noqa: E731
            kind = "heading"
        elif s.startswith("**"):
            hit = lambda line: line.startswith(s)  # noqa: E731
            kind = "bold"
        else:
            return None, "is neither a heading line ('### ...') nor the first words of a bold-lead paragraph ('**...')"
        found = [b for b in self.blocks if b["kind"] == kind and hit(self.lines[b["start"]])]
        if not found:
            inside = [nm for a, e, nm in self.regions if any(hit(self.lines[i]) for i in range(a, e))]
            if inside:
                return None, f"is inside the generated region '{inside[0]}', which a split never moves"
            return None, "is not on the page" + (" as a heading line" if kind == "heading" else
                                                  " as the start of a bold-lead paragraph")
        if len(found) > 1:
            where = ", ".join(f"L{self.offset + b['start'] + 1}" for b in found[:6])
            if kind == "heading":
                return None, f"is the line of {len(found)} identical headings ({where}), which a plan can't tell apart"
            return None, f"matches {len(found)} bold-lead paragraphs ({where}): give more of the line"
        b = found[0]
        if b["protected"]:
            where = f"the protected section '## {b['section']}'" if b["section"] else "the page's head (title and lead)"
            return None, f"is in {where}, which stays on the parent"
        if self.whole_evidence(b):
            return None, "is the page's whole evidence section; claim the blocks in it instead"
        return b, ""

    @staticmethod
    def whole_evidence(b: dict) -> bool:
        return b["kind"] == "heading" and b["level"] == 2 and bool(MAIN_EVIDENCE.match(b["section"]))


def vocabulary(allp: dict) -> set[str] | None:
    """The controlled tags (CLAUDE.md section 4): the facets file's tag map (every tag but status/), the status tags,
    and any tag a wiki page already carries. None, and so no check, when the tag map can't be read."""
    try:
        tag_map = json.loads(Path(FACETS).read_text(encoding="utf-8")).get("tag_map")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(tag_map, dict) or not tag_map:
        return None
    known = set(tag_map) | STATUS_TAGS
    for p in allp.values():
        known.update(p["tags"], p["topic_tags"], p["hub_tags"])
    return known


def cited(text: str, sources: set[str]) -> list[str]:
    """The distinct papers a text cites, in order: wikilinks to source pages, or to names shaped like a citekey."""
    out: dict[str, None] = {}
    for m in WIKILINK.finditer(text):
        t = m.group(1).strip()
        if t in sources or CITEKEY.match(t):
            out.setdefault(t)
    return list(out)


def _tally(texts: list[str], sources: set[str]) -> dict[str, int]:
    keys: set[str] = set()
    for t in texts:
        keys.update(cited(t, sources))
    return {"Contradiction callouts": sum(len(CONTRADICTION.findall(t)) for t in texts),
            "open questions": sum(len(QUESTION.findall(t)) for t in texts), "cited papers": len(keys)}


def _words(text: str) -> int:
    return len(text.split())


def _n(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def _short(text: str, n: int = 70) -> str:
    text = " ".join(str(text).split())
    return "'" + (text if len(text) <= n else text[:n - 1] + "…") + "'"


def _yaml(value: str) -> str:
    """A frontmatter value, quoted when YAML would misread it plain."""
    if re.search(r"^[\s\-?:,\[\]{}#&*!|>'\"%@`]|:(\s|$)|\s#|\s$", value) or value.lower() in (
            "true", "false", "null", "yes", "no", "on", "off", "~"):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return value


def _set_field(fm: str, key: str, value: str) -> str:
    """Frontmatter text (LF) with one top-level field set; a block list under the old line is replaced too."""
    lines, out, done, i = fm.rstrip("\n").split("\n"), [], False, 0
    while i < len(lines):
        if re.match(rf"{re.escape(key)}:", lines[i]):
            out.append(f"{key}: {value}")
            done, i = True, i + 1
            while i < len(lines) and re.match(r"\s+-\s", lines[i]):
                i += 1
            continue
        out.append(lines[i])
        i += 1
    if not done:
        out.append(f"{key}: {value}")
    return "\n".join(out) + "\n"


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)


def _placeholder(b: dict, ch: dict) -> list[str]:
    """What the parent gets where a child's first block was: a heading of the block's level, or a bold-lead paragraph,
    with the child's parent_summary and a link."""
    see = f"{ch['parent_summary']} See [[{ch['name']}]]."
    if b["kind"] == "heading":
        return ["#" * b["level"] + " " + ch["title"], "", see]
    title = ch["title"].rstrip()
    return [f"**{title}{'' if title[-1] in '.?!:' else '.'}** {see}"]


def _groups(doc: _Doc, blocks: list[dict]) -> tuple[list, list]:
    """A child's blocks under its headings, as (heading or None, text) for the sections before its evidence table and
    after it, where they sat on the parent. Blocks from the parent's Evidence (or Evidence by sub-claim) section go under
    '## Evidence'; blocks from another section under that section's heading; a ## block brings its own heading."""
    before: dict[str, list[str]] = {}
    after: dict[str, list[str]] = {}
    for k, b in enumerate(blocks):
        side = after if doc.table is not None and b["start"] > doc.table else before
        if b["kind"] == "heading" and b["level"] == 2:
            side[f"\0{k}"] = [doc.text(b)]
        else:
            head = "## Evidence" if MAIN_EVIDENCE.match(b["section"]) else f"## {b['section']}"
            side.setdefault(head, []).append(doc.text(b))
    out = lambda d: [(None if h.startswith("\0") else h, "\n\n".join(ts)) for h, ts in d.items()]  # noqa: E731
    return out(before), out(after)


def _child_page(ch: dict, parent: str, siblings: list[str], date: str, before: list, after: list) -> str:
    lead = "Current verdict" if ch["type"] == "debate" else "Summary"
    out = ["---", f"type: {ch['type']}", f"title: {_yaml(ch['title'])}", f"created: {date}", f"updated: {date}",
           f"tags: [{', '.join(ch['tags'])}]", f"sources: [{', '.join(ch['sources'])}]",
           f"topic_tags: [{', '.join(ch['topic_tags'])}]", f"parent: {parent}", "---", "",
           f"# {ch['title']}", "", f"**{lead}:** {ch['summary']}", "", "## Definition / scope", "", ch["scope"], "",
           f"Split from [[{parent}]] on {date}.", ""]
    for head, text in before:
        out += ([head, ""] if head else []) + [text, ""]
    out += ["## Evidence table", START.format("findings"), END, ""]
    for head, text in after:
        out += ([head, ""] if head else []) + [text, ""]
    out += ["## Contradictions and open questions", "",
            f"Contradictions and open questions recorded before the split are on the parent page, under "
            f"[[{parent}#Contradictions and open questions]].", "", "## Related", "",
            f"- [[{parent}]]: the page this one was split from"]
    out += [f"- [[{s}]]: also split from it" for s in siblings]
    return "\n".join(out) + "\n"


def _drop_emptied(new: list[tuple[str, int | None, str]], doc: _Doc) -> tuple[list, list[str]]:
    """Drop the headings the split leaves with nothing under them: all their content went to child pages whose summary
    landed elsewhere. Headings empty before the split, protected ones and headings with links stay."""
    level = {i: lv for i, lv, _ in doc.heads}
    had = {}
    for i, lv, _ in doc.heads:
        end = next((j for j, l2, _ in doc.heads if j > i and l2 <= lv), len(doc.lines))
        had[i] = any(doc.lines[x].strip() for x in range(i + 1, end))
    dropped: list[str] = []
    while True:
        heads = [(k, level[o] if kind == "orig" else len(HEADING.match(t).group(1)))
                 for k, (t, o, kind) in enumerate(new)
                 if (kind == "orig" and o in level) or (kind == "summary" and HEADING.match(t))]
        hit = None
        for x, (k, lv) in enumerate(heads):
            t, o, kind = new[k]
            if kind != "orig" or lv < 2 or not had[o] or "[[" in t or PROTECTED.match(HEADING.match(t).group(2)):
                continue
            end = next((k2 for k2, l2 in heads[x + 1:] if l2 <= lv), len(new))
            if not any(new[y][0].strip() for y in range(k + 1, end)):
                hit = k
                break
        if hit is None:
            return new, dropped
        dropped.append(new[hit][0])
        del new[hit]
        if hit < len(new) and not new[hit][0].strip() and (hit == 0 or not new[hit - 1][0].strip()):
            del new[hit]


def _plan_split(conn, plan: dict) -> tuple[list[str], dict]:
    """Check a split plan against its page and work out every page and membership change it makes. Returns the problems
    (the plan is refused when there are any) and the result."""
    problems: list[str] = []
    allp = pages()
    name = Path(str(plan.get("page") or "")).stem
    page = allp.get(name)
    if page is None or page["type"] not in TOPIC_TYPES:
        return [f"'{name}' is a {page['type'] or 'untyped'} page, not a topic page" if page else
                f"no wiki page '{name}'"], {}
    date = str(plan.get("date") or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        problems.append(f"date '{date}' is not YYYY-MM-DD")
    kids = plan.get("children")
    if not isinstance(kids, list) or not kids or not all(isinstance(c, dict) for c in kids):
        return problems + ["children must be a non-empty list of objects"], {}
    doc = _Doc(page["path"].read_bytes().decode("utf-8"))
    sources = {n for n, p in allp.items() if p["type"] == "source"}
    vocab = vocabulary(allp)
    # names are unique across the whole vault, and Windows and Obsidian ignore case
    taken = {p.stem.lower() for p in WIKI_DIR.parent.rglob("*.md")} | {n.lower() for n in allp}
    names = [str(c.get("name") or "") for c in kids]
    owner: dict[int, str] = {}
    children: list[dict] = []
    seen: set[str] = set()
    for c, cname in zip(kids, names):
        label = f"child '{cname}'"
        if not NAME.match(cname):
            problems.append(f"{label}: a name is lowercase kebab-case (a-z, 0-9, single hyphens)")
        elif cname in seen:
            problems.append(f"{label}: named twice in the plan")
        elif cname == name or cname in taken:
            problems.append(f"{label}: {cname}.md already exists in the vault, and a child page is new")
        elif conn.execute("SELECT 1 FROM topic_members WHERE page = ? LIMIT 1", (cname,)).fetchone():
            problems.append(f"{label}: the knowledge base already holds topic members for '{cname}' (a page deleted "
                            f"earlier?); clear them or choose another name")
        seen.add(cname)
        ctype = str(c.get("type") or "")
        if ctype not in FOLDERS:
            problems.append(f"{label}: type '{ctype}' is not one of {', '.join(FOLDERS)}")
        title = str(c.get("title") or "").strip()
        if not title or "\n" in title or "[[" in title or "]]" in title:
            problems.append(f"{label}: the title is one line of text, without links")
        tags, ttags = c.get("tags"), c.get("topic_tags")
        if not _strings(tags):
            problems.append(f"{label}: tags must be a list of tags")
            tags = []
        if not _strings(ttags) or not ttags:
            problems.append(f"{label}: topic_tags must list at least one tag (a page without them is routed nothing)")
            ttags = ttags if _strings(ttags) else []
        tags, ttags = [t.strip() for t in tags], [t.strip() for t in ttags]
        unknown = list(dict.fromkeys(t for t in tags + ttags if vocab is not None and t not in vocab))
        if unknown:
            problems.append(f"{label}: not in the controlled vocabulary (CLAUDE.md section 4): {', '.join(unknown)}")
        if any(t.startswith("status/") for t in ttags):
            problems.append(f"{label}: status/ tags route nothing; they go in tags, not topic_tags")
        texts = {}
        for field in ("summary", "scope", "parent_summary"):
            v = c.get(field)
            if not isinstance(v, str) or not v.strip():
                problems.append(f"{label}: {field} is missing")
                v = ""
            elif field != "scope" and "\n" in v.strip():
                problems.append(f"{label}: {field} is one paragraph, without line breaks")
            texts[field] = v.strip()
        if ctype == "debate":
            if "status/contested" not in tags:
                problems.append(f"{label}: a debate page's tags include status/contested")
            if not texts["summary"].lower().startswith(VERDICTS):
                problems.append(f"{label}: a debate's summary is its current verdict and starts with one of: "
                                f"{', '.join(VERDICTS)}")
        specs = c.get("blocks")
        if not _strings(specs) or not specs:
            problems.append(f"{label}: blocks must list at least one block")
            specs = []
        mine, complete = [], bool(specs)
        for s in specs:
            b, why = doc.find(s)
            if b is None:
                problems.append(f"{label}: block {_short(s)} {why}")
                complete = False
                continue
            if b["start"] in owner:
                other = owner[b["start"]]
                problems.append(f"{label}: block {_short(s)} is " + ("listed twice" if other == cname else
                                                                      f"also claimed by child '{other}'"))
                complete = False
                continue
            owner[b["start"]] = cname
            mine.append(b)
        children.append({"name": cname, "type": ctype, "title": title, "tags": tags, "topic_tags": ttags, **texts,
                         "blocks": sorted(mine, key=lambda b: b["start"]), "complete": complete})
    claimed = sorted((b for ch in children for b in ch["blocks"]), key=lambda b: b["start"])
    reach = None
    for b in claimed:
        if reach is not None and b["start"] < reach["end"]:
            problems.append(f"block {_short(b['line'])} (child '{owner[b['start']]}') lies inside block "
                            f"{_short(reach['line'])} (child '{owner[reach['start']]}'); claim one or the other")
        if reach is None or b["end"] > reach["end"]:
            reach = b
    for ch in children:
        ch["text"] = "\n\n".join(doc.text(b) for b in ch["blocks"])
        ch["sources"] = cited(ch["text"], sources)
        ch["words"] = _words(ch["text"])
        for field in ("summary", "scope", "parent_summary"):
            extra = [k for k in cited(ch[field], sources) if k not in ch["sources"]]
            if extra and ch["complete"]:  # with a block missing, its papers are unknown: fix the blocks first
                problems.append(f"child '{ch['name']}': its {field} cites {', '.join(extra)}, which its blocks do not")
            for m in WIKILINK.finditer(ch[field]):
                t = m.group(1).strip()
                if not (t in allp or t in names or t in sources or CITEKEY.match(t)):
                    problems.append(f"child '{ch['name']}': its {field} links [[{t}]], which is no page")
    if problems:
        return problems, {}

    # The parent: each child's blocks leave; its summary and link go where its first block was.
    first = {ch["blocks"][0]["start"]: ch for ch in children}
    starts = {b["start"]: b for b in claimed}
    new: list[tuple[str, int | None, str]] = []  # (line, line of the old body or None, "orig" or "summary")
    i = 0
    while i < len(doc.lines):
        b = starts.get(i)
        if b is None:
            new.append((doc.lines[i], i, "orig"))
            i += 1
            continue
        if i in first:
            lines = _placeholder(b, first[i])
            first[i]["at"] = (doc.offset + i + 1, lines[0])
            new += [(t, None, "summary") for t in lines] + [("", None, "summary")]
        i = b["end"]
    new, dropped = _drop_emptied(new, doc)
    body = re.sub(r"\s+\Z", "", "\n".join(t for t, _, _ in new)) + "\n"
    after_prose = "\n".join(t for t, o, kind in new if kind == "summary" or not doc.in_region(o))
    now_cited = cited(after_prose, sources)
    old_sources = listfield(page["fm"].get("sources", ""))
    new_sources = [k for k in old_sources if k in now_cited] + [k for k in now_cited if k not in old_sources]
    fm = _set_field(_set_field(doc.fm, "updated", date), "sources", f"[{', '.join(new_sources)}]")
    earlier = sorted(n for n, p in allp.items() if str(p["fm"].get("parent", "") or "").strip() == name)
    for ch in children:
        siblings = [x["name"] for x in children if x is not ch] + [n for n in earlier if n not in names]
        ch["page"] = _child_page(ch, name, siblings, date, *_groups(doc, ch["blocks"]))
        ch["path"] = WIKI_DIR / FOLDERS[ch["type"]] / f"{ch['name']}.md"
    # Members (adopted 2026-11-22): one joins each child whose moved text cites its paper and whose topic_tags its
    # finding fits, as routing would judge it (offered(), with the paper's tags); it may join several. Once it has
    # joined any child it leaves the parent; a member that fits no child stays. (Moving members by paper alone left the
    # A1 page with 364 of its 375 rows, since its Contradictions section cites most papers, and one child at 185.)
    rows = [(r[0], r[1], r[2] or "") for r in conn.execute(
        "SELECT citekey, gid, note FROM topic_members WHERE page = ? ORDER BY citekey, gid", (name,))]
    finding = {}  # a verified version of a finding wins over an unverified one
    for r in conn.execute("SELECT * FROM general_findings WHERE citekey IN (SELECT citekey FROM topic_members WHERE "
                          "page = ?) ORDER BY (verified_evidence = 1 AND verified_support = 1), id", (name,)):
        finding[(r["citekey"], r["gid"])] = dict(r)
    fits = lambda ch, r: (r[0], r[1]) in finding and offered(  # noqa: E731
        ch["topic_tags"], finding[(r[0], r[1])], allp.get(r[0], {}).get("tags", []))
    for ch in children:
        ch["join"] = [r for r in rows if r[0] in ch["sources"] and fits(ch, r)]
    joined = {(r[0], r[1]) for ch in children for r in ch["join"]}
    leave = [r for r in rows if (r[0], r[1]) in joined]
    return [], {"name": name, "path": page["path"], "date": date, "doc": doc, "nl": doc.nl,
                "parent_text": f"---\n{fm}---\n{body}", "children": children, "rows": rows, "leave": leave,
                "verified": {(r[0], r[1]) for r in conn.execute("SELECT citekey, gid FROM verified_findings")},
                "dropped": dropped, "words_before": _words(doc.prose()),
                "words_after": _words(after_prose), "sources_before": len(old_sources), "sources_after": new_sources,
                "before": _tally([doc.prose()], sources),
                "after": _tally([after_prose] + [_Doc(ch["page"]).prose() for ch in children], sources)}


def _report(r: dict, dry_run: bool) -> None:
    root = WIKI_DIR.parent
    rel = lambda p: p.relative_to(root).as_posix() if p.is_relative_to(root) else str(p)  # noqa: E731
    rows_of = lambda rs: sum(1 for x in rs if (x[0], x[1]) in r["verified"])  # noqa: E731
    line = lambda b: f"L{r['doc'].offset + b['start'] + 1}"  # noqa: E731
    print(("Dry run, nothing written. " if dry_run else "") + f"Plan: split {r['name']} into "
          f"{_n(len(r['children']), 'child page')} ({r['date']}).")
    for ch in r["children"]:
        print(f"  new {rel(ch['path'])} ({ch['type']}): {_short(ch['title'], 90)}")
        print(f"    {_n(len(ch['blocks']), 'block')}, {_n(ch['words'], 'word')} of prose; cites "
              f"{_n(len(ch['sources']), 'paper')}: {', '.join(ch['sources']) or 'none'}")
        print(f"    topic_tags [{', '.join(ch['topic_tags'])}]; members joining: {len(ch['join'])} "
              f"({_n(rows_of(ch['join']), 'evidence-table row')})")
        for b in ch["blocks"]:
            print(f"    moves {line(b)} {_short(b['line'], 90)}")
    stay = [x for x in r["rows"] if x not in r["leave"]]
    print(f"  parent {rel(r['path'])}: {_n(sum(len(ch['blocks']) for ch in r['children']), 'block')} out, a summary "
          f"and a link in for each child; {r['words_before']:,} -> {_n(r['words_after'], 'word')} of prose; sources "
          f"{r['sources_before']} -> {len(r['sources_after'])}")
    for ch in sorted(r["children"], key=lambda c: c["at"][0]):
        print(f"    at L{ch['at'][0]}: {_short(ch['at'][1], 90)}")
    print(f"    members: {len(r['rows'])} -> {len(stay)} ({rows_of(r['rows'])} -> "
          f"{_n(rows_of(stay), 'evidence-table row')})"
          + (f"; emptied headings dropped: {', '.join(_short(d, 50) for d in r['dropped'])}" if r["dropped"] else ""))
    print("  counts, parent before -> parent and child pages after: "
          + "; ".join(f"{k} {r['before'][k]} -> {r['after'][k]}" for k in r["before"]))


def cmd_split(conn, plan_path: str, dry_run: bool) -> int:
    try:
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"split refused: the plan {plan_path} can't be read ({exc.__class__.__name__}: {exc}); nothing written")
        return 1
    if not isinstance(plan, dict):
        print("split refused: a plan is a JSON object; nothing written")
        return 1
    problems, r = _plan_split(conn, plan)
    if problems:
        print(f"split refused ({len(problems)} problem{'s' if len(problems) > 1 else ''}); nothing written:")
        for p in problems:
            print(f"  - {p}")
        return 1
    _report(r, dry_run)
    fell = [k for k in r["before"] if r["after"][k] < r["before"][k]]
    if fell:
        print("split refused: " + "; ".join(f"{k} would fall from {r['before'][k]} to {r['after'][k]}" for k in fell)
              + "; nothing written")
        return 1
    if dry_run:
        print("The plan passes; run without --dry-run to apply it.")
        return 0
    name, path, nl = r["name"], r["path"], r["nl"]
    archive = WORK / "archive" / time.strftime("%Y%m%d-%H%M%S")
    archive.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, archive / path.name)
    (archive / f"{name}.split-plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    # the parent's membership before the split, in the format `import` reads: undoing a split restores it from here
    (archive / f"{name}.members.jsonl").write_text("".join(json.dumps({"citekey": k, "gid": g, "note": note},
                                                                      ensure_ascii=False) + "\n"
                                                           for k, g, note in r["rows"]), encoding="utf-8")
    now = time.strftime("%Y-%m-%d %H:%M")
    written: list[Path] = []
    try:
        for ch in r["children"]:
            ch["path"].parent.mkdir(parents=True, exist_ok=True)
            with ch["path"].open("x", encoding="utf-8", newline=nl) as f:  # "x": a child page is new, never replaced
                written.append(ch["path"])
                f.write(ch["page"])
        path.write_text(r["parent_text"], encoding="utf-8", newline=nl)
        with conn:
            for ch in r["children"]:
                conn.executemany("INSERT OR REPLACE INTO topic_members (page, citekey, gid, note, created) VALUES "
                                 "(?,?,?,?,?)", [(ch["name"], k, g, note, now) for k, g, note in ch["join"]])
            conn.executemany("DELETE FROM topic_members WHERE page = ? AND citekey = ? AND gid = ?",
                             [(name, k, g) for k, g, _ in r["leave"]])
    except Exception as exc:  # noqa: BLE001 - undo the pages, then report; the database rolled back on its own
        for p in written:
            p.unlink(missing_ok=True)
        shutil.copy2(archive / path.name, path)
        print(f"split failed and was undone ({exc.__class__.__name__}: {exc}); the wiki is as it was")
        return 1
    # The parent's earlier integration output predates the split: publishing or importing it would undo the split.
    out = WORK / "out"
    stale = [f for f in out.iterdir() if f.name.startswith(f"{name}.")] if out.exists() else []
    try:
        for f in stale:
            (archive / "out").mkdir(exist_ok=True)
            shutil.move(str(f), str(archive / "out" / f.name))
    except OSError as exc:
        print(f"  note: could not move the parent's earlier integration output to the archive ({exc}); don't "
              f"publish or import {out / name}.* from before the split")
    print(f"Split done: {_n(len(r['children']), 'child page')} written, "
          f"{_n(sum(len(c['blocks']) for c in r['children']), 'block')} moved, "
          f"{_n(sum(len(c['join']) for c in r['children']), 'member')} joined child pages and {len(r['leave'])} left "
          f"the parent. Previous page, plan and membership in {archive}"
          + (f"; the parent's earlier integration output ({_n(len(stale), 'file')}) moved there too." if stale else "."))
    names = [name] + [ch["name"] for ch in r["children"]]
    cmd_compile(conn, names, index=False)
    reindex(names)
    print("Next: litwik topics index (the hubs and index.md list the new pages), then litwik lint.")
    return 0


def _bold_spec(line: str, bolds: list[str]) -> str:
    """The shortest start of a bold-lead line that names it alone: its bold part, then more words until unique."""
    m = re.match(r"\*\*.+?\*\*", line)
    words = line.split(" ")
    spec = m.group(0) if m and len(m.group(0)) <= 160 else " ".join(words[:10])
    k = len(spec.split(" "))
    while sum(1 for b in bolds if b.startswith(spec)) > 1 and k < len(words):
        k += 1
        spec = " ".join(words[:k])
    return spec


def cmd_blocks(conn, name: str) -> int:
    allp = pages()
    name = Path(name).stem
    page = allp.get(name)
    if not page or page["type"] not in TOPIC_TYPES:
        print(f"no topic page '{name}'")
        return 1
    doc = _Doc(page["path"].read_bytes().decode("utf-8"))
    sources = {n for n, p in allp.items() if p["type"] == "source"}
    prose = doc.prose()
    t = _tally([prose], sources)
    rows = conn.execute("SELECT count(*) FROM topic_members m JOIN verified_findings f ON f.citekey = m.citekey AND "
                        "f.gid = m.gid WHERE m.page = ?", (name,)).fetchone()[0]
    print(f"{name} ({page['type']}): {_n(_words(prose), 'word')} of prose, {_n(rows, 'evidence-table row')}, "
          f"{_n(t['cited papers'], 'paper')} cited, {_n(t['Contradiction callouts'], 'Contradiction callout')}, "
          f"{_n(t['open questions'], 'open question')}")
    print("Blocks a split plan may move. Copy the quoted text into a child's \"blocks\". A heading block runs to the next "
          "heading of its level or higher and holds the blocks indented under it; a bold-lead block runs to the next "
          "bold lead or heading.")
    bolds = [doc.lines[i] for i in doc.bolds]
    heads = [b for b in doc.blocks if b["kind"] == "heading"]
    for b in doc.blocks:
        if b["protected"]:
            continue
        depth = sum(1 for h in heads if h["start"] < b["start"] < h["end"] and not h["protected"])
        spec = b["line"] if b["kind"] == "heading" else _bold_spec(doc.lines[b["start"]], bolds)
        text = doc.text(b)
        keys = cited(text, sources)
        about = f"{_n(_words(text), 'word')}; {_n(len(keys), 'paper')}: {', '.join(keys) or 'none'}"
        if doc.whole_evidence(b):  # the section itself stays; what is under it moves
            print(f"  L{doc.offset + b['start'] + 1:<5}{'  ' * depth}{b['line']} (the section stays; {about})")
        else:
            print(f"  L{doc.offset + b['start'] + 1:<5}{'  ' * depth}{json.dumps(spec, ensure_ascii=False)}  {about}")
    prot = list(dict.fromkeys(f"## {b['section']}" for b in doc.blocks if b["protected"] and b["section"]))
    print("Protected (they stay on the parent): the title and lead paragraph" + "".join(f", {s}" for s in prot))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik topics", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("route", help="affected topic pages' inputs and the integrate-topics workflow's args")
    p.add_argument("citekeys", nargs="+")
    p.add_argument("--pages", nargs="+", help="route to these topic pages only (for example, new pages)")
    p.add_argument("--findings", help="JSON file with a list of [citekey, gid]: route these findings only")
    p = sub.add_parser("check", help="what each rewritten page lost against the wiki's page (exit 1 when any did)")
    p.add_argument("pages", nargs="+")
    p = sub.add_parser("import", help="store membership decisions")
    p.add_argument("pages", nargs="*")
    p = sub.add_parser("add", help="add memberships decided outside an integration")
    p.add_argument("file")
    p = sub.add_parser("publish", help="install rewritten pages in the wiki, then compile them")
    p.add_argument("pages", nargs="+")
    p = sub.add_parser("compile", help="regenerate evidence tables")
    p.add_argument("pages", nargs="*")
    sub.add_parser("index", help="regenerate the hubs' lists and the root index.md")
    p = sub.add_parser("suggest", help="tags that no topic page covers and that have the findings for one")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("blocks", help="the blocks of a topic page that a split plan may move")
    p.add_argument("page")
    p = sub.add_parser("split", help="split an oversized topic page into child pages as a plan says "
                                     "(workflows/split-plan.js writes the plan)")
    p.add_argument("plan", help="the plan, a JSON file")
    p.add_argument("--dry-run", action="store_true", help="check the plan and print what it would write; write nothing")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    from . import claims, findings
    claims.migrate(conn)
    findings.migrate(conn)
    migrate(conn)
    if args.cmd == "route":
        allow = ({tuple(x) for x in json.loads(Path(args.findings).read_text(encoding="utf-8"))}
                 if args.findings else None)
        return cmd_route(conn, args.citekeys, args.pages, allow)
    if args.cmd == "check":
        return cmd_check(conn, args.pages)
    if args.cmd == "suggest":
        return cmd_suggest(conn, args.json)
    if args.cmd == "import":
        return cmd_import(conn, args.pages)
    if args.cmd == "add":
        return cmd_add(conn, args.file)
    if args.cmd == "publish":
        return cmd_publish(conn, args.pages)
    if args.cmd == "compile":
        return cmd_compile(conn, args.pages)
    if args.cmd == "blocks":
        return cmd_blocks(conn, args.page)
    if args.cmd == "split":
        return cmd_split(conn, args.plan, args.dry_run)
    return cmd_index(conn)


if __name__ == "__main__":
    sys.exit(main())
