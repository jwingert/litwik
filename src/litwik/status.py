"""Where every work in scope stands: which layers of the wiki's knowledge hold it.

Usage:
  litwik status                  how many works stand at each stage, and what is out of step
  litwik status --json           the same, as JSON
  litwik status sync             write every work's status to the database (table work_status), and record on its
                                 candidates row the citekey of each work that has one
  litwik status sync --dry-run   say what sync would write, and write nothing

A wiki's knowledge is built in layers, and a work can be in some and not in others:

  scope      screened into scope: a row of the candidates table, known by title, abstract and tags (the Library)
  full text  its text is on disk: raw/papers/<citekey>.xml or .pdf (a preprint's: <citekey>-preprint.*), or, for a
             work fetched ahead of the wiki (ahead.py), <kb dir>/fulltext/<citekey>.xml
  search     indexed: its passages and figure legends can be searched and quoted (the papers and passages tables)
  wiki       it has a source page, wiki/sources/<citekey>.md, which the topic pages build on

A work reaches "search" before "wiki" when `litwik ahead` has fetched and indexed it: it then has a citekey, reserved
in the table `ahead`, and no source page.

`stage` is the furthest of these four a work has reached. Beside it the status says what else there is: how many
passages are indexed, how many verified findings and claims were extracted, and whether its PDF is filed, waiting in
raw/inbox/ or missing.

Removed. A paper can be excluded on its full text after it was in the wiki (a second reader's verdict on a
borderline paper). It is then taken out of the wiki, and its record is excluded last (`discover import` refuses the
exclusion while its source page stands). Such a record keeps its citekey, because its files under raw/ keep their
names, and it is listed as `removed`: no longer a work in scope, but known, with its files. While anything of it is
left in the wiki or the tables (its page, its index entry, claims, findings, links, topic memberships) it is out of
step instead, and the status says what is left.

Nothing here is a second truth. Each layer is read where it lives: the candidates table, the files under raw/, the
index's own tables, the source pages. `read` works that out afresh, and it is what the app shows. `sync` writes it
down, so that a query, an agent or another tool can use it without reading files: it replaces the whole work_status
table in one transaction, and it can be run at any time, as often as wanted. `litwik build` ends by writing the table
too (not the citekeys below), so the table follows the index.

The citekey. A work gets a citekey when its files are fetched, and everything about it on disk carries that name. The
candidates table has a column for it, which several tools read (`discover import` leaves a work with a citekey alone,
`facets tags` takes its tags from the full text, `dedupe` keeps its record). `discover seed` fills that column, with a
lookup at OpenAlex; between two runs of it the column falls behind. `sync` fills in what is missing from the source
pages themselves: a page names its work by its OpenAlex id, or by its DOI. It is careful: it only sets a citekey on a
kept record that has none, never moves or clears one, and reports what it could not place (a page of a work that is
not kept, a citekey on another record than the one its page names). Those are `discover seed`'s and `dedupe`'s to
settle. What it set is listed in <kb dir>/status/sync-<time>.json.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from . import config, pdfs

STAGES = ("scope", "fulltext", "search", "wiki")  # in order: each later one is further along
STAGE_NAMES = {"scope": "in scope, known by title and abstract", "fulltext": "full text on disk, not indexed",
               "search": "searchable, not in the wiki", "wiki": "in the wiki"}
KEPT = "decision = 'include' AND duplicate_of IS NULL"  # one record per included work (dedupe.py)
VERIFIED_CLAIM = "verified_span = 1 AND verified_support = 1"  # as kb.py
VERIFIED_FINDING = "verified_evidence = 1 AND verified_support = 1"  # as claims.py
DDL = """CREATE TABLE IF NOT EXISTS work_status (
    openalex TEXT PRIMARY KEY,  -- the work's kept record in candidates
    citekey TEXT,               -- the name its files carry, when it has any
    stage TEXT NOT NULL,        -- scope, fulltext, search or wiki: the furthest layer it has reached; or removed:
                                -- excluded on its full text after it was in the wiki, its files kept
    fulltext TEXT,              -- which files hold its text: 'xml', 'pdf', 'xml+pdf', or NULL
    version TEXT,               -- 'published' or 'preprint': the version on disk
    indexed INTEGER NOT NULL,   -- 1 when its passages are in the index
    passages INTEGER NOT NULL,  -- those a search can find
    findings INTEGER NOT NULL,  -- verified general findings
    claims INTEGER NOT NULL,    -- verified claims
    wiki INTEGER NOT NULL,      -- 1 when it has a source page
    pdf TEXT,                   -- for a work with a source page: 'filed', 'waiting' (in raw/inbox) or 'missing'
    figures TEXT,               -- the source page's figures: value
    updated TEXT NOT NULL
)"""


def place(pages: list[dict], kept: dict[str, str]) -> tuple[dict[str, str], list[str], list[str]]:
    """Which kept work each source page is of. `kept` is {a kept work's key: its DOI, or ''}. A page names its work
    by its OpenAlex id, or else by its DOI. Gives {citekey: the work's key}; the citekeys of the pages that name no
    kept work; and those of the pages whose DOI belongs to more than one kept record, which are not placed."""
    by_doi: dict[str, str] = {}
    shared = set()
    for key, doi in kept.items():
        doi = (doi or "").lower()
        if doi:
            if doi in by_doi:
                shared.add(doi)
            by_doi.setdefault(doi, key)
    placed, lost, doubtful = {}, [], []
    for page in pages:
        doi = page["doi"].lower()
        if page["openalex"] in kept:
            placed[page["citekey"]] = page["openalex"]
        elif doi in shared:
            doubtful.append(page["citekey"])
        elif doi in by_doi:
            placed[page["citekey"]] = by_doi[doi]
        else:
            lost.append(page["citekey"])
    return placed, lost, doubtful


def files_of(names: set[str], citekey: str) -> tuple[str, str]:
    """Which files in raw/papers/ hold a work's text ('xml', 'pdf', 'xml+pdf' or ''), and of which version. The
    published version's files count before a preprint's."""
    for version, stem in (("published", citekey), ("preprint", f"{citekey}-preprint")):
        kinds = [kind for kind in ("xml", "pdf") if f"{stem}.{kind}" in names]
        if kinds:
            return "+".join(kinds), version
    return "", ""


def stage_of(wiki_page: bool, indexed: bool, fulltext: str) -> str:
    return "wiki" if wiki_page else "search" if indexed else "fulltext" if fulltext else "scope"


def _open(wiki: config.Wiki, write: bool = False) -> sqlite3.Connection | None:
    if not wiki.db_path.is_file():
        return None
    conn = (sqlite3.connect(wiki.db_path, timeout=120) if write
            else sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=30))
    conn.row_factory = sqlite3.Row
    return conn


def _counts(conn: sqlite3.Connection, tables: set[str], table: str, where: str = "") -> dict[str, int]:
    if table not in tables:
        return {}
    return dict(conn.execute(f"SELECT citekey, count(*) FROM {table}{' WHERE ' + where if where else ''} GROUP BY citekey").fetchall())


def read(wiki: config.Wiki) -> dict:
    """The status of every kept work, read from where each layer lives. Gives:
      works        {key: {citekey, stage, fulltext, version, indexed, passages, findings, claims, wiki, pdf, figures}}
      counts       how many works stand at each stage
      out_of_step  what does not fit, each as {what, citekey, detail}: for `discover seed` or `dedupe` to settle
      to_record    {key: citekey}: the citekeys the candidates table does not have yet (sync writes them)
      removed      {key: {citekey, fulltext, version}}: excluded on their full text after being in the wiki"""
    conn = _open(wiki)
    works, out, to_record, removed = {}, [], {}, {}
    if conn is None:
        return {"wiki": wiki.name, "works": works, "counts": dict.fromkeys(STAGES, 0), "out_of_step": out, "to_record": to_record,
                "removed": removed}
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    rows = conn.execute(f"SELECT openalex, doi, citekey FROM candidates WHERE {KEPT}").fetchall() if "candidates" in tables else []
    kept = {r["openalex"]: r for r in rows}
    held ={r["citekey"]: r["openalex"] for r in rows if r["citekey"]}  # the citekeys the table records, on kept works
    others = (conn.execute(f"SELECT openalex, citekey, decision, duplicate_of FROM candidates "
                           f"WHERE citekey IS NOT NULL AND citekey != '' AND NOT ({KEPT})").fetchall() if "candidates" in tables else [])
    elsewhere = {r["citekey"]: r["openalex"] for r in others}
    # a record excluded in its own right (not another record of a kept work) that still carries a citekey: a paper
    # taken out of the wiki, or one whose removal is not finished
    excluded = {r["citekey"]: r["openalex"] for r in others if r["decision"] == "exclude" and r["duplicate_of"] is None}
    indexed = {r["citekey"]: r["version"] for r in conn.execute("SELECT citekey, version FROM papers")} if "papers" in tables else {}
    # the names reserved for works fetched ahead of the wiki (ahead.py); candidates.citekey does not carry them
    ahead = dict(conn.execute("SELECT citekey, openalex FROM ahead WHERE citekey IS NOT NULL").fetchall()) if "ahead" in tables else {}
    kinds = "passages" in tables and "kind" in {r[1] for r in conn.execute("PRAGMA table_info(passages)")}
    passages = _counts(conn, tables, "passages", wiki.searched() if kinds else "")  # those a search can find
    findings = _counts(conn, tables, "general_findings", VERIFIED_FINDING)
    claims = _counts(conn, tables, "claims", VERIFIED_CLAIM)
    left_of: dict[str, list[str]] = {}  # for each excluded citekey: what of it is still in the tables
    for citekey in excluded:
        for table, column, what in (("papers", "citekey", "its index entry"), ("passages", "citekey", "passages"), ("claims", "citekey", "claims"),
                                    ("general_findings", "citekey", "general findings"), ("topic_members", "citekey", "topic memberships"),
                                    ("finding_links", "citekey_a", "finding links"), ("finding_links", "citekey_b", "finding links")):
            if table in tables and column in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
                n = conn.execute(f"SELECT count(*) FROM {table} WHERE {column} = ?", (citekey,)).fetchone()[0]
                if n and what not in left_of.setdefault(citekey, []):
                    left_of[citekey].append(what)
    conn.close()

    pages = pdfs.papers(wiki)
    page_of = {p["citekey"]: p for p in pages}
    placed, lost, doubtful = place(pages, {key: r["doi"] or "" for key, r in kept.items()})
    names = pdfs._names(wiki.root / "raw" / "papers") | pdfs._names(wiki.fulltext_dir)  # the store's files are named alike

    key_of = dict(held)  # citekey -> work: what the table records, then what the pages say
    for citekey, key in placed.items():
        if citekey in held and held[citekey] != key:
            out.append({"what": "citekey on another record", "citekey": citekey,
                        "detail": f"its page names {key}, the table has the citekey on {held[citekey]}: `litwik discover seed` moves it"})
            continue
        if kept[key]["citekey"] and kept[key]["citekey"] != citekey:
            out.append({"what": "two citekeys for one work", "citekey": citekey,
                        "detail": f"{key} carries {kept[key]['citekey']} in the table, and this page names it too"})
            continue
        key_of[citekey] = key
        if not kept[key]["citekey"]:
            to_record[key] = citekey
    for citekey in doubtful:
        out.append({"what": "DOI shared by two kept records", "citekey": citekey,
                    "detail": f"{page_of[citekey]['doi']} belongs to more than one kept record: `litwik dedupe` settles which"})
    for citekey in lost:
        if citekey in excluded:  # (said once, below, with everything else that is left of it)
            continue
        where = elsewhere.get(citekey)
        out.append({"what": "page of a work that is not kept", "citekey": citekey,
                    "detail": (f"its record {where} is excluded or another record of its work" if where
                               else "no kept record has its OpenAlex id or DOI") + ": `litwik discover seed`, then `litwik dedupe apply`"})

    citekey_of = {}
    for citekey, key in key_of.items():
        citekey_of.setdefault(key, citekey)
    for citekey, key in ahead.items():  # a work known by no other name takes the one reserved for it
        if key in kept and key not in citekey_of and citekey not in key_of:
            key_of[citekey] = key
            citekey_of[key] = citekey
    for key in kept:
        citekey = citekey_of.get(key, "")
        page = page_of.get(citekey)
        fulltext, version = files_of(names, citekey) if citekey else ("", "")
        is_indexed = citekey in indexed
        works[key] = {
            "citekey": citekey, "stage": stage_of(page is not None, is_indexed, fulltext), "fulltext": fulltext,
            "version": indexed.get(citekey) or version, "indexed": is_indexed, "passages": passages.get(citekey, 0),
            "findings": findings.get(citekey, 0), "claims": claims.get(citekey, 0), "wiki": page is not None,
            "pdf": ("filed" if page["status"] in ("filed", "extract") else page["status"]) if page else "",
            "figures": page["figures"] if page else ""}
        if citekey and page is None and not fulltext and not is_indexed:
            out.append({"what": "citekey with nothing behind it", "citekey": citekey,
                        "detail": f"{key} carries it in the table, but there is no page, no file and no index entry"})
    for citekey in sorted(set(indexed) - set(key_of) - set(excluded)):
        if citekey in ahead:
            out.append({"what": "indexed ahead, but no longer wanted", "citekey": citekey,
                        "detail": (f"{ahead[citekey]} is no longer in scope" if ahead[citekey] not in kept
                                   else f"its work is in the wiki as {citekey_of.get(ahead[citekey], 'another paper')}")
                                  + ": `litwik ahead tidy` takes it out"})
        else:
            out.append({"what": "indexed, but of no kept work", "citekey": citekey, "detail": "the index holds it; no kept record carries its citekey"})
    for citekey, key in sorted(excluded.items()):
        left = (["its source page"] if citekey in page_of else []) + left_of.get(citekey, [])
        if left:
            out.append({"what": "excluded, but not out of the wiki", "citekey": citekey,
                        "detail": f"{key} is excluded; still there: {', '.join(left)}. The removal is not finished (`litwik removal status`)"})
        else:
            fulltext, version = files_of(names, citekey)
            removed[key] = {"citekey": citekey, "fulltext": fulltext, "version": version}
    counts = {stage: sum(w["stage"] == stage for w in works.values()) for stage in STAGES}
    return {"wiki": wiki.name, "works": works, "counts": counts, "out_of_step": out, "to_record": to_record, "removed": removed}


def sync(wiki: config.Wiki, write: bool = True, record: bool = True) -> dict:
    """Write the status down (the module's head says what and why). Gives the counts, the citekeys recorded, what is
    out of step, and the report's path when citekeys were recorded. With write=False nothing is written. With
    record=False only the table work_status is written and no citekey is recorded on a candidates row (a build ends
    with this; `citekeys_missing` then says how many `litwik status sync` would record)."""
    found = read(wiki)
    result = {"wiki": wiki.name, "dry_run": not write, "works": len(found["works"]), "counts": found["counts"],
              "removed": len(found["removed"]),
              "citekeys_recorded": dict(sorted(found["to_record"].items(), key=lambda kv: kv[1])) if record else {},
              "citekeys_missing": 0 if record else len(found["to_record"]), "out_of_step": found["out_of_step"]}
    if not write or not wiki.db_path.is_file():
        return result
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    conn = _open(wiki, write=True)
    try:
        with conn:  # one transaction: readers see the old table or the new one, never half of it
            conn.execute(DDL)
            conn.execute("DELETE FROM work_status")
            conn.executemany(
                "INSERT INTO work_status VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(key, w["citekey"] or None, w["stage"], w["fulltext"] or None, w["version"] or None, int(w["indexed"]), w["passages"],
                  w["findings"], w["claims"], int(w["wiki"]), w["pdf"] or None, w["figures"] or None, now) for key, w in found["works"].items()]
                + [(key, r["citekey"], "removed", r["fulltext"] or None, r["version"] or None, 0, 0, 0, 0, 0, None, None, now)
                   for key, r in found["removed"].items()])
            for key, citekey in (found["to_record"].items() if record else ()):  # only where the table has none: never moved, never cleared
                conn.execute(f"UPDATE candidates SET citekey = ?, updated = ? WHERE openalex = ? AND (citekey IS NULL OR citekey = '') AND {KEPT}",
                             (citekey, now, key))
            conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('status_synced', ?)", (now,))
    finally:
        conn.close()
    result["synced"] = now
    if record and found["to_record"]:
        folder = wiki.kb_dir / "status"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"sync-{time.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps({"synced": now, "wiki": wiki.name, "citekeys_recorded": result["citekeys_recorded"],
                                    "undo": "UPDATE candidates SET citekey = NULL WHERE openalex IN (the keys above)"},
                                   ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        result["report"] = str(path)
    return result


def synced(wiki: config.Wiki) -> str:
    """When the status was last written to the database ('' when never)."""
    conn = _open(wiki)
    if conn is None:
        return ""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'status_synced'").fetchone()
    except sqlite3.OperationalError:
        row = None
    conn.close()
    return row[0] if row else ""


def _print(counts: dict, out: list[dict], removed: int = 0) -> None:
    width = max(len(str(n)) for n in counts.values())
    for stage in reversed(STAGES):
        print(f"  {str(counts[stage]).rjust(width)}  {STAGE_NAMES[stage]}")
    if removed:
        print(f"\n  {removed} removed from the wiki: excluded on the full text, no longer in scope; the files stay under raw/")
    if out:
        print(f"\nOut of step ({len(out)}):")
        for o in out:
            print(f"  {o['citekey']}: {o['what']}; {o['detail']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik status", description="Where every work in scope stands: in scope, full text on "
                                     "disk, searchable, in the wiki.")
    parser.add_argument("step", nargs="?", choices=["sync"], help="write the status to the database")
    parser.add_argument("--dry-run", action="store_true", help="with sync: say what would be written, and write nothing")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    wiki = config.active()
    if args.step == "sync":
        result = sync(wiki, write=not args.dry_run)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
            return 0
        print(f"{wiki.name}: {result['works']} works in scope" + (" (dry run: nothing written)" if args.dry_run else ""))
        _print(result["counts"], result["out_of_step"], result["removed"])
        recorded = result["citekeys_recorded"]
        if recorded:
            print(f"\n{'Would record' if args.dry_run else 'Recorded'} {len(recorded)} citekey{'' if len(recorded) == 1 else 's'} "
                  f"on their candidates rows" + (f"; the list is in {result['report']}" if result.get("report") else ""))
        if not args.dry_run:
            print(f"\nTable work_status written ({result.get('synced', 'no database')}).")
        return 0
    found = read(wiki)
    if args.json:
        print(json.dumps({k: found[k] for k in ("wiki", "counts", "out_of_step", "to_record", "removed")} | {"synced": synced(wiki)},
                         ensure_ascii=False, indent=1))
        return 0
    print(f"{wiki.name}: {len(found['works'])} works in scope")
    _print(found["counts"], found["out_of_step"], len(found["removed"]))
    behind = len(found["to_record"])
    last = synced(wiki)
    print(f"\nThe database's own record: {'written ' + last if last else 'never written'}"
          + (f"; {behind} citekey{'' if behind == 1 else 's'} not on their candidates rows yet" if behind else "")
          + (" (`litwik status sync` writes it)" if behind or not last else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
