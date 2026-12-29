"""Ingest batches: choose the next papers, look them up, name them, fetch and read them, draft their source pages, and
the bookkeeping between the workflows (a wiki's CLAUDE.md, section 6, Ingest). Written 2026-11-22 for the scheduled
weekly run, from the scripts batches 1 and 2 used.

Each batch lives in <kb dir>/ingest/<batch>/: selected.json, meta.json, keys.tsv (citekey, DOI, PMCID), fetch.json,
text/ (readable text for the readers), read-args.json, keys-in.txt (papers in scope, one per line), repair-<round>.json.

Selection (adopted 2026-11-22, the human's choice: the most on-topic and essential works first, working outwards):
  1. the user's queue (<kb dir>/runs/queue.jsonl, written by `litwik runs queue` and the app), in queue order, without
     the papers whose full text was out of scope, unless queued again since. A paper the user skipped (the last event
     of its work in that file) is passed over here and below until it is queued again;
  2. new papers (`is_new`: added after the wiki's first week, and published last year or later), best first;
  3. the other kept primary articles with PMC full text. The AC wiki (a scope file without a topic) scores papers by
     `priority`: focus on the wiki's question (animal auditory physiology
     first, then human auditory and animal other-sense work together, then the rest; animal physiology above human-only; awake above anesthetized) times importance (citations
     per year, and links to the corpus's own citation network). `tier` (1 = auditory x state x neural data, 2 = other
     senses or methods, 3 = the rest) is reported, not used to order. Every other wiki scores them by
     `general_priority`: the screening's probability times that importance.
  Only papers whose JATS XML is in NCBI's PMC dataset on AWS are taken (the ingest reads XML).

`reading_order` gives this order without writing anything or asking NCBI; `litwik pages ahead` shows it.

Usage, from inside the wiki:
  litwik batch select <batch> [--n N] [--kinds primary,review] [--weekly --allowance-now P]
                                           the next papers (selected.json); none when the week's cap is used up, and
                                           no more than the caps leave (litwik runs gate); --weekly: the scheduled
                                           run's, refused while it is paused
  litwik batch meta <batch>                OpenAlex and PubMed lookups (meta.json)
  litwik batch keys <batch>                citekeys (keys.tsv): first author, PubMed year, two title words; unique
  litwik batch fetch <batch>               litwik fetch_paper and jats_text for each paper (fetch.json, text/)
  litwik batch read-args <batch>           the read-scope workflow's args (read-args.json)
  litwik batch drafts <batch> <results>    source-page frontmatter for papers in scope (keys-in.txt); exclusions
                                           recorded through `litwik discover import` (screened_by: fulltext). A paper the
                                           reader calls borderline waits for the rejudge-scope workflow (rejudge-args.json;
                                           save its result as rejudge-results.json and run drafts again)
  litwik batch build <batch>               litwik build for the papers in scope, ten per process (GPU memory)
  litwik batch repair <batch> --round r2   repair-round inputs for papers with flagged items (repair-r2.json, and the
                                           workflow's args in repair-r2-args.json). --stale: for verified claims the span
                                           check of today would not pass, instead of flagged items
  litwik batch merge <batch> --round r2    the round's recheck verdicts over the earlier ones, by id
  litwik batch checklist <batch>           text-only papers onto wiki/pdf-checklist.md
  litwik batch reread <batch> [--keys K ...] [--pending]  papers read without figures whose PDF has been filed: inputs
                                           for the reread-figures workflow (reread-args.json, repair-fig.json)
  litwik batch reread-again <batch>        what the workflow's recheck did not accept, for a further round (from: repair)
  litwik batch reread-join <batch>         that round's corrections and verdicts merged into the first round's files
  litwik batch reread-check <batch>        after the workflow: nothing lost on the pages, every flag accounted for
  litwik batch reread-changes <batch>      what changed, and the topic pages that hold or cite it
  litwik batch reread-cites <batch>        every line of a topic page that cites a corrected paper, with the corrections,
                                           for the propagate-corrections workflow (cites-args.json)
  litwik batch reread-apply <batch>        that workflow's checked edits put into the topic pages (--dry-run to see them)
  litwik batch reread-done <batch>         record those papers as re-read (so --pending leaves them out)
  litwik batch zoom <citekey> <page> <left> <top> <right> <bottom> <out.png>   part of a PDF page at 300 dpi
  litwik batch cost <workflow dir> ...     list-price cost of workflow runs, by stage and model
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import datetime as dt
import glob
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from . import common, ties
from .common import KB_DIR, SOURCES, VAULT, connect, migrate_candidates

WORK = KB_DIR / "ingest"
RUNS = KB_DIR / "runs"
CLAIMS_OUT = KB_DIR / "claims" / "out"
S3 = "https://pmc-oa-opendata.s3.amazonaws.com"
UA = "litwik-fetch/0.1 (personal research wiki; Python urllib)"
STATES = ("arousal", "locomotion", "other_movement", "task_engagement", "selective_attention", "stimulus_expectation",
          "motor_prediction", "self_generated_sound", "behavioral_learning", "reward_or_value",
          "sleep_or_anesthesia_vs_wake", "task_context_or_rules", "neuromodulation", "arousal_source_sensory_link")
VOCAB = {  # CLAUDE.md section 4; status/ tags are not the reader's to set
    "state": "arousal locomotion movement engagement attention expectation reward learning context sleep-anesthesia",
    "area": "a1 aud-secondary mgb ic v1 visual-higher lgn s1 somatosensory-thalamus olfactory m2 prefrontal "
            "basal-forebrain lc brainwide",
    "cell": "pyramidal pv sst vip l1-ndnf",
    "mod": "acetylcholine noradrenaline dopamine serotonin",
    "species": "mouse rat ferret gerbil marmoset macaque human cat bat songbird insect",
    "method": "ephys two-photon widefield whole-cell optogenetics chemogenetics photometry-miniscope inactivation "
              "pupillometry face-video encoding-model eeg-meg fmri intracranial"}
ALLOWED = {f"{k}/{v}" for k, vs in VOCAB.items() for v in vs.split()}


def topic() -> str:
    """What the wiki is about, from its scope file; '' for the AC wiki, which keeps its own prompts, tags and scores."""
    from .builder import scope
    from .common import WIKI
    return scope(WIKI)["topic"]


def allowed_tags() -> set[str]:
    """The tags a reader may set: the AC wiki's vocabulary, or the tags of the wiki's own facets file (its tag_map).
    status/ tags are not the reader's to set."""
    if not topic():
        return ALLOWED
    from .common import WIKI
    path = WIKI.file("facets")
    tag_map = load(path).get("tag_map") if path.is_file() else None
    return {t for t in tag_map or {} if not t.startswith("status/")}


def facet_rows() -> dict[str, dict]:
    """OpenAlex id -> its line of discovery/facet-tags.jsonl. A wiki without that file has no tags there."""
    path = VAULT / "discovery" / "facet-tags.jsonl"
    if not path.is_file():
        return {}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {d["openalex"]: d for d in rows}


def bdir(batch: str) -> Path:
    d = WORK / batch
    d.mkdir(parents=True, exist_ok=True)
    return d


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def keys_tsv(b: Path) -> list[list[str]]:
    return [line.split("\t") for line in (b / "keys.tsv").read_text(encoding="utf-8").splitlines() if line.strip()]


def keys_in(b: Path) -> list[str]:
    return [k.strip() for k in (b / "keys-in.txt").read_text(encoding="utf-8").splitlines() if k.strip()]


def litwik(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run a litwik tool from inside the wiki, as its own process."""
    return subprocess.run([sys.executable, "-X", "utf8", "-m", "litwik", *args], cwd=VAULT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env={**os.environ, **(env or {})})


# ---------------------------------------------------------------------------------------------------------- select
def tier(f: dict) -> int:
    """The priority tier of a candidate from its screening facets (probabilities, discovery/facet-tags.jsonl)."""
    g = lambda k: f.get(k) or 0  # noqa: E731
    aud = max(g("auditory_cortex"), g("auditory_subcortical"))
    other = max(g("visual_system"), g("somatosensory_system"), g("olfactory_system"), g("multisensory_system"))
    state, neural = max(g(s) for s in STATES), g("neural_data")
    if g("clinical_focus") >= 0.5:
        return 3
    if aud >= 0.5 and state >= 0.5 and neural >= 0.5:
        return 1
    if ((other >= 0.5 and state >= 0.5 and neural >= 0.5) or (aud >= 0.5 and neural >= 0.5)
            or max(g("state_measurement_method"), g("method_pupillometry"), g("method_face_video")) >= 0.5):
        return 2
    return 3


def priority(f: dict, cites_per_year: float, links: int) -> float:
    """How soon a candidate is ingested (adopted 2026-11-22): focus on the wiki's question times importance.
    Focus: an auditory system (or, at 0.6, another sensory system) x an in-scope state variable x neural data, from the
    screening facets' probabilities; x0.6 for human-only studies and x0.8 for studies with no awake behaving animal;
    x0.5 for a clinical focus. Importance: log(1 + citations per year) x (1 + 0.25 per link to the corpus's own
    citation network, from discovery's snowballing)."""
    g = lambda k: f.get(k) or 0  # noqa: E731
    sensory = max(g("auditory_cortex"), g("auditory_subcortical"),
                  0.6 * max(g("visual_system"), g("somatosensory_system"), g("olfactory_system"),
                            g("multisensory_system")))
    focus = sensory * max(g(s) for s in STATES) * g("neural_data")
    focus = max(focus, 0.3 * max(g("state_measurement_method"), g("method_pupillometry"), g("method_face_video")))
    focus *= (0.6 if g("humans_only") >= 0.5 else 1.0) * (1.0 if g("awake_behaving") >= 0.5 else 0.8)
    focus *= 0.5 if g("clinical_focus") >= 0.5 else 1.0
    return focus * math.log1p(max(0.0, cites_per_year)) * (1 + 0.25 * links)


def general_priority(probability: float | None, cites_per_year: float, links: int) -> float:
    """`priority` for a wiki with a topic of its own: the screening's probability that the paper is in scope (0.5 when it
    has none) times the same importance."""
    p = 0.5 if probability is None else probability
    return p * math.log1p(max(0.0, cites_per_year)) * (1 + 0.25 * links)


def is_new(row: dict, first: str, year_now: int) -> bool:
    """Whether a candidate is a new paper, read before the backlog: published last year or later (journals date some
    papers a year ahead), and added more than 7 days after `first`, the day of the wiki's first record. `first` is ''
    when the wiki has records from before days were kept: then every record with a day came after its start."""
    if not row["added"] or (row["year"] or 0) < year_now - 1:
        return False
    return not first or (dt.date.fromisoformat(row["added"]) - dt.date.fromisoformat(first)).days > 7


def kind_of(row: dict) -> str:
    """The kind a candidate counts as for --kinds. The decision model takes papers in without a paper_kind: those go by
    OpenAlex's type. Nothing is stored; the full-text reader settles the kind."""
    return row["paper_kind"] or ("review" if row["type"] == "review" else "primary")


def _events() -> list[dict]:
    """The lines of queue.jsonl, oldest first, without those that are not one event."""
    path, events = RUNS / "queue.jsonl", []
    if not path.exists():
        return []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(e, dict):
            events.append(e)
    return events


def queued() -> dict[str, str]:
    """The user's ingest queue: openalex ids added and not removed since, oldest first (a re-add moves to the end), each
    with the time it was added."""
    order: dict[str, str] = {}
    for e in _events():
        oa = e.get("openalex") or ""
        order.pop(oa, None)
        if e.get("op") == "add" and oa:
            order[oa] = e.get("when", "")
    return order


def queue() -> list[str]:
    """The ids of the ingest queue, in its order."""
    return list(queued())


def queued_as(conn) -> dict[str, list[str]]:
    """The queue by work: an openalex id -> the queued ids that stand for it, itself or a record merged into it since."""
    kept = dict(conn.execute("SELECT openalex, duplicate_of FROM candidates WHERE duplicate_of IS NOT NULL").fetchall())
    out: dict[str, list[str]] = {}
    for oa in queue():
        for work in {oa, kept.get(oa) or oa}:
            out.setdefault(work, []).append(oa)
    return out


def kept_record(cand: dict[str, dict], oa: str) -> str:
    """The record kept for the work of this one, through as many merges as there were."""
    seen = {oa}
    while (onward := (cand.get(oa) or {}).get("duplicate_of")) and onward in cand and onward not in seen:
        seen.add(onward)
        oa = onward
    return oa


def skipped(cand: dict[str, dict]) -> set[str]:
    """The works the user passed over, by the record kept now: those whose last event in the queue's file is a skip."""
    last = {kept_record(cand, e.get("openalex") or ""): e.get("op") for e in _events()}
    return {oa for oa, op in last.items() if op == "skip"}


def put_out(added: str, state: dict | None) -> bool:
    """Whether the full-text reader put a queued paper out of scope, and nobody has queued it again since."""
    if not isinstance(state, dict) or state.get("state") != "excluded":
        return False
    from .runs import _when
    since, then = _when(added), _when(state.get("when"))
    return not (since and then and since > then)


def queue_state(updates: dict[str, dict]) -> None:
    path = RUNS / "queue-state.json"
    RUNS.mkdir(parents=True, exist_ok=True)
    state = load(path) if path.exists() else {}
    state.update(updates)
    save(path, state)


def s3_listing(pmcid: str):
    pmcid = "PMC" + re.sub(r"\D", "", pmcid)
    req = urllib.request.Request(f"{S3}/?list-type=2&prefix={pmcid}.", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - an unreachable listing only skips the paper this time
        return pmcid, None
    files = dict(zip(re.findall(r"<Key>([^<]+)</Key>", text), map(int, re.findall(r"<Size>(\d+)</Size>", text))))
    versions = sorted({k.split("/")[0] for k in files}, key=lambda v: int(v.rsplit(".", 1)[1]))
    if not versions:
        return pmcid, {}
    v = versions[-1]
    f = {k: s for k, s in files.items() if k.startswith(v + "/")}
    return pmcid, {"xml": f"{v}/{v}.xml" in f, "pdf": f"{v}/{v}.pdf" in f,
                   "imgs": sum(k.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".tif")) for k in f)}


CAND_COLS = ("openalex, doi, pmid, pmcid, title, year, venue, cited_by, species, areas, themes, first_author, reason, "
             "paper_kind, type, decision, citekey, duplicate_of, found_via, added, score")
READ = {"candidates": (*CAND_COLS.split(", "), "expanded"), "papers": ("citekey", "doi", "pmid", "pmcid", "openalex"),
        "verified_findings": ("citekey",)}  # what the order and the suggested topics read


@contextlib.contextmanager
def read_only():
    """The knowledge base opened read only, for a wiki of any age: a column or table of READ that it lacks reads as empty."""
    path = common.DB_PATH.resolve()
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=120) if path.is_file() else sqlite3.connect(":memory:")
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA temp_store = MEMORY")
        for table, cols in READ.items():
            have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            lacking = ", ".join(f"NULL AS {c}" for c in cols if c not in have)
            if lacking:  # a view of this connection alone, which stands before the table
                conn.execute(f"CREATE TEMP VIEW {table} AS SELECT " + (f"*, {lacking} FROM main.{table}" if have else f"{lacking} WHERE 0"))
        yield conn
    finally:
        conn.close()


class Order(NamedTuple):
    papers: list[dict]              # the candidates, next first
    why: dict[str, tuple]           # openalex id -> (queue, new or priority; tier; citations per year)
    score: dict[str, float]         # openalex id -> its priority; none for a queued paper
    pool: list[dict]                # those of `papers` that nobody queued
    wanted: dict[str, list[str]]    # queued_as
    no_fulltext: list[str]          # queued ids of papers without PMC full text


def reading_order(kinds: list[str], conn: sqlite3.Connection | None = None) -> Order:
    """The papers still to be read, next first (the three groups above). Writes nothing and asks no network. `conn`: a
    connection of `read_only`; without one, its own."""
    with contextlib.nullcontext(conn) if conn else read_only() as conn:
        fac = {oa: d.get("facets") or {} for oa, d in facet_rows().items()}
        done = set()
        # a paper indexed ahead of the wiki (litwik ahead) has no source page: it is still to be ingested
        paged = " WHERE coalesce(source_page, '') != ''" if "source_page" in {r[1] for r in conn.execute("PRAGMA table_info(papers)")} else ""
        for doi, pmcid, oa in conn.execute(f"SELECT doi, pmcid, openalex FROM papers{paged}"):
            done |= {(doi or "").lower(), (pmcid or "").upper(), (oa or "").upper()} - {""}
        cand = {r["openalex"]: dict(r) for r in conn.execute(f"SELECT {CAND_COLS} FROM candidates")}
        days = [r["added"] or "" for r in cand.values()]
        first = min(days, default="")  # '' when any record has no day

        pages = {p.stem for p in SOURCES.glob("*.md")}

        passed, wanted, skips = held(), queued_as(conn), skipped(cand)
        def taken(r) -> bool:
            """In the wiki: indexed, or with a source page. A citekey alone doesn't count: a paper removed from the wiki
            keeps its citekey, and is picked again when it is included again (2026-11-23)."""
            ids = {(r["doi"] or "").lower(), (r["openalex"] or "").upper()}
            if r["pmcid"]:
                ids.add("PMC" + re.sub(r"\D", "", r["pmcid"]))
            return bool(ids & done) or (r["openalex"] in passed and r["openalex"] not in wanted) or (r["citekey"] or "") in pages

        year_now = int(time.strftime("%Y"))
        order, why, without, refused = [], {}, [], set()
        states = load(RUNS / "queue-state.json") if (RUNS / "queue-state.json").exists() else {}
        for oa, added in queued().items():  # the user's queue first, whatever the screening said: the full-text reader decides
            r = cand.get(oa)
            if r is None or taken(r) or kept_record(cand, oa) in skips:
                continue
            if r["duplicate_of"]:  # merged into another record since it was queued: that one is read
                r = cand.get(r["duplicate_of"]) or r
                if taken(r):
                    continue
            if put_out(added, states.get(oa)) or put_out(added, states.get(r["openalex"])):  # and it has decided
                refused.add(r["openalex"])
                continue
            if not r["pmcid"]:
                without.append(oa)
                continue
            if r["openalex"] in why:  # queued under two records of the same work
                continue
            order.append(r)
            why[r["openalex"]] = ("queue", 0, 0.0)
        outside = ties.out_of_focus(conn)  # what the wiki's focus leaves out (ties.py); a paper the user queued is taken all the same
        pool = [r for r in cand.values() if r["decision"] == "include" and not r["duplicate_of"] and r["pmcid"]
                and kind_of(r) in kinds and (r["type"] in (None, "", "article", "review")) and not taken(r)
                and r["openalex"] not in why and r["openalex"] not in outside and r["openalex"] not in refused
                and r["openalex"] not in skips]
        score, general = {}, bool(topic())
        for r in pool:
            cites = (r["cited_by"] or 0) / max(1, year_now + 1 - (r["year"] or year_now))
            f = fac.get(r["openalex"], {})
            links = len(set(re.findall(r"(?:cites|refs):(W\d+)", r["found_via"] or "")))
            why[r["openalex"]] = ("new" if is_new(r, first, year_now) else "priority", tier(f), cites)
            score[r["openalex"]] = general_priority(r["score"], cites, links) if general else priority(f, cites, links)

        def newest(r) -> tuple:
            """New papers have few citations or none, so many score 0: the probability orders those, then the later id."""
            oa = r["openalex"]
            return score[oa], 0.5 if r["score"] is None else r["score"], len(oa), oa
        order += sorted((r for r in pool if why[r["openalex"]][0] == "new"), key=newest, reverse=True)
        order += sorted((r for r in pool if why[r["openalex"]][0] == "priority"), key=lambda r: -score[r["openalex"]])
        return Order(order, why, score, pool, wanted, without)


def cmd_select(batch: str, n: int, kinds: list[str], allowance_now: float | None = None, weekly: bool = False) -> int:
    from . import runs
    from .common import WIKI
    try:
        g = runs.gate(WIKI, allowance_now, weekly=weekly)
    except runs.RunsError as exc:
        print(f"No batch: {exc}")
        return 2
    if not g["ok"]:
        print(f"No batch: {g['why']} (litwik runs gate)")
        return 3
    if n > g["papers_max"]:
        print(f"{n} papers asked for; the caps leave room for {g['papers_max']} ({g['points_left']:g} points at {g['points_per_paper']:g} a paper)")
        n = g["papers_max"]
    run_settings = runs.read(WIKI)["settings"]["runs"]
    requested = run_settings["queue_requested"]
    if requested > 0:  # the works lab members asked for most, queued before the queue is read (no usage file: none)
        from . import usage
        served = run_settings["queue_requested_from"]  # empty: every served wiki
        print(f"queued from lab requests: {len(usage.queue_top(WIKI, requested, served=served))}")
    conn = connect()
    migrate_candidates(conn)
    conn.close()
    order, why, score, pool, wanted, without = reading_order(kinds)
    qstate = {oa: {"state": "no-fulltext", "batch": batch, "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "why": "no PMC full text; its PDF can't be read yet"} for oa in without}
    picked, i, silent = [], 0, 0
    with ThreadPoolExecutor(8) as ex:
        while len(picked) < n and i < len(order):
            window = order[i:i + max(16, 2 * (n - len(picked)))]
            i += len(window)
            for r, (_, info) in zip(window, ex.map(lambda r: s3_listing(r["pmcid"]), window)):
                if len(picked) >= n:
                    break
                if info is None:  # no answer says nothing about the paper: its place in the queue stays as it is
                    silent += 1
                    continue
                src, t, cites = why[r["openalex"]]
                if not info or not info.get("xml"):
                    if src == "queue":
                        qstate |= {oa: {"state": "no-fulltext", "batch": batch, "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                        "why": "no JATS XML in NCBI's PMC dataset"} for oa in wanted[r["openalex"]]}
                    continue
                picked.append({"source": src, "tier": t, "cites_per_year": round(cites, 1),
                               "priority": round(score.get(r["openalex"], 0.0), 3), "openalex": r["openalex"],
                               "doi": r["doi"], "pmid": r["pmid"], "pmcid": "PMC" + re.sub(r"\D", "", r["pmcid"]),
                               "title": r["title"], "year": r["year"], "venue": r["venue"], "cited_by": r["cited_by"],
                               "species": r["species"], "areas": r["areas"], "themes": r["themes"],
                               "first_author": r["first_author"], "reason": r["reason"], "s3": info})
                if src == "queue":
                    qstate |= {oa: {"state": "selected", "batch": batch, "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "why": ""}
                               for oa in wanted[r["openalex"]]}
    b = bdir(batch)
    save(b / "selected.json", picked)
    if qstate:
        queue_state(qstate)
    left = collections.Counter(why[r["openalex"]][1] for r in pool)
    print(f"{len(picked)} picked: {collections.Counter((p['source'], p['tier']) for p in picked).most_common()}; "
          f"eligible before this batch by tier: {sorted(left.items())}; with PDF: {sum(p['s3']['pdf'] for p in picked)}"
          f", with images: {sum(p['s3']['imgs'] > 0 for p in picked)}; written {b / 'selected.json'}")
    if silent:
        print(f"NCBI's PMC dataset did not answer for {silent} papers")
    return 1 if silent and not picked else 0


# ------------------------------------------------------------------------------------------------------------ meta
def _get(url: str):
    err = None
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001 - retried, then raised
            err = e
            time.sleep(2 * (i + 1))
    raise err


def cmd_meta(batch: str) -> int:
    b = bdir(batch)
    sel = load(b / "selected.json")
    key_file = KB_DIR / "openalex_key.txt"
    key = key_file.read_text(encoding="utf-8-sig").strip() if key_file.exists() else None
    out = []
    for o in sel:
        q = "https://api.openalex.org/works/doi:" + urllib.parse.quote(o["doi"] or "", safe="/")
        try:
            w = _get(q + (f"?api_key={key}" if key else "")) if o["doi"] else {}
        except Exception as e:  # noqa: BLE001
            print(f"  OpenAlex lookup failed: {o['doi']}: {e}")
            w = {}
        ids = w.get("ids") or {}
        out.append({"doi_in": o["doi"], "openalex": (w.get("id") or "").rsplit("/", 1)[-1] or None,
                    "openalex_candidate": o["openalex"], "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
                    "title": w.get("display_name") or w.get("title") or o["title"], "year": w.get("publication_year") or o["year"],
                    "type": w.get("type"),
                    "journal": ((w.get("primary_location") or {}).get("source") or {}).get("display_name"),
                    "pmid": (ids.get("pmid") or "").rsplit("/", 1)[-1] or None,
                    "pmcid": (ids.get("pmcid") or "").rsplit("/", 1)[-1] or None,
                    "oa_authors": [a["author"]["display_name"] for a in w.get("authorships") or []],
                    "cand_pmid": o["pmid"], "cand_pmcid": o["pmcid"], "source": o["source"], "tier": o["tier"]})
        time.sleep(0.15)
    pm = {}
    ids = [str(x["cand_pmid"]).replace("PMID:", "") for x in out if x["cand_pmid"]]
    for i in range(0, len(ids), 100):
        pm.update(_get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&retmode=json&tool=litwik"
                       "&id=" + ",".join(ids[i:i + 100]))["result"])
        time.sleep(0.4)
    flagged = 0
    for x in out:
        r = pm.get(str(x["cand_pmid"]).replace("PMID:", "")) or {}
        x["pm_authors"] = [a["name"] for a in r.get("authors", []) if a.get("authtype") == "Author"]
        x["pm_title"], x["pm_journal"] = r.get("title"), r.get("fulljournalname")
        x["pm_year"] = (r.get("pubdate") or "")[:4]
        x["pm_pmc"] = next((a["value"] for a in r.get("articleids", []) if a["idtype"] == "pmc"), None)
        x["pm_doi"] = next((a["value"] for a in r.get("articleids", []) if a["idtype"] == "doi"), None)
        flags = []
        if (x["doi"] or "").lower() != (x["doi_in"] or "").lower():
            flags.append(f"DOI differs: {x['doi']}")
        if x["pm_doi"] and x["pm_doi"].lower() != (x["doi_in"] or "").lower():
            flags.append(f"PubMed DOI {x['pm_doi']}")
        if x["type"] not in ("article", None):
            flags.append(f"type {x['type']}")
        if not x["pm_authors"]:
            flags.append("no PubMed authors")
        x["flags"] = flags
        flagged += bool(flags)
    save(b / "meta.json", out)
    for i, x in enumerate(out, 1):
        if x["flags"]:
            print(f"  {i} {x['doi_in']}: {'; '.join(x['flags'])}")
    print(f"{len(out)} looked up, {flagged} with something to check; written {b / 'meta.json'}")
    return 0


# ------------------------------------------------------------------------------------------------------------ keys
STOP = set("a an and are as at be between by can during for from how in into is its of on or over the their these "
           "this through to under via with within without across after against along among around before both but "
           "each than that then there thus up upon what when where whether which while who why yet also not no nor "
           "do does did has have had more most less least very two one three new novel using use used".split())
GENERIC = set("mouse mice rat rats human humans monkey monkeys macaque macaques neurons neuron neuronal neural "
              "activity activities cortex cortical response responses role roles effect effects study studies "
              "evidence mechanism mechanisms dependent based brain cells cell signals signal processing system "
              "systems function functions functional".split())
VERBS = set("modulates modulate modulated modulating shapes shape shaped controls control controlled regulates "
            "regulate regulated enhances enhance enhanced suppresses suppress suppressed reveals reveal revealed "
            "drives drive driven encodes encode encoded mediates mediate mediated underlies underlie underlying "
            "predicts predict predicted improves improve improved alters alter altered reflects reflect reflected "
            "requires require required determines determine determined supports support supported increases "
            "increase increased decreases decrease decreased reduces reduce reduced gates gate gated tracks track "
            "tracked links link linked impairs impair impaired facilitates facilitate facilitated".split())


def _ascii(s: str) -> str:
    """ASCII for citekeys: letters NFKD can't decompose are transliterated first (Aydın -> Aydin, Łuczak -> Luczak)."""
    s = (s or "").translate(str.maketrans({"ı": "i", "İ": "I", "ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d",
                                           "Đ": "D", "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE"}))
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def _initials(part: str) -> bool:
    """PubMed's initials after a surname ("Aydın Ç", "de Hoz L"): up to four capitals, not only ASCII ones."""
    return 0 < len(part) <= 4 and part.isalpha() and part.isupper()


def display_name(name: str, pubmed: bool) -> str:
    """An author's surname as written in a heading: PubMed's "de Hoz L" -> "de Hoz"; OpenAlex's "Livia de Hoz" ->
    "Hoz" is the best a display name allows, so PubMed's form is preferred where there is one."""
    parts = (name or "").split()
    if not parts:
        return "Anon"
    if re.search(r"consortium|laborator|collaboration", name, re.I):
        return name
    if pubmed:
        return " ".join(parts[:-1]) if len(parts) > 1 and _initials(parts[-1]) else name
    return parts[-1]


def first_author(m: dict) -> str:
    return display_name((m["pm_authors"] or m["oa_authors"] or [""])[0], bool(m["pm_authors"]))


def surname(m: dict) -> str:
    if m["pm_authors"]:
        name = m["pm_authors"][0]
        parts = name.split()
        name = " ".join(parts[:-1]) if len(parts) > 1 and _initials(parts[-1]) else name
    elif m["oa_authors"]:
        name = m["oa_authors"][0]
        if re.search(r"consortium|laborator|collaboration|group|network", name, re.I):
            return "".join(w[0] for w in re.findall(r"[A-Z][a-z]+", name)).lower() or "group"
        name = name.split()[-1]
    else:
        return "anon"
    return re.sub(r"[^a-z-]", "", re.sub(r"\s+", "-", _ascii(name).lower())).strip("-") or "anon"


def title_words(title: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", _ascii(re.sub(r"<[^>]+>", " ", title or "")).lower())
    return [w for w in words if w not in STOP and w not in GENERIC and w not in VERBS and len(w) >= 3
            and w != "preprint" and not w.isdigit()]


def reserved(conn) -> dict[str, str]:
    """OpenAlex id -> the citekey reserved for a work indexed ahead of the wiki (the table of `litwik ahead`, which a wiki
    may not have)."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ahead'").fetchone():
        return {}
    return {r[0]: r[1] for r in conn.execute("SELECT openalex, citekey FROM ahead WHERE citekey IS NOT NULL")}


def taken_keys() -> set[str]:
    conn = connect()
    keys = {p.stem for p in SOURCES.glob("*.md")}
    keys |= {re.sub(r"(-preprint)?(-supp-\d+)?$", "", p.stem) for p in (VAULT / "raw" / "papers").glob("*")}
    keys |= {r[0] for r in conn.execute("SELECT citekey FROM candidates WHERE citekey IS NOT NULL")}
    return keys | set(reserved(conn).values())


def cmd_keys(batch: str) -> int:
    b = bdir(batch)
    meta = load(b / "meta.json")
    used, lines = taken_keys(), []
    conn = connect()
    own = reserved(conn) | {r[0]: r[1] for r in conn.execute("SELECT openalex, citekey FROM candidates WHERE citekey IS NOT NULL")}
    for m in meta:
        pmcid = m["pmcid"] or m["pm_pmc"] or m["cand_pmcid"]
        mine = own.get(m["openalex_candidate"])
        # removed from the wiki earlier (raw/ names are permanent), or indexed ahead of it: the work keeps its name
        if mine and not (SOURCES / f"{mine}.md").exists():
            lines.append(f"{mine}\t{m['doi'] or m['doi_in']}\t{pmcid}")
            continue
        year = int(m["pm_year"] or m["year"] or 0)
        words = title_words(m["pm_title"] or m["title"])
        stem = f"{surname(m)}-{year}"
        key = f"{stem}-{'-'.join(words[:2]) or 'paper'}"
        if key in used and len(words) > 2:
            key = f"{stem}-{'-'.join(words[:3])}"
        base, n = key, 0
        while key in used:
            n += 1
            key = f"{base}-{chr(ord('a') + n)}"
        used.add(key)
        lines.append(f"{key}\t{m['doi'] or m['doi_in']}\t{pmcid}")
    from .runs import _write_bytes
    _write_bytes(b / "keys.tsv", ("\n".join(lines) + "\n").encode("utf-8"))  # in one step: `pages run` takes the file for finished names
    print("\n".join(f"  {line.split(chr(9))[0]}" for line in lines))
    print(f"{len(lines)} citekeys; written {b / 'keys.tsv'}")
    return 0


# ----------------------------------------------------------------------------------------------------------- fetch
PAPER_BYTES, SPARE_BYTES = 10_000_000, 200_000_000  # 281 papers took 2.5 GB of raw/ (2026-11-23); spare for the pages


def cmd_fetch(batch: str, force: bool = False) -> int:
    """Fetch each paper and make its readable text. Stops (exit code 2) when the vault's drive has no room for the batch:
    a full drive would leave half a batch's files, which are permanent, and half-written pages."""
    b = bdir(batch)
    (b / "text").mkdir(exist_ok=True)
    out = load(b / "fetch.json") if (b / "fetch.json").exists() else {}
    todo = [k for k, *_ in keys_tsv(b) if not out.get(k, {}).get("text")]
    need, free = PAPER_BYTES * len(todo) + SPARE_BYTES, shutil.disk_usage(VAULT).free
    if todo and free < need and not force:
        print(f"not fetched: {len(todo)} papers need about {need / 1e9:.1f} GB on the vault's drive, which has {free / 1e9:.2f} GB "
              "free. Free some space, take fewer papers, or --force")
        return 2
    for key, doi, pmcid in keys_tsv(b):
        if out.get(key, {}).get("text"):
            continue
        r = litwik("fetch_paper", key, "--doi", doi, "--pmcid", pmcid)
        xml = (VAULT / "raw" / "papers" / f"{key}.xml").exists()
        t = litwik("jats_text", key, "--out", str(b / "text")) if xml else None
        out[key] = {"exit": r.returncode, "xml": xml, "pdf": (VAULT / "raw" / "papers" / f"{key}.pdf").exists(),
                    "images": len(glob.glob(str(VAULT / "raw" / "assets" / key / f"{key}-*.jpg"))),
                    "text": bool(t and t.returncode == 0 and (b / "text" / f"{key}.txt").exists()),
                    "note": (r.stdout + r.stderr).strip().splitlines()[-1:] if r.returncode else []}
        print(f"  {key}: exit {r.returncode}, xml {xml}, images {out[key]['images']}, text {out[key]['text']}")
        save(b / "fetch.json", out)
    ok = sum(v["text"] for v in out.values())
    print(f"{ok} of {len(out)} with text; written {b / 'fetch.json'}")
    return 0 if ok else 1


# ------------------------------------------------------------------------------------------------------- read args
def supplement_texts(b: Path, files: list[Path]) -> list[str]:
    """The supplements as text, in the batch's text folder (<citekey>-supp-<N>.txt), for the readers of read-scope, which
    run no program: PDFs with pdftotext, .doc with antiword, .docx from its XML (parse.supplement_text). A file with no
    text (a spreadsheet, a movie, a scan) is left out."""
    from .parse import supplement_text
    out = []
    for path in files:
        dest = b / "text" / f"{path.stem}.txt"
        if not dest.exists():
            try:
                text = supplement_text(path)
            except Exception as exc:  # noqa: BLE001 - one supplement that cannot be read is named and left out
                print(f"  {path.name}: no text ({type(exc).__name__}: {exc})")
                continue
            if not text.strip():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
        out.append(str(dest))
    return out


def cmd_read_args(batch: str) -> int:
    b = bdir(batch)
    meta = load(b / "meta.json")
    tags = facet_rows()
    conn = connect()
    papers, missing = [], []
    for (key, doi, pmcid), m in zip(keys_tsv(b), meta):
        text = b / "text" / f"{key}.txt"
        if not text.exists():
            missing.append(key)
            continue
        cand = m["openalex_candidate"]
        row = conn.execute("SELECT reason FROM candidates WHERE openalex = ?", (cand,)).fetchone()
        t = (tags.get(cand) or tags.get(m["openalex"]) or {}).get("tags", {})
        t = t if isinstance(t, dict) else {x: 1.0 for x in t}
        supp = sorted(p for p in (VAULT / "raw" / "papers").glob(f"{key}-supp-*") if p.is_file())
        papers.append({"citekey": key, "title": m["title"], "year": int(m["pm_year"] or m["year"] or 0),
                       "journal": m["journal"], "first_author": first_author(m),
                       "text": str(text), "supp": [p.name for p in supp], "suppText": supplement_texts(b, supp),
                       "reason": row[0] if row else "",
                       "jev": ", ".join(f"{k} {v:.2f}" for k, v in sorted(t.items(), key=lambda kv: -kv[1])) or "none"})
    args = {"vault": str(VAULT), "papers": papers}
    if about := topic():
        args |= {"topic": about, "tags": sorted(allowed_tags())}
    save(b / "read-args.json", args)
    print(f"{len(papers)} papers with text; missing text: {missing}; written {b / 'read-args.json'}")
    return 0


# ---------------------------------------------------------------------------------------------------------- drafts
def _flow(items) -> str:
    out = []
    for x in items or []:
        x = str(x).strip().replace(",", ";")
        if any(ch in x for ch in "[]{}#:") or x.startswith(("-", "&", "*", "!", "|", ">", "'", '"', "%", "@", "`")):
            x = '"' + x.replace('"', "'") + '"'
        out.append(x)
    return "[" + ", ".join(out) + "]"


HELD = WORK / "held.jsonl"  # borderline papers kept out until the human decides; select passes them over


def held() -> set[str]:
    if not HELD.exists():
        return set()
    return {json.loads(x)["openalex"] for x in HELD.read_text(encoding="utf-8").splitlines() if x.strip()}


def second_reading(b: Path) -> dict[str, dict]:
    """citekey -> the rejudge-scope workflow's verdict on it (rejudge-results.json: its return value, or its list)."""
    f = b / "rejudge-results.json"
    if not f.exists():
        return {}
    data = load(f)
    return {r["citekey"]: r for r in (data.get("results", []) if isinstance(data, dict) else data)}


def borderline_verdict(r: dict, v: dict | None, queued: bool) -> str:
    """What becomes of a paper the first reader put in scope but called borderline: '' ingest it, 'wait' no second reading
    yet, 'out' two blind judges put it out. Nothing is held for a person (the human, 2026-11-30: the process decides, so a
    user never has to): the majority of the three readings stands. The first reader said in, so a split second reading
    (one in, one out) keeps the paper, and a lone judge's 'in' at low confidence keeps it too."""
    if not r.get("borderline") or queued:  # a paper the human queued is the human's decision already
        return ""
    if not v or v.get("verdict") in (None, "unjudged", "out-once"):
        return "wait"
    return "out" if v["verdict"] == "out" else ""


NOT_READ = ("review", "commentary")  # kinds that are listed and searchable, and not read into the wiki (the human, 2026-11-25)


def cmd_drafts(batch: str, results: str, date: str) -> int:
    """Frontmatter for each paper the readers judged in scope (never overwrites a page); keys-in.txt lists them. The
    papers judged out are recorded as exclusions (decisions file, then `litwik discover import`). A borderline paper is
    drafted only after a second, blind reading, and goes the way the majority of the readings goes (borderline_verdict)."""
    b = bdir(batch)
    data = load(Path(results))  # the workflow's return value ({results, missing}, as `flows run --out` writes it) or its list
    res = {r["citekey"]: r for r in (data.get("results", []) if isinstance(data, dict) else data)}
    meta = load(b / "meta.json")
    conn = connect()
    ins, excl, wait, hold, other = [], [], [], [], []
    again, queued_now, allowed, about = second_reading(b), queued_as(conn), allowed_tags(), topic()
    for (key, doi, pmcid), m in zip(keys_tsv(b), meta):
        r = res.get(key)
        if r is None:
            print(f"  {key}: no reader's result; left out")
            continue
        if r.get("in_scope") and r.get("source_kind") in NOT_READ and m["openalex_candidate"] not in queued_now:
            other.append({"openalex": m["openalex_candidate"], "decision": "include", "paper_kind": r["source_kind"], "screened_by": "fulltext",
                          "reason": f"Full text: in scope, and a {r['source_kind']}, so not read into the wiki"})
            print(f"  {key}: a {r['source_kind']}; not read into the wiki")
            continue
        if r.get("in_scope"):
            v = again.get(key)
            what = borderline_verdict(r, v, m["openalex_candidate"] in queued_now)
            if what == "wait":
                wait.append(key)
                continue
            if what == "out":
                last = v.get("second") or v.get("first") or {}
                r = {**r, "in_scope": False, "scope_reason": f"{last.get('reason', '')} (borderline; two blind judges)"}
            if what == "hold":
                why = f"{v['verdict']}, {(v.get('first') or {}).get('confidence', '')} confidence: {(v.get('first') or {}).get('reason', '')}"
                hold.append({"openalex": m["openalex_candidate"], "citekey": key, "title": m.get("title") or "", "why": why,
                             "batch": batch, "when": date})
                continue
        bad = [t for t in r.get("tags", []) if t not in allowed]
        if bad:
            print(f"  {key}: tags outside the vocabulary dropped: {bad}")
        r["tags"] = [t for t in dict.fromkeys(r.get("tags", [])) if t in allowed]
        if not r.get("in_scope"):
            cand = conn.execute("SELECT themes, species, areas, paper_kind FROM candidates WHERE openalex = ?",
                                (m["openalex_candidate"],)).fetchone()
            split = lambda s: [x for x in (s or "").split(";") if x]  # noqa: E731
            excl.append({"openalex": m["openalex_candidate"], "decision": "exclude",
                         "reason": f"Full text: {r.get('scope_reason', '')}".strip(),
                         "themes": split(cand[0]) if cand else [], "species": split(cand[1]) if cand else [],
                         "areas": split(cand[2]) if cand else [], "paper_kind": (cand[3] if cand else "") or "primary",
                         "screened_by": "fulltext"})
            print(f"  {key}: out of scope ({r.get('scope_reason', '')[:100]})")
            continue
        page = SOURCES / f"{key}.md"
        ins.append(key)
        if page.exists():
            print(f"  {key}: page exists, left alone")
            continue
        assets = VAULT / "raw" / "assets" / key
        imgs = sorted(p.name for p in assets.glob(f"{key}-*")) if assets.exists() else []
        figs = "images" if imgs else ("pdf-only" if (VAULT / "raw" / "papers" / f"{key}.pdf").exists() else "none")
        authors = m["pm_authors"] or m["oa_authors"]
        year = int(m["pm_year"] or m["year"] or 0)
        title = (m["title"] or "").rstrip(".")
        qtitle = json.dumps(title, ensure_ascii=False) if any(ch in title for ch in ":#[]{}") or title.startswith(
            ("'", '"')) else title
        first = first_author(m)
        two = f" & {display_name(authors[1], bool(m['pm_authors']))}" if len(authors) == 2 else ""
        head = f"# {title} ({first}{' et al.' if len(authors) > 2 else two}, {year})"
        lines = ["---", "type: source", f"title: {qtitle}", f"created: {date}", f"updated: {date}",
                 f"tags: {_flow(r['tags'])}", f"citekey: {key}", f"authors: {_flow(authors)}", f"year: {year}",
                 f"journal: {m['journal']}", f"doi: {m['doi'] or doi}", f"pmid: \"{m['pmid'] or m['cand_pmid']}\"",
                 f"pmcid: {pmcid}", f"openalex: {m['openalex']}", f"source_kind: {r.get('source_kind', 'primary')}",
                 f"species: {_flow(r.get('species'))}", f"preparation: {_flow(r.get('preparation'))}",
                 f"methods: {_flow(r.get('methods'))}", f"areas: {_flow(r.get('areas'))}",
                 f"state_variables: {_flow(r.get('state_variables'))}", f"raw: raw/papers/{key}.xml",
                 "evidence_basis: full-text", f"figures: {figs}", "human_reviewed: false", "---", "", head, ""]
        page.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"  {key}: written ({figs}, {len(imgs)} images)")
    (b / "keys-in.txt").write_text("\n".join(ins) + "\n", encoding="utf-8", newline="\n")
    if wait:
        save(b / "rejudge-args.json", {"vault": str(VAULT), "textDir": str(b / "text"), "papers": wait} | ({"topic": about} if about else {}))
        print(f"  {len(wait)} borderline papers wait for a second reading: rejudge-scope.js with {b / 'rejudge-args.json'}, its "
              f"result saved as {b / 'rejudge-results.json'}, then drafts again: {', '.join(wait)}")
    new = [h for h in hold if h["openalex"] not in held()]
    if new:
        HELD.parent.mkdir(parents=True, exist_ok=True)
        with open(HELD, "a", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(h, ensure_ascii=False) + "\n" for h in new)
    for h in hold:
        print(f"  {h['citekey']}: borderline, held for the human ({h['why'][:140]})")
    if excl or other:
        dec = KB_DIR / "decisions" / f"fulltext-{batch}.jsonl"
        dec.parent.mkdir(parents=True, exist_ok=True)
        dec.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in excl + other), encoding="utf-8", newline="\n")
        r = litwik("discover", "import", str(dec))
        print(f"  decisions recorded from {dec}: exit {r.returncode} {(r.stdout or '').strip()[-200:]}")
    qs, now = {}, time.strftime("%Y-%m-%dT%H:%M:%S%z")  # to the second: select asks whether a paper was queued again after it
    for (key, *_), m in zip(keys_tsv(b), meta):
        if key in ins:
            qs[m["openalex_candidate"]] = {"state": "ingested", "batch": batch, "when": now, "why": key}
        elif any(e["openalex"] == m["openalex_candidate"] for e in excl):
            qs[m["openalex_candidate"]] = {"state": "excluded", "batch": batch, "when": now, "why": "full text"}
    qs = {oa: v for work, v in qs.items() for oa in queued_now.get(work, [])}  # under the ids that stand in the queue
    if qs:
        queue_state(qs)
    print(f"{len(ins)} in scope (keys-in.txt), {len(excl)} excluded" + (f", {len(wait)} waiting for a second reading" if wait else "")
          + (f", {len(hold)} held for the human" if hold else ""))
    return 0


# ----------------------------------------------------------------------------------------------------------- build
def cmd_build(batch: str) -> int:
    keys = keys_in(bdir(batch))
    code = 0
    for i in range(0, len(keys), 10):
        chunk = keys[i:i + 10]
        r = litwik("build", *chunk, env={"PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"})
        tail = [x for x in (r.stdout + r.stderr).replace("\r", "\n").splitlines()
                if x.strip() and not re.search(r"Loading weights|it/s\]|Redirects|HF Hub", x)]
        print(f"  {i + 1}-{i + len(chunk)}: exit {r.returncode}; {tail[-1] if tail else ''}")
        code = code or r.returncode
    return code


# ---------------------------------------------------------------------------------------------- repair and merge
def _problems(s) -> list[str]:
    s = s or ""
    return json.loads(s) if s.strip().startswith("[") else [p for p in re.split(r"[;,]\s*", s) if p]


def write_flags(conn, k: str, rnd: str) -> tuple[int, int]:
    """A paper's still-flagged claims and general findings as a round's verdict files (<key>.<round>-verdicts.jsonl,
    -gverdicts.jsonl and an empty -page-review.json in <kb dir>/claims/out). Returns how many of each."""
    cl = conn.execute("SELECT * FROM claims WHERE citekey = ? AND NOT (verified_span = 1 AND verified_support = 1)",
                      (k,)).fetchall()
    gf = conn.execute("SELECT * FROM general_findings WHERE citekey = ? AND NOT (verified_evidence = 1 AND "
                      "verified_support = 1)", (k,)).fetchall()
    with open(CLAIMS_OUT / f"{k}.{rnd}-verdicts.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in cl:
            f.write(json.dumps({"id": r["cid"], "claim_start": " ".join((r["claim"] or "").split()[:8]),
                                "verdict": r["support_verdict"] or "partly", "problems": _problems(r["support_problems"]),
                                "note": r["support_note"] or r["span_note"] or ""}, ensure_ascii=False) + "\n")
    with open(CLAIMS_OUT / f"{k}.{rnd}-gverdicts.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in gf:
            note = r["support_note"] or ""
            if not r["verified_evidence"]:
                note = (note + " " if note else "") + "No verified evidence item: fix or replace its evidence items."
            f.write(json.dumps({"gid": r["gid"], "statement_start": " ".join((r["statement"] or "").split()[:8]),
                                "verdict": r["support_verdict"] if r["support_verdict"] not in (None, "", "supported")
                                else "partly",
                                "problems": _problems(r["support_problems"])
                                or (["no-verified-evidence"] if not r["verified_evidence"] else []),
                                "note": note}, ensure_ascii=False) + "\n")
    (CLAIMS_OUT / f"{k}.{rnd}-page-review.json").write_text(
        json.dumps({"page_problems": [], "missing_results": [], "missing_controls": []}), encoding="utf-8")
    return len(cl), len(gf)


def write_stale(k: str, rnd: str, stale: list[dict]) -> None:
    """A paper's verified claims that the span check of today would not pass, as a round's verdict files: each with what it
    lacks and, for numbers, the passages that hold them. The paper's flagged items are not among them."""
    with open(CLAIMS_OUT / f"{k}.{rnd}-verdicts.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for x in stale:
            other = [q for q in x["problems"] if not q.startswith("numbers not in")]
            note = " ".join(["Accepted before today's span check.", *(f"{q}." for q in other)])
            if x["numbers"]:
                note += f" Numbers in neither the span, the cited figure's legend nor the context passages: {', '.join(x['numbers'])}."
                note += (f" They stand together in: {', '.join(x['at'][:8])}." if x["at"] else "") + (
                    " Add to context_pids the passage that gives them for this claim, or quote the sentence that does, or cite the "
                    "panel whose legend does; where the claim rounds or converts a number, give the paper's own; a number that no "
                    "passage gives for this claim comes out. Change nothing else in the claim.")
            f.write(json.dumps({"id": x["row"]["cid"], "claim_start": " ".join((x["row"]["claim"] or "").split()[:8]), "verdict": "partly",
                                "problems": ["not-in-span"], "note": note}, ensure_ascii=False) + "\n")
    (CLAIMS_OUT / f"{k}.{rnd}-gverdicts.jsonl").write_text("", encoding="utf-8")
    (CLAIMS_OUT / f"{k}.{rnd}-page-review.json").write_text(
        json.dumps({"page_problems": [], "missing_results": [], "missing_controls": []}), encoding="utf-8")


def save_repair(b: Path, rnd: str, papers: list[dict]) -> Path:
    """The round's papers (repair-<round>.json, which `merge` reads) and the args of its lean-ingest workflow."""
    from .claims import CONFIG, WORK as CLAIMS
    from .common import ASSETS, WIKI
    save(b / f"repair-{rnd}.json", papers)
    save(b / f"repair-{rnd}-args.json", {
        "configFile": str(CONFIG), "index": str(WIKI.root / "index.md"),
        "claimsRoot": str(CLAIMS), "date": time.strftime("%Y-%m-%d"), "from": "repair", "round": rnd,
        "dirs": {"out": str(CLAIMS_OUT), "input": str(CLAIMS / "input"), "sources": str(SOURCES), "assets": str(ASSETS)}, "papers": papers})
    return b / f"repair-{rnd}-args.json"


def cmd_repair_stale(batch: str, rnd: str, keys: list[str] | None = None) -> int:
    """Inputs for a repair round on verified claims that the span check of today would not pass: accepted before one of its
    rules, they would be flagged unrepaired by the next import or build of their paper. For each paper (default: all that
    have such claims) the text as it is indexed now, its published page as the page to correct, and the round's verdict
    files; everything the round will change is archived first. Then as in any repair round: the lean-ingest workflow, merge,
    import, publish."""
    from . import claims as C
    b = bdir(batch)
    conn, cfg = connect(), C.settings()
    keys = keys or [r[0] for r in conn.execute("SELECT DISTINCT citekey FROM claims ORDER BY citekey")]
    todo, left, stamp = [], [], time.strftime("%Y%m%d-%H%M%S")
    for k in keys:
        stale = C.stale_claims(conn, k, cfg)
        if not stale:
            continue
        page = SOURCES / f"{k}.md"
        text = page.read_text(encoding="utf-8-sig").replace("\r\n", "\n") if page.exists() else ""
        ids = {c.get("id"): c.get("claim") for c in C.load_jsonl(CLAIMS_OUT / f"{k}.claims.jsonl")[0]} if (CLAIMS_OUT / f"{k}.claims.jsonl").exists() else {}
        why = [w for w, bad in (("no source page", not text), ("no claims file", not ids),
                                ("its claims file is not what is stored: import it first", ids and any(ids.get(x["row"]["cid"]) != x["row"]["claim"] for x in stale)),
                                ("its page is human-reviewed: ask first", re.search(r"^human_reviewed:\s*true\s*$", text, re.M)),
                                ("this round has been run on it", (CLAIMS_OUT / f"{k}.{rnd}-repair.json").exists())) if bad]
        if why:
            left.append(f"{k}: {'; '.join(why)}")
            continue
        todo.append((k, stale, text))
    if todo:  # the text as it is indexed now, without what is not searched; earlier output stays where it is
        C.cmd_prepare(conn, [k for k, _, _ in todo], cfg, keep_out=True)
    papers = []
    for k, stale, text in todo:
        archive = C.WORK / "archive" / f"repair-{rnd}-{stamp}"
        archive.mkdir(parents=True, exist_ok=True)
        for old in sorted(CLAIMS_OUT.glob(f"{k}.*")):
            shutil.copy2(old, archive / old.name)
        (CLAIMS_OUT / f"{k}.page.md").write_text(strip_flagged(text), encoding="utf-8", newline="\n")
        write_stale(k, rnd, stale)
        papers.append({"citekey": k, "words": len((C.WORK / "input" / f"{k}.txt").read_text(encoding="utf-8").split())})
    print(f"{len(papers)} papers; {sum(len(s) for _, s, _ in todo)} verified claims that the span check of today would not pass; "
          f"workflow args in {save_repair(b, rnd, papers)}")
    for line in left:
        print(f"  left out: {line}")
    return 0


def cmd_repair(batch: str, rnd: str, keys: list[str] | None = None) -> int:
    """Inputs for a repair round (the lean-ingest workflow started from its repair step, with `round`): for each paper
    that still has flagged claims or general findings, <key>.<round>-verdicts.jsonl, -gverdicts.jsonl and
    -page-review.json in <kb dir>/claims/out, then repair-<round>.json listing the papers and repair-<round>-args.json
    with the workflow's args."""
    b = bdir(batch)
    keys = keys or keys_in(b)
    conn = connect()
    papers, nc, ng = [], 0, 0
    for k in keys:
        if not (CLAIMS_OUT / f"{k}.claims.jsonl").exists():
            continue
        flagged = conn.execute("SELECT (SELECT count(*) FROM claims WHERE citekey = ?1 AND NOT (verified_span = 1 AND "
                               "verified_support = 1)) + (SELECT count(*) FROM general_findings WHERE citekey = ?1 AND "
                               "NOT (verified_evidence = 1 AND verified_support = 1))", (k,)).fetchone()[0]
        if not flagged:
            continue
        c, g = write_flags(conn, k, rnd)
        papers.append({"citekey": k})
        nc += c
        ng += g
    print(f"{len(papers)} papers; {nc} claims and {ng} general findings flagged; workflow args in {save_repair(b, rnd, papers)}")
    return 0


def cmd_merge(batch: str, rnd: str) -> int:
    """Merge each paper's <round>-recheck verdicts over its recheck verdicts (by id or gid), keeping the other lines."""
    b = bdir(batch)
    n = 0
    for p in load(b / f"repair-{rnd}.json"):
        k = p["citekey"]
        for base, key in (("recheck-verdicts", "id"), ("recheck-gverdicts", "gid")):
            new = CLAIMS_OUT / f"{k}.{rnd}-{base}.jsonl"
            if not new.exists():
                continue
            old = CLAIMS_OUT / f"{k}.{base}.jsonl"
            rows = {}
            for f in (old, new):
                if f.exists():
                    for line in f.read_text(encoding="utf-8").splitlines():
                        if line.strip():
                            rows[json.loads(line)[key]] = line
            with open(old, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("\n".join(rows.values()) + "\n")
            n += 1
    print(f"merged {n} files")
    return 0


# ------------------------------------------------------------------------------- re-reading papers against their figures
# CLAUDE.md, Process inbox, step 2: a paper read from its text alone is re-read once its PDF is filed. `litwik pdfs`
# files the PDF, makes the page images and reports in <kb dir>/pdfs/file-*.json; these commands prepare the
# reread-figures workflow for such papers and check what it leaves.
PDFS = KB_DIR / "pdfs"
RND = "fig"
FLAG_REGION = re.compile(r"\n*## Flagged by the reviewer\n<!-- litwik:generated start[^>]*-->.*?<!-- litwik:generated end -->\n*", re.S)
LINK = re.compile(r"!?\[\[([^\]|#]+)")


def filed_reports() -> dict[str, dict]:
    """citekey -> its latest filing that placed figure images (label, image, PDF page, how it was found)."""
    found: dict[str, dict] = {}
    for f in sorted(PDFS.glob("file-*.json")):
        try:
            items = load(f).get("filed", [])
        except (ValueError, OSError):
            continue
        for item in items:
            if item.get("kind") == "article" and item.get("figures_placed"):
                found[item["citekey"]] = item | {"report": f.name}
    return found


def reread_done() -> set[str]:
    f = PDFS / "reread.jsonl"
    if not f.exists():
        return set()
    return {json.loads(line)["citekey"] for line in f.read_text(encoding="utf-8").splitlines() if line.strip()}


def pending_rereads() -> list[str]:
    """Papers whose filed PDF gave them figure images after their page was written, not re-read yet, in filing order."""
    done = reread_done()
    return [k for k, item in filed_reports().items()
            if k not in done and item.get("figures_value") and (SOURCES / f"{k}.md").exists()]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKC", text).lower())


def _numbers(text: str) -> set[str]:
    """Numbers as compared between two copies of a text: '.05' and '0.05', '1,200' and '1200' are the same."""
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", unicodedata.normalize("NFKC", text))
    return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<![\d.])\.(?=\d)", "0.", text)))


def spans_not_in_pdf(claims: list[dict], pdf_text: str) -> list[dict]:
    """Claims whose span's wording or numbers the PDF's text does not have. The items were read from the PMC text, often
    the author manuscript: the published version may differ. Hyphenation and columns make it approximate, so this is a
    list for a reader to look at, not a verdict."""
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=[a-z])", "", unicodedata.normalize("NFKC", pdf_text))
    words = _words(text)
    grams = {tuple(words[i:i + 4]) for i in range(len(words) - 3)}
    numbers = _numbers(text)
    out = []
    for c in claims:
        span = c.get("span") or ""
        ws = _words(span)
        gs = [tuple(ws[i:i + 4]) for i in range(len(ws) - 3)]
        share = sum(g in grams for g in gs) / len(gs) if gs else 1.0
        missing = sorted(_numbers(span) - numbers)
        if share < 0.6 or missing:
            out.append({"id": c.get("id"), "pid": c.get("pid"), "share_of_wording_found": round(share, 2),
                        "numbers_not_found": missing, "span": span})
    return out


def strip_flagged(text: str) -> str:
    """A page without its generated "Flagged by the reviewer" section (a tool writes it after the page is published)."""
    return FLAG_REGION.sub("\n\n", text)


def cmd_reread(batch: str, keys: list[str] | None, pending: bool, date: str, reviewers: list[str]) -> int:
    """Inputs for the reread-figures workflow: for each paper, its published page as the page to correct, what is still
    flagged, its figure images with their PDF pages, and the spans the PDF does not have. Earlier output is archived."""
    from . import pdfs
    from .claims import CONFIG, WORK as CLAIMS, load_jsonl
    from .common import ASSETS, WIKI
    if pending:
        print("\n".join(pending_rereads()) or "no paper waits for a re-read")
        return 0
    reports = filed_reports()
    keys = keys or pending_rereads()
    b = bdir(batch)
    conn = connect()
    papers, left, stamp = [], [], time.strftime("%Y%m%d-%H%M%S")
    (b / "before").mkdir(exist_ok=True)
    for k in keys:
        page, pdf, report = SOURCES / f"{k}.md", VAULT / "raw" / "papers" / f"{k}.pdf", reports.get(k)
        why = [w for w, bad in (("no source page", not page.exists()), ("no PDF in raw/papers", not pdf.exists()),
                                ("no filing report with figure images", not report),
                                ("no claims file: ingest it first", not (CLAIMS_OUT / f"{k}.claims.jsonl").exists()),
                                ("no input text (litwik claims prepare)", not (CLAIMS / "input" / f"{k}.txt").exists()),
                                ("already prepared in this batch", (b / "before" / f"{k}.page.md").exists())) if bad]
        text = page.read_text(encoding="utf-8-sig").replace("\r\n", "\n") if page.exists() else ""
        if re.search(r"^human_reviewed:\s*true\s*$", text, re.M):
            why.append("its page is human-reviewed: ask first")
        if why:
            left.append(f"{k}: {'; '.join(why)}")
            continue
        archive = CLAIMS / "archive" / f"reread-{stamp}"  # everything in out/ as it was, before the page is replaced
        archive.mkdir(parents=True, exist_ok=True)
        for old in sorted(CLAIMS_OUT.glob(f"{k}.*")):
            shutil.copy2(old, archive / old.name)
        base = strip_flagged(text)
        for name in (f"{k}.claims.jsonl", f"{k}.findings.jsonl"):
            shutil.copy2(CLAIMS_OUT / name, b / "before" / name)
        (b / "before" / f"{k}.page.md").write_text(base, encoding="utf-8", newline="\n")
        (CLAIMS_OUT / f"{k}.page.md").write_text(base, encoding="utf-8", newline="\n")
        c, g = write_flags(conn, k, RND)
        claims, _ = load_jsonl(CLAIMS_OUT / f"{k}.claims.jsonl")
        missing = spans_not_in_pdf(claims, "\n".join(pdfs.page_texts(pdf)))
        save(b / f"{k}.not-in-pdf.json", missing)
        # compact, because workflow args are written out in full: [label, image name without the citekey, PDF page, note?]
        figures = [[f["label"], f["image"].removeprefix(f"{k}-"), f["page"]]
                   + ([] if f["how"].startswith("legend and figure on page") else ["only the legend was found here"])
                   for f in report["figures_placed"] if (ASSETS / k / f["image"]).exists()]
        papers.append({"citekey": k, "words": len((CLAIMS / "input" / f"{k}.txt").read_text(encoding="utf-8").split()),
                       "figures": figures})
        print(f"  {k}: {len(figures)} figures; {c} claims and {g} general findings still flagged; "
              f"{len(missing)} spans to compare with the published PDF")
    made = len(papers)
    if (b / "reread-args.json").exists():  # papers prepared earlier in this batch stay in it
        papers = [p for p in load(b / "reread-args.json")["papers"] if p["citekey"] not in {x["citekey"] for x in papers}] + papers
    save(b / "reread-args.json", {
        "configFile": str(CONFIG),
        "claimsRoot": str(CLAIMS), "date": date, "round": RND,
        "dirs": {"out": str(CLAIMS_OUT), "input": str(CLAIMS / "input"), "assets": str(ASSETS),
                 "papers": str(VAULT / "raw" / "papers"), "batch": str(b)},
        "reviewers": [{"name": m, "model": m} for m in reviewers], "papers": papers})
    save(b / f"repair-{RND}.json", [{"citekey": p["citekey"]} for p in papers])
    print(f"{made} papers prepared" + (f", {len(papers)} in the batch" if len(papers) != made else "")
          + f"; workflow args in {b / 'reread-args.json'}")
    for line in left:
        print(f"  left out: {line}")
    return 0


def _jsonl(path: Path, key: str) -> dict[str, dict]:
    if not path.exists():
        return {}
    return {str(d.get(key)): d for d in map(json.loads, filter(str.strip, path.read_text(encoding="utf-8").splitlines()))}


def _side(text: str) -> dict:
    parts = text.split("---", 2) if text.startswith("---") else ["", "", text]
    head, body = parts[1], parts[2]
    return {"words": len(re.findall(r"\w+", body)), "links": {m.strip() for m in LINK.findall(body)},
            "heads": re.findall(r"^#{1,3} (.+)$", body, re.M),
            "embeds": [m.strip() for m in re.findall(r"!\[\[([^\]|#]+)", body)],
            "front": {f: (re.search(rf"^{f}:\s*(.*)$", head, re.M) or [None, None])[1]
                      for f in ("type", "citekey", "doi", "raw", "source_kind", "human_reviewed", "figures", "updated")}}


def reread_problems(b: Path, k: str) -> tuple[list[str], list[str], dict]:
    """(problems that stop publishing, notes, counts) for one re-read paper."""
    from .claims import load_jsonl
    from .common import ASSETS
    bad, notes = [], []
    repair = CLAIMS_OUT / f"{k}.{RND}-repair.json"
    if not repair.exists():
        return ["no repair file: the workflow did not finish this paper"], [], {}
    r = load(repair)
    old = (b / "before" / f"{k}.page.md").read_text(encoding="utf-8")
    new = (CLAIMS_OUT / f"{k}.page.md").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    a, z = _side(old), _side(new)
    for f in ("type", "citekey", "doi", "raw", "source_kind", "human_reviewed"):
        if a["front"][f] != z["front"][f]:
            bad.append(f"frontmatter {f}: {a['front'][f]} -> {z['front'][f]}")
    if z["front"]["figures"] != "images":
        bad.append(f"figures: {z['front']['figures']}")
    lost = sorted(h for h in a["heads"] if h not in z["heads"])
    if lost:
        bad.append(f"headings lost: {lost}")
    gone = sorted(x for x in a["links"] - z["links"] if x != "pdf-checklist")
    if gone:
        bad.append(f"links lost: {gone}")
    if z["words"] < 0.95 * a["words"]:
        bad.append(f"page shrank: {a['words']} -> {z['words']} words")
    missing = [e for e in z["embeds"] if not (ASSETS / k / e).exists()]
    if missing:
        bad.append(f"embeds with no file: {missing}")
    if not z["embeds"]:
        notes.append("no figure embedded")
    if "## Flagged by the reviewer" in new:
        bad.append("the page still carries a flagged section")
    if re.search(r"[Ff]igure images? (?:are |is )?not in", new):
        notes.append("the page still says figure images are missing")
    # every flag, old or new, is accounted for: changed, kept or deleted; and what was changed or kept was judged again
    listed: dict[str, set] = {"id": set(), "gid": set()}
    for field, key in (("items_changed", "id"), ("items_added", "id"), ("items_deleted", "id"), ("items_kept", "id"),
                       ("findings_changed", "gid"), ("findings_kept", "gid"), ("findings_deleted", "gid")):
        listed[key] |= {str(x) for x in r.get(field, [])}
    flags = {"id": set(_jsonl(CLAIMS_OUT / f"{k}.{RND}-verdicts.jsonl", "id")),
             "gid": set(_jsonl(CLAIMS_OUT / f"{k}.{RND}-gverdicts.jsonl", "gid"))}
    for f in sorted(CLAIMS_OUT.glob(f"{k}.{RND}-figures-*.json")):
        try:
            review = load(f)
        except ValueError:
            notes.append(f"{f.name} does not parse")
            continue
        for field, key in (("items", "id"), ("findings", "gid")):
            flags[key] |= {str(x.get(key)) for x in review.get(field, []) if x.get("verdict") != "supported"}
    for key, what in (("id", "items"), ("gid", "findings")):
        loose = sorted(flags[key] - listed[key])
        if loose:
            notes.append(f"flagged {what} the repair does not mention: {loose}")
    judged = {"id": _jsonl(CLAIMS_OUT / f"{k}.{RND}-recheck-verdicts.jsonl", "id"),
              "gid": _jsonl(CLAIMS_OUT / f"{k}.{RND}-recheck-gverdicts.jsonl", "gid")}
    before = {"id": _jsonl(b / "before" / f"{k}.claims.jsonl", "id"), "gid": _jsonl(b / "before" / f"{k}.findings.jsonl", "gid")}
    after = {"id": _jsonl(CLAIMS_OUT / f"{k}.claims.jsonl", "id"), "gid": _jsonl(CLAIMS_OUT / f"{k}.findings.jsonl", "gid")}
    counts: dict = {}
    for key, what in (("id", "claims"), ("gid", "findings")):
        changed = {x for x in after[key] if after[key][x] != before[key].get(x)}
        need = (changed | listed[key]) & set(after[key])
        unjudged = sorted(need - set(judged[key]))
        if unjudged:
            bad.append(f"{what} changed or kept but not rechecked: {unjudged}")
        counts[what] = {"changed": len(changed & set(before[key])), "added": len(set(after[key]) - set(before[key])),
                        "deleted": len(set(before[key]) - set(after[key])), "rechecked": len(judged[key]),
                        "supported": sum(v.get("verdict") == "supported" for v in judged[key].values())}
    page = CLAIMS_OUT / f"{k}.{RND}-recheck-page.json"
    counts["page_problems_found"] = len(load(page).get("page_problems", [])) if page.exists() else None
    counts["words"] = [a["words"], z["words"]]
    counts["corrections"] = len(r.get("corrections", []))
    counts["additions"] = len(r.get("figure_additions_made", []))
    claims, errors = load_jsonl(CLAIMS_OUT / f"{k}.claims.jsonl")
    if errors or not claims:
        bad.append(f"claims file: {'; '.join(errors[:2]) or 'no claims'}")
    return bad, notes, counts


RND2 = "fig2"


def cmd_reread_again(batch: str) -> int:
    """Inputs for a further round of the reread-figures workflow (from: 'repair', round fig2): per paper, the items and
    general findings the recheck did not accept. Without it, a finding verified before the re-read would leave the topic
    pages because of wording the re-read added."""
    b = bdir(batch)
    args = load(b / "reread-args.json")
    papers, ni, ng = [], 0, 0
    (b / "before2").mkdir(exist_ok=True)
    for p in args["papers"]:
        k = p["citekey"]
        if not (CLAIMS_OUT / f"{k}.{RND}-repair.json").exists():
            print(f"  {k}: the first round did not finish it")
            continue
        left = {}
        for base, key in (("verdicts", "id"), ("gverdicts", "gid")):
            now = _jsonl(CLAIMS_OUT / f"{k}.{'claims' if key == 'id' else 'findings'}.jsonl", key)
            rows = [d for x, d in _jsonl(CLAIMS_OUT / f"{k}.{RND}-recheck-{base}.jsonl", key).items()
                    if x in now and (d.get("verdict") != "supported" or d.get("problems"))]
            (CLAIMS_OUT / f"{k}.{RND2}-{base}.jsonl").write_text(
                "".join(json.dumps(d, ensure_ascii=False) + "\n" for d in rows), encoding="utf-8", newline="\n")
            left[key] = rows
        if not left["id"] and not left["gid"]:
            continue
        shutil.copy2(CLAIMS_OUT / f"{k}.page.md", b / "before2" / f"{k}.page.md")
        papers.append(p)
        ni += len(left["id"])
        ng += len(left["gid"])
        print(f"  {k}: {len(left['id'])} items and {len(left['gid'])} general findings not accepted")
    save(b / "reread2-args.json", {**args, "from": "repair", "round": RND2, "before": "before2", "papers": papers})
    save(b / f"repair-{RND2}.json", [{"citekey": p["citekey"]} for p in papers])
    print(f"{len(papers)} papers; {ni} items and {ng} general findings; workflow args in {b / 'reread2-args.json'}")
    return 0


def cmd_reread_join(batch: str) -> int:
    """The further round's verdicts over the first round's (by id), and its lists of changes added to them, so that
    reread-check, merge and reread-changes see one round."""
    b, n = bdir(batch), 0
    for p in load(b / f"repair-{RND2}.json"):
        k = p["citekey"]
        second = CLAIMS_OUT / f"{k}.{RND2}-repair.json"
        if not second.exists():
            print(f"  {k}: the further round did not finish it; its first round stands")
            continue
        first_path = CLAIMS_OUT / f"{k}.{RND}-repair.json"
        first, second = load(first_path), load(second)
        for kind in ("items", "findings"):
            gone = {str(x) for x in first.get(f"{kind}_deleted", []) + second.get(f"{kind}_deleted", [])}
            changed = {str(x) for x in first.get(f"{kind}_changed", []) + second.get(f"{kind}_changed", [])} - gone
            added = {str(x) for x in first.get(f"{kind}_added", []) + second.get(f"{kind}_added", [])} - gone
            kept = {str(x) for x in first.get(f"{kind}_kept", []) + second.get(f"{kind}_kept", [])} - gone - changed - added
            first |= {f"{kind}_deleted": sorted(gone), f"{kind}_changed": sorted(changed), f"{kind}_added": sorted(added),
                      f"{kind}_kept": sorted(kept)}
        for field in ("page_changes", "figure_additions_made", "corrections", "not_fixed"):
            first[field] = first.get(field, []) + second.get(field, [])
        save(first_path, first)
        for base, key in (("recheck-verdicts", "id"), ("recheck-gverdicts", "gid")):
            rows = _jsonl(CLAIMS_OUT / f"{k}.{RND}-{base}.jsonl", key) | _jsonl(CLAIMS_OUT / f"{k}.{RND2}-{base}.jsonl", key)
            (CLAIMS_OUT / f"{k}.{RND}-{base}.jsonl").write_text(
                "".join(json.dumps(d, ensure_ascii=False) + "\n" for d in rows.values()), encoding="utf-8", newline="\n")
        n += 1
    print(f"joined {n} papers")
    return 0


def cmd_reread_check(batch: str) -> int:
    b, code = bdir(batch), 0
    for p in load(b / f"repair-{RND}.json"):
        bad, notes, counts = reread_problems(b, p["citekey"])
        code = 1 if bad else code
        print(f"{p['citekey']}: {'STOP' if bad else 'ok'} {json.dumps(counts)}")
        for x in bad:
            print(f"   ! {x}")
        for x in notes:
            print(f"   - {x}")
    return code


def cmd_reread_changes(batch: str) -> int:
    """Per paper: the corrections, the general findings whose text or fields changed (before and after), and the topic
    pages that hold each or cite the paper."""
    b = bdir(batch)
    conn = connect()
    out = []
    for p in load(b / f"repair-{RND}.json"):
        k = p["citekey"]
        before = _jsonl(b / "before" / f"{k}.findings.jsonl", "gid")
        after = _jsonl(CLAIMS_OUT / f"{k}.findings.jsonl", "gid")
        repair = CLAIMS_OUT / f"{k}.{RND}-repair.json"
        r = load(repair) if repair.exists() else {}
        print(f"== {k}")
        for line in r.get("corrections", []):
            print(f"   correction: {line}")
        cites = sorted(f.stem for d in ("concepts", "circuits", "methods", "debates")
                       for f in (SOURCES.parent / d).glob("*.md") if f"[[{k}" in f.read_text(encoding="utf-8"))
        changed = []
        for gid in sorted(set(before) | set(after)):
            x, y = before.get(gid), after.get(gid)
            if x == y:
                continue
            pages = [row[0] for row in conn.execute("SELECT page FROM topic_members WHERE citekey = ? AND gid = ? "
                                                    "ORDER BY page", (k, gid))]
            fields = [f for f in ("statement", "direction", "area", "layer", "cell_type", "state_variable", "species")
                      if (x or {}).get(f) != (y or {}).get(f)]
            changed.append({"gid": gid, "fields": fields, "before": x, "after": y, "pages": pages})
            print(f"   {gid} ({', '.join(fields) or 'other fields'}) on {len(pages)} pages: {', '.join(pages)}")
            if "statement" in fields:
                print(f"      was: {(x or {}).get('statement', '(new)')}")
                print(f"      now: {(y or {}).get('statement', '(deleted)')}")
        out.append({"citekey": k, "corrections": r.get("corrections", []), "findings": changed, "cited_on": cites})
        print(f"   cited on: {', '.join(cites)}")
    save(b / "reread-changes.json", out)
    print(f"written {b / 'reread-changes.json'}")
    return 0


GENERATED = re.compile(r"<!-- litwik:generated start[^>]*-->.*?<!-- litwik:generated end -->", re.S)
CITING = ("concepts", "circuits", "methods", "debates", "syntheses")


def citing_lines(citekey: str) -> list[dict]:
    """Every line (paragraph, bullet, table row) outside generated regions that links to a paper, on the topic pages and
    the overview."""
    wiki = SOURCES.parent
    files = [f for d in CITING for f in sorted((wiki / d).glob("*.md"))] + [f for f in [wiki / "overview.md"] if f.exists()]
    found = []
    for f in files:
        text = f.read_text(encoding="utf-8").replace("\r\n", "\n")
        head = text.split("---", 2)[1].count("\n") if text.startswith("---") else 0
        plain = GENERATED.sub(lambda m: "\n" * m.group().count("\n"), text)
        for n, line in enumerate(plain.split("\n")):
            if n > head and re.search(rf"\[\[{re.escape(citekey)}[\]|#]", line):
                found.append({"page": f.stem, "line": n + 1, "text": line})
    return found


def cmd_reread_cites(batch: str) -> int:
    """Inputs for the propagate-corrections workflow: per corrected paper, what changed and every line that cites it."""
    from .claims import WORK as CLAIMS
    b = bdir(batch)
    changes = {c["citekey"]: c for c in load(b / "reread-changes.json")}
    (b / "cites").mkdir(exist_ok=True)
    papers = []
    for k, c in changes.items():
        before, after = _jsonl(b / "before" / f"{k}.claims.jsonl", "id"), _jsonl(CLAIMS_OUT / f"{k}.claims.jsonl", "id")
        items = [{"id": i, "before": (before.get(i) or {}).get("claim"), "after": (after.get(i) or {}).get("claim"),
                  "figure_before": (before.get(i) or {}).get("figure"), "figure_after": (after.get(i) or {}).get("figure")}
                 for i in sorted(set(before) | set(after)) if before.get(i) != after.get(i)]
        findings = [{"gid": f["gid"], "before": f["before"], "after": f["after"]} for f in c["findings"]]
        lines = citing_lines(k)
        if not (items or findings or c["corrections"]) or not lines:
            continue
        path = b / "cites" / f"{k}.json"
        save(path, {"citekey": k, "corrections": c["corrections"], "findings": findings, "items": items, "lines": lines})
        papers.append({"citekey": k, "lines": len(lines)})
        print(f"  {k}: {len(items)} items and {len(findings)} general findings changed; {len(lines)} citing lines")
    save(b / "cites-args.json", {"wiki": str(SOURCES.parent), "root": str(b / "cites"), "out": str(CLAIMS_OUT),
                                 "input": str(CLAIMS / "input"), "papers": papers})
    print(f"{len(papers)} papers; workflow args in {b / 'cites-args.json'}")
    return 0


def cmd_reread_apply(batch: str, date: str, dry_run: bool) -> int:
    """Put the checked edits into the pages. An edit is applied only when the checker accepted it and its old text stands
    exactly once on the page, outside the generated regions; the pages replaced are archived."""
    b, wiki = bdir(batch), SOURCES.parent
    by_name = {f.stem: f for d in CITING for f in (wiki / d).glob("*.md")} | {"overview": wiki / "overview.md"}
    edits: dict[str, list[dict]] = {}
    refused = []
    for p in load(b / "cites-args.json")["papers"]:
        proposed, checked = (b / "cites" / f"{p['citekey']}.{x}.json" for x in ("edits", "checked"))
        if not proposed.exists():
            print(f"  {p['citekey']}: no edits file")
            continue
        verdicts = {v["n"]: v for v in load(checked)} if checked.exists() else {}
        for n, e in enumerate(load(proposed)):
            v = verdicts.get(n)
            if not v or not v.get("ok"):
                refused.append(f"{p['citekey']} on {e.get('page')}: not accepted ({(v or {}).get('note', 'not judged')})")
            elif e.get("page") not in by_name:
                refused.append(f"{p['citekey']}: no page {e.get('page')}")
            else:
                edits.setdefault(e["page"], []).append(e | {"citekey": p["citekey"]})
    stamp, changed, n_done = time.strftime("%Y%m%d-%H%M%S"), [], 0
    for page, todo in sorted(edits.items()):
        f = by_name[page]
        raw = f.read_bytes().decode("utf-8")
        text = new = raw.replace("\r\n", "\n")
        for e in todo:
            spans = [m.span() for m in GENERATED.finditer(new)]
            at = [m.start() for m in re.finditer(re.escape(e["old"]), new)]
            at = [i for i in at if not any(a <= i < z for a, z in spans)]
            links = set(LINK.findall(e["old"])) - set(LINK.findall(e["new"]))
            if len(at) != 1:
                refused.append(f"{e['citekey']} on {page}: its old text stands {len(at)} times")
            elif links - {e["citekey"]}:
                refused.append(f"{e['citekey']} on {page}: it would drop the link to {sorted(links - {e['citekey']})}")
            elif e["old"].count("> [!") != e["new"].count("> [!"):
                refused.append(f"{e['citekey']} on {page}: it would change a callout's marker")
            else:
                new = new[:at[0]] + e["new"] + new[at[0] + len(e["old"]):]
                n_done += 1
                if dry_run:
                    print(f"  {page} ({e['citekey']}): {e.get('why', '')}\n     - {e['old']}\n     + {e['new']}")
        if new != text and not dry_run:
            archive = KB_DIR / "topics" / "archive" / f"reread-{stamp}"
            archive.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, archive / f.name)
            new = re.sub(r"^updated: .*$", f"updated: {date}", new, count=1, flags=re.M)
            f.write_bytes((new.replace("\n", "\r\n") if "\r\n" in raw else new).encode("utf-8"))
            changed.append(page)
    print(f"{n_done} edits {'to make' if dry_run else 'made'} on {len(edits)} pages")
    for x in refused:
        print(f"  not made: {x}")
    if changed:
        from .topics import reindex
        reindex(changed)
    return 0


def cmd_reread_done(batch: str) -> int:
    PDFS.mkdir(parents=True, exist_ok=True)
    keys = [p["citekey"] for p in load(bdir(batch) / f"repair-{RND}.json")]
    with open(PDFS / "reread.jsonl", "a", encoding="utf-8", newline="\n") as f:
        for k in keys:
            f.write(json.dumps({"citekey": k, "batch": batch, "when": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")
    print(f"{len(keys)} papers recorded as re-read; {len(pending_rereads())} wait")
    return 0


def cmd_zoom(citekey: str, page: int, box: list[float], out: str) -> int:
    """Part of one page of a paper's PDF at 300 dpi, as a PNG in the agents' scratch folder. Reads raw/, never writes there."""
    import tempfile

    from PIL import Image

    from . import pdfs
    pdf, dest, scratch = VAULT / "raw" / "papers" / f"{citekey}.pdf", Path(out), KB_DIR / "claims" / "scratch"
    if not pdf.exists():
        print(f"no {pdf}")
        return 1
    if dest.suffix.lower() != ".png" or not dest.resolve().is_relative_to(scratch.resolve()):
        print(f"the output is a .png file under {scratch}")
        return 1
    left, top, right, bottom = box
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        print("corners are fractions of the page, 0 to 1: left < right, top < bottom")
        return 1
    tool = pdfs.poppler("pdftoppm")
    if not tool:
        print("Poppler's pdftoppm was not found")
        return 1
    with tempfile.TemporaryDirectory(prefix="litwik-zoom-") as tmp:
        base = Path(tmp) / "page"
        done = subprocess.run([tool, "-f", str(page), "-l", str(page), "-r", "300", "-png", "-singlefile", str(pdf),
                               str(base)], capture_output=True, text=True, timeout=180)
        if done.returncode != 0 or not base.with_suffix(".png").exists():
            print(f"page {page} could not be rendered: {done.stderr.strip()[:200]}")
            return 1
        with Image.open(base.with_suffix(".png")) as image:
            w, h = image.size
            crop = image.convert("RGB").crop((int(left * w), int(top * h), int(right * w), int(bottom * h)))
    dest.parent.mkdir(parents=True, exist_ok=True)
    crop.save(dest)
    print(f"{dest} ({crop.size[0]} x {crop.size[1]})")
    return 0


# ------------------------------------------------------------------------------------------------------- checklist
def cmd_checklist(batch: str, date: str) -> int:
    b = bdir(batch)
    path = VAULT / "wiki" / "pdf-checklist.md"
    rows = []
    for key in keys_in(b):
        page = SOURCES / f"{key}.md"
        if not page.exists():
            continue
        fm = page.read_text(encoding="utf-8").split("---", 2)[1]
        g = lambda f: (re.search(rf"^{f}:\s*(.*)$", fm, re.M) or [None, ""])[1].strip().strip('"')  # noqa: E731
        if g("figures") == "images" or (VAULT / "raw" / "papers" / f"{key}.pdf").exists():
            continue
        files = [p.name for p in (VAULT / "raw" / "papers").glob(f"{key}*")]
        pre = any("-preprint" in f and f.endswith(".pdf") for f in files)
        doi, pmc = g("doi"), g("pmcid")
        free = f"[{pmc}](https://pmc.ncbi.nlm.nih.gov/articles/{pmc}/)" if pmc and pmc != "null" else "none known"
        rows.append(f"| [[{key}]] | {'XML + preprint PDF' if pre else 'XML'} | "
                    f"{'Published PDF (preprint figures may differ)' if pre else 'PDF (figures)'} | "
                    f"[doi:{doi}](https://doi.org/{doi}) | {free} |")
    if not rows:
        print("no text-only papers in this batch")
        return 0
    raw = path.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    head = f"### Batch {batch} (added {date})"
    if head in text:
        print("this batch's section is already there")
        return 0
    section = (f"{head}\n\nText only from NCBI's dataset; the publishers' PDFs were refused to the script or are not "
               "open.\n\n| Citekey | What's filed | What's missing | Publisher (DOI) | Free copy |\n|---|---|---|---|---|\n"
               + "\n".join(rows) + "\n\n")
    anchors = ("### Figures present, published PDF missing", "## Filed automatically", "## Filed from the inbox")
    i = next((text.index(a) for a in anchors if a in text), None)
    if i is None:  # a page as `litwik new` writes it has none of them
        text = text.rstrip("\n") + "\n\n" + section.rstrip("\n") + "\n"
    else:
        text = text[:i] + section + text[i:]
    m = re.search(r"^## Still needed \((\d+)\)$", text, re.M)
    if m:
        text = text.replace(m.group(0), f"## Still needed ({int(m.group(1)) + len(rows)})")
    path.write_bytes(text.replace("\n", nl).encode("utf-8"))
    print(f"added {len(rows)} text-only papers to {path}")
    return 0


# ------------------------------------------------------------------------------------------------------------ cost
PRICE = {"opus": (4.0, 20.0, 0.20), "opus5": (5.0, 25.0, 0.50), "sonnet": (2.0, 10.0, 0.10), "haiku": (1.0, 5.0, 0.10)}


def _tier_of(model: str | None) -> str:
    if model and "sonnet" in model:
        return "sonnet"
    if model and "haiku" in model:
        return "haiku"
    return "opus5" if model == "claude-opus-5" else "opus"


def run_cost(d: str) -> dict:
    """List-price cost of one workflow run from its agents' transcripts (each API message counted once). Prices per
    million tokens: Opus 5.5 in 4 / out 20 / cache read 0.20; Sonnet 5.5 2 / 10 / 0.10; cache writes 1.25x input
    (5-minute TTL) or 2x (1-hour); claude-opus-5 is the classifier's fallback model. A folder of `litwik flows run`
    (<kb dir>/flows/<stamp>-<workflow>) holds each agent's outcome instead, with its tokens by kind: they are priced the
    same way, by the same label (the part before the colon), and where an outcome has none, the SDK's own figure counts."""
    by: dict[str, float] = collections.defaultdict(float)
    pieces = os.path.join(d, "pieces.jsonl")
    if os.path.exists(pieces):
        for line in open(pieces, encoding="utf-8"):
            try:
                x = json.loads(line)
            except json.JSONDecodeError:
                continue
            u, label = x.get("usage") or {}, str(x.get("piece") or "agent").split(":")[0] or "agent"
            if u:  # the tokens by kind, priced as above, so a flows run and a Workflow run are counted alike
                p_in, p_out, p_cr = PRICE[_tier_of(x.get("model"))]
                by[label] += ((u.get("input") or 0) * p_in + (u.get("output") or 0) * p_out + (u.get("cache_read") or 0) * p_cr
                              + (u.get("cache_write_5m") or 0) * p_in * 1.25 + (u.get("cache_write_1h") or 0) * p_in * 2.0) / 1e6
            elif isinstance(x.get("usd"), (int, float)):  # no tokens by kind: the SDK's own figure
                by[label] += x["usd"]
        return {k: round(v, 2) for k, v in by.items()}
    for f in sorted(glob.glob(os.path.join(d, "agent-*.jsonl"))):
        msgs = {}
        for line in open(f, encoding="utf-8"):
            try:
                x = json.loads(line)
            except json.JSONDecodeError:
                continue
            m = x.get("message") if isinstance(x.get("message"), dict) else {}
            if x.get("type") == "assistant" and m.get("usage"):
                msgs[m.get("id") or x.get("uuid")] = (m["usage"], m.get("model"))
        usd = 0.0
        for u, model in msgs.values():
            p_in, p_out, p_cr = PRICE[_tier_of(model)]
            cc = u.get("cache_creation") or {}
            c5, c1 = cc.get("ephemeral_5m_input_tokens") or 0, cc.get("ephemeral_1h_input_tokens") or 0
            unk = max(0, (u.get("cache_creation_input_tokens") or 0) - c5 - c1)
            usd += ((u.get("input_tokens") or 0) * p_in + (u.get("output_tokens") or 0) * p_out
                    + (u.get("cache_read_input_tokens") or 0) * p_cr + c5 * p_in * 1.25 + (c1 + unk) * p_in * 2.0) / 1e6
        meta = f[:-len(".jsonl")] + ".meta.json"
        label = json.load(open(meta, encoding="utf-8")).get("description", "") if os.path.exists(meta) else ""
        by[label.split(":")[0] or "agent"] += usd
    return {k: round(v, 2) for k, v in by.items()}


def cmd_cost(dirs: list[str]) -> int:
    total = 0.0
    for d in dirs:
        c = run_cost(d)
        total += sum(c.values())
        name = os.path.basename(d.rstrip("/\\"))
        print(f"{name}: ${sum(c.values()):.2f} {c}")
    print(f"total ${total:.2f}")
    return 0


# ------------------------------------------------------------------------------------------------------------ main
def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik batch", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select", help="the next papers: the user's queue, new papers, then the rest by priority")
    p.add_argument("batch")
    p.add_argument("--n", type=int, default=100)
    p.add_argument("--kinds", default="primary", help="paper kinds, comma-separated (primary, review, methods)")
    p.add_argument("--allowance-now", type=float, help="the week's total use in percent now (get_usage): held to the ceiling too")
    p.add_argument("--weekly", action="store_true", help="the scheduled run's batch: refused while the run is paused; needs --allowance-now")
    for name in ("meta", "keys", "fetch", "read-args", "build"):
        p = sub.add_parser(name)
        p.add_argument("batch")
        if name == "fetch":
            p.add_argument("--force", action="store_true", help="fetch even when the vault's drive looks too full")
    p = sub.add_parser("drafts")
    p.add_argument("batch")
    p.add_argument("results", help="the read-scope workflow's results (a JSON list)")
    p.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    for name in ("repair", "merge"):
        p = sub.add_parser(name)
        p.add_argument("batch")
        p.add_argument("--round", required=True, help="e.g. r2")
        if name == "repair":
            p.add_argument("--keys", nargs="*", help="papers (default: the batch's papers in scope; with --stale: all)")
            p.add_argument("--stale", action="store_true", help="verified claims that the span check of today would not pass, instead of flagged items")
    p = sub.add_parser("reread", help="inputs for re-reading papers against the figures of their newly filed PDF")
    p.add_argument("batch")
    p.add_argument("--keys", nargs="*", help="papers (default: every paper that waits for a re-read)")
    p.add_argument("--pending", action="store_true", help="only list the papers that wait")
    p.add_argument("--reviewers", default="opus", help="models that check the figures, comma-separated (default opus: on the "
                   "first six papers it caught all that Sonnet did, and 12 corrections more)")
    p.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    for name in ("reread-again", "reread-join", "reread-check", "reread-changes", "reread-cites", "reread-done"):
        sub.add_parser(name).add_argument("batch")
    p = sub.add_parser("reread-apply", help="the checked edits to topic pages")
    p.add_argument("batch")
    p.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("zoom", help="part of a PDF page at 300 dpi")
    p.add_argument("citekey")
    p.add_argument("page", type=int)
    p.add_argument("box", nargs=4, type=float, metavar=("left", "top", "right", "bottom"))
    p.add_argument("out")
    p = sub.add_parser("checklist")
    p.add_argument("batch")
    p.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    p = sub.add_parser("cost")
    p.add_argument("dirs", nargs="+", help="workflow transcript folders")
    a = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "select":
        if a.weekly and a.allowance_now is None:
            print("--weekly needs --allowance-now <the week's total use in percent, from get_usage>")
            return 2
        return cmd_select(a.batch, a.n, [k.strip() for k in a.kinds.split(",") if k.strip()], a.allowance_now, a.weekly)
    if a.cmd == "meta":
        return cmd_meta(a.batch)
    if a.cmd == "keys":
        return cmd_keys(a.batch)
    if a.cmd == "fetch":
        return cmd_fetch(a.batch, a.force)
    if a.cmd == "read-args":
        return cmd_read_args(a.batch)
    if a.cmd == "drafts":
        return cmd_drafts(a.batch, a.results, a.date)
    if a.cmd == "build":
        return cmd_build(a.batch)
    if a.cmd == "repair":
        return (cmd_repair_stale if a.stale else cmd_repair)(a.batch, a.round, a.keys)
    if a.cmd == "merge":
        return cmd_merge(a.batch, a.round)
    if a.cmd == "reread":
        return cmd_reread(a.batch, a.keys, a.pending, a.date, [m.strip() for m in a.reviewers.split(",") if m.strip()])
    if a.cmd == "reread-again":
        return cmd_reread_again(a.batch)
    if a.cmd == "reread-join":
        return cmd_reread_join(a.batch)
    if a.cmd == "reread-check":
        return cmd_reread_check(a.batch)
    if a.cmd == "reread-changes":
        return cmd_reread_changes(a.batch)
    if a.cmd == "reread-cites":
        return cmd_reread_cites(a.batch)
    if a.cmd == "reread-apply":
        return cmd_reread_apply(a.batch, a.date, a.dry_run)
    if a.cmd == "reread-done":
        return cmd_reread_done(a.batch)
    if a.cmd == "zoom":
        return cmd_zoom(a.citekey, a.page, a.box, a.out)
    if a.cmd == "checklist":
        return cmd_checklist(a.batch, a.date)
    return cmd_cost(a.dirs)


if __name__ == "__main__":
    sys.exit(main())
