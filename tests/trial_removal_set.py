"""A trial of removal_set.py on a copy of a real wiki and its database, with a script in place of the editors.

Run:  litwik's Python:  python tests/trial_removal_set.py --wiki "<vault>/wiki.toml" --to <folder on a disk with room> [--keep]

Nothing of the real wiki or its database is written. It copies wiki/, config/, index.md, wiki.toml and
discovery/facet-tags.jsonl (never raw/) and the database (with SQLite's backup API, since a service may hold it open) to
<folder>, and there:
  1. plans the set of papers out of focus, and looks that nothing changed;
  2. has the script (removal_set_script.py) edit every page, and runs the check. Pages the script cannot do (it does not
     reword) are named; papers cited on them are left out of the set, which is planned again, until every page passes.
     The script then approves each page, in place of the blind checkers: `apply` refuses a page without an approval;
  3. applies the removal, stopped after each step and among the papers and gone on with; looks for what is left, and
     has `litwik discover import` record the exclusions;
  4. undoes it, and compares every file and every content row with the start;
  5. applies again up to each stopping point and undoes from there, comparing each time.
No model is loaded: the search index is left alone (LITWIK_NO_WIKIINDEX), and undo runs with --no-build, so the index
rows of the papers (passages, references, embeddings) are not made again here. They are compared apart: what the archive
kept of them against what was deleted. The folder is deleted at the end unless --keep is given.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))
CONTENT = ("topic_members", "finding_links", "claims", "general_findings", "claim_relations", "candidates")
INDEXED = ("papers", "passages", "refs")
NAME = "trial"


def copy(wiki_toml: Path, to: Path) -> Path:
    """The parts of the vault and the knowledge base that the trial needs, copied to `to`. Returns the copy's wiki.toml."""
    import tomllib

    vault, cfg = wiki_toml.parent, tomllib.loads(wiki_toml.read_text(encoding="utf-8"))
    kb = Path(os.path.expanduser(cfg["kb"]["dir"]))
    db = kb / cfg["kb"].get("db", "kb.sqlite")
    new, new_kb = to / "vault", to / "kb"
    new_kb.mkdir(parents=True)
    shutil.copytree(vault / "wiki", new / "wiki")
    shutil.copytree(vault / "config", new / "config")
    shutil.copyfile(vault / "index.md", new / "index.md")
    (new / "discovery").mkdir()
    if (vault / "discovery" / "facet-tags.jsonl").is_file():
        shutil.copyfile(vault / "discovery" / "facet-tags.jsonl", new / "discovery" / "facet-tags.jsonl")
    lines, section = [], ""
    for line in wiki_toml.read_text(encoding="utf-8").splitlines():  # the same settings, with the knowledge base in the copy
        section = line.split("#")[0].strip() if line.strip().startswith("[") else section
        lines.append(f'dir = "{new_kb.as_posix()}"' if section == "[kb]" and line.split("=")[0].strip() == "dir" else line)
    (new / "wiki.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if (kb / "topics" / "out").is_dir():
        shutil.copytree(kb / "topics" / "out", new_kb / "topics" / "out")
    src = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=120)
    dst = sqlite3.connect(new_kb / db.name)
    with dst:
        src.backup(dst, pages=20000, sleep=0.01)
    dst.close()
    src.close()
    return new / "wiki.toml"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--wiki", required=True, help="the real wiki's wiki.toml (read only)")
    parser.add_argument("--to", required=True, help="a folder for the copy; it must not exist, unless --reuse")
    parser.add_argument("--reuse", action="store_true", help="work on a copy that is there already")
    parser.add_argument("--keep", action="store_true", help="do not delete the copy at the end")
    parser.add_argument("--report", help="write the numbers to this JSON file")
    a = parser.parse_args()
    to, t0 = Path(a.to).resolve(), time.time()
    said: dict = {"wiki": a.wiki, "copy": str(to)}
    if a.reuse and (to / "vault" / "wiki.toml").is_file():
        toml = to / "vault" / "wiki.toml"
    else:
        if to.exists():
            sys.exit(f"{to} exists: give another folder, or --reuse")
        toml = copy(Path(a.wiki).resolve(), to)
        said["copied_s"] = round(time.time() - t0)
        print(f"copied in {said['copied_s']} s to {to}", flush=True)
    for name in [k for k in os.environ if k.startswith("LITWIK_")]:
        del os.environ[name]
    os.environ.update({"LITWIK_WIKI": str(toml), "LITWIK_HOME": str(to / "home"), "LITWIK_DOCUMENTS": str(to / "documents"), "LITWIK_NO_WIKIINDEX": "1",
                       "HF_HUB_OFFLINE": "1"})
    import removal_set_script as script

    from litwik import common, discover
    from litwik import removal as R
    from litwik import removal_set as RS

    assert common.VAULT == to / "vault" and common.DB_PATH.is_relative_to(to) and RS.WORK.is_relative_to(to), (common.VAULT, common.DB_PATH, RS.WORK)
    home = RS.WORK / NAME

    def files() -> dict[str, str]:
        return {p.relative_to(common.VAULT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in common.VAULT.rglob("*") if p.is_file()}

    def rows(keys: list[str] | None = None) -> dict[str, str]:
        """A digest of each content table; with keys, the candidates table counts without those papers' rows (their
        decision changes when the exclusions are recorded)."""
        c = R.read_only()
        out = {}
        for t in CONTENT:
            got = sorted((tuple(r) for r in c.execute(f"SELECT * FROM {t}")), key=repr)
            if t == "candidates" and keys:
                at = [r[1] for r in c.execute("PRAGMA table_info(candidates)")].index("citekey")
                got = [r for r in got if r[at] not in keys]
            out[t] = hashlib.sha256(repr(got).encode()).hexdigest()
        edges = sorted(tuple(r) for r in c.execute("SELECT citekey, ref_id, target FROM refs WHERE target IS NOT NULL") if not keys or r[0] not in keys)
        out["refs.target"] = hashlib.sha256(repr(edges).encode()).hexdigest()  # (the papers' own references come back with litwik build)
        c.close()
        return out

    def indexed(keys: list[str]) -> dict[str, int]:
        c = R.read_only()
        marks = ", ".join("?" * len(keys))
        out = {t: c.execute(f"SELECT count(*) FROM {t} WHERE citekey IN ({marks})", keys).fetchone()[0] for t in INDEXED}
        c.close()
        return out

    def run(fn, *args, **how) -> tuple[object, str, float]:
        out, t = io.StringIO(), time.time()
        with contextlib.redirect_stdout(out):
            try:
                code = fn(*args, **how)
            except KeyboardInterrupt:
                code = "interrupted"
        return code, out.getvalue(), round(time.time() - t, 1)

    def same(label: str, keys: list[str] | None = None, but_targets: bool = False) -> bool:
        f, r = files(), rows(keys)
        differ = sorted(k for k in set(start_files) | set(f) if start_files.get(k) != f.get(k))
        want = start_rows_without if keys else start_rows
        tables = [t for t in r if r[t] != want[t] and not (but_targets and t == "refs.target")]
        ok = not differ and not tables
        print(f"  {'ok  ' if ok else 'FAIL'}  {label}: {'every file and content row is as at the start' if ok else f'files {differ[:6]} tables {tables}'}", flush=True)
        said.setdefault("comparisons", []).append({"what": label, "same": ok, "files": differ[:20], "tables": tables})
        return ok

    start_files, start_rows = files(), rows()
    reason = "trial: out of focus"

    print("== 1. Plan", flush=True)
    code, out, secs = run(RS.cmd_plan, NAME, reason, True)
    plan = RS.read_plan(NAME)
    if code != 0 or plan is None:
        print(out)
        return 1
    whole = {"papers": len(plan["keys"]), "pages": len(plan["pages"]), "topic_pages": sum(e["kind"] == "topic" for e in plan["pages"]),
             "places": sum(len(e["mentions"]) for e in plan["pages"]), "seconds": secs, "nearly_emptied": plan["nearly_emptied"]}
    said["plan"] = whole
    print(f"  {whole['papers']} papers, {whole['pages']} pages ({whole['topic_pages']} topic pages), {whole['places']} places, in {secs} s", flush=True)
    same("after the plan")

    print("== 2. The script edits every page; the check", flush=True)
    rounds, left_out = 0, {}
    while True:
        rounds += 1
        t = time.time()
        script.edit_all(R, RS, NAME)
        edit_s = round(time.time() - t, 1)
        t = time.time()
        results = RS.check_all(plan)
        check_s = round(time.time() - t, 1)
        failed = [r for r in results if r["problems"]]
        if rounds == 1:
            kinds: dict[str, int] = {}
            for r in failed:
                for x in r["problems"]:
                    key = "".join(ch for ch in x.split(":")[0] if not ch.isdigit())[:60]
                    kinds[key] = kinds.get(key, 0) + 1
            said["check"] = {"pages": len(results), "passed": len(results) - len(failed), "edit_seconds": edit_s, "check_seconds": check_s,
                             "failed": {r["page"]: r["problems"][:6] for r in failed}, "kinds": kinds,
                             "notes": sum(len(r["notes"]) for r in results)}
            print(f"  the script's pages pass the check on {len(results) - len(failed)} of {len(results)} pages (edit {edit_s} s, check {check_s} s)", flush=True)
            for r in failed:
                print(f"    {r['page']}: {r['problems'][0][:200]}" + (f" (+{len(r['problems']) - 1})" if len(r["problems"]) > 1 else ""), flush=True)
        if not failed:
            break
        by = {e["page"]: e for e in plan["pages"]}
        drop = {k for r in failed for k in by[r["page"]]["papers"]}
        left_out.update({k: sorted(r["page"] for r in failed if k in by[r["page"]]["papers"]) for k in drop})
        keys = [k for k in plan["keys"] if k not in drop]
        if not keys or rounds > 6:
            print("  no set is left that the script can edit")
            said["left_out"] = left_out
            return finish(a, to, said, 1)
        keyfile = to / "keys.json"
        keyfile.write_text(json.dumps(keys), encoding="utf-8")
        shutil.rmtree(home)
        code, out, secs = run(RS.cmd_plan, NAME, reason, False, str(keyfile))
        plan = RS.read_plan(NAME)
    said["set"] = {"papers": len(plan["keys"]), "pages": len(plan["pages"]), "places": sum(len(e["mentions"]) for e in plan["pages"]),
                   "left_out": left_out, "rounds": rounds}
    print(f"  the set the trial goes on with: {len(plan['keys'])} papers on {len(plan['pages'])} pages ({len(left_out)} papers left out, on pages the script "
          "cannot do)", flush=True)
    said["set"]["approved_by_the_script"] = len(script.approve_all(RS, NAME))  # (it judges nothing: see removal_set_script.py)
    print(f"  {said['set']['approved_by_the_script']} pages approved by the script, in place of the blind checkers", flush=True)
    keys = plan["keys"]
    start_rows_without = rows(keys)
    before = indexed(keys)

    print("== 3. Apply, stopped after each step and among the papers", flush=True)
    stops = [{"stop_after": "archive"}, {"stop_after": "pages"}, {"stop_after": "links"}, {"stop_at": max(1, len(keys) // 2)}, {"stop_after": "rows"},
             {"stop_after": "source"}, {}]
    timing = []
    for stop in stops:
        code, out, secs = run(RS.cmd_apply, NAME, **stop)
        timing.append({"to": stop or "the end", "code": code, "seconds": secs})
        print(f"  to {stop or 'the end'}: {code} in {secs} s; {out.strip().splitlines()[-1][:150] if out.strip() else ''}", flush=True)
        if code == 1 and stop:
            print(out)
            said["apply"] = timing
            return finish(a, to, said, 1)
    last = RS.runs(NAME)[-1]
    # with no model here the wiki's search index is not brought up to date: apply says so, and names the pages
    waiting = [x for x in last.progress.get("left", []) if x.endswith("(litwik wikiindex)")]
    left = [x for x in last.progress.get("left", []) if x not in waiting]
    if not last.progress.get("finished"):
        print(out)
        return finish(a, to, said, 1)
    gone = indexed(keys)
    kept = {t: sum(len(last.rows[k].get(t, [])) for k in keys) for t in INDEXED}
    decision = last.folder / "decision-exclude.jsonl"
    c, o = discover.connect(), io.StringIO()
    with contextlib.redirect_stdout(o):
        discover.cmd_import(c, [str(decision)])
    excluded = c.execute(f"SELECT count(*) FROM candidates WHERE decision = 'exclude' AND citekey IN ({', '.join('?' * len(keys))})", keys).fetchone()[0]
    c.close()
    said["apply"] = {"steps": timing, "left": left, "search_index_waiting": [x[:120] for x in waiting], "index_rows_before": before, "index_rows_after": gone, "index_rows_archived": kept,
                     "decisions": len(decision.read_text(encoding="utf-8").splitlines()), "excluded_by_import": excluded, "import": o.getvalue().strip().splitlines()[:3],
                     "sources_left": sum((common.SOURCES / f"{k}.md").exists() for k in keys)}
    ok = not left and not any(gone.values()) and kept == before and excluded == len(keys)
    print(f"  {'ok  ' if ok else 'FAIL'}  nothing left: {not left}; index rows {before} -> {gone}, archived {kept}; one decisions file with "
          f"{said['apply']['decisions']} lines, {excluded} exclusions recorded by `discover import`", flush=True)

    print("== 4. Undo (--no-build: no model here)", flush=True)
    code, out, secs = run(RS.cmd_undo, NAME, no_build=True)
    said["undo"] = {"code": code, "seconds": secs, "said": out.strip().splitlines()[-6:]}
    print(f"  undo: {code} in {secs} s", flush=True)
    c, o = discover.connect(), io.StringIO()
    with contextlib.redirect_stdout(o):
        discover.cmd_import(c, [str(last.folder / "decision-include.jsonl")])
    c.close()
    same("after the full removal and its undo (the papers' own candidates rows aside)", keys)

    print("== 5. Applied up to each stopping point, and undone from there", flush=True)
    cycles = []
    for stop in stops[:-1]:
        code0, out0, s0 = run(RS.cmd_plan, NAME, reason, False, str(to / "keys.json")) if (to / "keys.json").is_file() else run(RS.cmd_plan, NAME, reason, True)
        code1, out1, s1 = run(RS.cmd_apply, NAME, **stop)
        code2, out2, s2 = run(RS.cmd_undo, NAME, no_build=True)
        good = code0 == 0 and code1 in (2, "interrupted") and code2 == 0
        if not good:
            print((out0 if code0 else out1 if code1 == 1 else out2)[-1500:])
        ok = same(f"stopped at {stop}, then undone (plan {s0} s, apply {s1} s, undo {s2} s)", keys) and good
        cycles.append({"stop": stop, "ok": ok, "plan_s": s0, "apply_s": s1, "undo_s": s2})
    said["cycles"] = cycles
    bad = [x for x in said["comparisons"] if not x["same"]] or not ok
    return finish(a, to, said, 1 if bad else 0)


def finish(a, to: Path, said: dict, code: int) -> int:
    if a.report:
        Path(a.report).write_text(json.dumps(said, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if not a.keep:
        shutil.rmtree(to, ignore_errors=True)
        print(f"deleted {to}" if not to.exists() else f"COULD NOT DELETE {to}")
    print("trial: " + ("all as expected" if code == 0 else "NOT all as expected"))
    return code


if __name__ == "__main__":
    sys.exit(main())
