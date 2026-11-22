"""Check Jev's abstract-level facet answers against two blind readers of the same abstracts.

  litwik tag_audit prepare [--name tagaudit] [--n 120] [--batch 30] [--seed 20261120] [--prefix snow3-]
                                       [--qset FILE] [--targeted K] [--exclude NAME ...]
      Draws --n random included papers, optionally only those whose screened_by starts with --prefix. Papers used
      by earlier runs named in --exclude are left out.
      --targeted K adds K papers to each failure-mode stratum in TARGETS, picked using the baseline (live) answers
      and the screeners' themes. The strata are stored in <name>-strata.json and are never shown to the readers.
      --reuse NAME ... takes the papers (and strata) of earlier runs instead of drawing new ones. --only Q ... asks the
      readers only those questions; compare then scores only those.
      Writes to <kb dir>/tagaudit/:
        - <name>-NNN.jsonl: the batches, shuffled;
        - <name>-questions.json: the wording under test, taken from --qset;
        - <name>-ids.txt: the paper IDs, for `facets.py ask --ids`.
  Then run workflows/tag-audit.js, with defsFile = <name>-questions.json. Two blind readers per batch write
  <batch>-a.jsonl and <batch>-b.jsonl.
  For a draft wording, also ask Jev:
      facets.py ask --qset FILE --set facets --sample included --ids <name>-ids.txt
  litwik tag_audit compare [--name tagaudit] [--qset FILE] [--baseline FILE]
      Compares Jev (the pinned model, the --qset wording) with each reader and with the readers' consensus, per
      question and per tag. With strata, it also reports the random papers alone and the targeted checks against the
      --baseline wording. Writes discovery/facets-tag-audit-<date>-<name>.md. For the live question file with every
      tag question, it also writes discovery/facets-tag-audit.json, which `facets.py tags` reads.
  litwik tag_audit pool --runs NAME ... [--qset FILE]
      Pools the random papers of several runs per tag. It uses only runs whose readers saw the current wording of every
      question behind the tag. Writes discovery/facets-tag-audit-<date>-pooled.md, and for the live question file
      discovery/facets-tag-audit.json, so the tag summary shows the pooled numbers.

The readers are Claude agents reading the same title and abstract with the same question wording. They are not
ground truth. The numbers say whether Jev reads an abstract the way a careful reader does; the readers' agreement
with each other is the ceiling.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

from .common import DISCOVERY, KB_DIR, connect, migrate_candidates
from .facets import MODEL, QSET_PATH, flatten, load_answers, load_qset

AUDIT_DIR = KB_DIR / "tagaudit"
THRESHOLD = 0.5  # same as facets.py tags
SPECIES_TAG = {"mouse": "mouse", "rat": "rat", "ferret": "ferret", "gerbil": "gerbil", "cat": "cat",
               "marmoset": "marmoset", "macaque_or_other_monkey": "macaque", "bat": "bat", "songbird": "songbird",
               "insect": "insect", "human": "human"}
# failure modes found by the first audit (2026-11-20): stratum -> (focus question, test on baseline answers f and themes)
TARGETS = {
    "context-yes": ("task_context_or_rules", lambda f, th: f.get("task_context_or_rules", 0) >= THRESHOLD),
    "engagement-yes": ("task_engagement", lambda f, th: f.get("task_engagement", 0) >= THRESHOLD),
    "expectation-conditioning": ("stimulus_expectation", lambda f, th: f.get("stimulus_expectation", 0) >= THRESHOLD
                                 and "reward-learning" in th and "expectation-prediction" not in th),
    "arousal-theme-no": ("arousal", lambda f, th: f.get("arousal", 1) < THRESHOLD and "arousal-pupil" in th),
    "selfgen-theme-no": ("motor_prediction", lambda f, th: f.get("motor_prediction", 1) < THRESHOLD
                         and "self-generated-sound" in th),
    # added for the attention rewording (2026-11-20): likely misses, and the papers Jev tags
    "attention-theme-no": ("selective_attention", lambda f, th: f.get("selective_attention", 1) < THRESHOLD
                           and "attention" in th),
    "attention-yes": ("selective_attention", lambda f, th: f.get("selective_attention", 0) >= THRESHOLD),
}


def tag_questions(qset: dict) -> dict[str, dict]:
    """Facet questions that feed a tag in tag_map, in this question file's wording."""
    facets = set(qset["sets"]["facets"])
    names = sorted({f.split("=")[0] for feats in qset["tag_map"].values() for f in feats if f.split("=")[0] in facets})
    return {n: qset["questions"][n] for n in names}


def tags_of(qset: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for tag, feats in qset["tag_map"].items():
        for f in feats:
            out.setdefault(f.split("=")[0], []).append(tag)
    return out


def questions_file(name: str) -> Path:
    p = AUDIT_DIR / f"{name}-questions.json"
    return p if p.exists() else AUDIT_DIR / "questions.json"  # the first run (2026-11-20) used questions.json


def run_ids(name: str) -> set[str]:
    ids = set()
    for f in AUDIT_DIR.glob(f"{name}-[0-9][0-9][0-9].jsonl"):
        ids |= {json.loads(line)["openalex"] for line in f.read_text(encoding="utf-8").splitlines() if line.strip()}
    return ids


def cmd_prepare(conn, qset: dict, baseline: dict, args) -> None:
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    qs = tag_questions(qset)
    if args.only:
        unknown = set(args.only) - set(qs)
        if unknown:
            sys.exit(f"prepare: not tag questions: {sorted(unknown)}")
        qs = {k: v for k, v in qs.items() if k in args.only}
    defs = {k: {f: q[f] for f in ("type", "instructions", "criteria") if f in q} for k, q in qs.items()}
    (AUDIT_DIR / f"{args.name}-questions.json").write_text(json.dumps({"version": qset["version"], "questions": defs},
                                                                      indent=1, ensure_ascii=False), encoding="utf-8")
    rng = random.Random(args.seed)
    where = "decision = 'include' AND duplicate_of IS NULL" + (" AND screened_by LIKE ?" if args.prefix else "")
    rows = conn.execute(f"SELECT openalex, title, year, venue, type, abstract, themes FROM candidates WHERE {where} "
                        "ORDER BY openalex", ((args.prefix + "%",) if args.prefix else ())).fetchall()
    skip = set().union(*(run_ids(n) for n in args.exclude)) if args.exclude else set()
    if args.reuse:  # the papers of earlier runs, keeping their strata
        chosen: dict[str, str] = {}
        for run in args.reuse:
            sp = AUDIT_DIR / f"{run}-strata.json"
            labels = json.loads(sp.read_text(encoding="utf-8"))["papers"] if sp.exists() else {}
            for oa in sorted(run_ids(run)):
                chosen.setdefault(oa, labels.get(oa, "random"))
    else:
        eligible = [r for r in rows if r["openalex"] not in skip]
        chosen = {r["openalex"]: "random" for r in rng.sample(eligible, min(args.n, len(eligible)))}
    if args.targeted:  # targeted papers come from all includes not already chosen or excluded
        base = load_answers(conn, tag_questions(baseline), MODEL, complete=False)
        bqs = tag_questions(baseline)
        for stratum in args.targets or list(TARGETS):
            _, test = TARGETS[stratum]
            pool = [r for r in rows if r["openalex"] not in chosen and r["openalex"] not in skip
                    and r["openalex"] in base
                    and test(flatten(base[r["openalex"]], bqs), set((r["themes"] or "").split(";")))]
            for r in rng.sample(pool, min(args.targeted, len(pool))):
                chosen[r["openalex"]] = stratum
            print(f"prepare: {stratum}: {min(args.targeted, len(pool))} of {len(pool)} eligible")
    picked = [r for r in rows if r["openalex"] in chosen]
    rng.shuffle(picked)
    for old in AUDIT_DIR.glob(f"{args.name}-[0-9][0-9][0-9].jsonl"):
        old.unlink()
    for i in range(0, len(picked), args.batch):
        with (AUDIT_DIR / f"{args.name}-{i // args.batch + 1:03d}.jsonl").open("w", encoding="utf-8") as f:
            for r in picked[i:i + args.batch]:
                f.write(json.dumps({"openalex": r["openalex"], "title": r["title"], "year": r["year"],
                                    "venue": r["venue"], "type": r["type"],
                                    "abstract": (r["abstract"] or "(no abstract available)")[:6000]},
                                   ensure_ascii=False) + "\n")
    (AUDIT_DIR / f"{args.name}-strata.json").write_text(json.dumps(
        {"seed": args.seed, "baseline": baseline["version"], "tested": qset["version"], "papers": chosen,
         "focus": {s: q for s, (q, _) in TARGETS.items()}}, indent=1), encoding="utf-8")
    (AUDIT_DIR / f"{args.name}-ids.txt").write_text("\n".join(r["openalex"] for r in picked) + "\n", encoding="utf-8")
    print(f"prepare: {len(picked)} papers ({Counter(chosen.values())}) in {-(-len(picked) // args.batch)} batches "
          f"under {AUDIT_DIR}; {len(qs)} questions ({qset['version']}) in {args.name}-questions.json")


def kappa(x: list[bool], y: list[bool]) -> float | None:
    n = len(x)
    if not n:
        return None
    po = sum(a == b for a, b in zip(x, y)) / n
    px, py = sum(x) / n, sum(y) / n
    pe = px * py + (1 - px) * (1 - py)
    return None if pe >= 1 else (po - pe) / (1 - pe)


def fmt_k(k: float | None) -> str:
    return "n/a" if k is None else f"{k:.2f}"


def pct(x: int, y: int) -> str:
    return "n/a" if not y else f"{x / y:.0%}"


def read_jsonl(path: Path) -> dict[str, dict]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out[d["openalex"]] = d
    return out


def stats(papers, get_a, get_b, get_j) -> dict:
    xa = [bool(get_a(p)) for p in papers]
    xb = [bool(get_b(p)) for p in papers]
    xj = [bool(get_j(p)) for p in papers]
    cons = [(j, x) for j, x, y in zip(xj, xa, xb) if x == y]
    return {"n": len(papers), "a": sum(xa), "b": sum(xb), "j": sum(xj), "ab": kappa(xa, xb), "ja": kappa(xj, xa),
            "jb": kappa(xj, xb), "agree": sum(x == y for x, y in zip(xa, xb)), "n_cons": len(cons),
            "tp": sum(j and c for j, c in cons), "fp": sum(j and not c for j, c in cons),
            "fn": sum(c and not j for j, c in cons), "jc": kappa([j for j, _ in cons], [c for _, c in cons])}


def tag_table(rows) -> list[str]:
    out = ["| Tag | Yes: A / B / Jev | TP / FP / FN | Precision | Recall | Kappa Jev-consensus |", "|---|---|---|---|---|---|"]
    return out + [f"| {tg} | {s['a']} / {s['b']} / {s['j']} | {s['tp']} / {s['fp']} / {s['fn']} | "
                  f"{pct(s['tp'], s['tp'] + s['fp'])} | {pct(s['tp'], s['tp'] + s['fn'])} | {fmt_k(s['jc'])} |"
                  for tg, s in rows if s["a"] or s["b"] or s["j"]]


def cmd_compare(conn, qset: dict, baseline: dict, args) -> None:
    saw = json.loads(questions_file(args.name).read_text(encoding="utf-8"))["questions"]
    qs = {k: v for k, v in tag_questions(qset).items() if k in saw}  # only what the readers were asked
    stale = [k for k in qs if k not in saw or any(saw[k].get(f) != qs[k].get(f) for f in ("instructions", "criteria"))]
    if stale:
        print(f"compare: the readers saw different wording for {stale}; Jev's answers use the --qset wording")
    a, b = {}, {}
    for fa in sorted(AUDIT_DIR.glob(f"{args.name}-[0-9][0-9][0-9]-a.jsonl")):
        fb = fa.with_name(fa.name[:-len("-a.jsonl")] + "-b.jsonl")
        if not fb.exists():
            print(f"compare: {fb.name} missing; skipping {fa.name}")
            continue
        a |= read_jsonl(fa)
        b |= read_jsonl(fb)
    jev = load_answers(conn, qs, MODEL, complete=False)
    papers = sorted(p for p in set(a) & set(b) if all(k in jev.get(p, {}) for k in qs))
    if not papers:
        sys.exit("compare: no paper has answers from both readers and from Jev for every question")
    strata_path = AUDIT_DIR / f"{args.name}-strata.json"
    strata = json.loads(strata_path.read_text(encoding="utf-8")) if strata_path.exists() else None
    tagmap = tags_of(qset)
    ans = lambda r, k: r["answers"].get(k)  # noqa: E731
    cuts, bcuts = qset.get("thresholds", {}), baseline.get("thresholds", {})  # per-question cuts, as in facets.py tags
    cut = lambda k: cuts.get(k, THRESHOLD)  # noqa: E731

    hard = Counter()
    for r in list(a.values()) + list(b.values()):
        for k in qs:
            if k.replace("_", " ") in (r.get("notes") or "").replace("_", " "):
                hard[k] += 1

    def question_rows(ps):
        out = []
        for k, q in qs.items():
            if q["type"] != "noul":
                continue
            out.append((k, ", ".join(tagmap.get(k, [])),
                        stats(ps, lambda p: ans(a[p], k), lambda p: ans(b[p], k),
                              lambda p: jev[p][k]["noul"] >= cut(k))))
        return out

    def jev_tag(p: str, feats: list[str]) -> bool:
        f = flatten(jev[p], qs)
        return any(f.get(x, 0.0) >= cut(x.split("=")[0]) for x in feats)

    def reader_tag(r: dict, feats: list[str]) -> bool:
        hit = False
        for x in feats:
            base, _, opt = x.partition("=")
            v = r["answers"].get(base)
            hit |= (v == opt) if opt else bool(v)
        return hit

    def tag_rows(ps):
        return [(tg, stats(ps, lambda p, f=feats: reader_tag(a[p], f), lambda p, f=feats: reader_tag(b[p], f),
                           lambda p, f=feats: jev_tag(p, f)))
                for tg, feats in qset["tag_map"].items() if all(x.split("=")[0] in qs for x in feats)]

    qrows, trows = question_rows(papers), tag_rows(papers)

    species_lines: list[str] = []
    if "species" in qs:
        def jev_species(p: str) -> str | None:
            opt, pr = max(jev[p]["species"]["probabilities"].items(), key=lambda kv: kv[1])
            return opt if pr >= THRESHOLD else None

        sp_a = [ans(a[p], "species") for p in papers]
        sp_b = [ans(b[p], "species") for p in papers]
        sp_cons = [(jev_species(p), x) for p, x, y in zip(papers, sp_a, sp_b) if x == y]
        tag = lambda o: SPECIES_TAG.get(o or "", "no species tag")  # noqa: E731
        confusions = Counter(f"{tag(c)} (readers) / {tag(j)} (Jev)" for j, c in sp_cons if tag(j) != tag(c))
        species_lines = [
            "", "## Species", "",
            f"- Readers chose the same main species for {sum(x == y for x, y in zip(sp_a, sp_b))} of {len(papers)} papers.",
            f"- Where they agree ({len(sp_cons)} papers), Jev's species tag matches theirs for "
            f"{sum(tag(j) == tag(c) for j, c in sp_cons)} (no tag counts as a match when the readers' choice has no tag: "
            "several species, no subjects, not stated, other animals).",
            "- Disagreements (readers' tag / Jev's tag): " + ("; ".join(f"{k} x{v}" for k, v in confusions.most_common())
                                                             or "none") + "."]

    today = time.strftime("%Y-%m-%d")
    live = Path(args.qset).resolve() == QSET_PATH.resolve()
    sample_note = ("a random sample" if not strata else
                   f"a sample of {sum(1 for p in papers if strata['papers'].get(p) == 'random')} random papers plus "
                   f"{sum(1 for p in papers if strata['papers'].get(p, 'random') != 'random')} papers targeted at the "
                   "failure modes of the earlier wording (so the totals over-represent hard cases)")
    lines = [f"# Jev tag audit, question set {qset['version']} ({today})", "",
             f"Generated by `litwik tag_audit compare`. Jev (`{MODEL}`) answered from title and abstract with the "
             f"wording of `{qset['version']}`. Two Claude readers (A and B) answered the same {len(qs)} questions blind, "
             f"from the same title and abstract and the same wording, on {sample_note} of {len(papers)} included papers. "
             "The readers are not ground truth. Their agreement with each other (A-B kappa) is the ceiling for how "
             "consistently a question can be answered from an abstract.", "",
             "Columns: how many papers each reader and Jev said yes to; Cohen's kappa between the readers and between "
             "Jev and each reader; and, on the papers where the readers agree, Jev's hits (TP), extra tags (FP) and "
             f"misses (FN). Jev says yes at probability >= {THRESHOLD}"
             + (f", or at the question file's own cuts ({', '.join(f'{k} {v}' for k, v in cuts.items())})" if cuts else "")
             + ", as in `facets.py tags`.", "",
             "| Question | Tag | Yes: A / B / Jev | Readers agree | Kappa A-B | Kappa Jev-A / Jev-B | On consensus: TP / FP / FN | Kappa Jev-consensus |",
             "|---|---|---|---|---|---|---|---|"]
    lines += [f"| {k} | {t} | {s['a']} / {s['b']} / {s['j']} | {s['agree']}/{s['n']} | {fmt_k(s['ab'])} | "
              f"{fmt_k(s['ja'])} / {fmt_k(s['jb'])} | {s['tp']} / {s['fp']} / {s['fn']} (of {s['n_cons']}) | "
              f"{fmt_k(s['jc'])} |" for k, t, s in qrows]
    lines += ["", "## By tag", "",
              "The tags as `facets.py tags` sets them: a tag is on when any of its questions, or its species option, is "
              f"at probability >= {THRESHOLD}. On the papers where the readers agree, precision is the share of Jev's tags "
              "the readers confirm and recall is the share of the readers' tags that Jev finds.", ""] + tag_table(trows)
    if strata:
        rnd = [p for p in papers if strata["papers"].get(p) == "random"]
        lines += ["", f"### Random papers only ({len(rnd)})", ""] + tag_table(tag_rows(rnd))
        base_qs = tag_questions(baseline)
        base = load_answers(conn, base_qs, MODEL, complete=False)
        lines += ["", "## Targeted checks", "",
                  f"Papers picked for a failure mode of the baseline wording (`{baseline['version']}`). For each, the focus "
                  "question: how many the baseline and the tested wording tag, how many the readers tag where they agree, "
                  "and the tested wording's errors against the readers.", "",
                  "| Stratum | Papers | Focus question | Baseline Jev yes | Tested Jev yes | Readers yes (agreeing) | Tested: TP / FP / FN |",
                  "|---|---|---|---|---|---|---|"]
        for stratum, focus in strata["focus"].items():
            ps = [p for p in papers if strata["papers"].get(p) == stratum]
            if not ps or focus not in qs:
                continue
            s = stats(ps, lambda p: ans(a[p], focus), lambda p: ans(b[p], focus),
                      lambda p: jev[p][focus]["noul"] >= cut(focus))
            by = sum(1 for p in ps if base.get(p, {}).get(focus, {}).get("noul", 0) >= bcuts.get(focus, THRESHOLD))
            ry = sum(1 for p in ps if ans(a[p], focus) and ans(b[p], focus))
            lines.append(f"| {stratum} | {len(ps)} | {focus} | {by} | {s['j']} | {ry} (of {s['n_cons']}) | "
                         f"{s['tp']} / {s['fp']} / {s['fn']} |")
    lines += species_lines
    lines += ["", "## Questions the readers flagged as hard", "",
              ("; ".join(f"{k} {v}" for k, v in hard.most_common()) or "none") +
              " (number of reader notes naming the question).", ""]
    full = set(qs) == set(tag_questions(qset))
    # every run's report carries its run name, so runs on the same day never overwrite each other. Two earlier reports
    # predate this: facets-tag-audit-2026-11-20.md (first run, v3) and facets-tag-audit-2026-11-20-v4-draft-2026-11-20.md
    out = DISCOVERY / f"facets-tag-audit-{today}-{args.name}.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    if live and full:
        summary = {"date": today, "model": MODEL, "qset": qset["version"], "papers": len(papers),
                   "file": f"discovery/{out.name}",
                   "tags": {tg: {"tp": s["tp"], "fp": s["fp"], "fn": s["fn"], "kappa": s["jc"],
                                 "readers_kappa": s["ab"]} for tg, s in trows}}
        (DISCOVERY / "facets-tag-audit.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print("\n".join(lines[6:]))
    print(f"wrote {out}")


def cmd_pool(conn, qset: dict, args) -> None:
    """Pool the random papers of several runs, per tag, using only runs whose readers saw the current wording of every
    question behind that tag. Targeted papers are left out, so the numbers estimate the whole set of includes."""
    qs = tag_questions(qset)
    jev = load_answers(conn, qs, MODEL, complete=False)
    cuts = qset.get("thresholds", {})
    cut = lambda k: cuts.get(k, THRESHOLD)  # noqa: E731
    runs = []
    for name in args.runs:
        saw = json.loads(questions_file(name).read_text(encoding="utf-8"))["questions"]
        same = {k for k in qs if k in saw and all(saw[k].get(f) == qs[k].get(f) for f in ("instructions", "criteria"))}
        a, b = {}, {}
        for fa in sorted(AUDIT_DIR.glob(f"{name}-[0-9][0-9][0-9]-a.jsonl")):
            fb = fa.with_name(fa.name[:-len("-a.jsonl")] + "-b.jsonl")
            if fb.exists():
                a |= read_jsonl(fa)
                b |= read_jsonl(fb)
        sp = AUDIT_DIR / f"{name}-strata.json"
        strata = json.loads(sp.read_text(encoding="utf-8"))["papers"] if sp.exists() else {}
        runs.append((name, same, a, b, [p for p in a if p in b and strata.get(p, "random") == "random"]))

    def reader_tag(r: dict, feats: list[str]) -> bool:
        hit = False
        for x in feats:
            base, _, opt = x.partition("=")
            v = r["answers"].get(base)
            hit |= (v == opt) if opt else bool(v)
        return hit

    rows = []
    for tg, feats in qset["tag_map"].items():
        bases = {x.split("=")[0] for x in feats}
        if not bases <= set(qs):
            continue
        pts: dict[str, tuple] = {}
        used = []
        for name, same, a, b, papers in runs:
            if not bases <= same:
                continue
            used.append(name)
            for p in papers:  # a later run overrides an earlier one for the same paper
                if p in jev and all(k in jev[p] for k in bases):
                    f = flatten(jev[p], qs)
                    pts[p] = (reader_tag(a[p], feats), reader_tag(b[p], feats),
                              any(f.get(x, 0.0) >= cut(x.split("=")[0]) for x in feats))
        if pts:
            ps = list(pts)
            rows.append((tg, stats(ps, lambda p: pts[p][0], lambda p: pts[p][1], lambda p: pts[p][2]), used))
    today = time.strftime("%Y-%m-%d")
    out = DISCOVERY / f"facets-tag-audit-{today}-pooled.md"
    lines = [f"# Jev tag audit, pooled, question set {qset['version']} ({today})", "",
             f"Generated by `litwik tag_audit pool --runs {' '.join(args.runs)}`. For each tag: the random (not "
             "targeted) papers of every run whose two blind readers saw the current wording of all the questions behind "
             "the tag. Jev's answers use the current wording and cuts "
             f"({', '.join(f'{k} {v}' for k, v in cuts.items()) or 'none'}; {THRESHOLD} otherwise). Runs that helped "
             "choose a cut make that tag's numbers slightly optimistic; the per-run reports give each sample alone.", "",
             "| Tag | Papers | Runs | Yes: A / B / Jev | TP / FP / FN | Precision | Recall | Kappa Jev-consensus | Kappa A-B |",
             "|---|---|---|---|---|---|---|---|---|"]
    lines += [f"| {tg} | {s['n']} | {', '.join(u)} | {s['a']} / {s['b']} / {s['j']} | {s['tp']} / {s['fp']} / {s['fn']} | "
              f"{pct(s['tp'], s['tp'] + s['fp'])} | {pct(s['tp'], s['tp'] + s['fn'])} | {fmt_k(s['jc'])} | {fmt_k(s['ab'])} |"
              for tg, s, u in rows]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if Path(args.qset).resolve() == QSET_PATH.resolve():
        summary = {"date": today, "model": MODEL, "qset": qset["version"], "pooled": True, "runs": args.runs,
                   "papers": max(s["n"] for _, s, _ in rows), "file": f"discovery/{out.name}",
                   "tags": {tg: {"tp": s["tp"], "fp": s["fp"], "fn": s["fn"], "n": s["n"], "kappa": s["jc"],
                                 "readers_kappa": s["ab"], "runs": u} for tg, s, u in rows}}
        (DISCOVERY / "facets-tag-audit.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print("\n".join(lines[4:]))
    print(f"wrote {out}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Jev's facet answers against blind readers.")
    parser.add_argument("step", choices=["prepare", "compare", "pool"])
    parser.add_argument("--runs", nargs="*", default=[], help="pool: the runs to pool, oldest first")
    parser.add_argument("--name", default="tagaudit", help="run name: prefix of the batch and answer files")
    parser.add_argument("--n", type=int, default=120, help="prepare: random papers")
    parser.add_argument("--batch", type=int, default=30)
    parser.add_argument("--seed", type=int, default=20261120)
    parser.add_argument("--prefix", help="prepare: only includes whose screened_by starts with this")
    parser.add_argument("--targeted", type=int, default=0, help="prepare: papers per failure-mode stratum")
    parser.add_argument("--exclude", nargs="*", default=[], help="prepare: leave out papers of these earlier runs")
    parser.add_argument("--reuse", nargs="*", default=[], help="prepare: take the papers (and strata) of these earlier runs")
    parser.add_argument("--only", nargs="*", default=[], help="prepare: ask the readers only these questions")
    parser.add_argument("--targets", nargs="*", default=[], help=f"prepare: which strata --targeted draws "
                        f"(default all: {', '.join(TARGETS)})")
    parser.add_argument("--qset", default=str(QSET_PATH), help="the question wording under test")
    parser.add_argument("--baseline", default=str(QSET_PATH), help="the wording the strata and targeted checks use")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    qset, baseline = load_qset(args.qset), load_qset(args.baseline)
    conn = connect()
    migrate_candidates(conn)
    if args.step == "prepare":
        cmd_prepare(conn, qset, baseline, args)
    elif args.step == "pool":
        if not args.runs:
            sys.exit("pool: name the runs with --runs")
        cmd_pool(conn, qset, args)
    else:
        cmd_compare(conn, qset, baseline, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
