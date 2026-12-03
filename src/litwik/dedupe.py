"""Merge duplicate records of one work among the discovery candidates, so ingest takes each work once.

A work can enter discovery several times: as a preprint and as the published article, as two preprint versions or
servers, as a PubMed record and an OpenAlex record, or with a correction notice, a conference abstract, a repository
copy or a translation that carries the same title. CLAUDE.md asks for the version of record, with the preprint only
as a fallback.

  litwik dedupe links     preprint -> published links for included preprints (Europe PMC, Crossref, eLife),
                                      and OpenAlex merges for kept preprints. A preprint DOI that OpenAlex now files
                                      under another work gives an 'openalex' link to that work's DOI (never its PMID,
                                      which can be the preprint's own PubMed record), or an 'openalex-copy' row when
                                      the other work is a copy on another preprint server (no published version yet,
                                      so the preprint is asked again next run). When our record is itself the merged
                                      work, it takes the published metadata and the preprint becomes its own record
                                      ('DOI:<preprint doi>'); when that record is an ingested page that still reads
                                      the preprint, it is left alone and an 'openalex-upgrade' row flags the page
                                      for an upgrade (CLAUDE.md, Upgrade a preprint page).
  litwik dedupe score [--dry-run] [--workers N] [--limit N]
                                      Jev (the wiki's pairs file) gives each candidate pair a probability of being one
                                      work: kept works with close title-and-abstract embeddings, each kept preprint's
                                      nearest records, title matches, OpenAlex links and the known duplicates. Answers
                                      are cached, so a rerun asks only new pairs. After 25 failures (and more than one
                                      per ten answers) it stops sending; answers already in are saved.
  litwik dedupe calib [--sample N]
                                      with --sample, pair batches for the checkers spread over Jev's probability range;
                                      without, per band, the share of calibration-sample pairs the checkers called one
                                      work, and the share of rule-found duplicates at or above each cut, to set
                                      pairs.json "thresholds". Both references are frozen: sample pairs are marked in
                                      their batch files, and rule-found duplicates come from shared IDs, publisher
                                      links and the title rule only, so later merges cannot shift the numbers.
  litwik dedupe plan      duplicate groups. Certain links are applied by rule. Two kinds of batch go to
                                      <kb dir>/dedupe/:
                                        - pairs-NNN.jsonl: uncertain pairs, for two blind checkers;
                                        - conflicts-NNN.jsonl: works whose records got different decisions, for an
                                          adjudicator.
                                      Run it again after the verdicts arrive, to batch any new conflicts. An unjudged
                                      calibration batch is kept.
  (run workflows/dedupe-verify.js)
  litwik dedupe apply [--dry-run]
                                      picks the version of record per work, marks the other records duplicate_of it
                                      (they stay in the table for the audit trail), adds published versions missing
                                      from the table (fetched by the link's DOI; a PMID equal to the preprint's own is
                                      dropped), sets one decision per work (a decision ingest reached on the full text
                                      wins, then an exclusion by the wiki's focus rule, then an adjudication, then
                                      include), writes discovery/dedupe-report.md.
                                      A record whose decision it aligned keeps its own screening in dedupe_prior and
                                      gets it back when it leaves the group (a record dedupe added goes back to
                                      unscreened). A record already ingested always stays kept, so apply flags a work
                                      kept as an ingested preprint whose published version has since turned up, and a
                                      work ingested twice.

Edges: a "certain" edge comes from a publisher link (Crossref is-preprint-of, Europe PMC "Preprint of", an eLife
reviewed-preprint version, an OpenAlex merge), a shared DOI or PMID, or an identical title with the same first-author
surname where one record is a preprint. Every other candidate pair is "uncertain" and needs both checkers to say "same
work":
  - identical titles between two published records (they can be Part I and Part II);
  - identical titles with different first authors;
  - similar titles with the same first author.
Once pairs.json has thresholds, Jev routes the pairs it scored: at or above merge_at, a pair with a preprint is a
certain edge; between drop_below and merge_at, or two published records at or above drop_below (their relation, such
as a correction or a meeting abstract, decides which record is kept), it is uncertain and goes to the checkers; below
drop_below it is dropped, unless checkers already judged it or a title rule found it (those stay with the checkers).
An OpenAlex link merges on its own only when Jev scores it at or above merge_at (or has not scored it yet); below
that it goes to the checkers. Checker verdicts and
overrides.jsonl win over Jev, over OpenAlex links and over the identical-title rule; publisher links (Crossref, Europe
PMC) and shared DOIs or PMIDs stay certain.

Grouping is constrained: edges are joined strongest first (shared ID or publisher link, then confirmed pairs, the
identical-title rule, OpenAlex, Jev), and a union that would put two records the checkers both called different (or an
override separated) in one work is refused. A refused title, OpenAlex or Jev edge goes to the checkers as a pair; a
refused publisher or shared-ID edge goes to a human, in dedupe-report.md.

The kept record of a work: an ingested record; then not a correction, abstract, copy or translation; then not a
preprint, where an eLife record counts as published (the article-typed record first, then the unversioned DOI, then
the latest version); then a PMCID, a PMID, more citations.
"""
from __future__ import annotations

import argparse
import difflib
import json
import random
import re
import sqlite3
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import facets
from .common import DISCOVERY, KB_DIR, LINKS_DDL, SOURCES, WIKI, connect, frontmatter, migrate_candidates
from .discover import FIELDS, UA, add_row, by_doi, epmc_records, epmc_row, get, row, surname

DIR = KB_DIR / "dedupe"
PAIRS_PATH = WIKI.file("pairs")
PAIR_DDL = """CREATE TABLE IF NOT EXISTS pair_qa (pair TEXT, question TEXT, qhash TEXT, model TEXT, answer TEXT, at TEXT,
  PRIMARY KEY (pair, question, qhash, model));"""
RELATIONS = ["same-record", "preprint", "preprint-version", "correction", "conference-abstract", "repository-copy",
             "translation", "other-same-work"]
NOT_RECORD = {"correction", "conference-abstract", "repository-copy", "translation"}  # never the version of record
STOP = set("a an the of in and or for to on with by from at as is are into during its their between via".split())


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def norm_title(t: str | None) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def sname(name: str | None) -> str:
    return norm_title(surname(name)).replace(" ", "")


def doi_key(doi: str | None) -> str:
    d = (doi or "").lower().replace("https://doi.org/", "").strip()
    return re.sub(r"^(10\.7554/elife\.\d+)\.\d+$", r"\1", d)  # eLife reviewed-preprint versions share the VOR stem


def plain_doi(doi: str | None) -> str:
    return (doi or "").lower().replace("https://doi.org/", "").strip()


ELIFE = re.compile(r"^10\.7554/elife\.(\d+)(?:\.(\d+))?$")


def is_elife(doi: str | None) -> bool:
    """eLife publishes its reviewed preprints and versions of record under 10.7554/elife.N(.v); OpenAlex types many of
    them 'preprint', but they are eLife's peer-reviewed publication, not a preprint server's copy."""
    return bool(ELIFE.match(plain_doi(doi)))


def is_preprint(r) -> bool:
    """A preprint for ranking and relation labels: typed preprint and not an eLife record."""
    return r["type"] == "preprint" and not is_elife(r["doi"])


def pid(a: str, b: str) -> str:
    """A pair's ID, the same whichever way round: '<a>~<b>' with a < b."""
    return "~".join(sorted((a, b)))


# ---------------------------------------------------------------- OpenAlex merges

def openalex_work(doi: str) -> dict:
    """The OpenAlex work a DOI resolves to now, or {} when OpenAlex doesn't know the DOI."""
    try:
        return get(f"/works/doi:{urllib.parse.quote(doi, safe='/')}", {"select": FIELDS})
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {}
        raise


def split_preprint(conn, r, w) -> str:
    """Our record is the OpenAlex work that now names its published version: OpenAlex merged the two in place. The
    record takes the work's current, published metadata, and the preprint is kept as its own record, keyed by its DOI,
    with the old metadata, screening and embedding. A citekey stays on the record. Returns the preprint record's key."""
    twin = f"DOI:{plain_doi(r['doi'])}"
    if not conn.execute("SELECT 1 FROM candidates WHERE openalex = ?", (twin,)).fetchone():
        old = dict(r) | {"openalex": twin, "citekey": None, "duplicate_of": None, "dup_relation": None,
                         "found_via": f"dedupe:preprint-of:{r['openalex']}", "updated": now()}
        conn.execute(f"INSERT INTO candidates ({','.join(old)}) VALUES ({','.join('?' * len(old))})", list(old.values()))
        try:
            conn.execute("INSERT OR IGNORE INTO cand_emb SELECT ?, model, vec FROM cand_emb WHERE openalex = ?",
                         (twin, r["openalex"]))
        except sqlite3.OperationalError:  # no embedding table
            pass
    new = {k: v for k, v in row(w).items() if k != "openalex" and v not in (None, "")}  # never blank a field ...
    for k in ("pmid", "pmcid"):  # ... except the preprint's own PubMed and PMC IDs (NIH preprint pilot), which a merged
        if r[k] and new.get(k, r[k]) == r[k]:  # OpenAlex work keeps: they stay on the preprint record only
            new[k] = ""
    vias = set(filter(None, (r["found_via"] or "").split(";"))) | {"dedupe:openalex-merged-published"}
    conn.execute(f"UPDATE candidates SET {', '.join(k + ' = ?' for k in new)}, found_via = ?, updated = ? "
                 "WHERE openalex = ?", [*new.values(), ";".join(sorted(vias)), now(), r["openalex"]])
    return twin


def openalex_links(conn, checked: set) -> list[tuple]:
    """preprint_links rows from OpenAlex for kept preprints. OpenAlex merges a preprint with its published version over
    time; the preprint's DOI then resolves to the merged work, which names the published DOI. Only that DOI is stored:
    the PMID OpenAlex gives a merged work can be the preprint's own PubMed record (NIH preprint pilot). Sources:
      openalex          the merged work is a published version (or an eLife record): a found link, not asked again;
      openalex-copy     the merged work is another preprint server's copy: one work, but asked again on the next run,
                        in case the journal version appears, and no record is added for it;
      openalex-upgrade  our record is itself the merged work and its ingested page still reads the preprint: apply
                        flags the page for an upgrade (CLAUDE.md, Upgrade a preprint page).
    A record that is itself the merged work, with no page reading the preprint, is split (split_preprint)."""
    kept = conn.execute("SELECT * FROM candidates WHERE decision = 'include' AND duplicate_of IS NULL "
                        "AND type = 'preprint' AND doi != ''").fetchall()
    todo = [r for r in kept if (r["openalex"], "openalex") not in checked]
    rows, found, split, copies, upgrades = [], 0, 0, 0, 0
    for k, r in enumerate(todo, 1):
        if k % 100 == 0:
            print(f"  openalex {k}/{len(todo)}", flush=True)
        w = openalex_work(plain_doi(r["doi"]))
        got = plain_doi(w.get("doi"))
        if not got or got == plain_doi(r["doi"]):
            rows.append((r["openalex"], "", "", "openalex", now()))
            continue
        source = "openalex-copy" if w.get("type") == "preprint" and not is_elife(got) else "openalex"
        key = r["openalex"]
        if w["id"].rsplit("/", 1)[-1] == r["openalex"]:
            page = SOURCES / f"{r['citekey']}.md" if r["citekey"] else None
            if page and plain_doi(frontmatter(page).get("doi") if page.exists() else "") != got:
                rows.append((r["openalex"], got, "", "openalex-upgrade", now()))
                upgrades += 1
                continue
            key = split_preprint(conn, r, w)
            split += 1
        rows.append((key, got, "", source, now()))
        found += 1
        copies += source == "openalex-copy"
    print(f"  openalex: {len(todo)} kept preprints asked; {found} now resolve to another work ({copies} of them "
          f"another server's copy; {split} records were that work and were split from their preprint); "
          f"{upgrades} ingested preprints are due for a page upgrade")
    return rows


def migrate_links(conn) -> None:
    """Rows written before the 2026-11-21 review: an OpenAlex link keeps only its DOI (its PMID could be the preprint's
    own PubMed record), and a link to another preprint server's copy is 'openalex-copy'. Idempotent."""
    conn.executescript(LINKS_DDL)
    for pre, d, m, at in conn.execute("SELECT preprint, published_doi, published_pmid, at FROM preprint_links "
                                      "WHERE source = 'openalex' AND published_doi != ''").fetchall():
        types = {t for (t,) in conn.execute("SELECT type FROM candidates WHERE lower(doi) = ?", (plain_doi(d),))}
        source = "openalex-copy" if types == {"preprint"} and not is_elife(d) else "openalex"
        if m or source != "openalex":
            conn.execute("DELETE FROM preprint_links WHERE preprint = ? AND published_doi = ? AND published_pmid = ? "
                         "AND source = 'openalex'", (pre, d, m))
            conn.execute("INSERT OR IGNORE INTO preprint_links VALUES (?, ?, '', ?, ?)", (pre, d, source, at))
    conn.commit()


# ---------------------------------------------------------------- links

def crossref(doi: str) -> dict:
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                time.sleep(0.05)
                return json.load(r).get("message") or {}
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {}
            if exc.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            pass
        time.sleep(2 * (attempt + 1))
    return {}


def cmd_links(conn) -> None:
    conn.executescript(LINKS_DDL)
    pre = conn.execute("SELECT openalex, doi FROM candidates WHERE decision = 'include' AND type = 'preprint'").fetchall()
    # Only a found link is final. A preprint with no published version yet is asked again on every run, so a version
    # published after the last check is found even when its title changed (title matching would miss it).
    checked = {(r[0], r[1]) for r in conn.execute("SELECT preprint, source FROM preprint_links "
                                                  "WHERE published_doi != '' OR published_pmid != ''")}
    rows = []
    ppr = [r["openalex"][4:] for r in pre if r["openalex"].startswith("PPR:") and (r["openalex"], "epmc") not in checked]
    found = {}
    for res in epmc_records([("PPR", i) for i in ppr]):
        key = f"PPR:{res.get('id')}"
        for cc in ((res.get("commentCorrectionList") or {}).get("commentCorrection") or []):
            if cc.get("type") == "Preprint of" and cc.get("source") == "MED" and cc.get("id"):
                found.setdefault(key, set()).add(str(cc["id"]))
    for i in ppr:
        key = f"PPR:{i}"
        rows += [(key, "", m, "epmc", now()) for m in sorted(found.get(key, []))] or [(key, "", "", "epmc", now())]
    todo = [r for r in pre if r["doi"] and (r["openalex"], "crossref") not in checked]
    for k, r in enumerate(todo, 1):
        rel = (crossref(r["doi"]).get("relation") or {})
        dois = {doi_key(x.get("id")) for x in rel.get("is-preprint-of", []) if x.get("id-type") == "doi"}
        if r["doi"].lower().startswith("10.7554/elife.") and doi_key(r["doi"]) != r["doi"].lower():
            dois.add(doi_key(r["doi"]))  # an eLife reviewed preprint: the version of record is the unversioned DOI
        rows += [(r["openalex"], d, "", "crossref", now()) for d in sorted(dois)] or [(r["openalex"], "", "", "crossref", now())]
        if k % 100 == 0:
            print(f"  crossref {k}/{len(todo)}", flush=True)
    rows += openalex_links(conn, checked)
    conn.executemany("INSERT OR REPLACE INTO preprint_links VALUES (?, ?, ?, ?, ?)", rows)  # REPLACE: a re-check's date
    conn.commit()
    n = conn.execute("SELECT count(DISTINCT preprint) FROM preprint_links WHERE published_doi != '' OR published_pmid != ''")
    print(f"links: {len(pre)} included preprints, {len(ppr)} asked of Europe PMC and {len(todo)} of Crossref "
          f"(those without a published version yet); {n.fetchone()[0]} have a published version on record")


# ---------------------------------------------------------------- Jev pair scores

def pairs_cfg() -> dict:
    return json.loads(PAIRS_PATH.read_text(encoding="utf-8"))


def pair_question(cfg: dict) -> tuple[dict, str]:
    q = cfg["questions"]["same_work"]
    return q, facets.qhash(q)


def pair_state(a: dict, b: dict, chars: int) -> dict:
    def rec(r):
        return {"title": r["title"] or "", "first_author": r["first_author"] or "", "year": r["year"],
                "journal": r["venue"] or "", "publication_type": r["type"] or "", "doi": r["doi"] or "",
                "abstract": (r["abstract"] or "(no abstract available)")[:chars]}
    return {"record_a": rec(a), "record_b": rec(b)}


def pair_probs(conn, model: str | None = None) -> dict[str, float]:
    """Jev's probability that a pair is one work, for pairs asked in the current wording."""
    _, qh = pair_question(pairs_cfg())
    try:
        got = conn.execute("SELECT pair, answer FROM pair_qa WHERE question = 'same_work' AND qhash = ? AND model = ?",
                           (qh, model or facets.MODEL)).fetchall()
    except sqlite3.OperationalError:  # no pair_qa table yet
        return {}
    return {p: float(json.loads(a)["noul"]) for p, a in got}


def candidate_pairs(conn, rows, inc, certain) -> dict[str, str]:
    """{pair: why} for Jev, from the title-and-abstract embeddings in cand_emb. One record stands for each group the
    certain edges already form. Pairs: kept records at cosine >= embed_cut, or >= embed_cut_same_first_author with the
    same first author (a preprint's abstract is often rewritten), and each kept preprint's nearest records anywhere in
    the table at >= embed_cut (its published version may be excluded or unscreened)."""
    import numpy as np
    from .common import EMBED_MODEL

    c = pairs_cfg()["candidates"]
    rep = {}
    for members in groups_from(rows, list(certain)).values():
        k = canonical(rows, members, {})
        rep.update({x: k for x in members})
    kept = sorted({rep.get(x, x) for x in inc})
    want = set(kept)

    def stream():
        try:
            cur = conn.execute("SELECT openalex, vec FROM cand_emb WHERE model = ?", (EMBED_MODEL,))
        except sqlite3.OperationalError:
            return
        while batch := cur.fetchmany(5000):
            yield [x for x, _ in batch], np.stack([np.frombuffer(v, dtype=np.float32) for _, v in batch])

    want |= {x for x in rep if rep[x] in want}  # every member: published versions apply adds have no embedding yet
    vec = {}
    for ids, m in stream():
        for x, v in zip(ids, m):
            if x in want:
                vec[x] = v.copy()  # a copy, so each 5,000-row block can be freed
    for x, k in sorted(rep.items()):  # a group whose kept record has no vector borrows a member's
        if k not in vec and x in vec:
            vec[k] = vec[x]
    kept = [x for x in kept if x in vec]
    out: dict[str, str] = {}
    if not kept:
        return out
    K = np.stack([vec[x] for x in kept])
    same = lambda a, b: bool(sname(rows[a]["first_author"])) and sname(rows[a]["first_author"]) == sname(rows[b]["first_author"])  # noqa: E731
    for s in range(0, len(kept), 1000):
        S = K[s:s + 1000] @ K.T
        for i, j in zip(*np.nonzero(S >= c["embed_cut_same_first_author"])):
            a, b = kept[s + i], kept[j]
            if a < b and (S[i, j] >= c["embed_cut"] or same(a, b)):
                out[pid(a, b)] = f"embedding cosine {S[i, j]:.2f}"
    pre = [x for x in kept if rows[x]["type"] == "preprint"]
    if pre:
        P = np.stack([vec[x] for x in pre])
        best: list[list[tuple[float, str]]] = [[] for _ in pre]
        for ids, m in stream():
            S = P @ m.T
            for i in range(len(pre)):
                for j in np.nonzero(S[i] >= c["embed_cut"])[0]:
                    y = ids[j]
                    if y in rows and y != pre[i] and rep.get(y, y) != pre[i]:
                        best[i].append((float(S[i, j]), y))
                best[i] = sorted(best[i], reverse=True)[:c["preprint_neighbours"]]
        for i, x in enumerate(pre):
            for sim, y in best[i]:
                out.setdefault(pid(x, y), f"embedding cosine {sim:.2f}, near a kept preprint")
    return out


def cmd_score(conn, dry_run: bool, workers: int, limit: int | None) -> None:
    """Ask Jev whether each candidate pair is one work. Pairs answered in the current wording are not asked again."""
    conn.executescript(PAIR_DDL)
    conn.executescript(facets.DDL)
    cfg = pairs_cfg()
    q, qh = pair_question(cfg)
    rows, inc, certain, uncertain = build(conn, route=False)
    pairs = candidate_pairs(conn, rows, inc, certain)
    for (a, b), why in uncertain.items():
        pairs.setdefault(pid(a, b), why)
    for (a, b), why in certain.items():
        if why.startswith("openalex"):
            pairs.setdefault(pid(a, b), why)  # scored so that a doubtful OpenAlex merge goes to the checkers
    for x, k in conn.execute("SELECT openalex, duplicate_of FROM candidates WHERE duplicate_of IS NOT NULL"):
        pairs.setdefault(pid(x, k), "known duplicate (calibration)")
    have = set(pair_probs(conn))
    todo = [p for p in sorted(pairs) if p not in have and all(x in rows for x in p.split("~"))]
    todo = todo[:limit] if limit else todo
    chars = cfg["candidates"]["abstract_chars"]
    request = lambda p: {"model": facets.MODEL, "questions": {"same_work": q},  # noqa: E731
                         "state": pair_state(rows[p.split("~")[0]], rows[p.split("~")[1]], chars)}
    from . import spend

    meter = spend.Meter(WIKI.name, "dedupe score", facets.MODEL, spend.decision_rate(WIKI), facets.PROVIDER)
    sizes = [len(json.dumps(request(p))) / 4 * facets.TOKEN_FACTOR for p in todo]
    est = sum(sizes)
    said = lambda tokens: "no list price known" if meter.cost(tokens) is None else f"${meter.cost(tokens):.2f}"  # noqa: E731
    kinds = Counter(re.split(r" [\d(]|, ", why)[0] for why in pairs.values())
    print(f"score: {len(pairs)} candidate pairs ({dict(kinds.most_common())}); {len(todo)} still to ask the decision model; "
          f"~{est / 1e6:.1f}M input tokens, ~{said(est)}", flush=True)
    fit = meter.fits(sizes)
    left, left_tokens = len(todo) - fit, sum(sizes[fit:])
    if left and meter.unpriced:
        print(f"score: none of these {len(todo)} pairs is asked: {spend.unpriced_text(meter.rate)}", flush=True)
    elif left:
        print(f"score: the month's limit for services billed by use (${meter.limit:,.2f}, ${meter.before:,.2f} spent) has room for "
              f"{fit} of these {len(todo)} pairs", flush=True)
    if dry_run:
        return
    if not todo[:fit]:
        if left:
            spend.print_report(meter, meter.report(0, left, left_tokens, "pairs"))
        return
    size_of = dict(zip(todo, sizes))
    todo = todo[:fit]
    key, url = facets.service()
    tokens, failures, saved, stopped, refused = 0, [], 0, False, None
    stop = threading.Event()  # set: queued pairs return unasked. (Cancelling queued futures instead would leave
    skipped = object()        # as_completed waiting forever: no worker ever reports a future drained from the queue.)

    def ask(p):
        return skipped if stop.is_set() else facets.post(request(p), key, url=url)

    ex = ThreadPoolExecutor(max_workers=workers)
    futures = {ex.submit(ask, p): p for p in todo}
    try:
        for fut in as_completed(futures):
            p, res = futures[fut], None
            try:
                res = fut.result()
                if res is skipped:
                    left, left_tokens = left + 1, left_tokens + size_of[p]
                    continue
                ans = res["answers"]["same_work"]
                float(ans["noul"])
            except facets.KeyRefused as e:  # every pair would be refused the same way: stop sending now
                refused = refused or e
                stop.set()
                continue
            except Exception as e:  # noqa: BLE001 - one bad pair must not stop the run
                failures.append(f"{p}: {str(e)[:150]}")
                if isinstance(res, dict):  # answered but unusable: billed all the same
                    used = int(res.get("usage", {}).get("input_tokens", 0))
                    conn.execute("INSERT INTO facet_requests VALUES (?, ?, 1, ?, ?)", (p, facets.MODEL, used, now()))
                    meter.add(used, int(res.get("usage", {}).get("output_tokens", 0)), ref=p, usd=res.get("usage", {}).get("cost"))
                    tokens += used
                if len(failures) >= 25 and len(failures) > saved // 10:
                    stopped = True
                    stop.set()  # stop sending; answers to requests already sent are still saved
                continue
            used = int(res.get("usage", {}).get("input_tokens", 0))
            stamp = now()
            conn.execute("INSERT OR REPLACE INTO pair_qa VALUES (?, 'same_work', ?, ?, ?, ?)",
                         (p, qh, facets.MODEL, json.dumps(ans), stamp))
            conn.execute("INSERT INTO facet_requests VALUES (?, ?, 1, ?, ?)", (p, facets.MODEL, used, stamp))
            meter.add(used, int(res.get("usage", {}).get("output_tokens", 0)), ref=p, usd=res.get("usage", {}).get("cost"))
            if meter.over():
                stop.set()  # the month's limit is reached: pairs not yet sent are left unasked
            tokens += used
            saved += 1
            if saved % 250 == 0:
                conn.commit()
                print(f"  {saved}/{len(todo)} pairs, {tokens / 1e6:.2f}M tokens ({said(tokens)})", flush=True)
    finally:
        stop.set()  # also on Ctrl-C or an error here: nothing queued is sent
        ex.shutdown(wait=True)
        conn.commit()
        meter.close()
    print(f"score: {saved} pairs answered, {len(failures)} failed, {tokens / 1e6:.2f}M input tokens "
          f"({said(tokens)})" + (f"; first failure: {failures[0]}" if failures else ""))
    spend.print_report(meter, meter.report(saved, left, left_tokens, "pairs"))
    if refused:
        sys.exit(f"score: stopped: {refused}")
    if stopped:
        sys.exit(f"score: stopped after {len(failures)} failures; queued pairs were not sent; last: {failures[-1]}")


BANDS = [0.0, 0.05, 0.2, 0.5, 0.8, 0.95, 1.0001]


def band_of(p: float) -> int:
    return next(i for i in range(len(BANDS) - 1) if BANDS[i] <= p < BANDS[i + 1])


def cmd_calib(conn, sample: int, pair_batch: int) -> None:
    """With sample: pair batches for the two blind checkers, spread evenly over Jev's probability bands. Without:
    per band, how many calibration-sample pairs the checkers judged the same work (whatever was merged since), and
    the share of rule-found duplicates Jev puts at or above each cut, to set pairs.json 'thresholds'. Both use
    references that later merges cannot shift: calibration samples are marked in their batch files, and rule-found
    duplicates come from shared IDs, publisher links and the title rule only, never from Jev or the checkers."""
    scores = pair_probs(conn)
    if not scores:
        sys.exit("calib: no Jev scores yet; run dedupe.py score first")
    rows, _, certain, _ = build(conn, route=False)
    ver = verdicts()
    rule_rep = {}
    for members in groups_from(rows, [k for k, why in certain.items() if edge_tier(why) in (0, 2)]).values():
        rule_rep.update({x: members[0] for x in members})
    same_rule_group = lambda p: rule_rep.get(p.split("~")[0], 1) == rule_rep.get(p.split("~")[1], 2)  # noqa: E731
    known = {p for p in scores if same_rule_group(p)}
    pool = {p: s for p, s in scores.items() if p not in known and all(x in rows for x in p.split("~"))}
    sampled = set()
    for f in DIR.glob("pairs-[0-9][0-9][0-9].jsonl"):
        for line in f.read_text(encoding="utf-8").splitlines():
            if CALIB_WHY in line:
                sampled.add(json.loads(line)["pair"])
    names = [f"{BANDS[i]:.2f}-{min(BANDS[i + 1], 1):.2f}" for i in range(len(BANDS) - 1)]
    if sample:
        rng = random.Random(20261121)
        per = -(-sample // len(names))
        picks = []
        for i in range(len(names)):
            inband = sorted(p for p, s in pool.items() if band_of(s) == i and p not in ver)
            picks += rng.sample(inband, min(per, len(inband)))
        rng.shuffle(picks)  # mixed bands in every batch, so a batch's make-up gives the checkers no hint
        nums = [int(m.group(1)) for f in DIR.glob("pairs-*.jsonl") if (m := re.match(r"pairs-(\d{3})", f.name))]
        n0 = max(nums, default=0) + 1
        DIR.mkdir(parents=True, exist_ok=True)
        files = []
        for i in range(0, len(picks), pair_batch):
            f = DIR / f"pairs-{n0 + i // pair_batch:03d}.jsonl"
            with f.open("w", encoding="utf-8") as fh:
                for p in picks[i:i + pair_batch]:
                    a, b = p.split("~")
                    fh.write(json.dumps({"pair": p, "why_paired": CALIB_WHY,
                                         "a": summary(rows[a]), "b": summary(rows[b])}, ensure_ascii=False) + "\n")
            files.append(f.name)
        print(f"calib: {len(picks)} pairs ({per} per band where available) in {', '.join(files)}; "
              "run the dedupe-verify workflow on them, then dedupe.py calib")
        return
    print("Jev band   candidates  sampled  judged  same  different  split   (calibration samples, two blind checkers; "
          "split = they disagree)")
    for i, name in enumerate(names):
        ps = [p for p, s in pool.items() if band_of(s) == i]
        cal = [p for p, s in scores.items() if band_of(s) == i and p in sampled]
        lab = [ver[p] for p in cal if p in ver]
        same = sum(v["a"]["same_work"] and v["b"]["same_work"] for v in lab)
        diff = sum(not v["a"]["same_work"] and not v["b"]["same_work"] for v in lab)
        print(f"  {name:10} {len(ps):10} {len(cal):8} {len(lab):7} {same:5} {diff:10} {len(lab) - same - diff:6}")
    ks = sorted(scores[p] for p in known)
    if ks:
        print(f"rule-found duplicates scored (shared IDs, publisher links, title rule): {len(ks)}; share Jev puts at or "
              "above each cut:")
        for cut in (0.05, 0.2, 0.5, 0.8, 0.95):
            print(f"  {cut:.2f}: {sum(s >= cut for s in ks) / len(ks):.3f}")


# ---------------------------------------------------------------- plan

class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def load(conn):
    rows = {r["openalex"]: dict(r) for r in conn.execute(
        "SELECT openalex, doi, pmid, pmcid, title, abstract, year, venue, type, cited_by, first_author, decision, "
        "status, reason, themes, species, areas, paper_kind, screened_by, citekey FROM candidates")}
    by_doi_, by_pmid = defaultdict(set), defaultdict(set)
    for oa, r in rows.items():
        if doi_key(r["doi"]):
            by_doi_[doi_key(r["doi"])].add(oa)
        if r["pmid"]:
            by_pmid[str(r["pmid"])].add(oa)
    return rows, by_doi_, by_pmid


def verdicts() -> dict[str, dict]:
    """Pair verdicts: both blind checkers must say 'same work' for an uncertain pair to be merged."""
    out = {}
    for fa in sorted(DIR.glob("pairs-[0-9][0-9][0-9]-a.jsonl")):
        fb = fa.with_name(fa.name.replace("-a.jsonl", "-b.jsonl"))
        if not fb.exists():
            continue
        va = {d["pair"]: d for d in map(json.loads, filter(str.strip, fa.read_text(encoding="utf-8").splitlines()))}
        vb = {d["pair"]: d for d in map(json.loads, filter(str.strip, fb.read_text(encoding="utf-8").splitlines()))}
        for pid in set(va) & set(vb):
            out[pid] = {"same": bool(va[pid].get("same_work")) and bool(vb[pid].get("same_work")),
                        "a": va[pid], "b": vb[pid]}
    # manual overrides, one JSON line each: {"pair": "<a>~<b>", "same_work": false, "reason": "..."}
    over = DIR / "overrides.jsonl"
    if over.exists():
        for d in map(json.loads, filter(str.strip, over.read_text(encoding="utf-8").splitlines())):
            v = {"same_work": d["same_work"], "relation": d.get("relation", "different"), "which": d.get("which", "neither"),
                 "reason": "override: " + d.get("reason", "")}
            out[d["pair"]] = {"same": bool(d["same_work"]), "a": v, "b": v}
    return out


def adjudications() -> dict[str, dict]:
    out = {}
    for f in sorted(DIR.glob("conflicts-[0-9][0-9][0-9]-adjudicated.jsonl")):
        for d in map(json.loads, filter(str.strip, f.read_text(encoding="utf-8").splitlines())):
            out[d["group"]] = d
    return out


def summary(r: dict, abstract_chars: int = 1500) -> dict:
    return {"id": r["openalex"], "title": r["title"], "first_author": r["first_author"], "year": r["year"],
            "venue": r["venue"], "type": r["type"], "doi": r["doi"], "pmid": r["pmid"],
            "abstract": (r["abstract"] or "(no abstract available)")[:abstract_chars]}


def build(conn, route: bool = True):
    """Edges and groups among candidates that touch an include. route: use Jev's pair scores (pairs.json thresholds)."""
    rows, by_doi_, by_pmid = load(conn)
    # works with an include, plus records a dedupe decision touched (works adjudicated out stay grouped, so a rerun
    # gives the same marks)
    inc = {oa for oa, r in rows.items() if r["decision"] == "include" or (r["screened_by"] or "").startswith("dedupe")}
    certain, uncertain = {}, {}
    cuts = pairs_cfg().get("thresholds") or {} if route else {}
    scores = pair_probs(conn) if cuts else {}
    merge_at, drop_below = cuts.get("merge_at", 2.0), cuts.get("drop_below", -1.0)
    judged = verdicts()  # checker verdicts (and overrides) decide any pair they cover, except publisher links

    def edge(a, b, kind, why):
        if a == b:
            return
        key = tuple(sorted((a, b)))
        (certain if kind == "certain" else uncertain).setdefault(key, why)

    # shared identifiers
    for group in list(by_doi_.values()) + list(by_pmid.values()):
        if len(group) > 1 and group & inc:
            g = sorted(group)
            for x in g[1:]:
                edge(g[0], x, "certain", "same DOI or PMID")
    # publisher links from included preprints
    for pre, d, m, src in conn.execute("SELECT preprint, published_doi, published_pmid, source FROM preprint_links "
                                       "WHERE published_doi != '' OR published_pmid != ''"):
        for target in (by_doi_.get(doi_key(d), set()) if d else set()) | (by_pmid.get(str(m), set()) if m else set()):
            if pre in rows:
                p = scores.get(pid(pre, target))
                # OpenAlex merges are algorithmic and can be wrong (one merged two works both checkers told apart): a
                # checker verdict decides, and a Jev score below merge_at sends the pair to the checkers, so OpenAlex
                # alone never merges a doubtful pair. Crossref and Europe PMC links are asserted by publishers.
                if src.startswith("openalex") and pid(pre, target) in judged:
                    edge(pre, target, "uncertain", "openalex link, judged by the checkers")
                elif src.startswith("openalex") and p is not None and p < merge_at:
                    edge(pre, target, "uncertain", f"openalex link, Jev p={p:.2f}")
                else:
                    edge(pre, target, "certain", f"{src} link")
    # identical titles
    groups = defaultdict(list)
    for oa, r in rows.items():
        t = norm_title(r["title"])
        if len(t) > 15:
            groups[t].append(oa)
    for members in groups.values():
        if len(members) < 2 or not set(members) & inc:
            continue
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                ra, rb = rows[a], rows[b]
                same_author = sname(ra["first_author"]) == sname(rb["first_author"]) or not (ra["first_author"] and rb["first_author"])
                one_preprint = (ra["type"] == "preprint") != (rb["type"] == "preprint")
                both_preprints = ra["type"] == rb["type"] == "preprint"
                years_ok = abs((ra["year"] or 0) - (rb["year"] or 0)) <= 4
                if same_author and years_ok and (one_preprint or both_preprints) and pid(a, b) in judged:
                    edge(a, b, "uncertain", "identical title, judged by the checkers")  # an override can split it
                elif same_author and years_ok and (one_preprint or both_preprints):
                    edge(a, b, "certain", "identical title, same first author")
                else:
                    edge(a, b, "uncertain", "identical title" + ("" if same_author else ", different first author")
                         + ("" if (one_preprint or both_preprints) else ", two published records"))
    # similar titles, same first author, for included preprints still without a published version
    linked = {x for pair in certain for x in pair}
    by_author = defaultdict(list)
    for oa, r in rows.items():
        if r["type"] != "preprint" and r["first_author"]:
            by_author[sname(r["first_author"])].append(oa)
    for oa in sorted(inc):
        r = rows[oa]
        if r["type"] != "preprint" or oa in linked or not r["first_author"]:
            continue
        toks = set(norm_title(r["title"]).split()) - STOP
        for other in by_author.get(sname(r["first_author"]), []):
            o = rows[other]
            if (o["year"] or 0) < (r["year"] or 0) - 1 or (o["year"] or 0) > (r["year"] or 0) + 5:
                continue
            otoks = set(norm_title(o["title"]).split()) - STOP
            jac = len(toks & otoks) / max(1, len(toks | otoks))
            ratio = difflib.SequenceMatcher(None, norm_title(r["title"]), norm_title(o["title"])).ratio()
            if jac >= 0.45 or ratio >= 0.7:
                edge(oa, other, "uncertain", f"similar title (word overlap {jac:.2f}), same first author")
    rule_pairs = set(uncertain)  # found by a rule (title, OpenAlex link): Jev never drops these, the checkers decide
    if scores:  # Jev routes the pairs it scored; checker verdicts on a pair always win (cmd_apply reads them)
        for p_id, p in sorted(scores.items()):
            a, b = p_id.split("~")
            key = (a, b)
            if a not in rows or b not in rows or not {a, b} & inc or key in certain:
                continue
            has_preprint = "preprint" in (rows[a]["type"], rows[b]["type"])
            if p_id in judged:  # the checkers' verdict decides, whatever Jev said
                uncertain.setdefault(key, f"Jev p={p:.2f}, judged by the checkers")
            elif p >= merge_at and has_preprint:
                certain[key] = f"Jev same work, p={p:.2f}"
                uncertain.pop(key, None)
            elif p >= drop_below:
                uncertain.setdefault(key, f"Jev p={p:.2f}" + ("" if has_preprint else ", two published records"))
            elif key in uncertain and key not in rule_pairs:
                del uncertain[key]  # only an embedding put the pair here, Jev says different, and no checker saw it
    return rows, inc, certain, uncertain


def groups_from(rows, edges) -> dict[str, list[str]]:
    dsu = DSU()
    for a, b in edges:
        dsu.union(a, b)
    out = defaultdict(list)
    for x in list(dsu.p):
        out[dsu.find(x)].append(x)
    return {"|".join(sorted(v)): sorted(v) for v in out.values() if len(v) > 1}


CALIB_WHY = "candidate pair (calibration sample)"


def edge_tier(why: str) -> int:
    """How strong an edge is, for constrained_groups: 0 shared ID or publisher link, 2 the title rule, 3 an OpenAlex
    link, 4 Jev (1 is a checker-confirmed pair)."""
    if why.startswith(("same DOI or PMID", "epmc link", "crossref link", "page-upgrade link")):
        return 0
    if why.startswith("identical title"):
        return 2
    if why.startswith("openalex"):
        return 3
    return 4


def constrained_groups(rows, certain: dict, confirmed: list, judged: dict) -> tuple[dict, list]:
    """Groups from certain edges and checker-confirmed pairs, joined strongest first. A union that would put two
    records into one group although both checkers (or an override) judged them different works is refused: a verdict
    on one pair must not be undone through other edges. Returns (groups, refused), refused being
    [((a, b), why, tier, the separated pair)]."""
    cannot: dict[str, set] = defaultdict(set)
    for p, v in judged.items():
        if not v["a"].get("same_work") and not v["b"].get("same_work"):
            a, b = p.split("~")
            cannot[a].add(b)
            cannot[b].add(a)
    edges = sorted([(edge_tier(why), k, why) for k, why in certain.items()]
                   + [(1, k, "checker-confirmed") for k in confirmed if k not in certain])
    parent: dict[str, str] = {}
    members: dict[str, set] = {}

    def find(x):
        if x not in parent:
            parent[x], members[x] = x, {x}
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    refused = []
    for tier, (a, b), why in edges:
        ra, rb = find(a), find(b)
        if ra == rb:
            continue
        small, big = (ra, rb) if len(members[ra]) <= len(members[rb]) else (rb, ra)
        clash = next(((x, y) for x in members[small] for y in cannot.get(x, ()) if y in parent and find(y) == big), None)
        if clash:
            refused.append(((a, b), why, tier, pid(*clash)))
            continue
        parent[small] = big
        members[big] |= members.pop(small)
    groups = {"|".join(sorted(m)): sorted(m) for m in members.values() if len(m) > 1}
    return groups, refused


def route_refused(refused, ver, uncertain, pending) -> list[str]:
    """Refused unions: an unjudged title, OpenAlex or Jev edge goes to the checkers; anything else (a publisher link, a
    shared ID, a checker-confirmed pair) is left apart and reported for a human."""
    report = []
    for (a, b), why, tier, clash in refused:
        if tier >= 2 and pid(a, b) not in ver:
            uncertain.setdefault((a, b), why)
            if (a, b) not in pending:
                pending.append((a, b))
        else:
            report.append(f"{a}~{b} ({why}) would join {clash}, which the checkers or an override separated; "
                          "left apart: decide by hand (overrides.jsonl)")
    return report


def cmd_plan(conn, pair_batch: int, conflict_batch: int) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    rows, inc, certain, uncertain = build(conn)
    ver = verdicts()
    confirmed = [k for k in uncertain if ver.get(pid(*k), {}).get("same")]
    pending = [k for k in uncertain if pid(*k) not in ver]
    groups, refused = constrained_groups(rows, certain, confirmed, ver)
    human = route_refused(refused, ver, uncertain, pending)
    groups = {k: v for k, v in groups.items() if set(v) & inc}
    adj = adjudications()
    conflicts = {k: v for k, v in groups.items()  # a full-text decision needs no adjudicator, nor does the focus rule
                 if len({rows[x]["decision"] for x in v} - {None}) > 1 and k not in adj and not full_text(rows, v)
                 and not out_of_focus(rows, v)}
    # Batches that already have verdicts are kept as the audit record; unprocessed ones are rewritten. New batches are
    # numbered after every existing one, so a verdict file is never overwritten. An unjudged calibration sample is kept.
    def next_number(prefix: str, done_suffix: str) -> int:
        for old in DIR.glob(f"{prefix}-[0-9][0-9][0-9].jsonl"):
            if not any(DIR.glob(f"{old.stem}{done_suffix}")):
                if CALIB_WHY in old.read_text(encoding="utf-8")[:2000]:
                    print(f"      kept {old.name}: a calibration sample still waiting for the checkers")
                    continue
                old.unlink()
        nums = [int(m.group(1)) for f in DIR.glob(f"{prefix}-*.jsonl") if (m := re.match(rf"{prefix}-(\d{{3}})", f.name))]
        return max(nums, default=0) + 1

    p0, c0 = next_number("pairs", "-a.jsonl"), next_number("conflicts", "-adjudicated.jsonl")
    for i in range(0, len(pending), pair_batch):
        with (DIR / f"pairs-{p0 + i // pair_batch:03d}.jsonl").open("w", encoding="utf-8") as f:
            for a, b in pending[i:i + pair_batch]:
                why = uncertain[(a, b)]
                shown = "candidate pair" if why.startswith(("Jev", "openalex", "embedding")) else why  # no Jev score
                f.write(json.dumps({"pair": pid(a, b), "why_paired": shown, "a": summary(rows[a]),
                                    "b": summary(rows[b])}, ensure_ascii=False) + "\n")
    for line in human:
        print(f"      conflict: {line}")
    keys = sorted(conflicts)
    for i in range(0, len(keys), conflict_batch):
        with (DIR / f"conflicts-{c0 + i // conflict_batch:03d}.jsonl").open("w", encoding="utf-8") as f:
            for k in keys[i:i + conflict_batch]:
                f.write(json.dumps({"group": k, "records": [
                    summary(rows[x], 2500) | {"decision": rows[x]["decision"], "reason": rows[x]["reason"]}
                    for x in conflicts[k]]}, ensure_ascii=False) + "\n")
    print(f"plan: {len(certain)} certain edges ({Counter(certain.values()).most_common()}); "
          f"{len(uncertain)} uncertain pairs ({len(confirmed)} confirmed, {len(pending)} still to check)")
    print(f"      {len(groups)} duplicate groups touching includes, {sum(len(v) for v in groups.values())} records; "
          f"{len(conflicts)} with conflicting decisions still to adjudicate; {len(refused)} unions refused because "
          f"they would join records the checkers separated ({len(human)} need a human)")
    print(f"      batches: {-(-len(pending) // pair_batch)} pair files, {-(-len(keys) // conflict_batch)} conflict files "
          f"under {DIR}")


# ---------------------------------------------------------------- apply

def canonical(rows, members, relation_of) -> str:
    """The record kept for a work: an ingested record; then not a correction, abstract, copy or translation; then not a
    preprint (an eLife record counts as published: the article-typed one first, then the unversioned DOI, then later
    versions); then one with a PMCID, a PMID, more citations."""
    def rank(x):
        r = rows[x]
        m = ELIFE.match(plain_doi(r["doi"]))
        elife = (0 if r["type"] != "preprint" else 1, 0 if m.group(2) is None else 1, -int(m.group(2) or 0)) if m else (0, 0, 0)
        return (0 if r["citekey"] else 1,
                1 if relation_of.get(x) in NOT_RECORD else 0,
                1 if is_preprint(r) else 0,
                elife,
                0 if r["pmcid"] else (1 if r["pmid"] else 2),
                -(r["cited_by"] or 0), x)
    return min(members, key=rank)


def full_text(rows, members) -> list[str]:
    """The work's records decided at ingest on the full text (screened_by 'fulltext', CLAUDE.md Ingest step 5). Their
    decision settles the work, over title/abstract screening and dedupe adjudication."""
    return [x for x in members if (rows[x]["screened_by"] or "").startswith("fulltext") and rows[x]["decision"]]


def out_of_focus(rows, members) -> list[str]:
    """The work's records excluded by the wiki's focus rule (screened_by 'focus', written by `litwik.ties exclusions`).
    The rule judges the work, and the exclusion is recorded on the record kept for it. One such record settles the
    work, over title/abstract screening and dedupe adjudication: its other records said include, and would bring it
    back. A full-text decision still comes first."""
    return [x for x in members if rows[x]["screened_by"] == "focus" and rows[x]["decision"] == "exclude"]


def ingested_issue(rows, members, canon, relation_of) -> str:
    """How a work breaks CLAUDE.md's one-kept-record ingest rule, or '' if it doesn't. An ingested record always stays
    kept, so a work stays kept as an ingested preprint after its published version turns up."""
    ingested = [x for x in members if rows[x]["citekey"]]
    if len(ingested) > 1:
        keys = sorted({rows[x]["citekey"] for x in ingested})
        if len(keys) == 1:  # one page, citekey on several records: its page changed DOI, or seed predates 2026-11-21
            return (f"citekey {keys[0]} sits on {', '.join(sorted(ingested))}; run discover.py seed, which keeps it on "
                    "the one record its page names, then dedupe.py apply; resolve any records seed reports as unlinked")
        return "ingested twice: " + ", ".join(keys)
    published = [x for x in members if x != canon and not is_preprint(rows[x])
                 and relation_of.get(x) not in NOT_RECORD]
    if rows[canon]["citekey"] and is_preprint(rows[canon]) and published:
        return (f"kept as the ingested preprint {rows[canon]['citekey']}; published version now known: "
                f"{', '.join(published)}. Re-read the page from it (CLAUDE.md, Upgrade a preprint page)")
    return ""


PRIOR_DDL = """CREATE TABLE IF NOT EXISTS dedupe_prior (openalex TEXT PRIMARY KEY, decision TEXT, status TEXT, reason TEXT,
  themes TEXT, species TEXT, areas TEXT, paper_kind TEXT, screened_by TEXT, saved TEXT);"""
# A record's own screening, saved the first time apply aligns its decision to its work's, so that apply can give it
# back if the record later leaves the group (a link withdrawn, a checker or override separating it).


def cmd_apply(conn, dry_run: bool) -> None:
    migrate_candidates(conn)
    conn.executescript(PRIOR_DDL)
    rows, inc, certain, uncertain = build(conn)
    ver = verdicts()
    confirmed = [k for k in uncertain if ver.get(pid(*k), {}).get("same")]
    pending = [k for k in uncertain if pid(*k) not in ver]
    all_groups, refused = constrained_groups(rows, certain, confirmed, ver)
    human = route_refused(refused, ver, uncertain, pending)
    if pending:
        print(f"apply: {len(pending)} uncertain pairs have no verdict yet; they are left unmerged")
    groups = {k: v for k, v in all_groups.items() if set(v) & inc}
    # relation labels from the checkers: a record named as a correction, abstract, copy or translation is never the record
    relation_of = {}
    for k in confirmed:
        for side in ("a", "b"):
            v = ver[pid(*k)][side]
            if v.get("relation") in NOT_RECORD and v.get("which") in ("a", "b"):
                relation_of[k[0] if v["which"] == "a" else k[1]] = v["relation"]
    adj = adjudications()
    # Published versions on record but missing from the table: add them, then they join their preprint's group. A link
    # is keyed on its DOI (the PMID OpenAlex gives a merged work can be the preprint's own PubMed record); on its PMID
    # only when it has no DOI. Another server's copy and a pending page upgrade add nothing.
    missing = []
    known_doi = {doi_key(r["doi"]) for r in rows.values() if r["doi"]}
    known_pmid = {str(r["pmid"]) for r in rows.values() if r["pmid"]}
    in_groups = {x for v in groups.values() for x in v}
    for pre, d, m, src in conn.execute("SELECT preprint, published_doi, published_pmid, source FROM preprint_links "
                                       "WHERE published_doi != '' OR published_pmid != ''"):
        if src in ("openalex-copy", "openalex-upgrade") or pre not in rows or rows[pre]["decision"] != "include" \
                or pre in in_groups:
            continue
        if d and doi_key(d) not in known_doi:
            missing.append((pre, plain_doi(d), ""))
        elif not d and m and str(m) not in known_pmid:
            missing.append((pre, "", str(m)))
    report = {"groups": len(groups), "records": sum(len(v) for v in groups.values()), "marked": 0, "added": 0,
              "decisions_set": 0, "relations": Counter(), "examples": [], "ingested": [], "unadjudicated": [],
              "unfetched": [], "restored": [], "refused": human}
    added, new_rows = {}, {}
    if missing:
        pmids = sorted({m for _, _, m in missing if m})
        exact = sorted({d for _, d, _ in missing if d})
        fetched = [epmc_row(res) for res in epmc_records([("MED", p) for p in pmids])] if pmids else []
        fetched += [row(w) for w in by_doi(exact)] if exact else []
        by_key = {}
        for r in filter(None, fetched):
            if r.get("pmid"):
                by_key.setdefault(("pmid", str(r["pmid"])), r)
            if r.get("doi"):
                by_key.setdefault(("doi", plain_doi(r["doi"])), r)
        stems = sorted({doi_key(d) for d in exact if ("doi", d) not in by_key and doi_key(d) != d})
        for r in filter(None, (row(w) for w in (by_doi(stems) if stems else []))):  # an eLife version: its umbrella
            by_key.setdefault(("doi", plain_doi(r["doi"])), r)
        for pre, d, m in missing:
            r = (by_key.get(("doi", d)) or by_key.get(("doi", doi_key(d)))) if d else by_key.get(("pmid", m))
            if not r or (d and doi_key(r["doi"]) != doi_key(d)) or r.get("openalex") == pre:
                report["unfetched"].append((pre, d or f"PMID {m}", "not found"))
                continue
            r = dict(r)
            for k in ("pmid", "pmcid"):  # an OpenAlex work merged with the preprint can carry the preprint's own IDs
                if r.get(k) and str(r[k]) == str(rows[pre][k] or ""):
                    r[k] = ""
            if dry_run or add_row(conn, r, f"dedupe:published-version-of:{pre}", 0):
                added[r["openalex"]] = pre
                new_rows[r["openalex"]] = r
            else:
                report["unfetched"].append((pre, d or f"PMID {m}", f"a record with its ID exists ({r['openalex']})"))
    if added and not dry_run:
        conn.commit()
        rows, _, _ = load(conn)
    for new, pre in added.items():
        if new in rows or dry_run:
            key = next((k for k, v in groups.items() if pre in v), None)
            if key:
                groups[key] = sorted(set(groups[key]) | {new})
            else:
                groups[f"{pre}|{new}"] = sorted({pre, new})
            if dry_run and new not in rows:  # the record a real run would add, unscreened
                rows[new] = {"doi": "", "type": "article", "pmcid": "", "pmid": ""} | new_rows[new] | {
                    "openalex": new, "citekey": None, "cited_by": new_rows[new].get("cited_by") or 0, "decision": None,
                    "reason": "", "screened_by": "", "status": "harvested"}
    report["added"] = len(added)
    if not dry_run:  # rerunnable: marks are recomputed from the current links and verdicts
        conn.execute("UPDATE candidates SET duplicate_of = NULL, dup_relation = NULL WHERE duplicate_of IS NOT NULL")
    marked: set[str] = set()
    for key, members in sorted(groups.items()):
        canon = canonical(rows, members, relation_of)
        issue = ingested_issue(rows, members, canon, relation_of)
        if issue:
            report["ingested"].append((canon, issue))
        decisions = {rows[x]["decision"] for x in members} - {None}
        ft = full_text(rows, members)
        ft_decisions = {rows[x]["decision"] for x in ft}
        if len(ft_decisions) > 1:
            report["ingested"].append((canon, "full-text decisions disagree: "
                                       + ", ".join(f"{x} {rows[x]['decision']}" for x in ft)))
        by_adj = False
        focus = out_of_focus(rows, members)
        if len(ft_decisions) == 1:  # ingest read the full text, which settles the work
            work = rows[ft[0]]["decision"]
            why = f"dedupe: settled by the full text of {ft[0]} ({rows[ft[0]]['reason'] or ''})"
        elif focus:  # the focus rule judges the work, whichever of its records the exclusion is recorded on
            work = "exclude"
            why = f"dedupe: out of focus, as recorded on {focus[0]} ({rows[focus[0]]['reason'] or ''})"
        elif key in adj:
            work, by_adj = adj[key]["decision"], True
            why = f"dedupe adjudication: {adj[key].get('reason', '')}"
        elif decisions == {"include"} or "include" in decisions and len(decisions) == 1:
            work, why = "include", ""
        elif "include" in decisions and "exclude" in decisions:  # plan batches these for the adjudicator first
            work, why = "include", "dedupe: decisions conflicted and were not adjudicated; kept as include"
            report["unadjudicated"].append(key)
        else:
            work, why = (decisions.pop() if decisions else None), ""
        if len(ft_decisions) == 1:
            src = ft[0]
        elif focus:
            src = focus[0]
        else:
            src = next((x for x in members if rows[x]["decision"] == work), None) if work else None
        if by_adj:  # the adjudicator's own labels for the work
            a = adj[key]
            labels = {"reason": why, "themes": ";".join(a.get("themes") or []), "species": ";".join(a.get("species") or []),
                      "areas": ";".join(a.get("areas") or []), "paper_kind": a.get("paper_kind") or ""}
        elif src:
            s = rows[src]
            labels = {"reason": why or f"dedupe: same work as {src} ({s.get('reason') or ''})", "themes": s.get("themes"),
                      "species": s.get("species"), "areas": s.get("areas"), "paper_kind": s.get("paper_kind")}
        else:
            labels = None
        for x in members:
            r = rows[x]
            rel = None if x == canon else (relation_of.get(x) or (
                "preprint" if is_preprint(r) and not is_preprint(rows[canon]) else
                "preprint-version" if is_preprint(r) or (is_elife(r["doi"]) and is_elife(rows[canon]["doi"])) else
                "published-version" if is_preprint(rows[canon]) else "same-record"))
            if rel and not r["citekey"]:  # an ingested record is never marked (see ingested_issue)
                report["relations"][rel] += 1
                report["marked"] += 1
                marked.add(x)
            if dry_run or r["citekey"]:
                continue
            conn.execute("UPDATE candidates SET duplicate_of = ?, dup_relation = ? WHERE openalex = ?",
                         (None if x == canon else canon, rel, x))
            if work and r["decision"] != work and labels:
                conn.execute("INSERT OR IGNORE INTO dedupe_prior SELECT openalex, decision, status, reason, themes, "
                             "species, areas, paper_kind, screened_by, ? FROM candidates WHERE openalex = ? "
                             "AND coalesce(screened_by, '') NOT LIKE 'dedupe%'", (now(), x))
                conn.execute("UPDATE candidates SET decision = ?, status = 'screened', reason = ?, themes = ?, species = ?, "
                             "areas = ?, paper_kind = ?, screened_by = ?, updated = ? WHERE openalex = ?",
                             (work, labels["reason"], labels["themes"], labels["species"], labels["areas"],
                              labels["paper_kind"], "dedupe-adjudicated" if by_adj else "dedupe", now(), x))
                report["decisions_set"] += 1
        if len(report["examples"]) < 12 and len(members) > 2:
            report["examples"].append((canon, members))
    # A record whose decision apply aligned to its work's, and which is in no group now, gets its own screening back
    # (dedupe_prior); a record apply added goes back to unscreened. Otherwise it would stay an included work on the
    # strength of a merge that no longer holds.
    grouped = {x for v in groups.values() for x in v}
    for x, r in sorted(rows.items()):
        if not (r["screened_by"] or "").startswith("dedupe") or x in grouped:
            continue
        prior = conn.execute("SELECT * FROM dedupe_prior WHERE openalex = ?", (x,)).fetchone()
        if prior:
            back = {k: prior[k] for k in ("decision", "status", "reason", "themes", "species", "areas", "paper_kind",
                                          "screened_by")}
        else:
            back = {"decision": None, "status": "harvested", "reason": "dedupe: no longer grouped with the work it was "
                    "aligned to, and never screened on its own", "screened_by": None}
        report["restored"].append((x, r["decision"], back["decision"]))
        if not dry_run:
            conn.execute(f"UPDATE candidates SET {', '.join(k + ' = ?' for k in back)}, updated = ? WHERE openalex = ?",
                         [*back.values(), now(), x])
            conn.execute("DELETE FROM dedupe_prior WHERE openalex = ?", (x,))
    # An ingested preprint whose OpenAlex work now names its published version (links wrote 'openalex-upgrade').
    for pre, d in conn.execute("SELECT preprint, published_doi FROM preprint_links WHERE source = 'openalex-upgrade'"):
        if pre in rows and rows[pre]["citekey"] and plain_doi(rows[pre]["doi"]) != plain_doi(d):
            report["ingested"].append((pre, f"OpenAlex now names the published version {d} of the ingested preprint "
                                            f"{rows[pre]['citekey']}: upgrade the page (CLAUDE.md, Upgrade a preprint "
                                            "page), and run dedupe.py links before seed and apply"))
    # Ingested records that groups don't account for. A record that lost its page's citekey but is still kept would be
    # taken for a work not yet ingested and ingested again; a citekey on records in different groups counts twice.
    for x, r in sorted(rows.items()):
        if r["screened_by"] == "corpus" and not r["citekey"] and r["decision"] == "include" and x not in marked:
            report["ingested"].append((x, f"lost its page's citekey ({r['reason']}) but is still kept, so it looks like "
                                          "a work not yet ingested: link it to the page's record, or screen it again"))
    group_of = {x: key for key, members in groups.items() for x in members}
    holders: dict[str, list[str]] = defaultdict(list)
    for x, r in rows.items():
        if r["citekey"]:
            holders[r["citekey"]].append(x)
    for ck, xs in sorted(holders.items()):
        if len(xs) > 1 and len({group_of.get(x, x) for x in xs}) > 1:
            report["ingested"].append((sorted(xs)[0], f"citekey {ck} sits on {', '.join(sorted(xs))}, which dedupe "
                                                      "does not group as one work; run discover.py seed and resolve "
                                                      "what it reports"))
    if not dry_run:
        conn.commit()
    left = conn.execute("SELECT count(*) FROM candidates WHERE decision = 'include' AND duplicate_of IS NULL").fetchone()[0]
    print(f"apply{' (dry run)' if dry_run else ''}: {report['groups']} groups, {report['records']} records; "
          f"{report['marked']} marked duplicate ({dict(report['relations'])}); {report['added']} published versions "
          f"added; {report['decisions_set']} decisions aligned; unique included works "
          f"{'before this merge' if dry_run else 'now'}: {left}")
    if report["unadjudicated"]:
        print(f"  WARNING: {len(report['unadjudicated'])} works have records screened include and exclude, with no "
              f"adjudication, so the include default {'would decide' if dry_run else 'decided'} them. Run dedupe.py plan "
              f"(after any new pair verdicts) and the dedupe-verify workflow before apply: {report['unadjudicated'][:5]}")
    print(f"  ingested works flagged against the one-kept-record rule: {len(report['ingested'])}")
    for canon, issue in report["ingested"]:
        print(f"    {canon}: {issue}")
    for line in report["refused"]:
        print(f"  conflict for a human: {line}")
    if report["unfetched"]:
        print(f"  {len(report['unfetched'])} linked published versions could not be added: "
              + "; ".join(f"{p} -> {d} ({why})" for p, d, why in report["unfetched"]))
    if report["restored"]:
        print(f"  {len(report['restored'])} records left their group and {'would get' if dry_run else 'got'} their own "
              "screening back: " + "; ".join(f"{x} {a} -> {b}" for x, a, b in report["restored"]))
    if not dry_run:
        write_report(conn, report)


def write_report(conn, report) -> None:
    rows = conn.execute("SELECT openalex, title, year, type, dup_relation, duplicate_of FROM candidates "
                        "WHERE duplicate_of IS NOT NULL ORDER BY duplicate_of").fetchall()
    canon = {r[0]: r for r in conn.execute("SELECT openalex, title, year, type, venue FROM candidates WHERE openalex IN "
                                           f"({','.join('?' * len({x['duplicate_of'] for x in rows}))})",
                                           sorted({x["duplicate_of"] for x in rows}))} if rows else {}
    today = time.strftime("%Y-%m-%d")
    # totals from the table, not from this run, so a rerun reports the same state
    added = conn.execute("SELECT type, doi FROM candidates WHERE found_via LIKE 'dedupe:published-version-of:%'").fetchall()
    copies = sum(r[0] == "preprint" and not is_elife(r[1]) for r in added)
    report["added"] = f"{len(added) - copies}, plus {copies} copies on other preprint servers"
    report["decisions_set"] = conn.execute("SELECT count(*) FROM candidates WHERE screened_by LIKE 'dedupe%'").fetchone()[0]
    lines = [f"# Duplicate records merged ({today})", "",
             "Generated by `litwik dedupe apply`. Each work keeps one record, the version of record where one "
             "exists, and its other records point to it (`duplicate_of`, `dup_relation` in the candidates table and in "
             "`discovery/candidates.jsonl`). Ingest takes only records with no `duplicate_of`; a preprint stays available "
             "as the fallback CLAUDE.md allows.", "",
             f"- Groups: {report['groups']}; records in them: {report['records']}; marked duplicate: {report['marked']}.",
             f"- By relation: {', '.join(f'{k} {v}' for k, v in report['relations'].most_common())}.",
             f"- Published versions added to the table (their preprint was included): {report['added']}.",
             f"- Decisions aligned to one per work: {report['decisions_set']}.",
             f"- Ingested works flagged against the one-kept-record rule (CLAUDE.md, Ingest step 1): "
             f"{len(report['ingested'])}."]
    lines += [f"  - {canon}: {issue}" for canon, issue in report["ingested"]]
    lines += [f"- Unions refused because they would join records the checkers or an override separated, left for a "
              f"human: {len(report.get('refused', []))}."]
    lines += [f"  - {line}" for line in report.get("refused", [])]
    lines += [f"- Linked published versions that could not be added: {len(report.get('unfetched', []))}."]
    lines += [f"  - {p} -> {d} ({why})" for p, d, why in report.get("unfetched", [])]
    lines += [f"- Records that left their group and got their own screening back: {len(report.get('restored', []))}."]
    lines += [f"  - {x}: {a} -> {b}" for x, a, b in report.get("restored", [])]
    lines += ["", "| Kept (version of record) | Year | Duplicate | Relation |", "|---|---|---|---|"]
    for r in rows:
        c = canon.get(r["duplicate_of"])
        lines.append(f"| {(c['title'] if c else r['duplicate_of'])[:80]} ({r['duplicate_of']}) | {c['year'] if c else ''} | "
                     f"{r['openalex']} ({r['type']}, {r['year']}) | {r['dup_relation']} |")
    (DISCOVERY / "dedupe-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {DISCOVERY / 'dedupe-report.md'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge duplicate records of one work among the candidates.")
    parser.add_argument("step", choices=["links", "score", "calib", "plan", "apply"])
    parser.add_argument("--pair-batch", type=int, default=40)
    parser.add_argument("--conflict-batch", type=int, default=25)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--workers", type=int, default=8, help="score: parallel Jev requests")
    parser.add_argument("--limit", type=int, help="score: ask at most this many pairs")
    parser.add_argument("--sample", type=int, default=0, help="calib: pairs to write for the checkers")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    migrate_candidates(conn)
    migrate_links(conn)
    if args.step == "links":
        cmd_links(conn)
    elif args.step == "score":
        cmd_score(conn, args.dry_run, args.workers, args.limit)
    elif args.step == "calib":
        cmd_calib(conn, args.sample, args.pair_batch)
    elif args.step == "plan":
        cmd_plan(conn, args.pair_batch, args.conflict_batch)
    else:
        cmd_apply(conn, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
