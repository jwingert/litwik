"""Tests for ingest batches (litwik batch): which papers are picked, the citekeys they get, and re-reading a paper
against the figures of its newly filed PDF.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_batch.py
Everything happens in a temp folder, with no network: the knowledge base, the wiki's source pages and raw/papers. Nothing
in the real wiki or its knowledge base is read or written. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_batch_test_"))
os.environ["LITWIK_KB_DIR"] = str(T / "kb")
os.environ["LITWIK_DB"] = str(T / "kb" / "ac.sqlite")
os.environ["LITWIK_NO_WIKIINDEX"] = "1"
sys.path.insert(0, str(SRC))
from litwik import batch, build, common  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
VAULT = T / "vault"
SOURCES = VAULT / "wiki" / "sources"
for d in (SOURCES, VAULT / "raw" / "papers", VAULT / "discovery", T / "kb"):
    d.mkdir(parents=True, exist_ok=True)
batch.VAULT, batch.SOURCES = VAULT, SOURCES
# a scope file without a topic, as the AC wiki's, whichever wiki LITWIK_WIKI names
(T / "scope.json").write_text(json.dumps({"rules": "Running and tones."}), encoding="utf-8")
common.WIKI = dataclasses.replace(common.WIKI, files={**common.WIKI.files, "scope": T / "scope.json"})
batch.WORK, batch.RUNS = T / "kb" / "ingest", T / "kb" / "runs"
batch.s3_listing = lambda pmcid: (pmcid, {"xml": True, "pdf": False, "imgs": 0})  # no network
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg)


def quiet(fn, *args):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args)


conn = common.connect()
conn.executescript(build.SCHEMA)
build.migrate_papers(conn)
conn.executescript(common.CANDIDATES_DDL)


def cand(openalex, doi, pmcid, citekey=None, decision="include", cited=10):
    conn.execute("INSERT INTO candidates (openalex, doi, pmcid, title, year, type, cited_by, decision, paper_kind, citekey, "
                 "found_via) VALUES (?, ?, ?, ?, 2020, 'article', ?, ?, 'primary', ?, '')",
                 (openalex, doi, pmcid, f"Running and tone responses {openalex}", cited, decision, citekey))


cand("W1", "10.1/new", "1")                                                    # never ingested
cand("W2", "10.1/in", "2", citekey="alpha-2020-running")                       # in the wiki: page and index row
cand("W3", "10.1/back", "3", citekey="beta-2020-running")                      # removed earlier, included again
cand("W4", "10.1/out", "4", citekey="gamma-2020-running", decision="exclude")  # removed and still excluded
cand("W5", "10.1/page", "5", citekey="delta-2020-running")                     # a page whose index row is missing
conn.execute("INSERT INTO papers (citekey, doi, pmcid, openalex) VALUES ('alpha-2020-running', '10.1/in', 'PMC2', 'W2')")
conn.commit()
for key in ("alpha-2020-running", "delta-2020-running"):
    (SOURCES / f"{key}.md").write_text(f"---\ntype: source\ncitekey: {key}\n---\n", encoding="utf-8")
for key in ("alpha-2020-running", "beta-2020-running", "gamma-2020-running"):  # raw/ names are permanent
    (VAULT / "raw" / "papers" / f"{key}.xml").write_text("<article/>", encoding="utf-8")
facets = {"auditory_cortex": 0.9, "locomotion": 0.9, "neural_data": 0.9, "awake_behaving": 0.9}
(VAULT / "discovery" / "facet-tags.jsonl").write_text(
    "".join(json.dumps({"openalex": f"W{i}", "facets": facets}) + "\n" for i in range(1, 6)), encoding="utf-8")

print("\n== 1. select: what counts as already in the wiki")
quiet(batch.cmd_select, "t1", 10, ["primary"])
picked = [p["openalex"] for p in batch.load(T / "kb" / "ingest" / "t1" / "selected.json")]
check(sorted(picked) == ["W1", "W3"], f"a new paper and a removed one included again are picked ({sorted(picked)})")
check("W2" not in picked, "an indexed paper is not picked")
check("W5" not in picked, "nor a paper with a source page, indexed or not")
check("W4" not in picked, "nor a removed paper that is still excluded")



def test_ac_unchanged() -> None:
    """A wiki without a topic keeps its way of scoring papers and its readers' args."""
    cites = 10 / (int(time.strftime("%Y")) + 1 - 2020)
    want = round(0.9 ** 3 * math.log1p(cites), 3)
    got = [(p["source"], p["priority"]) for p in batch.load(T / "kb" / "ingest" / "t1" / "selected.json")]
    check(got == [("priority", want)] * 2, f"the scores are those of `priority`, as before ({got}, {want})")
    b = batch.bdir("t1")
    (b / "text").mkdir()
    (b / "text" / "beta-2020-tones.txt").write_text("Running.", encoding="utf-8")
    (b / "keys.tsv").write_text("beta-2020-tones\t10.1/new\tPMC1\n", encoding="utf-8")
    batch.save(b / "meta.json", [{"openalex_candidate": "W1", "openalex": "W1", "title": "Tones", "year": 2020, "pm_year": "2020", "journal": "J",
                                  "pm_authors": ["Beta B"], "oa_authors": []}])
    quiet(batch.cmd_read_args, "t1")
    paper = {"citekey": "beta-2020-tones", "title": "Tones", "year": 2020, "journal": "J", "first_author": "Beta",
             "text": str(b / "text" / "beta-2020-tones.txt"), "supp": [], "suppText": [], "reason": None, "jev": "none"}
    check(batch.load(b / "read-args.json") == {"vault": str(VAULT), "papers": [paper]}, "the read args are as before, with no topic or tags")
    check(batch.allowed_tags() == batch.ALLOWED, "and the tags are the vocabulary's")


print("\n== 1b. test_ac_unchanged")
test_ac_unchanged()

print("\n== 2. select: the user's queue")
(T / "kb" / "runs").mkdir(parents=True, exist_ok=True)
(T / "kb" / "runs" / "queue.jsonl").write_text(
    "".join(json.dumps({"op": "add", "openalex": w, "when": "2026-11-23"}) + "\n" for w in ("W2", "W4")), encoding="utf-8")
quiet(batch.cmd_select, "t2", 1, ["primary"])
first = batch.load(T / "kb" / "ingest" / "t2" / "selected.json")
check([p["openalex"] for p in first] == ["W4"] and first[0]["source"] == "queue",
      "a queued paper goes first even when excluded (its reader decides); one already in the wiki is passed over")

print("\n== 3. keys: a re-included paper keeps its name")
META = {"pm_authors": ["Beta B"], "oa_authors": [], "pm_year": "2020", "year": 2020, "pm_title": "Running and tone responses",
        "title": "", "pmcid": None, "pm_pmc": None}
meta = [{**META, "openalex_candidate": "W3", "doi": "10.1/back", "doi_in": "10.1/back", "cand_pmcid": "PMC3"},
        {**META, "openalex_candidate": "W1", "doi": "10.1/new", "doi_in": "10.1/new", "cand_pmcid": "PMC1"},
        {**META, "openalex_candidate": "W2", "doi": "10.1/in", "doi_in": "10.1/in", "cand_pmcid": "PMC2"}]
batch.save(batch.bdir("t3") / "meta.json", meta)
quiet(batch.cmd_keys, "t3")
rows = batch.keys_tsv(T / "kb" / "ingest" / "t3")
check(rows[0] == ["beta-2020-running", "10.1/back", "PMC3"], f"the removed paper gets its own citekey back ({rows[0]})")
check(rows[1][0] not in ("beta-2020-running", "alpha-2020-running") and rows[1][0].startswith("beta-2020-"),
      f"a new paper by the same author never takes a used name ({rows[1][0]})")
check(rows[2][0] != "alpha-2020-running", "a citekey whose page exists is not reused")
check(len({r[0] for r in rows}) == 3 and all(len(r) == 3 for r in rows), "citekeys are unique; each line has three fields")
check((VAULT / "raw" / "papers" / "beta-2020-running.xml").read_text(encoding="utf-8") == "<article/>",
      "the files already in raw/ are left alone")

print("\n== 4. names")
for name, want in (("Aydın Ç", "aydin"), ("de Hoz L", "de-hoz"), ("Batista-Brito R", "batista-brito"), ("Łuczak A", "luczak")):
    check(batch.surname({"pm_authors": [name], "oa_authors": []}) == want, f"{name} -> {want}")

print("\n== 5. re-reading a paper against its figures: what is prepared")
from litwik import claims as claims_mod  # noqa: E402
from litwik import pdfs  # noqa: E402

common.ASSETS = VAULT / "raw" / "assets"
OUT = T / "kb" / "claims" / "out"
for d in (OUT, T / "kb" / "claims" / "input", T / "kb" / "pdfs"):
    d.mkdir(parents=True, exist_ok=True)
check(str(batch.CLAIMS_OUT).startswith(str(T)) and str(claims_mod.WORK).startswith(str(T)) and str(batch.PDFS).startswith(str(T)),
      "the claim and PDF folders are the test's own")
PAGE = """---
type: source
title: Running and tones
citekey: {k}
doi: 10.1/{k}
raw: raw/papers/{k}.xml
source_kind: primary
figures: images
human_reviewed: {reviewed}
updated: 2026-11-01
---

# Running and tones (Alpha, 2020)

## Key findings
1. Running lowered tone responses by 20% (Fig. 2b) ([[a1-movement]]).

## Flagged by the reviewer
<!-- litwik:generated start: flagged -->
- **c002** (overstated): something.
<!-- litwik:generated end -->

## Figures
Figure images not in raw/; see [[pdf-checklist]].

## Connections
- Concepts: [[a1-movement]]
"""
CLAIMS = [{"id": "c001", "kind": "finding", "claim": "Running lowered tone-evoked rates by 20% in eight mice.",
           "span": "Running lowered tone-evoked firing rates by 20% (p < .05) in eight mice.", "pid": "{k}#p1"},
          {"id": "c002", "kind": "finding", "claim": "All cells were suppressed by running in every layer.",
           "span": "Cells in every layer were suppressed while the mouse was running on the wheel.", "pid": "{k}#p2"}]
FINDINGS = [{"gid": "G1", "statement": "Running lowers tone responses in A1.", "evidence": ["c001"]},
            {"gid": "G2", "statement": "Suppression by running spans the layers.", "evidence": ["c002"]}]


def paper(k, reviewed="false", pdf=True, with_claims=True, report=True):
    (SOURCES / f"{k}.md").write_text(PAGE.format(k=k, reviewed=reviewed), encoding="utf-8", newline="\n")
    if pdf:
        (VAULT / "raw" / "papers" / f"{k}.pdf").write_bytes(b"%PDF-1.4 stand-in")
    folder = common.ASSETS / k
    folder.mkdir(parents=True, exist_ok=True)
    for n in (1, 2):
        (folder / f"{k}-fig{n}.jpg").write_bytes(b"jpg")
    (T / "kb" / "claims" / "input" / f"{k}.txt").write_text("the paper text " * 20, encoding="utf-8")
    if with_claims:
        (OUT / f"{k}.claims.jsonl").write_text("".join(json.dumps({**c, "pid": c["pid"].format(k=k)}) + "\n" for c in CLAIMS), encoding="utf-8")
        (OUT / f"{k}.findings.jsonl").write_text("".join(json.dumps(f) + "\n" for f in FINDINGS), encoding="utf-8")
        (OUT / f"{k}.page.md").write_text("an older draft", encoding="utf-8")
        conn.execute("INSERT INTO claims (citekey, cid, claim, verified_span, verified_support, support_verdict, support_problems, "
                     "support_note) VALUES (?, 'c002', ?, 1, 0, 'partly', '[\"overstated\"]', 'not all cells')", (k, CLAIMS[1]["claim"]))
        conn.execute("INSERT INTO claims (citekey, cid, claim, verified_span, verified_support, support_verdict) "
                     "VALUES (?, 'c001', ?, 1, 1, 'supported')", (k, CLAIMS[0]["claim"]))
    if not report:
        return None
    return {"citekey": k, "kind": "article", "figures_value": "figures: none -> images",
            "figures_placed": [{"label": "Figure 1", "image": f"{k}-fig1.jpg", "page": 2, "how": "legend and figure on page 2"},
                               {"label": "Figure 2", "image": f"{k}-fig2.jpg", "page": 3, "how": "page 3 holds the legend; no image was found"},
                               {"label": "Figure 3", "image": f"{k}-fig3.jpg", "page": 4, "how": "legend and figure on page 4"}]}


conn.executescript(claims_mod.FINDINGS_TABLE)
claims_mod.migrate(conn) if hasattr(claims_mod, "migrate") else None
filed = [paper("one-2020-running"), paper("two-2020-running", reviewed="true"), paper("three-2020-running", pdf=False),
         paper("four-2020-running", with_claims=False),
         {"citekey": "supp-2020-running", "kind": "supplement", "figures_placed": []}]
paper("five-2020-running", report=False)
conn.commit()
(T / "kb" / "pdfs" / "file-20261122-000001.json").write_text(json.dumps({"filed": filed}), encoding="utf-8")
(T / "kb" / "pdfs" / "file-20261122-000002.json").write_text("{not json", encoding="utf-8")
check(batch.pending_rereads() == ["one-2020-running", "two-2020-running", "three-2020-running", "four-2020-running"],
      "papers whose filed PDF gave them figures wait, in filing order; a supplement and an unreadable report do not count")
pdfs.page_texts = lambda pdf: ["Running lowered tone-evoked firing rates by 20% (p < 0.05) in eight mice.", "Cells in some layers were\nexcited."]
said = io.StringIO()
with contextlib.redirect_stdout(said):
    batch.cmd_reread("p1", None, False, "2026-11-23", ["sonnet", "opus"])
args = batch.load(T / "kb" / "ingest" / "p1" / "reread-args.json")
check([p["citekey"] for p in args["papers"]] == ["one-2020-running"], "only a paper that can be re-read is prepared")
check(all(x in said.getvalue() for x in ("two-2020-running: its page is human-reviewed", "three-2020-running: no PDF", "four-2020-running: no claims file")),
      "the others are named, each with its reason (human-reviewed page, no PDF, not ingested)")
one = args["papers"][0]
check([f[:3] for f in one["figures"]] == [["Figure 1", "fig1.jpg", 2], ["Figure 2", "fig2.jpg", 3]] and [len(f) for f in one["figures"]] == [3, 4],
      "each figure comes with its image, its PDF page and any filing note; one whose image is missing is left out")
check([r["model"] for r in args["reviewers"]] == ["sonnet", "opus"] and args["round"] == "fig", "the reviewers' models and the round are in the args")
flags = [json.loads(x) for x in (OUT / "one-2020-running.fig-verdicts.jsonl").read_text(encoding="utf-8").splitlines()]
check([(f["id"], f["problems"], f["note"]) for f in flags] == [("c002", ["overstated"], "not all cells")], "what is still flagged is written for the round")
base = (OUT / "one-2020-running.page.md").read_text(encoding="utf-8")
check("Flagged by the reviewer" not in base and "## Figures\nFigure images not in raw/" in base and "Running lowered" in base,
      "the page to correct is the published one without its generated flagged section")
archived = list((T / "kb" / "claims" / "archive").glob("reread-*/one-2020-running.page.md"))
check(len(archived) == 1 and archived[0].read_text(encoding="utf-8") == "an older draft", "the earlier draft is archived, not lost")
check((SOURCES / "one-2020-running.md").read_text(encoding="utf-8") == PAGE.format(k="one-2020-running", reviewed="false"), "the published page is untouched")
missing = batch.load(T / "kb" / "ingest" / "p1" / "one-2020-running.not-in-pdf.json")
check([m["id"] for m in missing] == ["c002"], "a span the PDF does not have is listed; '.05' in the manuscript and '0.05' in the PDF are the same number")
with contextlib.redirect_stdout(io.StringIO()) as again:
    batch.cmd_reread("p1", ["one-2020-running"], False, "2026-11-23", ["sonnet"])
check("already prepared" in again.getvalue(), "preparing it again in the same batch is refused, so the 'before' copies stay")
check([p["citekey"] for p in batch.load(T / "kb" / "ingest" / "p1" / "reread-args.json")["papers"]] == ["one-2020-running"], "and the args keep the papers prepared earlier")

print("\n== 6. re-reading: what is checked before publishing")
K = "one-2020-running"
B = T / "kb" / "ingest" / "p1"
batch.save(B / "repair-fig.json", [{"citekey": K}])
good = base.replace("by 20% (Fig. 2b)", "by 20% (Fig. 2c), in most cells (read from Fig. 2c)").replace(
    "Figure images not in raw/; see [[pdf-checklist]].", f"- **Figure 1**: setup. `{K}-fig1.jpg`\n- **Figure 2**: rates. ![[{K}-fig2.jpg]]").replace("updated: 2026-11-01", "updated: 2026-11-23")
(OUT / f"{K}.page.md").write_text(good, encoding="utf-8", newline="\n")
new_claims = [{**CLAIMS[0], "pid": f"{K}#p1"}, {**CLAIMS[1], "pid": f"{K}#p2", "claim": "Cells in every layer were suppressed during running."}]
(OUT / f"{K}.claims.jsonl").write_text("".join(json.dumps(c) + "\n" for c in new_claims), encoding="utf-8")
batch.save(OUT / f"{K}.fig-repair.json", {"items_changed": ["c002"], "items_kept": [], "findings_changed": [], "findings_kept": [],
                                          "corrections": ["Fig. 2b -> Fig. 2c"], "figure_additions_made": ["most cells"]})
(OUT / f"{K}.fig-figures-sonnet.json").write_text(json.dumps({"items": [{"id": "c001", "verdict": "partly", "note": "panel"}], "findings": []}), encoding="utf-8")
bad, notes, counts = batch.reread_problems(B, K)
check(any("not rechecked: ['c002']" in x for x in bad), "a changed claim the recheck did not judge stops publishing")
check(any("does not mention: ['c001']" in x for x in notes), "a flag the repair does not account for is named")
(OUT / f"{K}.fig-recheck-verdicts.jsonl").write_text(json.dumps({"id": "c002", "claim_start": "Cells in every layer were suppressed during", "verdict": "supported", "problems": []}) + "\n", encoding="utf-8")
bad, notes, counts = batch.reread_problems(B, K)
check(bad == [] and counts["claims"] == {"changed": 1, "added": 0, "deleted": 0, "rechecked": 1, "supported": 1}, f"a clean correction passes ({bad})")
for label, text, want in (
        ("a lost link", good.replace("[[a1-movement]]", "a1 movement"), "links lost"),
        ("a lost heading", good.replace("## Connections\n", ""), "headings lost"),
        ("a page cut short", good.replace("Running lowered tone responses by 20% (Fig. 2c), in most cells (read from Fig. 2c) ", "")
         .replace(f"- **Figure 1**: setup. `{K}-fig1.jpg`\n- **Figure 2**: rates. ", ""), "page shrank"),
        ("an embed with no file", good.replace(f"![[{K}-fig2.jpg]]", f"![[{K}-fig9.jpg]]"), "embeds with no file"),
        ("a changed DOI", good.replace(f"doi: 10.1/{K}", "doi: 10.1/other"), "frontmatter doi"),
        ("a flagged section written by hand", good + "\n## Flagged by the reviewer\nx\n", "flagged section")):
    (OUT / f"{K}.page.md").write_text(text, encoding="utf-8", newline="\n")
    bad, _, _ = batch.reread_problems(B, K)
    check(any(want in x for x in bad), f"{label} stops publishing ({want})")
(OUT / f"{K}.page.md").write_text(good, encoding="utf-8", newline="\n")
print("\n== 6b. a further round on what the recheck did not accept")
(OUT / f"{K}.fig-recheck-verdicts.jsonl").write_text(json.dumps({"id": "c002", "claim_start": "Cells in every layer were suppressed during", "verdict": "partly", "problems": ["overstated"], "note": "most"}) + "\n", encoding="utf-8")
(OUT / f"{K}.fig-recheck-gverdicts.jsonl").write_text(json.dumps({"gid": "G9", "statement_start": "gone", "verdict": "partly", "problems": []}) + "\n", encoding="utf-8")
quiet(batch.cmd_reread_again, "p1")
args2 = batch.load(B / "reread2-args.json")
check(args2["from"] == "repair" and args2["round"] == "fig2" and [p["citekey"] for p in args2["papers"]] == [K], "a paper with something not accepted gets a further round")
check(list(batch._jsonl(OUT / f"{K}.fig2-verdicts.jsonl", "id")) == ["c002"] and not batch._jsonl(OUT / f"{K}.fig2-gverdicts.jsonl", "gid"),
      "with the items that were not accepted; a finding that no longer exists is left out")
check((B / args2["before"] / f"{K}.page.md").read_text(encoding="utf-8") == good and (B / "before" / f"{K}.claims.jsonl").exists(),
      "and with the page as the first round left it, and the claims as they were before any correction")
batch.save(OUT / f"{K}.fig2-repair.json", {"items_changed": [], "items_kept": [], "items_deleted": ["c002"], "corrections": ["c002 deleted"]})
(OUT / f"{K}.fig2-recheck-verdicts.jsonl").write_text(json.dumps({"id": "c003", "verdict": "supported", "problems": []}) + "\n", encoding="utf-8")
quiet(batch.cmd_reread_join, "p1")
joined = batch.load(OUT / f"{K}.fig-repair.json")
check(joined["items_deleted"] == ["c002"] and joined["items_changed"] == [] and joined["corrections"] == ["Fig. 2b -> Fig. 2c", "c002 deleted"],
      f"the two rounds' lists become one, and an item deleted later is not also listed as changed ({joined['items_changed']}, {joined['items_deleted']})")
check(set(batch._jsonl(OUT / f"{K}.fig-recheck-verdicts.jsonl", "id")) == {"c002", "c003"}, "and so do their verdicts")
quiet(batch.cmd_reread_done, "p1")
check(K not in batch.pending_rereads() and len(batch.pending_rereads()) == 3, "a paper recorded as re-read no longer waits")

print("\n== 6d. a repair round on claims accepted before a rule")
said = io.StringIO()
fake = {"one-2020-running": [], "five-2020-running": [{"row": {"cid": "c001", "claim": CLAIMS[0]["claim"]}, "problems": ["numbers not in the span: 20"],
                                                        "numbers": ["20"], "at": ["five-2020-running#p7"]}],
        "two-2020-running": [{"row": {"cid": "c001", "claim": CLAIMS[0]["claim"]}, "problems": ["x"], "numbers": [], "at": []}],
        "four-2020-running": [{"row": {"cid": "c001", "claim": "x"}, "problems": ["x"], "numbers": [], "at": []}],
        "three-2020-running": [{"row": {"cid": "c001", "claim": "another text than the file's"}, "problems": ["x"], "numbers": [], "at": []}]}
prepared = []
real = claims_mod.stale_claims, claims_mod.cmd_prepare
claims_mod.stale_claims = lambda conn, k, cfg: fake.get(k, [])
claims_mod.cmd_prepare = lambda conn, keys, cfg, keep_out=False: prepared.append((keys, keep_out))
(OUT / "five-2020-running.page.md").write_text("the page as it was first written", encoding="utf-8")
with contextlib.redirect_stdout(said):
    batch.cmd_repair_stale("s1", "num", list(fake))
args = batch.load(T / "kb" / "ingest" / "s1" / "repair-num-args.json")
check([p["citekey"] for p in args["papers"]] == ["five-2020-running"] and batch.load(T / "kb" / "ingest" / "s1" / "repair-num.json") == args["papers"],
      "only a paper with such claims that can be repaired is in the round")
check(args["from"] == "repair" and args["round"] == "num" and {"out", "input", "sources", "assets"} <= set(args["dirs"]) and "checker" not in args,
      "the workflow's args start it at its repair step")
check(all(x in said.getvalue() for x in ("two-2020-running: its page is human-reviewed", "four-2020-running: no claims file", "three-2020-running: its claims file is not what is stored")),
      "the others are named, each with its reason")
flags = [json.loads(x) for x in (OUT / "five-2020-running.num-verdicts.jsonl").read_text(encoding="utf-8").splitlines()]
check(len(flags) == 1 and flags[0]["id"] == "c001" and flags[0]["claim_start"] == " ".join(CLAIMS[0]["claim"].split()[:8]) and "five-2020-running#p7" in flags[0]["note"]
      and "context_pids" in flags[0]["note"], "the round's verdicts hold those claims, what each lacks and where it stands; the flagged c002 is not among them")
check((OUT / "five-2020-running.num-gverdicts.jsonl").read_text(encoding="utf-8") == "" and batch.load(OUT / "five-2020-running.num-page-review.json")["page_problems"] == [],
      "no general finding and no page problem is in the round")
check(prepared == [(["five-2020-running"], True)], "the text is prepared again, and earlier output stays")
page = (OUT / "five-2020-running.page.md").read_text(encoding="utf-8")
kept = list((T / "kb" / "claims" / "archive").glob("repair-num-*/five-2020-running.page.md"))
check("Flagged by the reviewer" not in page and "Running lowered tone responses" in page and len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "the page as it was first written",
      "the page to correct is the published one; the earlier draft is archived")
(OUT / "five-2020-running.num-repair.json").write_text("{}", encoding="utf-8")
with contextlib.redirect_stdout(said):
    batch.cmd_repair_stale("s1", "num", ["five-2020-running"])
check("five-2020-running: this round has been run on it" in said.getvalue(), "a paper the round has been run on is not prepared again")
claims_mod.stale_claims, claims_mod.cmd_prepare = real

print("\n== 6c. corrections carried to the pages that cite the paper")
topic = VAULT / "wiki" / "concepts" / "a1-movement.md"
topic.parent.mkdir(parents=True, exist_ok=True)
TOPIC = f"""---
type: concept
title: Movement in A1
updated: 2026-11-01
sources: [{K}]
---

# Movement in A1

**Summary:** Running lowers responses ([[{K}|Alpha 2020]], Fig. 2b; [[other-2019-x|Other 2019]]).

## Evidence
- Responses fell by 20% ([[{K}|Alpha 2020]], Fig. 2b).
- Another paper's result ([[other-2019-x|Other 2019]]).

> [!warning] Contradiction
> All cells were suppressed ([[{K}|Alpha 2020]]), against [[other-2019-x|Other 2019]].

## Evidence table
<!-- litwik:generated start: findings -->
| [[{K}]] | Responses fell by 20% |
<!-- litwik:generated end -->
"""
topic.write_bytes(TOPIC.replace("\n", "\r\n").encode("utf-8"))  # a page with Windows line ends keeps them
batch.save(B / "reread-changes.json", [{"citekey": K, "corrections": ["Fig. 2b -> Fig. 2c"], "findings": [], "cited_on": ["a1-movement"]}])
quiet(batch.cmd_reread_cites, "p1")
cites = batch.load(B / "cites-args.json")["papers"]
seen = batch.load(B / "cites" / f"{K}.json")["lines"]
check(len(cites) == 1 and [x["page"] for x in seen] == ["a1-movement"] * 3 and not any(x["text"].startswith("|") for x in seen),
      f"the three citing lines outside the generated table are listed ({len(seen)})")
check(seen[0]["text"].startswith("**Summary:**") and TOPIC.split("\n")[seen[0]["line"] - 1] == seen[0]["text"], "with their line numbers")
edits = [{"page": "a1-movement", "line": 13, "old": f"- Responses fell by 20% ([[{K}|Alpha 2020]], Fig. 2b).", "new": f"- Responses fell by 20% ([[{K}|Alpha 2020]], Fig. 2c).", "why": "panel"},
         {"page": "a1-movement", "line": 17, "old": "> All cells were suppressed", "new": "> Most cells were suppressed", "why": "overstated"},
         {"page": "a1-movement", "line": 10, "old": "; [[other-2019-x|Other 2019]]).", "new": ").", "why": "would drop another paper"},
         {"page": "a1-movement", "line": 10, "old": "Running lowers", "new": "Running raises", "why": "not accepted by the checker"},
         {"page": "a1-movement", "line": 22, "old": "| Responses fell by 20% |", "new": "| Responses rose |", "why": "a generated row"}]
batch.save(B / "cites" / f"{K}.edits.json", edits)
batch.save(B / "cites" / f"{K}.checked.json", [{"n": i, "ok": i != 3, "note": ""} for i in range(5)])
said = io.StringIO()
with contextlib.redirect_stdout(said):
    batch.cmd_reread_apply("p1", "2026-11-23", True)
check(topic.read_bytes() == TOPIC.replace("\n", "\r\n").encode("utf-8") and "2 edits to make" in said.getvalue(), "a dry run changes nothing and shows the edits")
said = io.StringIO()
with contextlib.redirect_stdout(said):
    batch.cmd_reread_apply("p1", "2026-11-23", False)
after = topic.read_bytes().decode("utf-8")
check("- Responses fell by 20% ([[one-2020-running|Alpha 2020]], Fig. 2c)." in after and "> Most cells were suppressed" in after and "updated: 2026-11-23" in after,
      "accepted edits are made and the page's date moves")
check("Running lowers" in after and "[[other-2019-x|Other 2019]])." in after.split("## Evidence")[0] and "| [[one-2020-running]] | Responses fell by 20% |" in after,
      "an edit the checker refused, one that drops another paper's link and one inside a generated region are not made")
check(all(x in said.getvalue() for x in ("not accepted", "would drop the link", "stands 0 times")), "each of them is named with its reason")
check("\r\n" in after and after.count("\n") == after.count("\r\n"), "the page keeps its line ends")
check(len(list((T / "kb" / "topics" / "archive").glob("reread-*/a1-movement.md"))) == 1, "the page replaced is archived")

print("\n== 7. zooming into a page")
scratch = T / "kb" / "claims" / "scratch"
check(quiet(batch.cmd_zoom, K, 1, [0, 0, 1, 1], str(VAULT / "raw" / "x.png")) == 1, "an output outside the agents' scratch folder is refused")
check(quiet(batch.cmd_zoom, K, 1, [0.5, 0, 0.2, 1], str(scratch / "x.png")) == 1, "corners out of order are refused")
check(quiet(batch.cmd_zoom, "none-2020-x", 1, [0, 0, 1, 1], str(scratch / "x.png")) == 1, "a paper without a PDF is refused")
if pdfs.poppler("pdftoppm"):
    from PIL import Image
    Image.new("RGB", (600, 800), "white").save(VAULT / "raw" / "papers" / "zoom-2020-x.pdf", "PDF", resolution=100)
    code = quiet(batch.cmd_zoom, "zoom-2020-x", 1, [0, 0, 0.5, 0.5], str(scratch / "zoom-2020-x-a.png"))
    with Image.open(scratch / "zoom-2020-x-a.png") as im:
        check(code == 0 and abs(im.size[0] - 900) <= 4 and abs(im.size[1] - 1200) <= 4, f"a quarter of a 6 x 8 inch page at 300 dpi ({im.size})")
else:
    print("  skip  Poppler's pdftoppm was not found")


print("\n== 8. borderline papers: a second reading before they are ingested")
imports = []
batch.litwik = lambda *a, **k: imports.append(a) or type("R", (), {"returncode": 0, "stdout": "import: 1 decisions", "stderr": ""})()
NAMES = {"B1": "clear-2021-tones", "B2": "unjudged-2021-tones", "B3": "out-2021-tones", "B4": "weak-2021-tones", "B5": "firm-2021-tones",
         "B6": "wanted-2021-tones", "B7": "split-2021-tones"}
D = batch.bdir("t8")
(D / "text").mkdir(exist_ok=True)
(D / "keys.tsv").write_text("".join(f"{k}\t10.8/{w}\tPMC8{w[1]}\n" for w, k in NAMES.items()), encoding="utf-8")
batch.save(D / "meta.json", [{**META, "openalex_candidate": w, "openalex": w, "doi": f"10.8/{w}", "doi_in": f"10.8/{w}", "title": f"Title {w}", "journal": "J",
                              "pmid": "1", "cand_pmid": "1", "cand_pmcid": f"PMC8{w[1]}"} for w in NAMES])
for w in NAMES:
    cand(w, f"10.8/{w}", f"8{w[1]}")
conn.commit()
batch.save(D / "read.json", [{"citekey": k, "in_scope": True, "borderline": w != "B1", "scope_reason": "reason", "tags": [], "species": ["mouse"]}
                             for w, k in NAMES.items()])
(T / "kb" / "runs" / "queue.jsonl").write_text(json.dumps({"op": "add", "openalex": "B6", "when": "2026-11-23"}) + "\n", encoding="utf-8")
said = io.StringIO()
with contextlib.redirect_stdout(said):
    batch.cmd_drafts("t8", str(D / "read.json"), "2026-11-29")
check(batch.keys_in(D) == ["clear-2021-tones", "wanted-2021-tones"], f"a clear paper is drafted, and a borderline one the user queued ({batch.keys_in(D)})")
args8 = batch.load(D / "rejudge-args.json")
check(sorted(args8["papers"]) == sorted(NAMES[w] for w in ("B2", "B3", "B4", "B5", "B7")) and args8["textDir"].endswith("text")
      and "wait for a second reading" in said.getvalue(), "the other borderline ones wait for a second reading, with the workflow's args written")
judged = lambda v, c="medium": {"verdict": v, "first": {"confidence": c, "reason": "first reason"}, "second": {"reason": "second reason"}}  # noqa: E731
batch.save(D / "rejudge-results.json", {"results": [{"citekey": NAMES["B3"], **judged("out")}, {"citekey": NAMES["B4"], **judged("in", "low")},
                                                     {"citekey": NAMES["B5"], **judged("in")}, {"citekey": NAMES["B7"], **judged("split")}]})
said = io.StringIO()
with contextlib.redirect_stdout(said):
    batch.cmd_drafts("t8", str(D / "read.json"), "2026-11-29")
check(batch.keys_in(D) == ["clear-2021-tones", "weak-2021-tones", "firm-2021-tones", "wanted-2021-tones", "split-2021-tones"],
      f"the second reading's majority decides: kept at low confidence or by a split vote, a paper is drafted ({batch.keys_in(D)})")
dec = [json.loads(x) for x in (T / "kb" / "decisions" / "fulltext-t8.jsonl").read_text(encoding="utf-8").splitlines()]
check([(d["openalex"], d["decision"], d["screened_by"]) for d in dec] == [("B3", "exclude", "fulltext")] and "second reason (borderline; two blind judges)" in dec[0]["reason"],
      "one that two judges put out is excluded, with the second judge's reason")
check(batch.held() == set() and (SOURCES / f"{NAMES['B4']}.md").exists(), f"nothing is held for a person ({batch.held()})")
check(batch.load(D / "rejudge-args.json")["papers"] == [NAMES["B2"]], "one the judges gave no verdict on still waits")
(VAULT / "discovery" / "facet-tags.jsonl").write_text("".join(json.dumps({"openalex": w, "facets": facets}) + "\n" for w in NAMES), encoding="utf-8")
for k in NAMES.values():
    (SOURCES / f"{k}.md").unlink(missing_ok=True)
quiet(batch.cmd_select, "t9", 20, ["primary"])
picked = {p["openalex"] for p in batch.load(T / "kb" / "ingest" / "t9" / "selected.json")}
check("B5" in picked, f"select picks the papers whose pages are gone again ({sorted(picked)})")
(T / "kb" / "runs" / "queue.jsonl").write_text(json.dumps({"op": "add", "openalex": "B4", "when": "2026-11-23"}) + "\n", encoding="utf-8")
quiet(batch.cmd_select, "t10", 20, ["primary"])
check(batch.load(T / "kb" / "ingest" / "t10" / "selected.json")[0]["openalex"] == "B4", "unless the human queues one")

print("\n== 9. fetching: the vault's drive has room")
import collections as _c  # noqa: E402
usage = batch.shutil.disk_usage
imports.clear()
batch.shutil.disk_usage = lambda p: _c.namedtuple("U", "total used free")(15e9, 15e9, 79e6)
said = io.StringIO()
with contextlib.redirect_stdout(said):
    code = batch.cmd_fetch("t8")
check(code == 2 and not imports and "0.08 GB free" in said.getvalue(), f"a full drive stops the fetch before anything is fetched ({said.getvalue().strip()[:110]})")
with contextlib.redirect_stdout(io.StringIO()):
    batch.cmd_fetch("t8", force=True)
check(len([a for a in imports if a[0] == "fetch_paper"]) == 7, "--force fetches anyway")
batch.shutil.disk_usage = usage

print("\n== 10. papers indexed ahead of the wiki")
check(batch.reserved(conn) == {}, "a wiki without the table has none")
conn.execute("CREATE TABLE ahead (openalex TEXT PRIMARY KEY, citekey TEXT UNIQUE)")
cand("A1", "10.9/ahead", "91")
conn.execute("INSERT INTO ahead VALUES ('A1', 'ahead-2020-tones')")
conn.execute("INSERT INTO papers (citekey, doi, pmcid, openalex, source_page) VALUES ('ahead-2020-tones', '10.9/ahead', 'PMC91', 'A1', '')")
cand("A2", "10.9/in", "92")
conn.execute("INSERT INTO papers (citekey, doi, pmcid, openalex, source_page) VALUES ('in-2020-tones', '10.9/in', 'PMC92', 'A2', 'wiki/sources/in-2020-tones.md')")
conn.commit()
(VAULT / "discovery" / "facet-tags.jsonl").write_text("".join(json.dumps({"openalex": w, "facets": facets}) + "\n" for w in ("A1", "A2")), encoding="utf-8")
(T / "kb" / "runs" / "queue.jsonl").write_text("", encoding="utf-8")
quiet(batch.cmd_select, "t11", 20, ["primary"])
picked = {p["openalex"] for p in batch.load(T / "kb" / "ingest" / "t11" / "selected.json")}
check("A1" in picked and "A2" not in picked, f"a paper indexed ahead is still picked for ingest; one indexed with its page is not ({sorted(picked)})")
batch.save(batch.bdir("t12") / "meta.json", [{**META, "openalex_candidate": "A1", "doi": "10.9/ahead", "doi_in": "10.9/ahead", "cand_pmcid": "PMC91"},
                                             {**META, "pm_authors": ["Ahead A"], "openalex_candidate": "W1", "doi": "10.1/new", "doi_in": "10.1/new", "cand_pmcid": "PMC1"}])
quiet(batch.cmd_keys, "t12")
names = [x[0] for x in batch.keys_tsv(T / "kb" / "ingest" / "t12")]
check(names[0] == "ahead-2020-tones" and names[1] != "ahead-2020-tones" and "ahead-2020-tones" in batch.taken_keys(),
      f"it keeps its reserved name at ingest, and no other paper is given it ({names})")

print("\n== 11. works out of the wiki's focus")
quiet(batch.cmd_select, "t13", 20, ["primary"])
before = {p["openalex"] for p in batch.load(T / "kb" / "ingest" / "t13" / "selected.json")}
batch.ties.out_of_focus = lambda c: {"A1", "B1"}
quiet(batch.cmd_select, "t14", 20, ["primary"])
picked = {p["openalex"] for p in batch.load(T / "kb" / "ingest" / "t14" / "selected.json")}
check({"A1", "B1"} <= before and picked == before - {"A1", "B1"}, f"select passes over them ({sorted(before - picked)})")
(T / "kb" / "runs" / "queue.jsonl").write_text(json.dumps({"op": "add", "openalex": "B1", "when": "2026-11-29"}) + "\n", encoding="utf-8")
quiet(batch.cmd_select, "t15", 20, ["primary"])
check(batch.load(T / "kb" / "ingest" / "t15" / "selected.json")[0]["openalex"] == "B1", "unless the human queued one")

print("\n== 12. reviews are not read into the wiki")
KINDS = {"K1": ("primary-2022-tones", "primary"), "K2": ("review-2022-tones", "review"), "K3": ("wanted-2022-review", "review"), "K4": ("comment-2022-tones", "commentary")}
D = batch.bdir("t16")
(D / "text").mkdir(exist_ok=True)
(D / "keys.tsv").write_text("".join(f"{k}\t10.16/{w_}\tPMC16{w_[1]}\n" for w_, (k, _) in KINDS.items()), encoding="utf-8")
batch.save(D / "meta.json", [{**META, "openalex_candidate": w_, "openalex": w_, "doi": f"10.16/{w_}", "doi_in": f"10.16/{w_}", "title": f"Title {w_}", "journal": "J",
                              "pmid": "1", "cand_pmid": "1", "cand_pmcid": f"PMC16{w_[1]}"} for w_ in KINDS])
for w_ in KINDS:
    cand(w_, f"10.16/{w_}", f"16{w_[1]}")
conn.commit()
batch.save(D / "read.json", [{"citekey": k, "in_scope": True, "borderline": False, "scope_reason": "reason", "source_kind": kind, "tags": [], "species": ["mouse"]}
                             for k, kind in KINDS.values()])
(T / "kb" / "runs" / "queue.jsonl").write_text(json.dumps({"op": "add", "openalex": "K3", "when": "2026-11-25"}) + "\n", encoding="utf-8")
imports.clear()
quiet(batch.cmd_drafts, "t16", str(D / "read.json"), "2026-11-25")
check(batch.keys_in(D) == ["primary-2022-tones", "wanted-2022-review"] and not (SOURCES / "review-2022-tones.md").exists(),
      f"a review or commentary gets no page, unless the human queued it ({batch.keys_in(D)})")
dec = [json.loads(x) for x in (T / "kb" / "decisions" / "fulltext-t16.jsonl").read_text(encoding="utf-8").splitlines()]
check([(d["openalex"], d["decision"], d["paper_kind"], d["screened_by"]) for d in dec] == [("K2", "include", "review", "fulltext"), ("K4", "include", "commentary", "fulltext")]
      and any(a[:2] == ("discover", "import") for a in imports), "it stays in scope with its kind, so it is listed and searchable, and not picked again")

print("\n== 13. test_select_queues_requested")
from litwik import runs as runs_mod  # noqa: E402
from litwik import usage as usage_mod  # noqa: E402

os.environ["LITWIK_HOME"] = str(T / "home")  # the usage file is the test's own
cand("R1", "10.13/requested", "131", cited=0)  # eligible: not ingested, not a duplicate
conn.commit()
(T / "kb" / "runs" / "queue.jsonl").write_text("", encoding="utf-8")
toml = T / "requested" / "wiki.toml"
toml.parent.mkdir(parents=True, exist_ok=True)
toml.write_text(common.WIKI.config_path.read_text(encoding="utf-8") + "\n[runs]\nqueue_requested = 1\n", encoding="utf-8")
real_wiki = common.WIKI
common.WIKI = dataclasses.replace(real_wiki, config_path=toml)
check(runs_mod.read(common.WIKI)["settings"]["runs"]["queue_requested"] == 1 and runs_mod.queue(common.WIKI)["items"] == [],
      "the wiki asks for one requested paper; its queue is empty")
said = io.StringIO()
with contextlib.redirect_stdout(said):
    batch.cmd_select("t17", 20, ["primary"])
check(runs_mod.queue(common.WIKI)["items"] == [] and "queued from lab requests: 0" in said.getvalue(),
      "with no usage file, nothing is queued from lab requests")
usage_mod.Usage().record(member="ann", wiki=common.WIKI.name, release="r1", via="mcp", tool="search_works",
                         arguments={"query": "running"}, status=200, ms=5,
                         result=[{"id": "R1", "title": "Running and tone responses R1", "stage": "scope"}])
said = io.StringIO()
with contextlib.redirect_stdout(said):
    batch.cmd_select("t18", 20, ["primary"])
chosen = batch.load(T / "kb" / "ingest" / "t18" / "selected.json")
check([item["openalex"] for item in runs_mod.queue(common.WIKI)["items"]] == ["R1"], "the work lab members asked for is queued")
check("queued from lab requests: 1" in said.getvalue(), f"select says how many it queued ({said.getvalue().strip()[:90]})")
check(chosen and chosen[0]["openalex"] == "R1" and chosen[0]["source"] == "queue", "the requested work is selected first")
check("W2" not in {item["openalex"] for item in chosen}, "a paper already in the wiki is still not selected")
common.WIKI = real_wiki


def test_queued_out_of_scope() -> None:
    """A queued paper that its full text put out of scope is not picked again, unless somebody queues it again."""
    cand("Q1", "10.14/out", "141", decision="exclude")
    conn.commit()
    queue_file, states = T / "kb" / "runs" / "queue.jsonl", T / "kb" / "runs" / "queue-state.json"
    kept = states.read_text(encoding="utf-8") if states.exists() else None

    def picks(name: str, *added: str) -> int:
        queue_file.write_text("".join(json.dumps({"op": "add", "openalex": "Q1", "when": when}) + "\n" for when in added), encoding="utf-8")
        quiet(batch.cmd_select, name, 100, ["primary"])
        return sum(p["openalex"] == "Q1" for p in batch.load(T / "kb" / "ingest" / name / "selected.json"))
    batch.save(states, {"Q1": {"state": "excluded", "batch": "1", "when": "2026-12-20T09:00:00-0800", "why": "full text"}})
    first = "2026-12-13T08:00:00-08:00"
    check(picks("t19", first) == 0, "a queued paper that the full-text reader put out of scope is not picked again")
    conn.execute("UPDATE candidates SET decision = 'include' WHERE openalex = 'Q1'")
    conn.commit()
    check(picks("t20", first) == 0, "nor through the rest of the pool")
    check(picks("t21", first, "2026-12-20T10:00:00-08:00") == 1, "queued again later, the same day too, it is")
    queue_file.write_text(json.dumps({"op": "add", "openalex": "Q1", "when": first}) + "\n", encoding="utf-8")
    b = batch.bdir("t22")
    (b / "keys.tsv").write_text("beta-2020-out\t10.14/out\tPMC141\n", encoding="utf-8")
    batch.save(b / "meta.json", [{**META, "openalex_candidate": "Q1", "openalex": "Q1"}])
    batch.save(b / "read.json", {"results": [{"citekey": "beta-2020-out", "in_scope": False, "scope_reason": "fish"}]})
    real, batch.litwik = batch.litwik, lambda *args, **more: subprocess.CompletedProcess(args, 0, "", "")
    try:
        quiet(batch.cmd_drafts, "t22", str(b / "read.json"), "2026-12-28")
    finally:
        batch.litwik = real
    state = batch.load(states)["Q1"]
    check(state["state"] == "excluded" and runs_mod._when(state["when"]) and "T" in state["when"], "drafts notes the exclusion with its time")
    if kept is not None:
        states.write_text(kept, encoding="utf-8")


def test_select_without_answer() -> None:
    """NCBI does not answer: that is a failure, not a wiki with nothing to read, and no paper is marked for it."""
    cand("QUIET", "10.16/quiet", "161")
    conn.commit()
    queue_file, states = T / "kb" / "runs" / "queue.jsonl", T / "kb" / "runs" / "queue-state.json"
    queue_file.write_text(json.dumps({"op": "add", "openalex": "QUIET", "when": "2026-12-20T08:00:00-08:00"}) + "\n", encoding="utf-8")
    real, before = batch.s3_listing, states.read_bytes() if states.exists() else None
    try:
        batch.s3_listing = lambda pmcid: (pmcid, None)
        check(quiet(batch.cmd_select, "t23", 100, ["primary"]) == 1, "no answer for any paper is exit 1")
        check((states.read_bytes() if states.exists() else None) == before, "and the queue's states stay as they are")
        batch.s3_listing = lambda pmcid: (pmcid, {})
        check(quiet(batch.cmd_select, "t24", 100, ["primary"]) == 0, "papers without XML are no failure")
        check(batch.load(states)["QUIET"]["state"] == "no-fulltext", "a queued one is marked")
        batch.s3_listing = lambda pmcid: (pmcid, None if pmcid.endswith("161") else {"xml": True, "pdf": False, "imgs": 0})
        check(quiet(batch.cmd_select, "t25", 100, ["primary"]) == 0, "nor is an answer for some of them")
    finally:
        batch.s3_listing = real


def test_queued_then_merged() -> None:
    """A queued record that was merged into another since stands for that one: its page, its exclusion and its state count."""
    for n in ("1", "2"):
        cand(f"MERGEDP{n}", f"10.15/pre{n}", None)
        cand(f"MERGEDK{n}", f"10.15/kept{n}", f"15{n}")
        conn.execute("UPDATE candidates SET duplicate_of = ? WHERE openalex = ?", (f"MERGEDK{n}", f"MERGEDP{n}"))
    conn.execute("UPDATE candidates SET citekey = 'merged-2020-running' WHERE openalex = 'MERGEDK1'")
    conn.commit()
    page = SOURCES / "merged-2020-running.md"
    page.write_text("---\ntype: source\n---\n", encoding="utf-8")
    queue_file, states = T / "kb" / "runs" / "queue.jsonl", T / "kb" / "runs" / "queue-state.json"
    kept = states.read_text(encoding="utf-8") if states.exists() else None
    batch.save(states, {})

    def picks(name: str, *added: tuple[str, str]) -> list[str]:
        queue_file.write_text("".join(json.dumps({"op": "add", "openalex": oa, "when": when}) + "\n" for oa, when in added), encoding="utf-8")
        quiet(batch.cmd_select, name, 100, ["primary"])
        return [p["openalex"] for p in batch.load(T / "kb" / "ingest" / name / "selected.json") if p["openalex"] in ("MERGEDK1", "MERGEDK2", "MERGEDP1", "MERGEDP2")]
    first = "2026-12-13T08:00:00-08:00"
    both = [("MERGEDP1", first), ("MERGEDP2", first)]
    check(picks("t23", *both) == ["MERGEDK2"], "of two merged records, only the one whose kept record has no page is picked")
    check(batch.load(states).get("MERGEDP2", {}).get("state") == "selected" and "MERGEDK2" not in batch.load(states), "its state stands under the queued id")
    check(picks("t24", *both, ("MERGEDK2", first)) == ["MERGEDK2"], "a work queued under both its records is picked once")
    queue_file.write_text(json.dumps({"op": "add", "openalex": "MERGEDP2", "when": first}) + "\n", encoding="utf-8")
    b = batch.bdir("t25")
    (b / "keys.tsv").write_text("beta-2020-merged\t10.15/kept2\tPMC152\n", encoding="utf-8")
    batch.save(b / "meta.json", [{**META, "openalex_candidate": "MERGEDK2", "openalex": "MERGEDK2"}])
    batch.save(b / "read.json", {"results": [{"citekey": "beta-2020-merged", "in_scope": False, "scope_reason": "fish"}]})
    real, batch.litwik = batch.litwik, lambda *args, **more: subprocess.CompletedProcess(args, 0, "", "")
    try:
        quiet(batch.cmd_drafts, "t25", str(b / "read.json"), "2026-12-28")
    finally:
        batch.litwik = real
    check(batch.load(states)["MERGEDP2"]["state"] == "excluded", "drafts notes the exclusion of the kept record under the queued id")
    check(picks("t26", *both) == [], "and it is not picked again")
    check(picks("t27", *both, ("MERGEDK2", "2099-01-01T00:00:00-08:00")) == ["MERGEDK2"], "unless somebody queues it again")
    page.unlink()
    if kept is not None:
        states.write_text(kept, encoding="utf-8")


def test_checklist_new_wiki() -> None:
    """The checklist page as `litwik new` writes it has no section yet: the batch's goes at its end."""
    key, path = "beta-2020-textonly", VAULT / "wiki" / "pdf-checklist.md"
    (SOURCES / f"{key}.md").write_text(f"---\ntype: source\ncitekey: {key}\ndoi: 10.16/t\npmcid: PMC16\nfigures: none\n---\n", encoding="utf-8")
    kept = path.read_bytes() if path.exists() else None
    new = "---\ntype: meta\n---\n\n# PDF checklist\n\nIngested sources still missing a local PDF or figure images.\n"
    for name in ("t28", "t29"):
        (batch.bdir(name) / "keys-in.txt").write_text(key + "\n", encoding="utf-8")
    path.write_text(new, encoding="utf-8")
    code = quiet(batch.cmd_checklist, "t28", "2026-12-28")
    text = path.read_text(encoding="utf-8")
    check(code == 0 and text.startswith(new + "\n### Batch t28 (added 2026-12-28)\n") and f"| [[{key}]] |" in text, "the section is added at the end")
    path.write_text(text + "\n## Filed from the inbox\n\n- one\n", encoding="utf-8")
    quiet(batch.cmd_checklist, "t29", "2026-12-28")
    text = path.read_text(encoding="utf-8")
    check(text.index("### Batch t28") < text.index("### Batch t29") < text.index("## Filed from the inbox"), "a later one goes before what was filed")
    (SOURCES / f"{key}.md").unlink()
    path.unlink() if kept is None else path.write_bytes(kept)


def test_keys_cut_off() -> None:
    """`batch keys` that is cut off while it writes leaves no keys.tsv: `litwik pages run` takes the file for finished names."""
    b, real = batch.bdir("t30"), Path.open
    batch.save(b / "meta.json", [{**META, "openalex_candidate": "CUT1", "doi": "10.17/cut", "doi_in": "10.17/cut", "cand_pmcid": "PMC17"}])

    def cut(self, mode="r", *args, **more):
        f = real(self, mode, *args, **more)
        if "w" in mode and self.name.startswith("keys.tsv"):
            f.close()
            raise KeyboardInterrupt
        return f
    Path.open = cut
    try:
        quiet(batch.cmd_keys, "t30")
        ended = True
    except KeyboardInterrupt:
        ended = False
    finally:
        Path.open = real
    check(not ended and not (b / "keys.tsv").exists(), "names cut off midway leave no keys.tsv")
    quiet(batch.cmd_keys, "t30")
    check(len(batch.keys_tsv(b)) == 1 and (b / "keys.tsv").read_bytes().endswith(b"PMC17\n"), "and the next run writes them all")


def test_no_year() -> None:
    """A paper whose lookups give no year takes the candidate's; one without any goes through every step."""
    b = batch.bdir("t31")
    (b / "text").mkdir(exist_ok=True)
    picked = {"doi": "", "pmid": None, "pmcid": None, "source": "best", "tier": 1}  # no DOI, no PubMed ID: nothing is looked up
    batch.save(b / "selected.json", [{**picked, "openalex": "Y1", "title": "Dated whiskers", "year": 2019},
                                     {**picked, "openalex": "Y2", "title": "Undated whiskers", "year": None}])
    quiet(batch.cmd_meta, "t31")
    check([m["year"] for m in batch.load(b / "meta.json")] == [2019, None], "meta falls back to the candidate's own year")
    quiet(batch.cmd_keys, "t31")
    keys = [k for k, *_ in batch.keys_tsv(b)]
    for k in keys:
        (b / "text" / f"{k}.txt").write_text("text", encoding="utf-8")
    quiet(batch.cmd_read_args, "t31")
    check([p["year"] for p in batch.load(b / "read-args.json")["papers"]] == [2019, 0], "read-args takes a paper without a year")
    batch.save(b / "read.json", [{"citekey": k, "in_scope": True, "source_kind": "primary", "tags": []} for k in keys])
    quiet(batch.cmd_drafts, "t31", str(b / "read.json"), "2026-12-28")
    check(batch.keys_in(b) == keys and all((SOURCES / f"{k}.md").is_file() for k in keys), "and drafts writes its page")


@contextlib.contextmanager
def small_wiki(rows: list[dict], events: tuple = ()):
    """A wiki with a topic: a knowledge base, a queue and a sources folder of its own, in the year 2026. Yields the
    database and a function that runs select."""
    folder = Path(tempfile.mkdtemp(dir=T))
    kept = common.DB_PATH, batch.RUNS, batch.SOURCES, batch.WORK, batch.time, common.WIKI
    (folder / "scope.json").write_text(json.dumps({"topic": "tones", "rules": "Tones."}), encoding="utf-8")
    common.WIKI = dataclasses.replace(common.WIKI, kb_dir=folder, db_path=folder / "small.sqlite", files={**common.WIKI.files, "scope": folder / "scope.json"})
    common.DB_PATH, batch.RUNS, batch.SOURCES, batch.WORK = folder / "small.sqlite", folder / "runs", folder / "sources", folder / "ingest"
    batch.time = types.SimpleNamespace(strftime=lambda form, *a: "2026" if form == "%Y" else time.strftime(form, *a))
    batch.RUNS.mkdir()
    batch.SOURCES.mkdir()
    (batch.RUNS / "queue.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    db = common.connect()
    db.executescript(build.SCHEMA)
    build.migrate_papers(db)
    db.executescript(common.CANDIDATES_DDL)
    for i, r in enumerate(rows, 1):
        r = {"doi": f"10.1/{r['openalex']}", "pmcid": str(i), "title": "Tones", "type": "article", "decision": "include", "paper_kind": "primary",
             "found_via": "", "cited_by": 0, **r}
        db.execute(f"INSERT INTO candidates ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", list(r.values()))
    db.commit()

    def select(name: str) -> list[dict]:
        quiet(batch.cmd_select, name, 20, ["primary"])
        return batch.load(batch.WORK / name / "selected.json")
    try:
        yield db, select
    finally:
        db.close()
        common.DB_PATH, batch.RUNS, batch.SOURCES, batch.WORK, batch.time, common.WIKI = kept


def event(op: str, oa: str, when: str = "2026-02-01T08:00:00-08:00") -> dict:
    return {"op": op, "openalex": oa, "doi": "", "title": "", "when": when, "note": ""}


# the rows of test_any_wiki.py's order tests, with a merged record, a refused one, one without full text and one in the wiki
ORDER = [{"openalex": "W1", "year": 1995, "cited_by": 3, "score": 0.9, "added": "2026-01-31"},
         {"openalex": "W2", "year": 2005, "cited_by": 500, "score": 0.9, "added": "2026-01-01", "found_via": "cites:W1;refs:W4"},
         {"openalex": "W3", "year": 2026, "score": 0.6, "added": "2026-01-31"},
         {"openalex": "W4", "year": 2010, "added": "2026-01-01", "decision": "exclude"},
         *({"openalex": w, "year": 2026, "score": s, "added": "2026-01-31"} for w, s in (("W99", 0.7), ("W100", 0.7), ("W5", 0.95), ("W6", None))),
         {"openalex": "W7", "year": 2026, "score": 0.1, "cited_by": 1, "added": "2026-01-31"},
         {"openalex": "W8", "year": 2019, "cited_by": 9, "added": "2026-01-01"},
         {"openalex": "W9", "year": 2018, "cited_by": 9, "added": "2026-01-01", "duplicate_of": "W8"},
         {"openalex": "W10", "year": 2017, "cited_by": 90, "added": "2026-01-01"},
         {"openalex": "W11", "year": 2017, "cited_by": 90, "added": "2026-01-01", "pmcid": None},
         {"openalex": "W12", "year": 2017, "cited_by": 90, "added": "2026-01-01", "citekey": "in-2017-tones"},
         {"openalex": "W13", "year": 2017, "cited_by": 90, "added": "2026-01-01", "paper_kind": "review"}]


def test_order_unchanged() -> None:
    """The order as the code gave it before it became a function of its own (commit 65c6dbe)."""
    with small_wiki(ORDER, tuple(event("add", oa) for oa in ("W4", "W9", "W10", "W11", "W12"))) as (_, select):
        (batch.SOURCES / "in-2017-tones.md").write_text("---\ntype: source\n---\n", encoding="utf-8")
        batch.save(batch.RUNS / "queue-state.json", {"W10": {"state": "excluded", "batch": "1", "when": "2026-02-02T08:00:00-08:00", "why": "full text"}})
        got = select("order")
        file = (batch.WORK / "order" / "selected.json").read_bytes()
        states = {oa: s["state"] for oa, s in batch.load(batch.RUNS / "queue-state.json").items()}
    brief = [(p["openalex"], p["source"], p["priority"]) for p in got]
    check(brief == ORDER_WAS, f"the same papers in the same order ({brief})")
    check(hashlib.sha256(file).hexdigest() == ORDER_FILE_WAS, f"and selected.json is the same to the byte ({hashlib.sha256(file).hexdigest()})")
    check(states == {"W10": "excluded", "W11": "no-fulltext", "W4": "selected", "W9": "selected"}, f"and so are the queue's states ({states})")


ORDER_WAS = [("W4", "queue", 0.0), ("W8", "queue", 0.0), ("W7", "new", 0.069), ("W5", "new", 0.0), ("W100", "new", 0.0), ("W99", "new", 0.0),
             ("W3", "new", 0.0), ("W6", "new", 0.0), ("W2", "priority", 4.275), ("W1", "priority", 0.081)]
ORDER_FILE_WAS = "644361b26439c447adeb747ce17e091b9915151e17ec800a4ffb5dd0a910836f"


def test_skip() -> None:
    """A skipped paper is passed over among the new ones and in the backlog, until somebody asks for it."""
    rows = [{"openalex": "S0", "year": 2020, "added": "2026-01-01"}, {"openalex": "S1", "year": 2026, "added": "2026-01-31"}]
    with small_wiki([*rows, {"openalex": "S2", "year": 2019, "added": "2026-01-01"}]) as (db, select):
        check([p["source"] for p in select("before")] == ["new", "priority", "priority"], "a new paper and two of the backlog")
        for oa in ("S1", "S2"):
            runs_mod.queue_skip(common.WIKI, oa)
        check([p["openalex"] for p in select("skipped")] == ["S0"], "the new one and one of the backlog skipped: neither is chosen")
        check([d for d, in db.execute("SELECT decision FROM candidates")] == ["include"] * 3, "both stay in scope")
        runs_mod.queue_add(common.WIKI, "S2")
        got = [(p["openalex"], p["source"]) for p in select("asked")]
        check(got == [("S2", "queue"), ("S0", "priority")], f"requested afterwards, it is chosen first ({got})")


def test_skip_removed() -> None:
    """A paper removed from the wiki keeps its citekey: included again it waits like any other, and can be skipped and requested."""
    rows = [{"openalex": oa, "year": 2020, "added": "2026-01-01", "citekey": f"{oa.lower()}-2020-tones"} for oa in ("R1", "R2", "R3")]
    with small_wiki([*rows[:2], {**rows[2], "decision": "exclude"}]) as (db, select):
        common.WIKI = dataclasses.replace(common.WIKI, root=batch.SOURCES.parent / "vault")
        batch.SOURCES = common.WIKI.root / "wiki" / "sources"
        batch.SOURCES.mkdir(parents=True)
        (batch.SOURCES / "r2-2020-tones.md").write_text("---\ntype: source\n---\n", encoding="utf-8")
        db.execute("INSERT INTO papers (citekey, openalex, source_page) VALUES ('r1-2020-tones', 'R1', '')")  # indexed ahead: not in the wiki
        db.commit()
        check([p["openalex"] for p in select("waiting")] == ["R1"], "the removed paper waits, the one with a page does not")
        runs_mod.queue_skip(common.WIKI, "R1")
        check(select("skipped") == [], "skipped, it is not chosen")
        runs_mod.queue_add(common.WIKI, "R1")
        check([(p["openalex"], p["source"]) for p in select("asked")] == [("R1", "queue")], "requested afterwards, it is chosen")
        db.execute("UPDATE papers SET source_page = 'wiki/sources/r1-2020-tones.md'")
        db.commit()
        for what, call in (("a skip of an indexed paper", lambda: runs_mod.queue_skip(common.WIKI, "R1")),
                           ("a skip of a paper with a page", lambda: runs_mod.queue_skip(common.WIKI, "R2")),
                           ("a request for a removed paper still excluded", lambda: runs_mod.queue_add(common.WIKI, "R3"))):
            try:
                call()
                status = 0
            except runs_mod.RunsError as exc:
                status = exc.status
            check(status == 409, f"refused: {what} ({status})")


def test_skip_merged() -> None:
    """A skip is the work's: it holds when the record is merged into another later, in one step or two."""
    rows = [{"openalex": oa, "year": 2020, "added": "2026-01-01"} for oa in ("P1", "K1", "L1")]
    with small_wiki(rows[:2]) as (db, select):
        runs_mod.queue_skip(common.WIKI, "P1")
        db.execute("UPDATE candidates SET duplicate_of = 'K1' WHERE openalex = 'P1'")
        db.commit()
        got = select("merged")
        check(got == [], f"neither the skipped record nor the one it was merged into: {len(got)} papers")
        runs_mod.queue_add(common.WIKI, "P1")
        check([p["openalex"] for p in select("asked")] == ["K1"], "a request for the work ends the skip")
    with small_wiki(rows, (event("add", "P1"), event("skip", "K1"))) as (db, select):
        db.execute("UPDATE candidates SET duplicate_of = 'K1' WHERE openalex = 'P1'")
        db.commit()
        check([p["openalex"] for p in select("later")] == ["L1"], "the kept record skipped after its merged one was requested: the skip is the last word")
        db.execute("UPDATE candidates SET duplicate_of = 'L1' WHERE openalex = 'K1'")
        db.commit()
        check(select("twice") == [], "and it holds when that one is merged further")


def test_order_reads_only() -> None:
    """The order can be asked of a wiki that has no database, or one from before the newer columns, and changes nothing."""
    with small_wiki([{"openalex": "O1", "year": 2020}]) as (db, _):
        db.execute("DROP TRIGGER IF EXISTS candidates_added")
        db.execute("DROP INDEX IF EXISTS candidates_duplicate_of")
        for col in ("duplicate_of", "added"):
            db.execute(f"ALTER TABLE candidates DROP COLUMN {col}")
        db.execute("DROP TABLE papers")
        db.commit()
        before = common.DB_PATH.read_bytes()
        check([r["openalex"] for r in batch.reading_order(["primary"]).papers] == ["O1"] and common.DB_PATH.read_bytes() == before,
              "columns and a table that are missing read as empty, and are not added")
        common.DB_PATH = common.DB_PATH.with_name("none.sqlite")
        check(batch.reading_order(["primary"]).papers == [] and not common.DB_PATH.exists(), "no database: an empty order, and none is made")


print("\n== 14. test_queued_out_of_scope")
test_queued_out_of_scope()
print("\n== 15. test_queued_then_merged")
test_queued_then_merged()
print("\n== 16. test_checklist_new_wiki")
test_checklist_new_wiki()
print("\n== 17. test_keys_cut_off")
test_keys_cut_off()
print("\n== 18. test_no_year")
test_no_year()
print("\n== 19. test_select_without_answer")
test_select_without_answer()
print("\n== 20. test_order_unchanged")
test_order_unchanged()
print("\n== 21. test_skip")
test_skip()
test_skip_removed()
print("\n== 22. test_skip_merged")
test_skip_merged()
print("\n== 23. test_order_reads_only")
test_order_reads_only()

conn.close()
failed = [m for ok_, m in RESULTS if not ok_]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)
