"""A wiki's core topic, and the works outside it that the core literature is tied to.

A wiki can say what it is centrally about, and let in other work only where the core literature builds on it (the AC
wiki, 2026-11-24: the auditory system, and what at least so many auditory papers cite or are cited by). Its scope file
then holds

    "focus": {"core": "the auditory system",
              "tags": ["area/a1", ...],           a work with one of these tags is core,
              "questions": ["auditory_cortex"],   or with one of these screening questions answered 0.5 or more,
              "words": "audit|sound|...",         or with a title that matches this (a regular expression, any case)
              "ties": 5,                          any other work is in focus when this many core works are linked to it
              "keep": ["citekey", ...]}           or when the human decided to keep it

Links are citations in either direction between works in scope: the reference lists OpenAlex holds (`collect`), those of
the papers indexed here, and the ones discovery's snowballing found (`cite_edges`).

  python -m litwik.ties collect                  the reference list of every work in scope, from OpenAlex (a request for 100
                                                 works); replaces what it collected before
  python -m litwik.ties report [--at 3 5 10] [--json]   what each number of ties would keep
  python -m litwik.ties apply [--dry-run] [--json]      works the decision model took in (`litwik.screen accept`) that are out of
                                                 focus are parked again, with their ties as the reason. The next `accept`
                                                 takes them in and the next `apply` looks again, so a work comes back when
                                                 enough core works are tied to it. A work goes with all its records (a
                                                 record left in scope would bring the others back at the next merge of
                                                 duplicates). Decisions of agents and of the human, and papers with a
                                                 citekey, are left alone
  python -m litwik.ties exclusions [--out FILE]  a decisions file for `litwik discover import`: the works in scope and out of
                                                 focus that are not in the wiki. It only writes the file

`litwik batch select` passes over works out of focus, except those the human queued. Without "focus" in the scope file
nothing here applies.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

from . import discover, screen
from .common import DISCOVERY, KB_DIR, SOURCES, connect

IN_SCOPE = "decision = 'include' AND duplicate_of IS NULL"
# citations between works in scope, by the ids of the candidates table
DDL = "CREATE TABLE IF NOT EXISTS work_links (citing TEXT, cited TEXT, PRIMARY KEY (citing, cited));"
PER_REQUEST = 100


def settings() -> dict | None:
    try:
        f = discover.scope().get("focus")
    except FileNotFoundError:  # a wiki without a scope file has no focus either
        return None
    return f if isinstance(f, dict) and f.get("ties") else None


def noted() -> dict[str, dict]:
    """Each work's tags and screening answers, as `litwik facets tags` writes them."""
    path, out = DISCOVERY / "facet-tags.jsonl", {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                out[d["openalex"]] = d
    return out


def page_tags(citekey: str | None) -> set[str]:
    """The tags of a paper's source page (they come from the full text)."""
    path = SOURCES / f"{citekey}.md"
    if not citekey or not path.exists():
        return set()
    head = path.read_text(encoding="utf-8").split("---", 2)
    m = re.search(r"^tags:\s*(\[[^\]]*\]|(?:\n\s*-.*)+)", head[1] if len(head) > 2 else "", re.M)
    return set(re.findall(r"[a-z]+/[a-z0-9-]+", m[0])) if m else set()


def is_core(row, note: dict, cfg: dict) -> bool:
    tags = set(note.get("tags", [])) | page_tags(row["citekey"])
    answers = note.get("facets", {})
    return (bool(tags & set(cfg.get("tags", []))) or any((answers.get(q) or 0) >= 0.5 for q in cfg.get("questions", []))
            or bool(cfg.get("words") and re.search(cfg["words"], row["title"] or "", re.I)))


def in_scope(conn) -> list:
    return conn.execute(f"SELECT openalex, doi, pmid, title, citekey, expanded FROM candidates WHERE {IN_SCOPE}").fetchall()


def core_works(conn, cfg: dict, rows=None) -> set[str]:
    note = noted()
    return {r["openalex"] for r in (rows if rows is not None else in_scope(conn)) if is_core(r, note.get(r["openalex"], {}), cfg)}


def counts(conn, core: set[str], rows) -> Counter:
    """For each work in scope that is not core: how many core works cite it or are cited by it."""
    by_key = {f"MED:{r['pmid']}": r["openalex"] for r in rows if r["pmid"]}
    by_doi = {(r["doi"] or "").lower(): r["openalex"] for r in rows if r["doi"]}
    linked: dict[str, set[str]] = {}

    def link(a: str | None, b: str | None) -> None:
        if a and b and a != b:
            for x, y in ((a, b), (b, a)):
                if x in core and y not in core:
                    linked.setdefault(y, set()).add(x)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for a, b in conn.execute("SELECT citing, cited FROM cite_edges") if "cite_edges" in tables else ():
        if a in by_key and b in by_key:
            link(by_key[a], by_key[b])
    if "work_links" in tables:
        have = {r["openalex"] for r in rows}
        for a, b in conn.execute("SELECT citing, cited FROM work_links"):
            if a in have and b in have:
                link(a, b)
    if {"refs", "papers"} <= tables:
        for oa, doi, pmid, rdoi, rpmid in conn.execute("SELECT p.openalex, p.doi, p.pmid, r.doi, r.pmid FROM refs r JOIN papers p USING (citekey)"):
            me = by_key.get(f"MED:{pmid}") if pmid else None
            me = me or by_doi.get((doi or "").lower() or "-")
            to = by_key.get(f"MED:{rpmid}") if rpmid else None
            link(me, to or by_doi.get((rdoi or "").lower() or "-"))
    return Counter({k: len(v) for k, v in linked.items()})


def judge(conn, cfg: dict | None = None) -> dict[str, dict]:
    """Every work in scope: core or not, its ties, and whether it is in focus."""
    cfg = cfg or settings()
    if not cfg:
        return {}
    rows = in_scope(conn)
    core = core_works(conn, cfg, rows)
    n = counts(conn, core, rows)
    keep = set(cfg.get("keep", []))
    return {r["openalex"]: {"core": r["openalex"] in core, "ties": n[r["openalex"]], "citekey": r["citekey"], "title": r["title"],
                            "focus": r["openalex"] in core or n[r["openalex"]] >= cfg["ties"] or (r["citekey"] or "") in keep} for r in rows}


def out_of_focus(conn) -> set[str]:
    return {oa for oa, j in judge(conn).items() if not j["focus"]}


def collect(conn) -> int:
    """Read the reference list of every work in scope from OpenAlex, and keep the citations among them."""
    rows = in_scope(conn)
    asked: list[tuple[str, dict[str, str]]] = []  # an OpenAlex filter, and the candidate each of its values stands for
    for field, ids in (("openalex", {r["openalex"]: r["openalex"] for r in rows if r["openalex"].startswith("W")}),
                       ("pmid", {r["pmid"]: r["openalex"] for r in rows if not r["openalex"].startswith("W") and r["pmid"]}),
                       ("doi", {r["doi"].lower(): r["openalex"] for r in rows if not r["openalex"].startswith("W") and not r["pmid"] and r["doi"]})):
        keys = sorted(ids)
        asked += [(field, {k: ids[k] for k in keys[i:i + PER_REQUEST]}) for i in range(0, len(keys), PER_REQUEST)]
    mine: dict[str, str] = {}              # OpenAlex id -> candidate
    cited: dict[str, list[str]] = {}       # candidate -> the OpenAlex ids it cites
    for n, (field, part) in enumerate(asked, 1):
        got = discover.get("/works", {"filter": f"{field}:{'|'.join(part)}", "select": "id,ids,doi,referenced_works", "per-page": 2 * PER_REQUEST})
        for w in got.get("results", []):
            wid, ids = w["id"].rsplit("/", 1)[-1], w.get("ids") or {}
            key = wid if field == "openalex" else (ids.get("pmid") or "").rstrip("/").rsplit("/", 1)[-1] if field == "pmid" else (w.get("doi") or "").lower().replace("https://doi.org/", "")
            if key in part:
                mine[wid] = part[key]
                cited.setdefault(part[key], []).extend(x.rsplit("/", 1)[-1] for x in w.get("referenced_works") or [])
        if n % 20 == 0:
            print(f"  {n}/{len(asked)} requests", flush=True)
    pairs = {(a, mine[x]) for a, refs in cited.items() for x in refs if x in mine and mine[x] != a}
    conn.executescript(DDL)
    with conn:
        conn.execute("DELETE FROM work_links")
        conn.executemany("INSERT INTO work_links VALUES (?, ?)", sorted(pairs))
    print(f"ties: OpenAlex has {len(cited)} of {len(rows)} works in scope, {sum(map(bool, cited.values()))} with a reference list; "
          f"{len(pairs)} citations among them", flush=True)
    return len(pairs)


def numbers(conn, at: list[int]) -> dict:
    """What the rule and other numbers of ties keep, for the report and for a setting to show."""
    cfg = settings()
    if not cfg:
        return {"focus": False}
    j = judge(conn, cfg)
    core = [x for x in j.values() if x["core"]]
    pages = {p.stem for p in SOURCES.glob("*.md")}
    inside = lambda x: (x["citekey"] or "") in pages  # noqa: E731
    keep = set(cfg.get("keep", []))
    out = {"focus": True, "core_name": cfg.get("core", "core"), "ties": cfg["ties"], "works": len(j), "core": len(core),
           "wiki": sum(map(inside, j.values())), "wiki_core": sum(map(inside, core)), "at": {}}
    for n in sorted({*at, cfg["ties"]}):
        k = [x for x in j.values() if x["core"] or x["ties"] >= n or (x["citekey"] or "") in keep]
        out["at"][str(n)] = {"works": len(k), "wiki": sum(map(inside, k))}
    return out


def report(conn, at: list[int]) -> str:
    s = numbers(conn, at)
    if not s["focus"]:
        return "ties: the scope file has no \"focus\", so every work in scope is in focus"
    lines = [f"{s['works']} works in scope, {s['core']} of them {s['core_name']}; in the wiki {s['wiki']}, {s['wiki_core']} core"]
    for n, x in s["at"].items():
        lines.append(f"  core, or {n} ties or more: {x['works']} works in scope, {x['wiki']} in the wiki" + ("   <- the wiki's rule" if int(n) == s["ties"] else ""))
    return "\n".join(lines)


def apply(conn, dry_run: bool = False) -> dict:
    """Park the works in scope on the decision model's word alone that are out of focus, each with all its records."""
    cfg = settings()
    if not cfg:
        return {"focus": False, "parked": 0, "kept": 0}
    j = judge(conn, cfg)
    works = screen.model_works(conn)
    out = [oa for oa in sorted(works) if not j[oa]["focus"]]
    if not dry_run:
        with conn:
            conn.executemany("UPDATE candidates SET decision = NULL, status = 'parked', screened_by = NULL, reason = ? WHERE openalex = ?",
                             [(f"out of focus: {j[oa]['ties']} ties to {cfg.get('core', 'the core topic')}, of {cfg['ties']}", x) for oa in out for x in works[oa]])
    return {"focus": True, "parked": len(out), "kept": len(works) - len(out)}


def exclusions(conn, out: Path) -> int:
    """Write the works in scope and out of focus as decisions, but for those in the wiki (they leave by `litwik removal`)."""
    cfg = settings()
    if not cfg:
        sys.exit("ties: the scope file has no \"focus\"")
    pages = {p.stem for p in SOURCES.glob("*.md")}
    rows = [(oa, x) for oa, x in judge(conn, cfg).items() if not x["focus"] and (x["citekey"] or "") not in pages]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for oa, x in rows:
            f.write(json.dumps({"openalex": oa, "decision": "exclude", "screened_by": "focus",
                                "reason": f"Not on {cfg.get('core', 'the core topic')}, and tied to {x['ties']} such works in scope (fewer than {cfg['ties']})."}) + "\n")
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik ties", description="The wiki's core topic, and what is tied to it.")
    parser.add_argument("cmd", choices=["collect", "report", "apply", "exclusions"])
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="apply: count, and change nothing")
    parser.add_argument("--at", type=int, nargs="+", default=[3, 5, 10, 20])
    parser.add_argument("--out", default=str(KB_DIR / "decisions" / f"focus-{time.strftime('%Y-%m-%d')}.jsonl"))
    a = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    if a.cmd == "collect":
        collect(conn)
    elif a.cmd == "report":
        print(json.dumps(numbers(conn, a.at)) if a.json else report(conn, a.at))
    elif a.cmd == "apply":
        s = apply(conn, a.dry_run)
        print(json.dumps(s) if a.json else "ties: the scope file has no \"focus\"; nothing to do" if not s["focus"] else
              f"ties{' (dry run)' if a.dry_run else ''}: {s['parked']} works the decision model took in are out of focus and parked, {s['kept']} stay")
    else:
        n = exclusions(conn, Path(a.out))
        print(f"ties: {n} works in scope and out of focus, none of them in the wiki, written to {a.out}. Record them with "
              f"`litwik discover import {a.out}`")
    return 0


if __name__ == "__main__":
    sys.exit(main())
