"""Ingest batches: choose the next papers, look them up, name them, fetch and read them, draft their source pages, and
the bookkeeping between the workflows (a wiki's CLAUDE.md, section 6, Ingest). Written 2026-11-22 for the scheduled
weekly run, from the scripts batches 1 and 2 used.

Each batch lives in <kb dir>/ingest/<batch>/: selected.json, meta.json, keys.tsv (citekey, DOI, PMCID), fetch.json,
text/ (readable text for the readers), read-args.json, keys-in.txt (papers in scope, one per line), repair-<round>.json.

Selection (adopted 2026-11-22, the human's choice: the most on-topic and essential works first, working outwards):
  1. the user's queue (<kb dir>/runs/queue.jsonl, written by `litwik runs queue` and the app), in queue order;
  2. kept primary articles with PMC full text, by `priority`: focus on the wiki's question (animal auditory physiology
     first, then human auditory and animal other-sense work together, then the rest; animal physiology above human-only; awake above anesthetized) times importance (citations
     per year, and links to the corpus's own citation network). `tier` (1 = auditory x state x neural data, 2 = other
     senses or methods, 3 = the rest) is reported, not used to order.
  Only papers whose JATS XML is in NCBI's PMC dataset on AWS are taken (the ingest reads XML).

Usage, from inside the wiki:
  litwik batch select <batch> [--n N] [--kinds primary,review]   the next papers (selected.json)
  litwik batch meta <batch>                OpenAlex and PubMed lookups (meta.json)
  litwik batch keys <batch>                citekeys (keys.tsv): first author, PubMed year, two title words; unique
  litwik batch fetch <batch>               litwik fetch_paper and jats_text for each paper (fetch.json, text/)
  litwik batch read-args <batch>           the read-scope workflow's args (read-args.json)
  litwik batch drafts <batch> <results>    source-page frontmatter for papers in scope (keys-in.txt); exclusions
                                           recorded through `litwik discover import` (screened_by: fulltext)
  litwik batch build <batch>               litwik build for the papers in scope, ten per process (GPU memory)
  litwik batch repair <batch> --round r2   repair-round inputs for papers with flagged items (repair-r2.json)
  litwik batch merge <batch> --round r2    the round's recheck verdicts over the earlier ones, by id
  litwik batch checklist <batch>           text-only papers onto wiki/pdf-checklist.md
  litwik batch cost <workflow dir> ...     list-price cost of workflow runs, by stage and model
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import KB_DIR, SOURCES, VAULT, connect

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
    import math
    return focus * math.log1p(max(0.0, cites_per_year)) * (1 + 0.25 * links)


def queue() -> list[str]:
    """The user's ingest queue: openalex ids added and not removed since, oldest first (a re-add moves to the end)."""
    path, order = RUNS / "queue.jsonl", {}
    if not path.exists():
        return []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        oa = e.get("openalex") or ""
        order.pop(oa, None)
        if e.get("op") == "add" and oa:
            order[oa] = e.get("when", "")
    return list(order)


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


def cmd_select(batch: str, n: int, kinds: list[str]) -> int:
    conn = connect()
    fac = {}
    for line in (VAULT / "discovery" / "facet-tags.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            fac[d["openalex"]] = d.get("facets") or {}
    done = set()
    for doi, pmcid, oa in conn.execute("SELECT doi, pmcid, openalex FROM papers"):
        done |= {(doi or "").lower(), (pmcid or "").upper(), (oa or "").upper()} - {""}
    cols = "openalex, doi, pmid, pmcid, title, year, venue, cited_by, species, areas, themes, first_author, reason, " \
           "paper_kind, type, decision, citekey, duplicate_of, found_via"
    cand = {r["openalex"]: dict(r) for r in conn.execute(f"SELECT {cols} FROM candidates")}

    pages = {p.stem for p in SOURCES.glob("*.md")}

    def taken(r) -> bool:
        """In the wiki: indexed, or with a source page. A citekey alone doesn't count: a paper removed from the wiki
        keeps its citekey, and is picked again when it is included again (2026-11-23)."""
        ids = {(r["doi"] or "").lower(), (r["openalex"] or "").upper()}
        if r["pmcid"]:
            ids.add("PMC" + re.sub(r"\D", "", r["pmcid"]))
        return bool(ids & done) or (r["citekey"] or "") in pages

    year_now = int(time.strftime("%Y"))
    order, why, qstate = [], {}, {}
    for oa in queue():  # the user's queue first, whatever the screening said: the full-text reader decides
        r = cand.get(oa)
        if r is None or taken(r):
            continue
        if r["duplicate_of"]:
            r = cand.get(r["duplicate_of"]) or r
        if not r["pmcid"]:
            qstate[oa] = {"state": "no-fulltext", "batch": batch, "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                          "why": "no PMC full text; its PDF can't be read yet"}
            continue
        order.append(r)
        why[r["openalex"]] = ("queue", 0, 0.0)
    pool = [r for r in cand.values() if r["decision"] == "include" and not r["duplicate_of"] and r["pmcid"]
            and r["paper_kind"] in kinds and (r["type"] in (None, "", "article", "review")) and not taken(r)
            and r["openalex"] not in why]
    score = {}
    for r in pool:
        cites = (r["cited_by"] or 0) / max(1, year_now + 1 - (r["year"] or year_now))
        f = fac.get(r["openalex"], {})
        links = len(set(re.findall(r"(?:cites|refs):(W\d+)", r["found_via"] or "")))
        why[r["openalex"]] = ("priority", tier(f), cites)
        score[r["openalex"]] = priority(f, cites, links)
    order += sorted(pool, key=lambda r: -score[r["openalex"]])
    picked, i = [], 0
    with ThreadPoolExecutor(8) as ex:
        while len(picked) < n and i < len(order):
            window = order[i:i + max(16, 2 * (n - len(picked)))]
            i += len(window)
            for r, (_, info) in zip(window, ex.map(lambda r: s3_listing(r["pmcid"]), window)):
                if len(picked) >= n:
                    break
                src, t, cites = why[r["openalex"]]
                if not info or not info.get("xml"):
                    if src == "queue":
                        qstate[r["openalex"]] = {"state": "no-fulltext", "batch": batch,
                                                 "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                                 "why": "no JATS XML in NCBI's PMC dataset"}
                    continue
                picked.append({"source": src, "tier": t, "cites_per_year": round(cites, 1),
                               "priority": round(score.get(r["openalex"], 0.0), 3), "openalex": r["openalex"],
                               "doi": r["doi"], "pmid": r["pmid"], "pmcid": "PMC" + re.sub(r"\D", "", r["pmcid"]),
                               "title": r["title"], "year": r["year"], "venue": r["venue"], "cited_by": r["cited_by"],
                               "species": r["species"], "areas": r["areas"], "themes": r["themes"],
                               "first_author": r["first_author"], "reason": r["reason"], "s3": info})
                if src == "queue":
                    qstate[r["openalex"]] = {"state": "selected", "batch": batch,
                                             "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "why": ""}
    b = bdir(batch)
    save(b / "selected.json", picked)
    if qstate:
        queue_state(qstate)
    left = collections.Counter(why[r["openalex"]][1] for r in pool)
    print(f"{len(picked)} picked: {collections.Counter((p['source'], p['tier']) for p in picked).most_common()}; "
          f"eligible before this batch by tier: {sorted(left.items())}; with PDF: {sum(p['s3']['pdf'] for p in picked)}"
          f", with images: {sum(p['s3']['imgs'] > 0 for p in picked)}; written {b / 'selected.json'}")
    return 0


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
                    "title": w.get("display_name") or w.get("title") or o["title"], "year": w.get("publication_year"),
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


def taken_keys() -> set[str]:
    keys = {p.stem for p in SOURCES.glob("*.md")}
    keys |= {re.sub(r"(-preprint)?(-supp-\d+)?$", "", p.stem) for p in (VAULT / "raw" / "papers").glob("*")}
    keys |= {r[0] for r in connect().execute("SELECT citekey FROM candidates WHERE citekey IS NOT NULL")}
    return keys


def cmd_keys(batch: str) -> int:
    b = bdir(batch)
    meta = load(b / "meta.json")
    used, lines = taken_keys(), []
    own = {r[0]: r[1] for r in connect().execute("SELECT openalex, citekey FROM candidates WHERE citekey IS NOT NULL")}
    for m in meta:
        pmcid = m["pmcid"] or m["pm_pmc"] or m["cand_pmcid"]
        mine = own.get(m["openalex_candidate"])
        if mine and not (SOURCES / f"{mine}.md").exists():  # removed from the wiki earlier: raw/ names are permanent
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
    (b / "keys.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(f"  {line.split(chr(9))[0]}" for line in lines))
    print(f"{len(lines)} citekeys; written {b / 'keys.tsv'}")
    return 0


# ----------------------------------------------------------------------------------------------------------- fetch
def cmd_fetch(batch: str) -> int:
    b = bdir(batch)
    (b / "text").mkdir(exist_ok=True)
    out = load(b / "fetch.json") if (b / "fetch.json").exists() else {}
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
def cmd_read_args(batch: str) -> int:
    b = bdir(batch)
    meta = load(b / "meta.json")
    tags = {}
    for line in (VAULT / "discovery" / "facet-tags.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            tags[d["openalex"]] = d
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
        papers.append({"citekey": key, "title": m["title"], "year": int(m["pm_year"] or m["year"]),
                       "journal": m["journal"], "first_author": first_author(m),
                       "text": str(text), "supp": sorted(p.name for p in (VAULT / "raw" / "papers").glob(f"{key}-supp-*")),
                       "reason": row[0] if row else "",
                       "jev": ", ".join(f"{k} {v:.2f}" for k, v in sorted(t.items(), key=lambda kv: -kv[1])) or "none"})
    args = {"vault": str(VAULT), "scratch": str(KB_DIR / "claims" / "scratch"), "papers": papers}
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


def cmd_drafts(batch: str, results: str, date: str) -> int:
    """Frontmatter for each paper the readers judged in scope (never overwrites a page); keys-in.txt lists them. The
    papers judged out are recorded as exclusions (decisions file, then `litwik discover import`)."""
    b = bdir(batch)
    res = {r["citekey"]: r for r in load(Path(results))}
    meta = load(b / "meta.json")
    conn = connect()
    ins, excl = [], []
    for (key, doi, pmcid), m in zip(keys_tsv(b), meta):
        r = res.get(key)
        if r is None:
            print(f"  {key}: no reader's result; left out")
            continue
        bad = [t for t in r.get("tags", []) if t not in ALLOWED]
        if bad:
            print(f"  {key}: tags outside the vocabulary dropped: {bad}")
        r["tags"] = [t for t in dict.fromkeys(r.get("tags", [])) if t in ALLOWED]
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
        year = int(m["pm_year"] or m["year"])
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
    if excl:
        dec = KB_DIR / "decisions" / f"fulltext-{batch}.jsonl"
        dec.parent.mkdir(parents=True, exist_ok=True)
        dec.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in excl), encoding="utf-8", newline="\n")
        r = litwik("discover", "import", str(dec))
        print(f"  exclusions recorded from {dec}: exit {r.returncode} {(r.stdout or '').strip()[-200:]}")
    qs = {}
    for (key, *_), m in zip(keys_tsv(b), meta):
        if key in ins:
            qs[m["openalex_candidate"]] = {"state": "ingested", "batch": batch, "when": date, "why": key}
        elif any(e["openalex"] == m["openalex_candidate"] for e in excl):
            qs[m["openalex_candidate"]] = {"state": "excluded", "batch": batch, "when": date, "why": "full text"}
    queued = set(queue())
    qs = {k: v for k, v in qs.items() if k in queued}
    if qs:
        queue_state(qs)
    print(f"{len(ins)} in scope (keys-in.txt), {len(excl)} excluded")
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


def cmd_repair(batch: str, rnd: str, keys: list[str] | None = None) -> int:
    """Inputs for a repair round (the lean-ingest workflow started from its repair step, with `round`): for each paper
    that still has flagged claims or general findings, <key>.<round>-verdicts.jsonl, -gverdicts.jsonl and
    -page-review.json in <kb dir>/claims/out, then repair-<round>.json listing the papers."""
    b = bdir(batch)
    keys = keys or keys_in(b)
    conn = connect()
    papers, nc, ng = [], 0, 0
    for k in keys:
        if not (CLAIMS_OUT / f"{k}.claims.jsonl").exists():
            continue
        cl = conn.execute("SELECT * FROM claims WHERE citekey = ? AND NOT (verified_span = 1 AND verified_support = 1)",
                          (k,)).fetchall()
        gf = conn.execute("SELECT * FROM general_findings WHERE citekey = ? AND NOT (verified_evidence = 1 AND "
                          "verified_support = 1)", (k,)).fetchall()
        if not cl and not gf:
            continue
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
        papers.append({"citekey": k})
        nc += len(cl)
        ng += len(gf)
    save(b / f"repair-{rnd}.json", papers)
    print(f"{len(papers)} papers; {nc} claims and {ng} general findings flagged; written {b / f'repair-{rnd}.json'}")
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
    anchor = "### Figures present, published PDF missing"
    anchor = anchor if anchor in text else "## Filed automatically"
    i = text.index(anchor)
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
    (5-minute TTL) or 2x (1-hour); claude-opus-5 is the classifier's fallback model."""
    by: dict[str, float] = collections.defaultdict(float)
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
    p = sub.add_parser("select", help="the next papers: the user's queue, then priority tiers")
    p.add_argument("batch")
    p.add_argument("--n", type=int, default=100)
    p.add_argument("--kinds", default="primary", help="paper kinds, comma-separated (primary, review, methods)")
    for name in ("meta", "keys", "fetch", "read-args", "build"):
        sub.add_parser(name).add_argument("batch")
    p = sub.add_parser("drafts")
    p.add_argument("batch")
    p.add_argument("results", help="the read-scope workflow's results (a JSON list)")
    p.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    for name in ("repair", "merge"):
        p = sub.add_parser(name)
        p.add_argument("batch")
        p.add_argument("--round", required=True, help="e.g. r2")
        if name == "repair":
            p.add_argument("--keys", nargs="*", help="papers (default: the batch's papers in scope)")
    p = sub.add_parser("checklist")
    p.add_argument("batch")
    p.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    p = sub.add_parser("cost")
    p.add_argument("dirs", nargs="+", help="workflow transcript folders")
    a = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "select":
        return cmd_select(a.batch, a.n, [k.strip() for k in a.kinds.split(",") if k.strip()])
    if a.cmd == "meta":
        return cmd_meta(a.batch)
    if a.cmd == "keys":
        return cmd_keys(a.batch)
    if a.cmd == "fetch":
        return cmd_fetch(a.batch)
    if a.cmd == "read-args":
        return cmd_read_args(a.batch)
    if a.cmd == "drafts":
        return cmd_drafts(a.batch, a.results, a.date)
    if a.cmd == "build":
        return cmd_build(a.batch)
    if a.cmd == "repair":
        return cmd_repair(a.batch, a.round, a.keys)
    if a.cmd == "merge":
        return cmd_merge(a.batch, a.round)
    if a.cmd == "checklist":
        return cmd_checklist(a.batch, a.date)
    return cmd_cost(a.dirs)


if __name__ == "__main__":
    sys.exit(main())
