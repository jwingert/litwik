"""Topic pages, hubs and the root index (a wiki's CLAUDE.md, sections 4, 5 and 7; Ingest steps 8 and 9).

Topic pages (concept, circuit, method, debate) name the tags whose papers they cover in `topic_tags`; hubs name
theirs in `hub_tags`. This module writes only between `<!-- litwik:generated start: <name> -->` and
`<!-- litwik:generated end -->` markers, plus index.md; every other line of a page stays as written.
- `route` sends newly imported papers' verified general findings to the topic pages their tags name, and writes each
  affected page's input for the integrate-topics workflow (the page's members so far, the new candidates, and the
  links among them). A page listing both state and area tags gets only findings that match one of each (`offered`).
- `import` stores the workflow's membership decisions (the topic_members table).
- `publish` installs the pages the workflow rewrote, then compiles them.
- `compile` regenerates each topic page's evidence table from its verified members: one row per general finding.
- `index` regenerates each hub's topic list and paper table, and index.md as the root index (overview, hubs, debates,
  concepts, circuits, methods, syntheses), keeping the one-line summaries already written there.

Usage, from inside the wiki:
  litwik topics route <citekey> ...   affected pages' inputs and the integrate-topics workflow's args
  litwik topics import [<page> ...]   store membership from <kb dir>/topics/out/<page>.members.jsonl
  litwik topics publish <page> ...    install <kb dir>/topics/out/<page>.md in the wiki, then compile it
  litwik topics compile [<page> ...]  regenerate evidence tables (default: every topic page with members)
  litwik topics index                 regenerate the hubs' lists and the root index.md
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

from .common import KB_DIR, SOURCES, VAULT, connect, frontmatter, short_cite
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
    neuromodulators. Method and species tags fit every finding of a paper carrying the tag."""
    kind, _, value = tag.partition("/")
    if kind == "state":
        return value in [v.strip() for v in re.split(r"[;,]", finding["state_variable"] or "")]
    if kind == "area":
        fam = AREA_TAG_FAMILIES.get(value)
        fams = {fam} if isinstance(fam, str) else set(fam or ())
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
    """Whether a verified general finding goes to a topic page with these topic_tags. Any one tag suffices, except that
    a page listing both state and area tags gets a finding only when it matches one of each (adopted 2026-11-22: such a
    page covers a state within some areas, and state-only matching sent it every V1 or barrel-cortex finding of its
    state). Tags of other kinds stay alternatives."""
    states = [t for t in tags if t.startswith("state/")]
    areas = [t for t in tags if t.startswith("area/")]
    if not (states and areas):
        return any(matches(t, finding, paper_tags) for t in tags)
    rest = [t for t in tags if t not in states and t not in areas]
    return ((any(matches(t, finding, paper_tags) for t in states) and _area_ok(areas, finding, paper_tags))
            or any(matches(t, finding, paper_tags) for t in rest))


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
    (WORK / "args.json").write_text(json.dumps(args, indent=1), encoding="utf-8")
    print(f"wrote {len(items)} page inputs under {WORK / 'input'}; workflow args in {WORK / 'args.json'}")
    return 0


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
        rows, bad = [], []
        for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                bad.append(f"line {n}: not JSON")
                continue
            pair = (str(d.get("citekey", "")), str(d.get("gid", "")))
            if pair not in known:
                bad.append(f"line {n}: {pair[0]} {pair[1]} is not a verified general finding")
                continue
            rows.append((name, *pair, str(d.get("note", ""))[:300], now))
        with conn:
            conn.execute("DELETE FROM topic_members WHERE page = ?", (name,))
            conn.executemany("INSERT OR REPLACE INTO topic_members (page, citekey, gid, note, created) VALUES "
                             "(?,?,?,?,?)", rows)
        print(f"  {name}: {len(rows)} members" + (f"; {len(bad)} lines refused: {' | '.join(bad[:3])}" if bad else ""))
        code = code or (1 if bad else 0)
    return code


def _cell(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).replace("|", "\\|").strip() or "–"


def cite(key: str, allp: dict) -> str:
    fm = allp.get(key, {}).get("fm", {})
    label = short_cite(fm.get("authors", ""), fm.get("year", "")) if fm.get("authors") else key
    return f"[[{key}\\|{label}]]"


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


def cmd_compile(conn, names: list[str]) -> int:
    allp = pages()
    names = names or sorted({r[0] for r in conn.execute("SELECT DISTINCT page FROM topic_members")})
    changed: list[str] = []
    for name in names:
        page = allp.get(name)
        if not page or page["type"] not in TOPIC_TYPES:
            print(f"  {name}: not a topic page; skipped")
            continue
        body, n = evidence_table(conn, name, allp)
        text = page["path"].read_text(encoding="utf-8")
        new = put_region(text, "findings", body, "## Evidence table",
                         ("Mechanisms", "Contradictions and open questions", "Reconciliation hypotheses", "Related"))
        if new != text:
            page["path"].write_text(new, encoding="utf-8")
            changed.append(name)
        print(f"  {name}: evidence table with {n} rows" + ("" if new != text else " (unchanged)"))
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


def _summary(page: dict) -> str:
    text = page["path"].read_text(encoding="utf-8")
    m = re.search(r"\*\*(?:Summary|Scope|Current verdict|One-line takeaway):\*\*\s*(.+)", text)
    s = re.sub(r"\[\[([^\]|]+)(?:\\?\|([^\]]+))?\]\]", lambda x: x.group(2) or x.group(1), m.group(1)) if m else page["title"]
    s = s.strip()
    return s if len(s) <= 220 else s[:217].rsplit(" ", 1)[0] + "..."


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
        text = hub["path"].read_text(encoding="utf-8")
        text = put_region(text, "topics", "\n".join(tlines), "## Topic pages", ("Papers",))
        text = put_region(text, "papers", "\n".join(plines), "## Papers", ())
        hub["path"].write_text(text, encoding="utf-8")
        print(f"  hub {name}: {len(topics)} topic pages, {len(papers)} papers")
    reindex(sorted(hubs))
    old = INDEX.read_text(encoding="utf-8") if INDEX.exists() else "# Index\n"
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
        out += ["", f"## {title}"] + ([f"- [[{n}]]: {written.get(n) or _summary(allp[n])}" for n in names] or ["None yet."])
    out += ["", "## Sources", f"{by['source']} source pages, one per paper, are listed in the hubs above."]
    INDEX.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    print(f"  index.md: {sum(1 for p in allp.values() if p['type'] not in ('source',))} pages listed; "
          f"{by['source']} source pages left to the hubs")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik topics", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("route", help="affected topic pages' inputs and the integrate-topics workflow's args")
    p.add_argument("citekeys", nargs="+")
    p.add_argument("--pages", nargs="+", help="route to these topic pages only (for example, new pages)")
    p.add_argument("--findings", help="JSON file with a list of [citekey, gid]: route these findings only")
    p = sub.add_parser("import", help="store membership decisions")
    p.add_argument("pages", nargs="*")
    p = sub.add_parser("publish", help="install rewritten pages in the wiki, then compile them")
    p.add_argument("pages", nargs="+")
    p = sub.add_parser("compile", help="regenerate evidence tables")
    p.add_argument("pages", nargs="*")
    sub.add_parser("index", help="regenerate the hubs' lists and the root index.md")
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
    if args.cmd == "import":
        return cmd_import(conn, args.pages)
    if args.cmd == "publish":
        return cmd_publish(conn, args.pages)
    if args.cmd == "compile":
        return cmd_compile(conn, args.pages)
    return cmd_index(conn)


if __name__ == "__main__":
    sys.exit(main())
