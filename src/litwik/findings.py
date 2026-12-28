"""Links between general findings across papers (a wiki's CLAUDE.md, Ingest step 8; section 9, Graph).

A lean paper's general findings (claims.py: the general_findings table) are its results at the level of a Results
heading. This module links each verified general finding of a newly ingested paper to verified general findings of
other papers, as one of:
- replicates: the same effect, same direction, in comparable conditions;
- extends: the same direction in a new condition (another area, cell type, species or task), or a mechanism for it;
- qualifies: one limits the other (holds only in some conditions, or rests on a variable the other did not control);
- conflicts: opposite directions, or an effect against a null, in conditions comparable enough that both cannot
  hold as stated;
- unrelated: similar words, different questions (stored, so the pair is not asked again).
A model judges each pair; every link keeps its confidence, a note, and the evidence claims of both sides.

Usage, from inside the wiki:
  litwik findings candidates <citekey> ...  write each paper's candidate pairs and the link-findings workflow's args
  litwik findings import [<citekey> ...]    store the workflow's judgments (finding_links)
  litwik findings show <citekey>            a paper's links, both directions
  litwik findings conflicts [--all]         the conflict links not checked yet, with both statements and their quoted evidence
  litwik findings check <link> <verdict> --note TEXT [--by WHO]   record a check of one link: "confirmed", or the relation
                                            it should have had (a debate page relies only on confirmed conflicts)

Candidates: for each verified general finding, up to --k verified general findings of other papers that share a
state variable (when both name one), ranked by the similarity of their statements (the knowledge base's embedding
model) plus small bonuses for a shared area and a shared state variable. Each pair is judged once, from the newer
paper's side: pairs already linked in either direction are skipped. Working files live under <kb dir>/findings:
input/ (candidates), out/ (judgments), args.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from .builder import scope
from .common import KB_DIR, WIKI, connect

WORK = KB_DIR / "findings"
RELATIONS = ("replicates", "extends", "qualifies", "conflicts", "unrelated")
TABLE = ("CREATE TABLE IF NOT EXISTS finding_links (id INTEGER PRIMARY KEY, citekey_a TEXT, gid_a TEXT, "
         "citekey_b TEXT, gid_b TEXT, relation TEXT, confidence REAL, note TEXT, evidence_a TEXT, evidence_b TEXT, "
         "model TEXT, created TEXT, checked TEXT)")
# Coarse area families, so that 'A1' and 'primary auditory cortex' count as the same place. A bonus in the ranking,
# never a filter: the statements' similarity carries the ranking.
AREA_FAMILIES = {
    # human and ferret auditory cortex, Allen AUD labels and MEG/MMN sources added 2026-11-22: "superior temporal
    # gyrus", "ACtx" and the like had left auditory findings unmatched. Also 2026-11-22, for routing by state and area:
    # "auditory cortices", human fMRI "temporal cortex/lobe/ROI" and rodent temporal association cortex (TeA), but not
    # the visual middle, inferior, ventral or occipito-temporal areas, nor the medial or anterior temporal lobe
    "auditory-cortex": r"\b(a1|aaf|a2|auditory cortex|auditory cortic\w*|ac|actx|acx|aud|audp|audd|audv|"
                       r"secondary auditory|belt|core auditory|superior temporal gyrus|stg|heschl\w*|planum temporale|"
                       r"peg|dpeg|m100|mismatch negativity|mmn|tea|"
                       r"(?<!middle )(?<!inferior )(?<!ventral )(?<!medial )(?<!anterior )(?<!occipito-)"
                       r"temporal (?:cortex|cortices|lobe|association\w*|roi))\b",
    "auditory-thalamus": r"\b(mgb|mgbv|mgbd|mgbm|mgv|mgd|mgm|medial geniculate|auditory thalamus)\b",
    "inferior-colliculus": r"\b(ic|inferior colliculus|central nucleus of the inferior colliculus|icc)\b",
    # auditory structures only: the bare word "brainstem" also named locomotor and arousal nuclei
    "auditory-brainstem": r"\b(cochlear nucleus|dcn|vcn|superior olive\w*|auditory brainstem|auditory nerve|"
                          r"lateral lemniscus)\b",
    "visual": r"\b(v1|visual cortex|lgn|dlgn|lateral geniculate|higher visual|lm|al|pm)\b",
    "somatosensory": r"\b(s1|barrel|somatosensory|vpm|pom|ws1)\b",
    "olfactory": r"\b(olfactory|piriform|mitral|glomerul)\w*",
    "motor": r"\b(m1|m2|motor cortex|secondary motor)\b",
    "prefrontal": r"\b(prefrontal|pfc|acc|anterior cingulate|orbitofrontal|ofc|mpfc|prelimbic|infralimbic)\b",
    "thalamus": r"\b(thalam\w*|trn|reticular nucleus|cmt|intralaminar|midline)\b",
    "hippocampus": r"\b(hippocamp\w*|ca1|ca3|dentate)\b",
    "neuromodulatory": r"\b(locus coeruleus|lc|basal forebrain|nucleus basalis|vta|raphe|substantia nigra)\b",
    "brainwide": r"\b(brainwide|brain-wide|whole brain|cortex-wide|dorsal cortex)\b",
}


def migrate(conn) -> None:
    conn.execute(TABLE)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS finding_links_pair ON finding_links(citekey_a, gid_a, citekey_b, gid_b)")
    conn.execute("CREATE INDEX IF NOT EXISTS finding_links_b ON finding_links(citekey_b)")
    conn.commit()


def _values(field) -> list[str]:
    return [v.strip() for v in re.split(r"[;,]", str(field or "")) if v.strip()]


def families(area: str) -> set[str]:
    text = (area or "").lower()
    return {name for name, rx in AREA_FAMILIES.items() if re.search(rx, text)}


def verified(conn) -> list[dict]:
    """Every verified general finding, with its main evidence: the first two verified evidence claims it lists."""
    rows = [dict(r) for r in conn.execute("SELECT * FROM verified_findings ORDER BY citekey, id")]
    claims_by_paper: dict[str, dict] = {}
    for r in rows:
        if r["citekey"] not in claims_by_paper:
            claims_by_paper[r["citekey"]] = {c["cid"]: dict(c) for c in conn.execute(
                "SELECT cid, claim, span, pid, figure FROM verified_claims WHERE citekey = ?", (r["citekey"],))}
        ev = claims_by_paper[r["citekey"]]
        r["evidence_items"] = [{"id": i, "claim": ev[i]["claim"], "span": ev[i]["span"], "pid": ev[i]["pid"],
                                "figure": ev[i]["figure"]} for i in _values(r["evidence"]) if i in ev][:2]
    return rows


def _cosines(texts: list[str]):
    """Pairwise cosine similarity of the statements, with the knowledge base's embedding model; None if unavailable."""
    try:
        from .search import embedder
        vecs = embedder().encode(texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False)
        return vecs @ vecs.T
    except Exception as exc:  # noqa: BLE001 - fall back to word overlap without a GPU or a model
        print(f"  (embeddings unavailable: {exc.__class__.__name__}; ranking by shared words)")
        return None


def _jaccard(a: str, b: str) -> float:
    wa, wb = set(re.findall(r"[a-z0-9]+", a.lower())), set(re.findall(r"[a-z0-9]+", b.lower()))
    return len(wa & wb) / max(1, len(wa | wb))


def _brief(r: dict) -> dict:
    return {"citekey": r["citekey"], "gid": r["gid"], "statement": r["statement"], "species": r["species"],
            "area": r["area"], "layer": r["layer"], "cell_type": r["cell_type"],
            "state_variable": r["state_variable"], "direction": r["direction"], "other_states": r["other_states"],
            "evidence": r["evidence_items"]}


def candidates(conn, citekeys: list[str], k: int) -> dict[str, list[dict]]:
    """For each paper, its verified general findings, each with the candidate findings of other papers it judges.

    Every finding of the batch ranks its own top k; a pair either side ranks is judged once, by the newer paper of
    the two (year, then citekey), so two papers ingested together are not asked about the same pair twice."""
    rows = verified(conn)
    linked = {(r[0], r[1], r[2], r[3]) for r in conn.execute(
        "SELECT citekey_a, gid_a, citekey_b, gid_b FROM finding_links")}
    year = {r[0]: str(r[1] or "") for r in conn.execute("SELECT citekey, year FROM papers")}
    batch = set(citekeys)
    sims = _cosines([r["statement"] for r in rows]) if rows else None
    pairs: dict[tuple[int, int], float] = {}  # (judging finding, other finding) -> score
    for i, f in enumerate(rows):
        if f["citekey"] not in batch:
            continue
        sv_f, fam_f = set(_values(f["state_variable"])), families(f["area"])
        scored = []
        for j, g in enumerate(rows):
            if g["citekey"] == f["citekey"]:
                continue
            a, b = (f["citekey"], f["gid"]), (g["citekey"], g["gid"])
            if (*a, *b) in linked or (*b, *a) in linked:
                continue
            sv_g = set(_values(g["state_variable"]))
            if sv_f and sv_g and not sv_f & sv_g:
                continue
            sim = float(sims[i, j]) if sims is not None else _jaccard(f["statement"], g["statement"])
            scored.append((sim + (0.1 if fam_f & families(g["area"]) else 0) + (0.05 if sv_f & sv_g else 0), j))
        scored.sort(reverse=True)
        for s, j in scored[:k]:
            g = rows[j]
            newer = (year.get(g["citekey"], ""), g["citekey"]) > (year.get(f["citekey"], ""), f["citekey"])
            judge, other = (j, i) if g["citekey"] in batch and newer else (i, j)
            pairs[(judge, other)] = max(s, pairs.get((judge, other), 0))
    out: dict[str, list[dict]] = {key: [] for key in citekeys}
    by_judge: dict[int, list[tuple[float, int]]] = {}
    for (judge, other), s in pairs.items():
        by_judge.setdefault(judge, []).append((s, other))
    for i, f in enumerate(rows):
        if f["citekey"] in batch:
            cands = sorted(by_judge.get(i, []), reverse=True)
            out[f["citekey"]].append({**_brief(f), "candidates": [dict(_brief(rows[j]), score=round(s, 3))
                                                                  for s, j in cands]})
    return out


def cmd_candidates(conn, citekeys: list[str], k: int) -> int:
    known = {r[0] for r in conn.execute("SELECT DISTINCT citekey FROM verified_findings")}
    missing = [c for c in citekeys if c not in known]
    if missing:
        print(f"no verified general findings (import the lean ingest first): {', '.join(missing)}")
    keys = [c for c in citekeys if c in known]
    (WORK / "input").mkdir(parents=True, exist_ok=True)
    (WORK / "out").mkdir(parents=True, exist_ok=True)
    papers = []
    for key, fs in candidates(conn, keys, k).items():
        path = WORK / "input" / f"{key}.json"
        path.write_text(json.dumps({"citekey": key, "findings": fs}, ensure_ascii=False, indent=1), encoding="utf-8")
        pairs = sum(len(f["candidates"]) for f in fs)
        papers.append({"citekey": key, "input": str(path), "out": str(WORK / "out" / f"{key}.links.jsonl"),
                       "pairs": pairs})
        print(f"  {key}: {len(fs)} general findings, {pairs} candidate pairs")
    args = {"claimsInput": str(KB_DIR / "claims" / "input"), "findingsRoot": str(WORK), "papers": papers}
    if topic := scope(WIKI)["topic"]:  # the AC wiki has none, and keeps its own prompt
        args["topic"] = topic
    (WORK / "args.json").write_text(json.dumps(args, indent=1), encoding="utf-8")
    print(f"wrote {len(papers)} candidate files under {WORK / 'input'}; workflow args in {WORK / 'args.json'}")
    return 1 if missing else 0


def cmd_import(conn, citekeys: list[str], model: str) -> int:
    files = sorted((WORK / "out").glob("*.links.jsonl"))
    keys = citekeys or [f.name.split(".", 1)[0] for f in files]
    valid = {(r[0], r[1]) for r in conn.execute("SELECT citekey, gid FROM verified_findings")}
    now = time.strftime("%Y-%m-%d %H:%M")
    code = 0
    for key in keys:
        path = WORK / "out" / f"{key}.links.jsonl"
        if not path.exists():
            print(f"  {key}: no {path.name}")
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
            gid, other, ogid = str(d.get("gid", "")), str(d.get("other", "")), str(d.get("other_gid", ""))
            rel = str(d.get("relation", "")).strip().lower()
            try:
                conf = float(d.get("confidence"))
            except (TypeError, ValueError):
                conf = -1
            why = [w for w, cond in (
                (f"{key} {gid} is not a verified general finding", (key, gid) not in valid),
                (f"{other} {ogid} is not a verified general finding", (other, ogid) not in valid),
                (f"relation '{rel}' is not one of {', '.join(RELATIONS)}", rel not in RELATIONS),
                ("confidence is not between 0 and 1", not 0 <= conf <= 1)) if cond]
            if why:
                bad.append(f"line {n}: {'; '.join(why)}")
                continue
            rows.append((key, gid, other, ogid, rel, conf, str(d.get("note", ""))[:400],
                         "; ".join(_values(d.get("evidence"))), "; ".join(_values(d.get("other_evidence"))),
                         model, now))
        with conn:
            conn.execute("DELETE FROM finding_links WHERE citekey_a = ?", (key,))
            conn.executemany("INSERT OR REPLACE INTO finding_links (citekey_a, gid_a, citekey_b, gid_b, relation, "
                             "confidence, note, evidence_a, evidence_b, model, created) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                             rows)
            done = checks()
            kept = sum(apply_check(conn, done[x[:4]]) for x in rows if x[:4] in done)  # recorded checks stay on their links
        counts = {r: sum(x[4] == r for x in rows) for r in RELATIONS}
        print(f"  {key}: {len(rows)} links stored ({', '.join(f'{v} {r}' for r, v in counts.items() if v)})"
              + (f"; {kept} with a recorded check" if kept else "")
              + (f"; {len(bad)} lines refused: {' | '.join(bad[:3])}" if bad else ""))
        code = code or (1 if bad else 0)
    return code


def _pair(r) -> tuple:
    return (r["citekey_a"], r["gid_a"], r["citekey_b"], r["gid_b"])


def checks() -> dict[tuple, dict]:
    """pair -> its latest recorded check (<kb dir>/findings/checks.jsonl, append-only: the table is rebuilt by import)."""
    path = WORK / "checks.jsonl"
    found: dict[tuple, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                found[tuple(d["pair"])] = d
    return found


def _checked_text(d: dict) -> str:
    verdict = "confirmed" if d["relation"] == d["was"] else f"{d['was']} -> {d['relation']}"
    return f"{verdict}, {d['when'][:10]} ({d['by']}): {d['note']}"


def apply_check(conn, d: dict) -> int:
    """Put one recorded check on its link. A link judged differently since (a new import) is left unchecked."""
    a, ga, b, gb = d["pair"]
    return conn.execute("UPDATE finding_links SET relation = ?, checked = ? WHERE citekey_a = ? AND gid_a = ? AND "
                        "citekey_b = ? AND gid_b = ? AND relation IN (?, ?)",
                        (d["relation"], _checked_text(d), a, ga, b, gb, d["was"], d["relation"])).rowcount


def cmd_check(conn, link: int, verdict: str, note: str, by: str) -> int:
    r = conn.execute("SELECT * FROM finding_links WHERE id = ?", (link,)).fetchone()
    if r is None:
        print(f"no link {link}")
        return 1
    verdict = verdict.strip().lower()
    if verdict != "confirmed" and verdict not in RELATIONS:
        print(f"the verdict is 'confirmed' or one of {', '.join(RELATIONS)}")
        return 1
    earlier = checks().get(_pair(r))
    was = earlier["was"] if earlier and earlier["relation"] == r["relation"] else r["relation"]
    d = {"pair": list(_pair(r)), "was": was, "relation": r["relation"] if verdict == "confirmed" else verdict,
         "note": note.strip(), "by": by, "when": time.strftime("%Y-%m-%dT%H:%M:%S")}
    WORK.mkdir(parents=True, exist_ok=True)
    with open(WORK / "checks.jsonl", "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(d, ensure_ascii=False) + "\n")
    with conn:
        apply_check(conn, d)
    print(f"  {link}: {r['citekey_a']} {r['gid_a']} and {r['citekey_b']} {r['gid_b']}: {_checked_text(d)}")
    return 0


def cmd_conflicts(conn, everything: bool) -> int:
    """The conflict links to check, each with both statements, scope and the spans of their evidence."""
    rows = conn.execute("SELECT * FROM finding_links WHERE relation = 'conflicts'" + ("" if everything else " AND checked IS NULL")
                        + " ORDER BY confidence DESC, id").fetchall()
    print(f"{len(rows)} conflict links" + ("" if everything else " not checked yet"))
    for r in rows:
        print(f"\n== {r['id']} (confidence {r['confidence']:.2f}) {r['checked'] or 'not checked'}\n   judge's note: {r['note']}")
        for k, gid in ((r["citekey_a"], r["gid_a"]), (r["citekey_b"], r["gid_b"])):
            f = conn.execute("SELECT * FROM general_findings WHERE citekey = ? AND gid = ?", (k, gid)).fetchone()
            if f is None:
                print(f"   {k} {gid}: no such finding any more")
                continue
            scope = " | ".join(str(f[c] or "") for c in ("species", "area", "layer", "cell_type", "state_variable", "direction"))
            print(f"   {k} {gid} [{scope}]: {f['statement']}\n      other states: {f['other_states'] or '-'}")
            for cid in _values(f["evidence"]):
                c = conn.execute("SELECT * FROM claims WHERE citekey = ? AND cid = ?", (k, cid)).fetchone()
                if c is not None:
                    flag = "" if c["verified_span"] and c["verified_support"] else " [flagged]"
                    print(f"      {cid} {c['role'] or ''} {c['figure'] or ''}{flag}: {c['span']}")
    return 0


def cmd_show(conn, key: str) -> int:
    rows = conn.execute("SELECT * FROM finding_links WHERE (citekey_a = ? OR citekey_b = ?) AND relation != "
                        "'unrelated' ORDER BY relation, confidence DESC", (key, key)).fetchall()
    print(f"# {key}: {len(rows)} links (unrelated pairs not shown)")
    for r in rows:
        mine, other = ((r["gid_a"], (r["citekey_b"], r["gid_b"])) if r["citekey_a"] == key
                       else (r["gid_b"], (r["citekey_a"], r["gid_a"])))
        print(f"- {mine} {r['relation']} {other[0]} {other[1]} (confidence {r['confidence']:.2f}): {r['note']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik findings", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("candidates", help="each paper's candidate pairs, and the link-findings workflow's args")
    p.add_argument("citekeys", nargs="+")
    p.add_argument("--k", type=int, default=6, help="candidates per general finding (default 6)")
    p = sub.add_parser("import", help="store the workflow's judgments in finding_links")
    p.add_argument("citekeys", nargs="*")
    p.add_argument("--model", default="claude", help="the judging model, recorded with each link")
    p = sub.add_parser("show", help="a paper's links")
    p.add_argument("citekey")
    p = sub.add_parser("conflicts", help="the conflict links not checked yet, with both statements and their evidence")
    p.add_argument("--all", action="store_true", help="checked ones too")
    p = sub.add_parser("check", help="record a check of one link")
    p.add_argument("link", type=int)
    p.add_argument("verdict", help="'confirmed', or the relation it should have had")
    p.add_argument("--note", required=True)
    p.add_argument("--by", default="agent")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    from . import claims
    claims.migrate(conn)  # general_findings and its views
    migrate(conn)
    if args.cmd == "candidates":
        return cmd_candidates(conn, args.citekeys, args.k)
    if args.cmd == "import":
        return cmd_import(conn, args.citekeys, args.model)
    if args.cmd == "conflicts":
        return cmd_conflicts(conn, args.all)
    if args.cmd == "check":
        return cmd_check(conn, args.link, args.verdict, args.note, args.by)
    return cmd_show(conn, args.citekey)


if __name__ == "__main__":
    sys.exit(main())
