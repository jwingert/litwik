"""Citation snowballing at scale (CLAUDE.md section 6, Discovery), free via Europe PMC.

Usage (each step resumes where it stopped):
  litwik snowball links            reference + citation lists of included, unexpanded papers,
                                               and the citation lists again after 28 days
  litwik snowball fetch            metadata and abstracts for linked works not yet candidates
  litwik snowball rank [--recall 0.95 | --depth 0.2] [--dry-run]
                                               rank every undecided candidate; above the cut -> pending
  litwik snowball sample [--per-stratum 100] [--prefix calib]
                                               stratified random sample across rank strata, as screening batches
  litwik snowball merge [--prefix calib]
                                               combine two independent screenings of those batches
  litwik snowball calib [--prefix calib]
                                               in-scope rate per stratum, estimated total, screener agreement

`links` stores ground-truth citation edges (citing -> cited, Europe PMC IDs such as MED:25162524)
in the cite_edges table, which the knowledge base reuses as its citation graph.

`rank` trains a logistic regression on every include/exclude decision so far, using the paper's
embedding plus how many included papers it is linked to, and picks the cutoff that keeps the target
share of known in-scope papers in cross-validation. Candidates above it (plus a random audit sample
below it) go to screening. This is the prioritized-screening approach of systematic-review tools.

The earlier decisions come from topic searches, not from the snowball pool, so their recall estimate
may not transfer. The calibration steps fix that: `sample` draws a stratified random sample of the
pool across rank strata, two screeners judge it independently (workflows/dual-screen.js),
`merge` keeps agreements and sends disagreements to adjudication (workflows/adjudicate.js), and
`calib` estimates the in-scope rate per stratum, the total in scope and the screeners' agreement.
Once the sample is imported, `rank` also requires the cut to keep the target share of the sample's
in-scope papers, weighted by inverse sampling probability.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import random
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np

from .common import DISCOVERY, KB_DIR, connect, migrate_candidates
from .discover import BATCH_DIR, add_row, epmc_get, epmc_links, epmc_row, now

THREADS = 8
AUDIT_FRACTION = 0.02
MIN_EACH = 10  # decisions of each kind before `rank` fits its classifier
POOL = "decision IS NULL AND status IN ('harvested', 'parked', 'pending')"  # every undecided candidate
CALIB_DIR = KB_DIR / "calib"  # the two independent screenings of each calibration batch
DECISION_DIR = KB_DIR / "decisions"
DECISIONS = ("include", "exclude", "borderline")
# Calibration strata by rank percentile of the pool: fine near the top, where the cut falls; coarse below.
STRATA = [0, .005, .01, .025, .05, .10, .20, .35, .55, .75, 1.0]
DDL = """
CREATE TABLE IF NOT EXISTS cite_edges (citing TEXT, cited TEXT, PRIMARY KEY (citing, cited));
CREATE INDEX IF NOT EXISTS cite_edges_cited ON cite_edges(cited);
CREATE TABLE IF NOT EXISTS cand_emb (openalex TEXT PRIMARY KEY, model TEXT, vec BLOB);
CREATE TABLE IF NOT EXISTS calib (openalex TEXT PRIMARY KEY, prefix TEXT, stratum INTEGER, stratum_size INTEGER,
  stratum_n INTEGER, weight REAL, score REAL, d1 TEXT, d2 TEXT, drawn TEXT);
"""


def epmc_key(row) -> str | None:
    if row["pmid"]:
        return f"MED:{row['pmid']}"
    if row["openalex"].startswith("PPR:"):
        return row["openalex"]
    return None


def cmd_links(conn, again_days: int = 28, most: int = 1000) -> None:
    """Both lists of every included paper not followed yet; and who cites the ones followed before, looked up again when
    the last look is `again_days` old, the oldest first and at most `most` in one call (updates.py counts them by the
    same rule). A paper whose lookup fails is left as it was, for the next call."""
    today = dt.date.today()
    todo = conn.execute("SELECT openalex, pmid FROM candidates WHERE decision = 'include' "
                        "AND expanded = 0 AND pmid != ''").fetchall()
    again = conn.execute("SELECT openalex, pmid FROM candidates WHERE decision = 'include' AND expanded = 1 AND pmid != '' "
                         "AND duplicate_of IS NULL AND (links_checked IS NULL OR links_checked <= ?) "
                         "ORDER BY links_checked, openalex LIMIT ?",  # (SQLite sorts NULL first)
                         ((today - dt.timedelta(days=again_days)).isoformat(), most)).fetchall()
    skipped = conn.execute("SELECT count(*) FROM candidates WHERE decision = 'include' AND expanded = 0 "
                           "AND (pmid IS NULL OR pmid = '')").fetchone()[0]
    print(f"links: {len(todo)} included papers to expand ({skipped} without a PMID are left for OpenAlex), "
          f"{len(again)} to look up again", flush=True)

    def fetch(r, kinds):
        return {kind: epmc_links(r["pmid"], kind) for kind in kinds}

    done = edges = failed = 0
    total = len(todo) + len(again)
    t0 = time.time()
    with ThreadPoolExecutor(THREADS) as pool:
        asked = {pool.submit(fetch, r, ("references", "citations")): r for r in todo}
        asked |= {pool.submit(fetch, r, ("citations",)): r for r in again}
        for fut in as_completed(asked):
            r = asked[fut]
            try:
                got = fut.result()
            except Exception as exc:  # noqa: BLE001  (one paper's lookup; the others go on)
                failed += 1
                print(f"  PMID {r['pmid']}: {type(exc).__name__}: {exc}", flush=True)
                continue
            me = f"MED:{r['pmid']}"
            pairs = [(me, f"{s}:{i}") for s, i in got.get("references", [])] + [(f"{s}:{i}", me) for s, i in got["citations"]]
            conn.executemany("INSERT OR IGNORE INTO cite_edges VALUES (?, ?)", pairs)
            conn.execute("UPDATE candidates SET expanded = 1, links_checked = ? WHERE openalex = ?", (today.isoformat(), r["openalex"]))
            conn.commit()
            done += 1
            edges += len(pairs)
            if done % 100 == 0:
                rate = done / (time.time() - t0)
                print(f"  {done}/{total} papers, {edges} edges, ~{(total - done) / rate / 60:.0f} min left", flush=True)
    print(f"links: {done} papers looked up, {edges} edges read"
          + (f"; {failed} lookup{'' if failed == 1 else 's'} failed, to be tried again next time" if failed else ""), flush=True)


def cmd_fetch(conn) -> None:
    have = {f"MED:{r[0]}" for r in conn.execute("SELECT pmid FROM candidates WHERE pmid != ''")}
    have |= {r[0] for r in conn.execute("SELECT openalex FROM candidates WHERE openalex LIKE 'PPR:%'")}
    ends = {e for row in conn.execute("SELECT citing, cited FROM cite_edges") for e in row}
    todo = sorted(e for e in ends if e not in have and e.split(":")[0] in ("MED", "PPR"))
    rnd = (conn.execute("SELECT max(round) FROM candidates").fetchone()[0] or 0) + 1
    print(f"fetch: {len(todo)} linked works are not yet candidates (round {rnd})", flush=True)
    chunks = [todo[i:i + 100] for i in range(0, len(todo), 100)]

    def get(chunk):
        src = chunk[0].split(":")[0]
        ids = [c.split(":", 1)[1] for c in chunk if c.startswith(src + ":")]
        q = f"EXT_ID:({' OR '.join(ids)}) AND SRC:{src}"
        res = epmc_get("/search", {"query": q, "resultType": "core", "format": "json", "pageSize": 100})
        return (res.get("resultList") or {}).get("result") or []

    # keep each chunk single-source so the SRC filter applies to every ID in it
    chunks = [[c for c in ch if c.startswith(s)] for ch in chunks for s in ("MED:", "PPR:")]
    chunks = [c for c in chunks if c]
    added = skipped = 0
    t0 = time.time()
    with ThreadPoolExecutor(THREADS) as pool:
        for n, fut in enumerate(as_completed(pool.submit(get, ch) for ch in chunks), 1):
            for res in fut.result():
                r = epmc_row(res)
                if r is None:
                    skipped += 1
                elif add_row(conn, r, "snowball", rnd):
                    added += 1
            conn.commit()
            if n % 100 == 0:
                rate = n / (time.time() - t0)
                print(f"  {n}/{len(chunks)} requests, {added} added, ~{(len(chunks) - n) / rate / 60:.0f} min left", flush=True)
    print(f"fetch: {added} new candidates, {skipped} skipped (editorials, comments, errata)", flush=True)


def embeddings(conn, rows) -> np.ndarray:
    """Cached document embeddings of title + abstract (same model and text as the prefilter)."""
    from .common import EMBED_MODEL
    from .search import embedder

    cached = {r[0]: np.frombuffer(r[1], dtype="float32") for r in conn.execute(
        "SELECT openalex, vec FROM cand_emb WHERE model = ?", (EMBED_MODEL,))}
    missing = [r for r in rows if r["openalex"] not in cached]
    if missing:
        model = embedder()
        t0 = time.time()
        for i in range(0, len(missing), 2048):
            part = missing[i:i + 2048]
            vecs = model.encode([f"{r['title']}. {(r['abstract'] or '')[:3000]}" for r in part],
                                batch_size=32, normalize_embeddings=True)
            conn.executemany("INSERT OR REPLACE INTO cand_emb VALUES (?, ?, ?)",
                             [(r["openalex"], EMBED_MODEL, v.astype("float32").tobytes()) for r, v in zip(part, vecs)])
            conn.commit()
            for r, v in zip(part, vecs):
                cached[r["openalex"]] = v.astype("float32")
            done = min(i + 2048, len(missing))
            left = (len(missing) - done) / (done / (time.time() - t0)) / 60
            print(f"  embedded {done}/{len(missing)}, ~{left:.0f} min left", flush=True)
    return np.stack([cached[r["openalex"]] for r in rows])


def link_counts(conn) -> dict[str, int]:
    """How many included papers each work cites or is cited by (keys such as MED:25162524)."""
    inc = {f"MED:{r[0]}" for r in conn.execute("SELECT pmid FROM candidates WHERE decision = 'include' AND pmid != ''")}
    counts: dict[str, int] = {}
    for a, b in conn.execute("SELECT citing, cited FROM cite_edges"):
        if b in inc:
            counts[a] = counts.get(a, 0) + 1
        if a in inc:
            counts[b] = counts.get(b, 0) + 1
    return counts


def fit_logreg(x: np.ndarray, y: np.ndarray, l2: float = 1e-2, iters: int = 400) -> np.ndarray:
    w = np.zeros(x.shape[1])
    pos = y.mean()
    sw = np.where(y == 1, 0.5 / pos, 0.5 / (1 - pos))  # balance classes
    for _ in range(iters):  # plain gradient descent with a fixed step on standardized features
        p = 1 / (1 + np.exp(-(x @ w)))
        grad = x.T @ (sw * (p - y)) / len(y) + l2 * w
        w -= 2.0 * grad
    return w


def wquantile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    """Weighted quantile: the smallest value v whose weight share strictly below v is under q."""
    order = np.argsort(values)
    v, c = values[order], np.cumsum(weights[order]) / weights.sum()
    return float(v[min(int(np.searchsorted(c, q, side="left")), len(v) - 1)])


def cmd_rank(conn, recall: float, dry_run: bool, depth: float | None = None) -> None:
    labeled = conn.execute("SELECT openalex, pmid, title, abstract, decision FROM candidates "
                           "WHERE decision IN ('include', 'exclude')").fetchall()
    unl = conn.execute(f"SELECT openalex, pmid, title, abstract FROM candidates WHERE {POOL}").fetchall()
    if not unl:
        print("rank: nothing to rank")
        return
    included = sum(r["decision"] == "include" for r in labeled)
    print(f"rank: {len(labeled)} labeled ({included} include), {len(unl)} undecided to rank", flush=True)
    if min(included, len(labeled) - included) < MIN_EACH:
        sys.exit(f"rank: the ranking is learned from decisions, and needs at least {MIN_EACH} included and {MIN_EACH} excluded papers "
                 f"({included} and {len(labeled) - included} so far). Screen a first batch, then rank.")
    counts = link_counts(conn)

    def feats(rows):
        links = np.array([counts.get(epmc_key(r) or "", 0) for r in rows], dtype="float32")
        return np.hstack([embeddings(conn, rows), np.log1p(links)[:, None]])

    xl, xu = feats(labeled), feats(unl)
    y = np.array([r["decision"] == "include" for r in labeled], dtype=float)
    mu, sd = xl.mean(0), xl.std(0) + 1e-6
    xl_ = np.hstack([(xl - mu) / sd, np.ones((len(xl), 1))])
    xu_ = np.hstack([(xu - mu) / sd, np.ones((len(xu), 1))])

    oof = np.zeros(len(y))  # out-of-fold scores give an honest recall estimate for the cutoff
    folds = np.arange(len(y)) % 5
    np.random.default_rng(0).shuffle(folds)
    for f in range(5):
        w = fit_logreg(xl_[folds != f], y[folds != f])
        oof[folds == f] = xl_[folds == f] @ w
    cut_cv = float(np.quantile(oof[y == 1], 1 - recall))
    report = {"labeled": len(y), "pool": len(unl), "target_recall": recall, "cut_cv": round(cut_cv, 3)}

    w = fit_logreg(xl_, y)
    s = xu_ @ w
    cut = cut_cv

    # A screened calibration sample is a stratified random sample of the pool itself, so its in-scope
    # papers, weighted by inverse sampling probability, show the recall a cut reaches in the pool.
    weight = {r[0]: r[1] for r in conn.execute("SELECT openalex, weight FROM calib")}
    wl = np.array([weight.get(r["openalex"], 0.0) for r in labeled])
    cal_pos = (wl > 0) & (y == 1)
    if cal_pos.sum() >= 10:
        cut_cal = wquantile(oof[cal_pos], wl[cal_pos], 1 - recall)
        cut = min(cut_cv, cut_cal)

        def pool_recall(c: float) -> float:
            return float((wl[cal_pos] * (oof[cal_pos] >= c)).sum() / wl[cal_pos].sum())

        curve = {}
        for d in (0.02, 0.05, 0.10, 0.20, 0.35, 0.50, 0.75):
            t = float(np.quantile(s, 1 - d))
            curve[f"top {d:.0%}"] = {"papers": int((s >= t).sum()), "pool_recall": round(pool_recall(t), 3)}
        report |= {"calibration_labeled": int((wl > 0).sum()), "calibration_includes": int(cal_pos.sum()),
                   "cut_calibration": round(cut_cal, 3), "pool_recall_at_cv_cut": round(pool_recall(cut_cv), 3),
                   "pool_recall_at_cut": round(pool_recall(cut), 3), "depth_curve": curve}
    if depth:  # screen a fixed share of the pool instead of the recall-based cut
        cut = float(np.quantile(s, 1 - depth))
        report["depth"] = depth
        if cal_pos.sum() >= 10:
            report["pool_recall_at_depth"] = round(pool_recall(cut), 3)
    keep = s >= cut
    rng = random.Random(len(unl))
    audit = np.array([not k and rng.random() < AUDIT_FRACTION for k in keep])
    report |= {"cut": round(cut, 3), "cv_precision_at_cut": round(float(y[oof >= cut].mean()), 3),
               "to_screen": int(keep.sum()), "audit": int(audit.sum()), "parked": int((~keep & ~audit).sum()),
               "links_weight": round(float(w[-2]), 3)}
    print(json.dumps(report), flush=True)
    if dry_run:
        return
    conn.executemany("UPDATE candidates SET score = ?, status = ?, audit = ? WHERE openalex = ?",
                     [(float(sc), "pending" if (k or a) else "parked", int(a), r["openalex"])
                      for r, sc, k, a in zip(unl, s, keep, audit)])
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('snowball_rank', ?)", (json.dumps(report | {"at": now()}),))
    conn.commit()


def write_batch(path: Path, rows) -> None:
    """Same line format as discover.py batches, which the screening workflows read."""
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            r = dict(r)
            f.write(json.dumps({"openalex": r["openalex"], "title": r["title"], "year": r["year"],
                                "venue": r["venue"], "type": r["type"],
                                "abstract": (r["abstract"] or "(no abstract available)")[:2500],
                                **({"first_screener_reason": r["first_screener_reason"]}
                                   if r.get("first_screener_reason") else {})}) + "\n")


def cmd_sample(conn, per_stratum: int, prefix: str, size: int = 100) -> None:
    if conn.execute("SELECT 1 FROM calib WHERE prefix = ?", (prefix,)).fetchone():
        sys.exit(f"sample: prefix '{prefix}' is already used; pick another with --prefix")
    ranked = json.loads((conn.execute("SELECT value FROM meta WHERE key = 'snowball_rank'").fetchone() or ["{}"])[0])
    rows = conn.execute("SELECT openalex, title, abstract, year, venue, type, score FROM candidates "
                        f"WHERE {POOL} ORDER BY score DESC").fetchall()
    if ranked.get("pool") != len(rows):
        sys.exit("sample: the undecided candidates have not been ranked, or have changed since they were. Run `litwik snowball rank` "
                 "(without --dry-run) first")
    taken = {r[0] for r in conn.execute("SELECT openalex FROM calib")}
    rows = [r for r in rows if r["openalex"] not in taken]
    n_pool = len(rows)
    rng = random.Random(f"{prefix}:{n_pool}")
    picked = []
    for h, (a, b) in enumerate(zip(STRATA, STRATA[1:])):
        stratum = rows[round(a * n_pool):round(b * n_pool)]
        n = min(per_stratum, len(stratum))
        picked += [(r, h, len(stratum), n) for r in rng.sample(stratum, n)]
    conn.executemany("INSERT INTO calib (openalex, prefix, stratum, stratum_size, stratum_n, weight, score, drawn) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     [(r["openalex"], prefix, h, nh, n, nh / n, r["score"], now()) for r, h, nh, n in picked])
    conn.commit()
    rng.shuffle(picked)  # every batch mixes strata; screeners never see scores or strata
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    for old in BATCH_DIR.glob(f"{prefix}-*.jsonl"):
        old.unlink()
    for i in range(0, len(picked), size):
        write_batch(BATCH_DIR / f"{prefix}-{i // size + 1:03d}.jsonl", [r for r, *_ in picked[i:i + size]])
    print(f"sample: {len(picked)} of {n_pool} pool candidates in {len(STRATA) - 1} strata, "
          f"{-(-len(picked) // size)} batch files {prefix}-NNN.jsonl under {BATCH_DIR}")


def read_jsonl(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
                out[d["openalex"]] = d
            except (json.JSONDecodeError, KeyError, TypeError):
                continue
    return out


def cmd_merge(conn, prefix: str, size: int = 50) -> None:
    """Agreements become decisions; disagreements and borderlines become adjudication batches."""
    DECISION_DIR.mkdir(parents=True, exist_ok=True)
    conflicts, tally, missing = [], Counter(), []
    for batch in sorted(BATCH_DIR.glob(f"{prefix}-[0-9][0-9][0-9].jsonl")):
        a = read_jsonl(CALIB_DIR / f"{batch.stem}-a.jsonl")
        b = read_jsonl(CALIB_DIR / f"{batch.stem}-b.jsonl")
        agreed = []
        for i, r in read_jsonl(batch).items():
            if i not in a or i not in b or a[i].get("decision") not in DECISIONS or b[i].get("decision") not in DECISIONS:
                missing.append(i)
                continue
            da, db = a[i]["decision"], b[i]["decision"]
            conn.execute("UPDATE calib SET d1 = ?, d2 = ? WHERE openalex = ?", (da, db, i))
            tally[(da, db)] += 1
            if da == db and da != "borderline":
                agreed.append(b[i] | {"screened_by": "dual-agree"})
            else:
                conflicts.append(r | {"first_screener_reason": f"Screener A said {da}: {a[i].get('reason', '')} "
                                                                f"Screener B said {db}: {b[i].get('reason', '')}"})
        (DECISION_DIR / f"{batch.stem}.jsonl").write_text("".join(json.dumps(d) + "\n" for d in agreed),
                                                          encoding="utf-8")
    conn.commit()
    if not tally:
        sys.exit(f"merge: no screener files found under {CALIB_DIR} for batches {prefix}-NNN")
    for old in BATCH_DIR.glob(f"{prefix}x-*.jsonl"):
        old.unlink()
    for k in range(0, len(conflicts), size):
        write_batch(BATCH_DIR / f"{prefix}x-{k // size + 1:03d}.jsonl", conflicts[k:k + size])
    n = sum(tally.values())
    po = sum(tally[(c, c)] for c in DECISIONS) / n if n else 0.0
    pe = sum(sum(v for (x, _), v in tally.items() if x == c) * sum(v for (_, z), v in tally.items() if z == c)
             for c in DECISIONS) / n / n if n else 0.0
    print(json.dumps({"screened_twice": n, "agreed": n - len(conflicts), "to_adjudicate": len(conflicts),
                      "adjudication_batches": -(-len(conflicts) // size), "missing_or_invalid": len(missing),
                      "kappa": round((po - pe) / (1 - pe), 3) if pe < 1 else None,
                      "table_a_by_b": {f"{x}/{z}": v for (x, z), v in sorted(tally.items())}}))
    if missing:
        print(f"merge: rescreen these (absent or invalid in a screener's file): {', '.join(missing[:20])}"
              f"{' ...' if len(missing) > 20 else ''}")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    centre, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def cmd_calib(conn, prefix: str) -> None:
    rows = conn.execute("SELECT c.stratum, c.stratum_size, c.d1, c.d2, k.decision FROM calib c "
                        "JOIN candidates k USING (openalex) WHERE c.prefix = ?", (prefix,)).fetchall()
    if not rows:
        sys.exit(f"calib: no calibration sample with prefix '{prefix}'")
    strata, total, var, upper = [], 0.0, 0.0, 0.0
    for h in sorted({r["stratum"] for r in rows}):
        rs = [r for r in rows if r["stratum"] == h]
        size = rs[0]["stratum_size"]
        done = [r for r in rs if r["decision"] in ("include", "exclude")]
        n, k = len(done), sum(r["decision"] == "include" for r in done)
        p = k / n if n else 0.0
        lo, hi = wilson(k, n)
        total += size * p
        upper += size * hi
        # Agresti-Coull adjusted rate for the variance, so strata with no includes still carry uncertainty
        adj = (k + 1.92) / (n + 3.84)
        var += size * size * adj * (1 - adj) / (n + 3.84) * max(0.0, 1 - n / size)
        strata.append({"stratum": f"{STRATA[h] * 100:g}-{STRATA[h + 1] * 100:g}%", "pool": size, "sampled": len(rs),
                       "decided": n, "in_scope": k, "rate": round(p, 4), "ci95": [round(lo, 4), round(hi, 4)],
                       "est": size * p, "est_in_scope": round(size * p)})
    running = 0.0
    for s in strata:
        running += s.pop("est")
        s["cumulative_share"] = round(running / total, 3) if total else None
    final = [r for r in rows if r["decision"] in ("include", "exclude") and r["d1"] and r["d2"]]

    def screener(col: str) -> dict:
        inc = [r for r in final if r["decision"] == "include"]
        exc = [r for r in final if r["decision"] == "exclude"]
        return {"final_includes": len(inc),
                "missed_includes": sum(r[col] == "exclude" for r in inc),  # an exclude the other screener caught
                "flagged_borderline": sum(r[col] == "borderline" for r in final),
                "false_includes": sum(r[col] == "include" for r in exc)}

    report = {"prefix": prefix, "sampled": len(rows), "decided": sum(s["decided"] for s in strata),
              "est_in_scope_total": round(total), "ci95": [round(max(0.0, total - 1.96 * math.sqrt(var))),
                                                           round(total + 1.96 * math.sqrt(var))],
              "upper_sum_of_stratum_limits": round(upper), "screener_a": screener("d1"),
              "screener_b": screener("d2"), "strata": strata, "at": now()}
    conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (f"calib_report:{prefix}", json.dumps(report)))
    conn.commit()
    lines = [f"# Calibration sample `{prefix}` ({report['at'][:10]})", "",
             f"{report['sampled']} candidates drawn at random within {len(strata)} strata of the snowball pool, "
             f"ranked by the screening classifier. Each was screened by two independent screeners; "
             f"disagreements and borderlines were adjudicated.", "",
             f"Estimated in-scope papers in the pool: **{report['est_in_scope_total']}** "
             f"(95% CI {report['ci95'][0]}-{report['ci95'][1]}; sum of per-stratum upper limits "
             f"{report['upper_sum_of_stratum_limits']}).", "",
             "| rank stratum | pool | sampled | decided | in scope | rate (95% CI) | est. in scope | cumulative share |",
             "|---|---|---|---|---|---|---|---|"]
    lines += [f"| {s['stratum']} | {s['pool']} | {s['sampled']} | {s['decided']} | {s['in_scope']} | "
              f"{s['rate']:.1%} ({s['ci95'][0]:.1%}-{s['ci95'][1]:.1%}) | {s['est_in_scope']} | "
              f"{s['cumulative_share']} |" for s in strata]
    lines += ["", "| screener | final includes | missed (said exclude) | borderline flags | false includes |",
              "|---|---|---|---|---|"]
    lines += [f"| {name} | {d['final_includes']} | {d['missed_includes']} | {d['flagged_borderline']} | "
              f"{d['false_includes']} |" for name, d in (("A", report["screener_a"]), ("B", report["screener_b"]))]
    DISCOVERY.mkdir(exist_ok=True)
    (DISCOVERY / f"{prefix}-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "strata"}))
    print("\n".join(lines[6:]))
    print(f"wrote {DISCOVERY / f'{prefix}-report.md'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Citation snowballing via Europe PMC.")
    parser.add_argument("step", choices=["links", "fetch", "rank", "sample", "merge", "calib"])
    parser.add_argument("--recall", type=float, default=0.95)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--depth", type=float, help="rank: screen this share of the pool (e.g. 0.2) "
                        "instead of the recall-based cut")
    parser.add_argument("--per-stratum", type=int, default=100)
    parser.add_argument("--prefix", default="calib")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    conn.executescript(DDL)
    migrate_candidates(conn)
    if args.step == "links":
        cmd_links(conn)
    elif args.step == "fetch":
        cmd_fetch(conn)
    elif args.step == "rank":
        cmd_rank(conn, args.recall, args.dry_run, args.depth)
    elif args.step == "sample":
        cmd_sample(conn, args.per_stratum, args.prefix)
    elif args.step == "merge":
        cmd_merge(conn, args.prefix)
    else:
        cmd_calib(conn, args.prefix)
    return 0


if __name__ == "__main__":
    sys.exit(main())
