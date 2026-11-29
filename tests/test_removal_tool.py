"""Tests for taking an ingested paper out of the wiki (removal.py), and for fetching it again when it comes back.

Run:  litwik's Python:  python tests/test_removal_tool.py

Everything happens in one small wiki and knowledge base built in a temp folder, with no network and no model: the
paper's index rows are built from a small JATS file without embeddings (made-up vectors stand in for them). No real wiki
or database is read or written. What `discover import` and `status` say at each step of a removal is also tested in
test_removal.py, where the removal is played by hand. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_removal_tool_test_")).resolve()
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
ROOT, KB = T / "vault", T / "kb"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_HOME": str(T / "home"), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


WIKI = ROOT / "wiki"
for sub in ("raw/papers", "raw/inbox", "raw/notes", "raw/assets/gone-2021-rebound", "wiki/sources", "wiki/concepts", "wiki/circuits", "wiki/methods",
            "wiki/debates", "wiki/hubs", "config", "discovery"):
    (ROOT / sub).mkdir(parents=True)
KB.mkdir()
(ROOT / "wiki.toml").write_text(f'name = "rt"\ntitle = "Removal tool test"\n[kb]\ndir = "{KB.as_posix()}"\n', encoding="utf-8")

# GONE is taken out; GONER is another paper whose citekey begins with GONE's; KEEP and THIRD stay
GONE, GONER, KEEP, THIRD = "gone-2021-rebound", "gone-2021-rebound-model", "keep-2020-tones", "third-2022-null"
DOI = {GONE: "10.6000/gone", GONER: "10.6000/goner", KEEP: "10.6000/keep", THIRD: "10.6000/third"}
OPENALEX = {GONE: "W2", GONER: "W4", KEEP: "W1", THIRD: "W3"}
PMCID = {GONE: "PMC2", GONER: "PMC4", KEEP: "PMC1", THIRD: "PMC3"}
SAID = {GONE: "Running lowered tone responses of mouse A1 neurons and a rebound followed each bout.",
        GONER: "The model rebounds after each running bout in simulated A1 networks.",
        KEEP: "Running lowered tone responses of mouse A1 neurons across the whole bout.",
        THIRD: "Running left tone responses of deep mouse A1 neurons unchanged in every session."}


def jats(key: str, cites: tuple[str, ...], said: str = "") -> bytes:
    refs = "".join(f'<ref id="R{i}"><element-citation><article-title>{c}</article-title><pub-id pub-id-type="doi">{DOI[c]}</pub-id></element-citation></ref>'
                   for i, c in enumerate(cites, 1))
    xref = "".join(f'<xref ref-type="bibr" rid="R{i}">{i}</xref>' for i in range(1, len(cites) + 1))
    return (f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta><article-id pub-id-type="doi">{DOI[key]}</article-id>'
            f"<title-group><article-title>The {key} paper</article-title></title-group><abstract><p>An abstract of {key}.</p></abstract></article-meta></front>"
            f"<body><sec><title>Results</title><p>{said or SAID[key]} {xref}</p><p>Pupil size was not measured in this study of {key}.</p></sec>"
            f'<fig id="F1"><label>Figure 1</label><caption><p>Tone responses of {key}.</p></caption><graphic xlink:href="fig-{key}.jpg"/></fig></body>'
            f"<back><ref-list>{refs}</ref-list></back></article>").encode()


CITES = {GONE: (KEEP,), GONER: (GONE,), KEEP: (GONE, THIRD), THIRD: (GONE, KEEP)}
for key, cites in CITES.items():
    (ROOT / "raw" / "papers" / f"{key}.xml").write_bytes(jats(key, cites))
(ROOT / "raw" / "papers" / f"{GONE}.pdf").write_bytes(b"%PDF-1.4 the removed paper's file\n%%EOF\n")
(ROOT / "raw" / "assets" / GONE / f"{GONE}-fig1.jpg").write_bytes(b"the figure as it was filed")
(ROOT / "raw" / "notes" / "Lab-meeting.md").write_text(f"The human's own note links [[{GONE}]].\n", encoding="utf-8")


def page(path: str, fm: dict, body: str, nl: str = "\r\n") -> Path:
    text = "\n".join(["---", *[f"{k}: {v}" for k, v in fm.items()], "---", "", body.strip("\n"), ""])
    out = WIKI / path
    out.write_bytes(text.replace("\n", nl).encode("utf-8"))
    return out


def source(key: str, authors: str, body: str = "", **more) -> Path:
    return page(f"sources/{key}.md", {
        "type": "source", "title": f"The {key} paper", "created": "2026-11-01", "updated": "2026-11-01",
        "tags": "[state/locomotion, area/a1, species/mouse]", "citekey": key, "authors": authors, "year": key.split("-")[1], "journal": "Test Journal",
        "doi": DOI[key], "pmid": "null", "pmcid": PMCID[key], "openalex": OPENALEX[key], "source_kind": "primary", "species": "[mouse]", "areas": "[A1]",
        "state_variables": "[locomotion]", "methods": "[ephys]", "raw": f"raw/papers/{key}.xml", "evidence_basis": "full-text", "figures": "none",
        "human_reviewed": "false"} | more, f"# The {key} paper\n\n{body}")


source(GONE, "[Gone AB, Other C, More D]", "**One-line takeaway:** a rebound.\n\n## Connections\n- Supports: [[keep-2020-tones]]\n- Concepts: [[tone-suppression]]")
source(GONER, "[Model E, Gone AB, More D]", "A model.\n\n## Connections\n- Concepts: [[tone-suppression]]")
source(KEEP, "[Keep A, Other B, Third C]", "Tones.\n\n## Connections\n- Concepts: [[tone-suppression]]", human_reviewed="false")
source(THIRD, "[Third A, Other B, More C]", "No change.\n\n## Flagged by the reviewer\n<!-- litwik:generated start: flagged -->\nOne claim.\n<!-- litwik:generated end -->\n\n"
       f"## Connections\n- Supports / extends: [[{KEEP}]]\n- Conflicts with: [[{GONE}]] (rebound)\n- Concepts: [[tone-suppression]]")
TONES_BODY = f"""
# Tone suppression

**Summary:** Running lowers tone responses in mouse A1 ([[{KEEP}|Keep 2020]]; [[{GONE}|Gone 2021]]), with a rebound afterwards.

## Definition / scope

Running and tone responses.

## Evidence

### Running suppresses tones

Running lowers A1 responses ([[{KEEP}|Keep 2020]], Fig. 1a; [[{GONE}|Gone 2021]], Fig. 2c). Only one study shows a rebound ([[{GONE}|Gone 2021]]). Deep neurons did not change ([[{THIRD}|Third 2022]]).

- Gone 2021 did not measure pupil; Gone's mice were not trained.
- A model rebounds too ([[{GONER}|Model 2021]]).
- In one study a rebound followed each bout ([[{GONE}|Gone 2021]], Fig. 4). It also grew with speed (Fig. 5). Deep neurons had none ([[{THIRD}|Third 2022]]).

| Paper | Direction |
|---|---|
| [[{KEEP}\\|Keep 2020]] | down |
| [[{GONE}\\|Gone 2021]] | down, then up |

### The rebound

After running, responses overshoot ([[{GONE}|Gone 2021]], Fig. 3).

![[{GONE}-fig1.jpg]]

### Layers

Deep layers differ ([[{THIRD}|Third 2022]]).

## Evidence table
<!-- litwik:generated start: findings -->
<!-- litwik:generated end -->

## Contradictions and open questions

> [!warning] Contradiction
> Keep and Third differ ([[{KEEP}|Keep 2020]]; [[{THIRD}|Third 2022]]).

> [!warning] Contradiction
> The rebound is absent in deep neurons ([[{GONE}|Gone 2021]]; [[{THIRD}|Third 2022]]).

> [!question] Open question
> Does the layer matter ([[{THIRD}|Third 2022]])?

> [!question] Open question
> How long does the rebound last ([[{GONE}|Gone 2021]])?

> [!note] Confound
> Arousal was not measured.

## Related

- [[test-circuit]]
"""
TONES = page("concepts/tone-suppression.md", {
    "type": "concept", "title": "Tone suppression", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[state/locomotion, area/a1, status/stub]",
    "sources": f"[{KEEP}, {GONE}, {THIRD}, {GONER}]", "topic_tags": "[state/locomotion, area/a1]", "parent": "test-circuit"}, TONES_BODY)
CIRCUIT = page("circuits/test-circuit.md", {
    "type": "circuit", "title": "Test circuit", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[area/a1]",
    "sources": f"[{GONE}, {KEEP}]", "topic_tags": "[area/a1]"}, f"""
# Test circuit

**Summary:** A1 and running ([[{KEEP}|Keep 2020]]).

## Evidence

Running lowers responses ([[{KEEP}|Keep 2020]]; [[{GONE}|Gone 2021]]).

## Evidence table
<!-- litwik:generated start: findings -->
<!-- litwik:generated end -->

## Related

- [[tone-suppression]]
""", nl="\n")  # a page with LF line endings among pages with CRLF
METHOD = page("methods/test-method.md", {  # its evidence table holds the paper; its text does not cite it
    "type": "method", "title": "Test method", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[method/ephys]", "sources": f"[{KEEP}]",
    "topic_tags": "[method/ephys]"}, f"""
# Test method

**Summary:** Recording while running ([[{KEEP}|Keep 2020]]).

## Evidence table
<!-- litwik:generated start: findings -->
<!-- litwik:generated end -->

## Related

- [[test-circuit]]
""", nl="\n")
DEBATE = page("debates/debate-rebound.md", {  # lists the paper in `sources` alone
    "type": "debate", "title": "Is there a rebound", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[status/contested]",
    "sources": f"[{KEEP}, {GONE}]", "topic_tags": "[state/arousal]"}, f"""
# Is there a rebound

**Current verdict:** insufficient evidence. One study shows none ([[{KEEP}|Keep 2020]]).

## Related

- [[tone-suppression]]
""")
page("hubs/hub-locomotion.md", {"type": "hub", "title": "Locomotion", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]", "hub_tags": "[state/locomotion]"},
     "# Locomotion\n\n**Scope:** Running.\n\n## Topic pages\n<!-- litwik:generated start: topics -->\n<!-- litwik:generated end -->\n## Papers\n"
     "<!-- litwik:generated start: papers -->\n<!-- litwik:generated end -->", nl="\n")
page("hubs/hub-other.md", {"type": "hub", "title": "Other", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]", "hub_tags": "[area/a1, method/ephys, state/arousal]"},
     "# Other\n\n**Scope:** The rest.")
OVERVIEW = page("overview.md", {"type": "overview", "title": "Overview", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]", "sources": f"[{GONE}, {KEEP}]"},
                f"# Overview\n\nRunning lowers tone responses ([[{KEEP}|Keep 2020]]; [[{GONE}|Gone 2021]]).\n\nSee [[tone-suppression]], [[debate-rebound]], "
                "[[test-method]], [[pdf-checklist]], [[reading-queue]].")
page("reading-queue.md", {"type": "meta", "title": "Reading queue", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]"},
     "# Reading queue\n\n- [ ] Follows up Gone 2021.")  # names it without a link: nothing breaks
CHECKLIST = page("pdf-checklist.md", {"type": "meta", "title": "PDF checklist", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]"}, f"""
# PDF checklist

## Still needed (3)

| Citekey | What's filed | What's missing | Publisher (DOI) | Free copy |
|---|---|---|---|---|
| [[{KEEP}]] | XML | PDF (figures) | doi | PMC |

### Batch 1 (added 2026-11-01)

| Citekey | What's filed | What's missing | Publisher (DOI) | Free copy |
|---|---|---|---|---|
| [[{THIRD}]] | XML | PDF (figures) | doi | PMC |
| [[{GONE}]] | XML | PDF (figures) | doi | PMC |

## Filed from the inbox

- [[{GONE}]] (2026-11-01): `{GONE}.pdf` filed.
- [[{GONER}]] (2026-11-01): `{GONER}.pdf` filed.
""")
(ROOT / "index.md").write_bytes(f"# Index\r\n\r\nStats (2026-11-01): old.\r\n\r\n## Overview\r\n- [[overview]]: start\r\n\r\n## Concepts\r\n\r\n## Circuits\r\n"
                                "- [[test-circuit]]: written by hand, from Keep and Gone\r\n".encode())
(ROOT / "config" / "gold.jsonl").write_text(json.dumps({"q": "Is there a rebound?", "citekey": GONE, "must": "rebound"}) + "\n"
                                            + json.dumps({"q": "Do tones fall?", "citekey": KEEP, "must": "lowered"}) + "\n", encoding="utf-8")
(ROOT / "log.md").write_text(f"## [2026-11-01] ingest | Gone 2021\n- Created: [[{GONE}]]\n", encoding="utf-8")

import numpy as np  # noqa: E402

from litwik import build, claims, common, config, discover, findings, lint, removal, status, topics, vectors, wikiindex  # noqa: E402

assert common.VAULT == ROOT and common.DB_PATH.is_relative_to(T) and removal.WORK == KB / "removal", (common.VAULT, common.DB_PATH)
W = config.load(config.find(str(ROOT)))
index_for_real = wikiindex.index
wikiindex.index = lambda pages=None, **how: index_for_real(pages=pages, embed=False)  # no model
# citekey, gid, statement, evidence
GF = [(GONE, "G1", "Running lowers tone responses in mouse A1."), (GONE, "G2", "Responses rebound after running in mouse A1."),
      (GONE, "G3", "A finding that did not pass."), (GONER, "G1", "Simulated A1 networks rebound after running."),
      (KEEP, "G1", "Running lowers tone responses in mouse A1 throughout."), (THIRD, "G1", "Deep A1 neurons do not change with running.")]


def quiet(fn, *args, **how):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **how)


def fake_vectors(conn) -> None:
    """Made-up embeddings for the passages that have none (the model is never loaded)."""
    missing = [i for (i,) in conn.execute("SELECT p.id FROM passages p LEFT JOIN passage_codes c ON c.id = p.id WHERE c.id IS NULL")]
    if missing:
        vectors.put(conn, "passage", missing, np.ones((len(missing), common.EMBED_DIM)))
    conn.commit()


quiet(build.build, list(DOI), embed=False)
conn = common.connect()
claims.migrate(conn)
findings.migrate(conn)
topics.migrate(conn)
fake_vectors(conn)
for key, gid, statement in GF:
    bad = statement == "A finding that did not pass."
    conn.execute("INSERT INTO general_findings (citekey, gid, statement, species, area, layer, cell_type, state_variable, direction, figure, other_states, evidence, "
                 "interpretations, check_note, verified_evidence, verified_support, model) VALUES (?, ?, ?, 'mouse', 'A1', '', '', 'locomotion', 'decrease', 'Fig. 1', "
                 "'pupil not measured', 'c001', '', '', 1, ?, 'test')", (key, gid, statement, 0 if bad else 1))
for key in DOI:
    conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, figure, direction, state_variable, verified_span, verified_support, support_verdict, version, "
                 "context_pids, gid, role) VALUES (?, 'c001', 'finding', ?, ?, ?, '', 'decrease', 'locomotion', 1, 1, 'supported', 'published', '', 'G1', 'main')",
                 (key, SAID[key], SAID[key], f"{key}#p1"))
conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, direction, verified_span, verified_support, support_verdict, version) VALUES "
             "(?, 'c002', 'method', 'Pupil was not measured.', 'Pupil size was not measured in this study of gone-2021-rebound.', ?, '', 1, 0, 'partly', 'published')",
             (GONE, f"{GONE}#p2"))
one, two = (conn.execute("SELECT id FROM claims WHERE citekey = ? AND cid = 'c001'", (k,)).fetchone()[0] for k in (GONE, KEEP))
conn.execute("INSERT INTO claim_relations VALUES (?, ?, 'supports', 0.9, 'e', 's', '2026-11-01')", (one, two))
LINKS = [(KEEP, "G1", GONE, "G1", "replicates"), (GONE, "G2", THIRD, "G1", "conflicts"), (KEEP, "G1", THIRD, "G1", "qualifies"), (GONE, "G1", GONER, "G1", "extends")]
for a, ga, b, gb, how in LINKS:
    conn.execute("INSERT INTO finding_links (citekey_a, gid_a, citekey_b, gid_b, relation, confidence, note, evidence_a, evidence_b, model, created) VALUES "
                 "(?, ?, ?, ?, ?, 0.83, 'a note', 'c001', 'c001', 'test', '2026-11-01 10:00')", (a, ga, b, gb, how))
MEMBERS = [("tone-suppression", GONE, "G1"), ("tone-suppression", GONE, "G2"), ("tone-suppression", KEEP, "G1"), ("tone-suppression", THIRD, "G1"),
           ("test-circuit", GONE, "G1"), ("test-circuit", KEEP, "G1"), ("test-method", GONE, "G1")]
conn.executemany("INSERT INTO topic_members VALUES (?, ?, ?, 'why it is here', '2026-11-01 10:00')", MEMBERS)
conn.executescript(common.CANDIDATES_DDL)
for key in DOI:
    conn.execute("INSERT INTO candidates (openalex, doi, pmcid, title, year, type, paper_kind, cited_by, status, decision, citekey, screened_by, reason) VALUES "
                 "(?, ?, ?, ?, ?, 'article', 'primary', 10, 'screened', 'include', ?, 'corpus', 'already ingested')",
                 (OPENALEX[key], DOI[key], PMCID[key], key, int(key.split("-")[1]), key))
conn.commit()
for key in DOI:
    claims.recheck(conn, key)  # (as a build leaves them)
# a claim verified under earlier rules: checked again today, it would fail (its number is not in its span), and so would the general finding on it
conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, figure, direction, state_variable, verified_span, verified_support, support_verdict, version, "
             "context_pids, gid, role, span_note) VALUES (?, 'c003', 'finding', 'Responses rebounded by 42 percent.', ?, ?, '', 'increase', 'locomotion', 1, 1, 'supported', "
             "'published', '', 'G2', 'main', '')", (GONE, SAID[GONE], f"{GONE}#p1"))
conn.execute("UPDATE general_findings SET evidence = 'c003' WHERE citekey = ? AND gid = 'G2'", (GONE,))
conn.commit()
quiet(topics.cmd_compile, conn, [])
quiet(topics.cmd_index, conn)
LF_PAGES = (CIRCUIT, METHOD, WIKI / "hubs" / "hub-locomotion.md")
for path in (TONES, DEBATE, OVERVIEW, WIKI / "hubs" / "hub-other.md", ROOT / "index.md", *LF_PAGES):  # (written with this machine's line endings just now)
    data = path.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(data if path in LF_PAGES else data.replace(b"\n", b"\r\n"))
quiet(wikiindex.index)
conn.close()
quiet(status.sync, W)
# an earlier integration's output of two of the pages, already published
OUT = KB / "topics" / "out"
OUT.mkdir(parents=True)
for path in (TONES, METHOD):
    (OUT / path.name).write_bytes(path.read_bytes())
    (OUT / f"{path.stem}.members.jsonl").write_text("{}\n", encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------ what there is
def files(root: Path = ROOT) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def rows(*tables: str) -> dict[str, list[tuple]]:
    c = common.connect()
    out = {t: sorted((tuple(r) for r in c.execute(f"SELECT * FROM {t}")), key=repr) for t in tables}
    c.close()
    return out


CONTENT = ("topic_members", "finding_links", "claims", "general_findings", "claim_relations", "candidates")


def text_rows() -> dict[str, list[tuple]]:
    """The index rows as they read: without row ids and build times, which a rebuild gives anew."""
    c = common.connect()
    out = {"papers": sorted(tuple(r) for r in c.execute("SELECT citekey, title, cite, doi, version, parsed_file FROM papers")),
           "passages": sorted(tuple(r) for r in c.execute("SELECT pid, citekey, kind, section, label, text, image, ord FROM passages")),
           "refs": sorted(tuple(map(str, r)) for r in c.execute("SELECT * FROM refs")),
           "passage_refs": sorted(tuple(r) for r in c.execute("SELECT * FROM passage_refs")),
           "passage_figs": sorted(tuple(r) for r in c.execute("SELECT * FROM passage_figs")),
           "vectors": [(c.execute("SELECT count(*) FROM passage_codes").fetchone()[0], c.execute("SELECT count(*) FROM passages").fetchone()[0])],
           "found": sorted(r[0] for r in c.execute("SELECT p.pid FROM passages_fts f JOIN passages p ON p.id = f.rowid WHERE passages_fts MATCH 'rebound'"))}
    c.close()
    return out


def n(sql: str, *args) -> int:
    c = common.connect()
    got = c.execute(sql, args).fetchone()[0]
    c.close()
    return got


def sql(*statements: str) -> None:
    c = common.connect()
    for s in statements:
        c.execute(s)
    c.commit()
    c.close()


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = removal.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue()


def apply(stop_after: str = "", force: bool = False) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = removal.cmd_apply(GONE, REASON, stop_after=stop_after, force=force)
    return code, out.getvalue()


HOME = KB / "removal" / GONE
FOUR = ("test-circuit", "tone-suppression", "overview", THIRD)  # the pages that cite GONE, in the plan's order
REASON = "a rebound in a model animal, out of scope"


def progress() -> dict:
    return json.loads(sorted(HOME.glob("*/progress.json"))[-1].read_text(encoding="utf-8"))


def tones_without(text: str) -> str:
    """The page as a careful editor leaves it: the paper's own sentences, rows, callouts and heading go; a sentence that
    others support keeps them."""
    for old, new in ((f"([[{KEEP}|Keep 2020]]; [[{GONE}|Gone 2021]]), with a rebound afterwards.", f"([[{KEEP}|Keep 2020]])."),
                     (f"; [[{GONE}|Gone 2021]], Fig. 2c)", ")"), (f" Only one study shows a rebound ([[{GONE}|Gone 2021]]).", ""),
                     ("- Gone 2021 did not measure pupil; Gone's mice were not trained.\n", ""),
                     (f"- In one study a rebound followed each bout ([[{GONE}|Gone 2021]], Fig. 4). It also grew with speed (Fig. 5). Deep", "- Deep"), (f"| [[{GONE}\\|Gone 2021]] | down, then up |\n", ""),
                     (f"### The rebound\n\nAfter running, responses overshoot ([[{GONE}|Gone 2021]], Fig. 3).\n\n![[{GONE}-fig1.jpg]]\n\n", ""),
                     (f"> [!warning] Contradiction\n> The rebound is absent in deep neurons ([[{GONE}|Gone 2021]]; [[{THIRD}|Third 2022]]).\n\n", ""),
                     (f"> [!question] Open question\n> How long does the rebound last ([[{GONE}|Gone 2021]])?\n\n", ""),
                     (f"sources: [{KEEP}, {GONE}, {THIRD}, {GONER}]", f"sources: [{KEEP}, {THIRD}, {GONER}]")):
        assert old in text, old
        text = text.replace(old, new)
    return text


def lf(path: Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def approve(*pages: str) -> None:
    """The blind checker's approval of each edited page as it stands: a verdict that is not older than its page."""
    for name in pages:
        review, edited = HOME / "review" / f"{name}.json", HOME / "out" / f"{name}.md"
        review.write_text(json.dumps({"approve": True, "problems": []}), encoding="utf-8")
        at = max(review.stat().st_mtime_ns, edited.stat().st_mtime_ns)
        os.utime(review, ns=(at, at))


def edit_all(approved: bool = True) -> None:
    """Every edited page as the workflow would leave it: written by its editors (LF line endings, as an agent's Write tool
    makes them) and approved by its blind checkers, unless the test is about pages that no checker has seen."""
    out = HOME / "out"
    (out / "tone-suppression.md").write_bytes(tones_without(lf(TONES)).encode())
    (out / "test-circuit.md").write_bytes(lf(CIRCUIT).replace(f"; [[{GONE}|Gone 2021]])", ")").replace(f"[{GONE}, {KEEP}]", f"[{KEEP}]").encode())
    (out / "overview.md").write_bytes(lf(OVERVIEW).replace(f"; [[{GONE}|Gone 2021]])", ")").replace(f"[{GONE}, {KEEP}]", f"[{KEEP}]").encode())
    (out / f"{THIRD}.md").write_bytes(lf(WIKI / "sources" / f"{THIRD}.md").replace(f"- Conflicts with: [[{GONE}]] (rebound)\n", "").encode())
    for name in FOUR:
        (HOME / "review" / f"{name}.json").unlink(missing_ok=True)
    if approved:
        approve(*FOUR)


START, START_ROWS, START_TEXT = files(), rows(*CONTENT), text_rows()
RAW = {k: v for k, v in START.items() if k.startswith("raw/")}

print("\n== 1. The plan: what rests on the paper, read only")
db_before = common.DB_PATH.read_bytes()
code, out = run("plan", GONE, "--reason", REASON)
plan = json.loads((HOME / "plan.json").read_text(encoding="utf-8"))
kb_new = {k.split("/")[0] for k in files(KB) if k not in {"rt.sqlite"} and not k.startswith("topics/")}
check(code == 0 and files() == START and common.DB_PATH.read_bytes() == db_before and kb_new <= {"removal", "status"},
      f"plan writes under <kb dir>/removal and nowhere else ({kb_new})")
entries = {e["page"]: e for e in plan["pages"]}
check([e["page"] for e in plan["pages"]] == ["test-circuit", "tone-suppression", "overview", THIRD], f"the pages to edit: topic pages, then the others ({list(entries)})")
tones = entries["tone-suppression"]["mentions"]
check([(m["kind"], m["how"]) for m in tones] == [("sentence", ["link"]), ("sentence", ["link"]), ("sentence", ["link"]), ("sentence", ["name"]), ("sentence", ["link"]), ("row", ["link"]),
                                                ("sentence", ["link"]), ("sentence", ["figure"]), ("callout", ["link"]), ("callout", ["link"])],
      f"each sentence, table row, figure and callout that cites or names it, outside generated regions ({[(m['kind'], m['how']) for m in tones]})")
check(tones[1]["text"] == f"Running lowers A1 responses ([[{KEEP}|Keep 2020]], Fig. 1a; [[{GONE}|Gone 2021]], Fig. 2c)." and tones[1]["others"] == [KEEP]
      and tones[1]["section"] == "Evidence > Running suppresses tones" and tones[2]["others"] == [], "a sentence is given whole, with its section and the other papers it cites")
check(lf(TONES).split("\n")[tones[5]["line"] - 1].startswith(f"| [[{GONE}"), "and with its line in the file")
check([b["text"] for b in entries["tone-suppression"]["beside"]] == ["It also grew with speed (Fig. 5)."], "a sentence that cites nobody and stands beside one that cites it is pointed out")
check([c["what"] for c in entries["tone-suppression"]["callouts"]] == ["Contradiction callout", "open question"], "the callouts that cite it are listed")
check(not any(GONER in m["text"] and GONE + "|" not in m["text"] for m in tones), "a paper whose citekey begins with its citekey is another paper")
naming = plan["paper"]["naming"]
finder = removal.Finder(GONE, set(DOI), naming)
check(naming["aliases"] == ["Gone 2021", "Gone et al. 2021"] and all(finder.hits(x) == {"name"} for x in ("As Gone and colleagues (2021) say", "Gone et al., 2021", "(Gone  2021)"))
      and not any(finder.hits(x) for x in ("Gone & Mooney 2021", "Gone 2020", "Gone 20211", "Begone 2021")),
      f"its name is what its links are shown as, its short citation, and its first author with the year ({naming['aliases']})")
two = removal.names_of(GONE, {k: (WIKI / "sources" / f"{k}.md").read_text(encoding="utf-8").replace("[Gone AB, Other C, More D]", "[Gone AB, Other C]") for k in DOI})
check(removal.Finder(GONE, set(DOI), two).hits("Gone & Other (2021)") == {"name"} and not removal.Finder(GONE, set(DOI), two).hits("Gone & More 2021"), "a paper of two authors is named by both")
double = {k: (WIKI / "sources" / f"{k}.md").read_text(encoding="utf-8") for k in DOI} | {"x": f"[[{GONE}|Gone 2021]] and [[{GONER}|Gone 2021]]"}
double[GONER] = double[GONER].replace("[Model E, Gone AB, More D]", "[Gone AB, Model E, More D]")
shared = removal.names_of(GONE, double)
check(shared["aliases"] == [] and shared["pattern"] == "" and shared["surname"] != "", "a name that another paper of the wiki goes by too is not taken for it")
check(any("Gone's mice" in m["text"] for m in entries["tone-suppression"]["by_surname"]), "a sentence with the surname and no year is pointed out")
check([e["page"] for e in plan["sources_only"]] == ["debate-rebound"] and plan["tables"] == ["test-circuit", "test-method", "tone-suppression"],
      "pages that list it in `sources` alone, and the evidence tables that hold it")
check(plan["generated"]["hub-locomotion"] == ["papers"] and [x["page"] for x in plan["named"]] == ["reading-queue"],
      f"generated lists, and pages that name it without a link ({plan['named']})")
check({k: plan["rows"][k] for k in ("topic_members", "finding_links", "claims", "general_findings", "claim_relations", "papers", "passages", "refs", "refs_to_it", "embeddings")}
      == {"topic_members": 4, "finding_links": 3, "claims": 3, "general_findings": 3, "claim_relations": 1, "papers": 1, "passages": 4, "refs": 1, "refs_to_it": 3, "embeddings": 4},
      f"the row counts ({plan['rows']})")
check(len(plan["checklist"]["rows"]) == 1 and GONE in plan["checklist"]["rows"][0] and len(plan["checklist"]["lines"]) == 1, "its PDF-checklist row, and the line that links to it")
args = json.loads((HOME / "args.json").read_text(encoding="utf-8"))
check([(p["page"], p["kind"], p["edited"]) for p in args["pages"]] == [(e["page"], e["kind"], False) for e in plan["pages"]] and args["root"] == str(HOME)
      and "-m litwik.removal --wiki" in args["command"] and args["reason"] == REASON and json.loads(out.split("args.json:\n")[1].split("\nNext")[0]) == args,
      "the workflow's args, written and printed")
given = json.loads((HOME / "in" / "tone-suppression.json").read_text(encoding="utf-8"))
check([f["gid"] for f in given["its_findings_on_this_page"]] == ["G1", "G2"] and given["generated_regions"][0]["name"] == "findings"
      and (HOME / "in" / "tone-suppression.md").read_bytes() == TONES.read_bytes(), "each page's input: a copy of the page, its mentions, the paper's findings on it")
check("4 topic memberships on 3 evidence tables" in out and "3 finding links" in out and "Next: the workflow" in out and plan["gold"] == 1 and "1 question on it" in out,
      "and a summary is printed, with the questions of the retrieval gold set that rest on it")
check(run("plan", "nobody-1999-x")[0] == 1 and run("plan", "../x")[0] == 2 and not (KB / "removal" / "nobody-1999-x").exists(), "a paper without a source page is refused, and so is a name that is no citekey")

print("\n== 2. The check")
code, out = run("check", GONE)
check(code == 1 and out.count("no out/") == 4, "without edited pages the check fails, and names each page that is missing")
edit_all(approved=False)
code, out = run("check", GONE)
check(code == 0 and "4 pages, all pass" in out, f"pages edited with care pass, LF or CRLF ({out.strip()[-200:]})")
check(f"blind checks: 0 of 4 edited pages approved; no verdict on the page as it stands: test-circuit, tone-suppression, overview, {THIRD} (`apply` refuses these)" in out
      and "blind checks" not in run("check", GONE, "--pages", "tone-suppression")[1],
      "the check of the whole plan ends with what `apply` will ask of the blind checks: none has approved these pages yet")
diff = (HOME / "diff" / "tone-suppression.txt").read_text(encoding="utf-8")
check("@@ frontmatter\n- sources:" in diff and f"- Only one study shows a rebound ([[{GONE}|Gone 2021]])." in diff and "- ### The rebound" in diff
      and f"+ Running lowers A1 responses ([[{KEEP}|Keep 2020]], Fig. 1a)." in diff and "Deep neurons did not change" not in diff,
      "what changed is written sentence by sentence, and nothing else")
check("note: no longer links to gone-2021-rebound-fig1.jpg" in out
      and re.findall("changed or dropped, (.*)", out) == ["uncited beside a sentence that cites the paper: It also grew with speed (Fig. 5)."],
      f"only a sentence that does not name it is noted as changed beyond it: a heading or callout that stood over its own text goes with it ({out})")
good = tones_without(lf(TONES))
bad_edits = [
    ("a link left", lambda t: t.replace("Deep layers differ (", f"Deep layers differ ([[{GONE}]]; "), "still links to it"),
    ("a link to a section", lambda t: t + f"\nSee [[{GONE}#Key findings|there]].\n", "still links to it"),
    ("a figure of it", lambda t: t + f"\n![[{GONE}-fig1.jpg]]\n", "still shows a figure of it"),
    ("its citekey as text", lambda t: t + f"\nFrom `raw/papers/{GONE}.xml`.\n", "still names its citekey"),
    ("its name", lambda t: t.replace("Deep layers differ", "Unlike Gone 2021, deep layers differ"), "still names it"),
    ("its name, written otherwise", lambda t: t.replace("Deep layers differ", "Unlike Gone and colleagues (2021), deep layers differ"), "still names it"),
    ("sources", lambda t: t.replace(f"sources: [{KEEP}, ", f"sources: [{KEEP}, {GONE}, "), "`sources` still lists it"),
    ("sources, another paper", lambda t: t.replace(f"sources: [{KEEP}, ", "sources: ["), "`sources` changed beyond"),
    ("type", lambda t: t.replace("type: concept", "type: circuit"), "frontmatter `type` changed"),
    ("topic_tags", lambda t: t.replace("topic_tags: [state/locomotion, area/a1]", "topic_tags: [state/locomotion]"), "frontmatter `topic_tags` changed"),
    ("parent", lambda t: t.replace("parent: test-circuit\n", ""), "frontmatter `parent` changed"),
    ("tags", lambda t: t.replace("tags: [state/locomotion, area/a1, status/stub]", "tags: [area/a1]"), "frontmatter `tags` changed"),
    ("another paper's citation", lambda t: t.replace(f"([[{GONER}|Model 2021]])", ""), f"no longer cites {GONER}"),
    ("a new citation", lambda t: t.replace("Arousal was not measured.", "Arousal was not measured ([[fourth-2023-new]])."), "cites fourth-2023-new, which the page did not"),
    ("a Contradiction callout", lambda t: t.replace("> [!warning] Contradiction\n> Keep and Third differ", "> [!note] Contradiction\n> Keep and Third differ"), "Contradiction callout lost or changed"),
    ("an open question", lambda t: t.replace(f"> [!question] Open question\n> Does the layer matter ([[{THIRD}|Third 2022]])?\n\n", ""), "open question lost or changed"),
    ("a generated region", lambda t: re.sub(r"(generated start: findings -->\n).*?\n(\| \[\[keep)", r"\1\2", t, flags=re.S), "a generated region was changed"),
    ("a generated region taken out", lambda t: re.sub(r"<!-- litwik:generated start: findings -->.*?<!-- litwik:generated end -->\n", "", t, flags=re.S), "a generated region was changed: findings -> none"),
    ("a heading", lambda t: t.replace("### Layers\n\n", ""), "the heading '### Layers' is gone"),
    ("the rest of the page", lambda t: t[:t.index("## Definition")], "almost nothing is left"),
    ("two callouts run together", lambda t: t.replace("|Third 2022]]).\n\n> [!question]", "|Third 2022]]).\n> [!question]"), "runs into the callout above it"),
    ("a heading left with nothing under it", lambda t: t.replace("### Layers\n", "### The rebound\n\n### Layers\n"), "'### The rebound' has nothing under it any more"),
]
for label, change, expect in bad_edits:
    changed = change(good)
    assert changed != good, label
    (HOME / "out" / "tone-suppression.md").write_bytes(changed.encode())
    code, out = run("check", GONE, "--pages", "tone-suppression")
    check(code == 1 and expect in out, f"fails: {label} ({next((x.strip() for x in out.splitlines() if expect in x), out.strip()[:300])[:120]})")
(HOME / "out" / "tone-suppression.md").write_bytes(good.replace("status/stub", "status/needs-sources").replace("updated: 2026-11-01", "updated: 2026-11-23").encode())
check(run("check", GONE, "--pages", "tone-suppression")[0] == 0, "a status/ tag and the date may change")
kept_callout = good.replace("> [!question] Open question\n> Does the layer", "> [!warning] Contradiction\n> The rebound was seen once and not in deep neurons "
                            f"([[{THIRD}|Third 2022]]).\n\n> [!question] Open question\n> Does the layer")
(HOME / "out" / "tone-suppression.md").write_bytes(kept_callout.encode())
check(run("check", GONE, "--pages", "tone-suppression")[0] == 0, "a callout that cited it may be kept, rewritten")
(HOME / "out" / "tone-suppression.md").write_bytes(good.replace("Deep neurons did not change", "Deep neurons did not change at all").encode())
code, out = run("check", GONE, "--pages", "tone-suppression")
check(code == 0 and "changed or dropped, though it does not name the paper: Deep neurons did not change" in out and "is left, uncited" not in out, "a sentence changed that did not name it passes, but is noted for the checker")
(HOME / "out" / "tone-suppression.md").write_bytes(good.replace("- Deep neurons had none", "- It also grew with speed (Fig. 5). Deep neurons had none").encode())
code, out = run("check", GONE, "--pages", "tone-suppression")
check(code == 0 and "is left, uncited beside a sentence that cited the paper: It also grew with speed (Fig. 5)." in out,
      "a sentence left behind that may rest on it is noted for the checker")
(HOME / "out" / "tone-suppression.md").write_bytes(good.replace("- Deep neurons had none", "- Responses also overshoot in other areas. Deep neurons had none").encode())
code, out = run("check", GONE, "--pages", "tone-suppression")
check(code == 0 and "note: added (L" in out and "of the edited page): - Responses also overshoot in other areas." in out, "an added sentence that cites nobody is noted for the checker")
check(run("check", GONE, "--pages", "nowhere")[0] == 1, "a page that is not in the plan is refused")
(HOME / "out" / f"{THIRD}.md").write_bytes(lf(WIKI / "sources" / f"{THIRD}.md").replace("- Conflicts with: ", "- Once in conflict with ").encode())
check("still links to it" in run("check", GONE, "--pages", THIRD)[1], "another kind of page is held to the same check: no broken link is left")
edit_all(approved=False)
(HOME / "out" / "overview.md").write_bytes(lf(OVERVIEW).replace(f"[[{GONE}|Gone 2021]]", "Gone 2021").replace(f"[{GONE}, {KEEP}]", f"[{KEEP}]").encode())
check("overview: 1 problem" in run("check", GONE)[1] and "still names it" in run("check", GONE)[1], "the overview holds claims: the paper's name must go too")
(HOME / "out" / f"{THIRD}.md").write_bytes(lf(WIKI / "sources" / f"{THIRD}.md").replace(f"[[{GONE}]]", "Gone et al. 2021").encode())
code, out = run("check", GONE, "--pages", THIRD)
check(code == 0 and "still names it: - Conflicts with: Gone et al. 2021" in out, "a source page may name it in plain text: no link is left, and it is noted")
edit_all(approved=False)

print("\n== 2b. A plan made again hands the workflow what is left to do")
review = HOME / "review" / "test-circuit.json"
review.write_text(json.dumps({"approve": True, "problems": []}), encoding="utf-8")
(HOME / "out" / "overview.md").unlink()
code, out = run("plan", GONE)
args = json.loads((HOME / "args.json").read_text(encoding="utf-8"))
check({p["page"]: p["edited"] for p in args["pages"]} == {"tone-suppression": True, "overview": False, THIRD: True}
      and "edited and approved already: test-circuit" in out and f"edited already, to be checked by a blind agent: {THIRD}, tone-suppression" in out,
      f"a page a blind check has approved is left out; an edited one that passes is only to be checked ({args['pages']})")
os.utime(HOME / "out" / "test-circuit.md", (time.time() + 5, time.time() + 5))
run("plan", GONE)
check("test-circuit" in [p["page"] for p in json.loads((HOME / "args.json").read_text(encoding="utf-8"))["pages"]], "an approval older than the edited page does not count")
review.unlink()
edit_all()

print("\n== 3. What apply refuses")


def refused(label: str, expect: str, **how) -> None:
    was, db = files(), common.DB_PATH.read_bytes()
    code, out = apply(**how)
    check(code == 1 and expect in out and "nothing changed" in out and files() == was and common.DB_PATH.read_bytes() == db and not list(HOME.glob("*/progress.json")),
          f"refused, nothing changed: {label} ({next((x.strip() for x in out.splitlines() if expect in x), out.strip()[:300])[:130]})")


code, out = run("apply", GONE)
check(code == 2 and "--reason" in out, "no reason given")
code, out = run("apply", KEEP, "--reason", "x")
check(code == 1 and "no plan" in out, "no plan")
moved = HOME / "out" / "test-circuit.md"
data = moved.read_bytes()
moved.unlink()
refused("a topic page without its edited version", "test-circuit: no out/test-circuit.md")
moved.write_bytes(data.replace(b"([[keep", b"([[gone-2021-rebound]]; [[keep", 1))
refused("an edited page that fails the check", "test-circuit: L13 of the edited page still links to it")
moved.write_bytes(data)
other = HOME / "out" / "overview.md"
data = other.read_bytes()
other.unlink()
refused("another wiki page that links to it", "other wiki pages still link to it, and have no edited version in out/: overview")
other.write_bytes(data)
was = TONES.read_bytes()
TONES.write_bytes(was.replace(b"Running and tone responses.", b"Running, and tone responses."))
refused("a page changed since the plan", "tone-suppression: the page changed since the plan")
TONES.write_bytes(was)
was = DEBATE.read_bytes()
DEBATE.write_bytes(was.replace(b"One study", b"A study"))
refused("a page that lists it in `sources` changed since the plan", "changed since the plan: debate-rebound")
DEBATE.write_bytes(was)
new_page = page("concepts/new-page.md", {"type": "concept", "title": "New", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]", "topic_tags": "[area/a1]"}, f"# New\n\nIt rebounds ([[{GONE}]]).")
refused("a page that cites it since the plan", "now also: new-page")
new_page.write_bytes(new_page.read_bytes().replace(f"([[{GONE}]])".encode(), b"(Gone et al. 2021)"))
refused("a topic page that names it without a link since the plan", "now also: new-page")
new_page.unlink()
sql(f"INSERT INTO topic_members VALUES ('test-circuit', '{GONE}', 'G2', '', '')")
refused("its rows changed since the plan", "the paper's rows changed since the plan (topic_members)")
sql(f"DELETE FROM topic_members WHERE page = 'test-circuit' AND citekey = '{GONE}' AND gid = 'G2'")
sql("UPDATE candidates SET citekey = NULL WHERE openalex = 'W2'")
refused("no record whose exclusion could be recorded", "no candidates row carries this citekey")
check("record: NONE" in run("plan", GONE)[1], "(the plan says so too)")
sql(f"UPDATE candidates SET citekey = '{GONE}' WHERE openalex = 'W2'")
run("plan", GONE)
src = WIKI / "sources" / f"{GONE}.md"
was = src.read_bytes()
src.write_bytes(was.replace(b"a rebound.", b"a rebound?"))
refused("its source page changed since the plan", "its source page changed since the plan")
src.write_bytes(was.replace(b"human_reviewed: false", b"human_reviewed: true"))
run("plan", GONE)
refused("a human has reviewed its source page", "human_reviewed: true")
src.write_bytes(was)
third = WIKI / "sources" / f"{THIRD}.md"
was_third = third.read_bytes()
third.write_bytes(was_third.replace(b"human_reviewed: false", b"human_reviewed: true"))
run("plan", GONE)
edit_all()
refused("a human has reviewed a page that would be edited", f"a human has reviewed pages that would be edited: {THIRD}")
third.write_bytes(was_third)
run("plan", GONE)
edit_all()
review = HOME / "review" / "tone-suppression.json"
review.write_text(json.dumps({"approve": False, "problems": ["x"]}), encoding="utf-8")
refused("the blind checker did not approve a page", "the blind checker did not approve the edited page")
check("blind checks: 3 of 4 edited pages approved; not approved: tone-suppression (`apply` refuses these)" in run("check", GONE)[1], "(the check names the page too)")
later = time.time() + 5
os.utime(HOME / "out" / "tone-suppression.md", (later, later))
UNSEEN = "no blind check has approved the edited pages as they stand: "
code, out = run("apply", GONE, "--reason", REASON, "--dry-run")
check(code == 1 and UNSEEN + "tone-suppression (" in out and "did not approve" not in out,
      "a verdict older than the edited page is no verdict: not a disapproval, and not an approval either (a dry run says so too)")
refused("a page whose verdict is older than its edited version", UNSEEN + "tone-suppression (")
review.unlink()
refused("a page no blind check has ruled on", UNSEEN + "tone-suppression (")
for unreadable in ('{"approve": tru', json.dumps({"approved": True}), json.dumps({"approve": "yes"}), json.dumps([True])):
    review.write_text(unreadable, encoding="utf-8")
    os.utime(review, (later, later))
    refused(f"a page whose verdict does not say that it is approved: {unreadable}", UNSEEN + "tone-suppression (")
for f in (HOME / "review").glob("*.json"):
    f.unlink()
refused("pages no blind check has ruled on are named together", UNSEEN + f"test-circuit, tone-suppression, overview, {THIRD} (")
check(run("apply", GONE, "--reason", REASON, "--dry-run", "--force")[0] == 0, "(--force passes over it)")
approve(*FOUR)
code, out = run("apply", GONE, "--reason", REASON, "--dry-run")
check(code == 0, "approved as they stand, the pages pass")
check(run("check", GONE)[1].rstrip().endswith("blind checks: 4 of 4 edited pages approved"), "(and the check says that all four are approved)")
waiting = OUT / "tone-suppression.md"
was = waiting.read_bytes()
waiting.write_bytes(was.replace(b"Deep layers differ", b"Integrated: deep layers differ"))
os.utime(waiting, (later, later))
refused("an integration of one of the pages is not published yet", "an integration of tone-suppression has not been published")
waiting.write_bytes(was)
check(not list(HOME.glob("*/progress.json")), "no run has been started by any of these")

print("\n== 4. A dry run writes nothing")
before_all, before_db = files(T), common.DB_PATH.read_bytes()
code, out = run("apply", GONE, "--reason", REASON, "--dry-run")
check(code == 0 and files(T) == before_all and common.DB_PATH.read_bytes() == before_db, "no file in the wiki or under the knowledge-base folder, and no row, is written")
check("1 pages:" in out and "5 finish:" in out and "3 finding links" in out, "it says what would be done")

print("\n== 5. A plan made again keeps the edits whose pages did not change")
sql("UPDATE general_findings SET statement = 'Running lowers tone responses in mouse A1 in every bout.' WHERE citekey = 'keep-2020-tones'")
c = common.connect()
quiet(topics.cmd_compile, c, ["test-circuit", "tone-suppression"])
c.close()
code, out = run("plan", GONE)
check(code == 0 and "set aside" not in out and sorted(p.stem for p in (HOME / "out").glob("*.md")) == sorted(["test-circuit", "tone-suppression", "overview", THIRD])
      and run("check", GONE)[0] == 0, f"tables compiled since: the edited pages stay and pass ({run('check', GONE)[1][-300:]})")
was = CIRCUIT.read_bytes()
CIRCUIT.write_bytes(was.replace(b"A1 and running", b"A1 and a run"))
code, out = run("plan", GONE)
check("set aside, because the page changed since it was edited, or no longer cites it: test-circuit" in out and not (HOME / "out" / "test-circuit.md").exists()
      and list((HOME / "superseded").glob("*/test-circuit.md"))
      and [p["page"] for p in json.loads((HOME / "args.json").read_text(encoding="utf-8"))["pages"] if not p["edited"]] == ["test-circuit"],
      "a page whose text changed: its edited version is set aside, never applied, and it alone is to be edited again")
CIRCUIT.write_bytes(was)
sql("UPDATE general_findings SET statement = 'Running lowers tone responses in mouse A1 throughout.' WHERE citekey = 'keep-2020-tones'")
c = common.connect()
quiet(topics.cmd_compile, c, ["test-circuit", "tone-suppression"])
c.close()
check(lf(CIRCUIT).encode() == START["wiki/circuits/test-circuit.md"] and TONES.read_bytes() == START["wiki/concepts/tone-suppression.md"] and rows(*CONTENT) == START_ROWS,
      "(the wiki and its rows are as they were at the start)")
CIRCUIT.write_bytes(START["wiki/circuits/test-circuit.md"])  # (topics compile wrote it with this machine's line endings)
run("plan", GONE)
edit_all()
check(run("check", GONE)[0] == 0, "(and the plan and the edits are up to date again)")

print("\n== 6. The order: stopped after each step, the work is still included and what is left shows")


def stands() -> dict:
    found = status.read(W)
    c = common.connect()
    row = tuple(c.execute("SELECT decision, citekey, screened_by FROM candidates WHERE openalex = 'W2'").fetchone())
    c.close()
    return {"work": found["works"].get("W2"), "out": found["out_of_step"], "row": row, "steps": list(progress()["steps"]), "said": run("status", GONE)}


def decide(path: Path) -> str:
    c, o = discover.connect(), io.StringIO()
    with contextlib.redirect_stdout(o):
        discover.cmd_import(c, [str(path)])
    c.close()
    return o.getvalue()


def included(s: dict) -> bool:
    return s["row"] == ("include", GONE, "corpus") and not s["out"] and {k: v for k, v in files().items() if k.startswith("raw/")} == RAW


def has(table: str, col: str = "citekey") -> int:
    return n(f"SELECT count(*) FROM {table} WHERE {col} = ?", GONE)


code, out = apply(stop_after="archive")
check("no blind check" not in out and removal.runs(GONE)[-1].manifest["unapproved"] == [],
      f"every page approved: apply has no note about the blind checks, and the archive records none unapproved ({out.strip()[:200]})")
s = stands()
check(code == 2 and included(s) and files() == START and rows(*CONTENT) == START_ROWS and s["steps"] == ["archive"], "the archive comes first: nothing has changed yet")
check(s["said"][0] == 1 and "HALF DONE: stopped after the archive, before pages" in s["said"][1], f"`status` shows the half-done run ({s['said'][1].strip()[:120]})")
arch = sorted(HOME.glob("*/manifest.json"))[-1].parent
kept = {p.relative_to(arch / "files").as_posix(): p.read_bytes() for p in (arch / "files").rglob("*") if p.is_file()}
check({"wiki/concepts/tone-suppression.md", "wiki/circuits/test-circuit.md", "wiki/overview.md", f"wiki/sources/{THIRD}.md", "wiki/debates/debate-rebound.md",
       "wiki/methods/test-method.md", f"wiki/sources/{GONE}.md", "wiki/pdf-checklist.md", "index.md", "wiki/hubs/hub-locomotion.md"} <= set(kept)
      and all(kept[k] == START[k] for k in kept), "every file it will change is in the archive, byte for byte")
stored = json.loads((arch / "rows.json").read_text(encoding="utf-8"))
check({t: len(stored[t]) for t in ("topic_members", "finding_links", "claims", "general_findings", "claim_relations", "papers", "passages", "refs", "refs_to_it")}
      == {"topic_members": 4, "finding_links": 3, "claims": 3, "general_findings": 3, "claim_relations": 1, "papers": 1, "passages": 4, "refs": 1, "refs_to_it": 3}
      and "litwik build" in json.loads((arch / "manifest.json").read_text(encoding="utf-8"))["index_rows"], "and every row it will delete, as JSON; the embeddings are recorded as made again by litwik build")
check(run("plan", GONE)[0] == 1 and "a removal is under way" in run("plan", GONE)[1], "no new plan while a run is under way")

real_composed, calls = removal.composed, []


def failing(*a, **k):
    calls.append(a)
    if len(calls) == 2:
        raise OSError("disk full")
    return real_composed(*a, **k)


removal.composed = failing
try:
    apply()
    raised = False
except OSError:
    raised = True
removal.composed = real_composed
half = files()
changed = sorted(k for k in START if half.get(k) != START[k])
s = stands()
check(raised and len(changed) == 1 and included(s) and s["steps"] == ["archive"] and rows(*CONTENT) == START_ROWS,
      f"an error in the middle of the first step leaves one page replaced and the rest as it was ({changed})")
code, out = apply(stop_after="pages")
s = stands()
now_tones = TONES.read_bytes()
check(code == 2 and "going on with the run" in out and s["steps"] == ["archive", "pages"], "run again, it goes on where it stopped")
check(included(s) and s["work"]["stage"] == "wiki" and s["work"]["indexed"] and s["work"]["claims"] == 2 and s["work"]["findings"] == 2 and has("topic_members") == 4,
      "1 pages: the work is included, with its page, index, claims, findings and memberships")
check(b"[[gone-2021-rebound|" not in now_tones.split(b"litwik:generated start")[0] and b"[[gone-2021-rebound\\|" in now_tones, "its citations are gone from the prose; the evidence table still lists it")
check(now_tones.count(b"\r\n") == now_tones.count(b"\n") and b"\r" not in CIRCUIT.read_bytes(), "a CRLF page stays CRLF and an LF page LF, whatever the editor wrote")
check(f"updated: {time.strftime('%Y-%m-%d')}".encode() in now_tones and f"sources: [{KEEP}]".encode() in DEBATE.read_bytes() and b"updated: 2026-11-01" not in DEBATE.read_bytes(),
      "`updated` is set, and the page that listed it in `sources` alone no longer does")
check(f"([[{KEEP}|Keep 2020]], Fig. 1a).".encode() in now_tones and f"([[{KEEP}|Keep 2020]]).".encode() in CIRCUIT.read_bytes(), "a sentence cited to two papers keeps the other's citation")
check("stopped after pages, before links" in s["said"][1], "`status` says what comes next")

code, out = apply(stop_after="links")
s = stands()
check(code == 2 and s["steps"] == ["archive", "pages", "links"] and has("topic_members") == 0 and has("finding_links", "citekey_a") + has("finding_links", "citekey_b") == 0,
      "2 links: its memberships and its finding links, on either side, are gone")
check(n("SELECT count(*) FROM finding_links") == 1 and n("SELECT count(*) FROM topic_members") == 3, "other papers' links and memberships stay")
tables = [p.read_bytes() for p in (TONES, CIRCUIT, METHOD)]
check(all(b"[[gone-2021-rebound\\|" not in t for t in tables) and b"[[keep-2020-tones\\|" in tables[0] and b"No verified general findings" in tables[2],
      "the evidence tables are compiled without it")
check(b"\r" not in METHOD.read_bytes() + CIRCUIT.read_bytes(), "a compiled LF page stays LF")
check(included(s) and s["work"]["stage"] == "wiki" and s["work"]["claims"] == 2 and s["work"]["findings"] == 2 and s["work"]["indexed"], "the work is included, with its page, index, claims and findings")
check(not (OUT / "tone-suppression.md").exists() and not (OUT / "test-method.members.jsonl").exists() and (arch / "topics-out" / "tone-suppression.md").exists(),
      "the pages' earlier integration output is set aside, so that it can't bring the paper back")

code, out = apply(stop_after="rows")
s = stands()
check(code == 2 and s["steps"][-1] == "rows" and all(has(t) == 0 for t in ("claims", "general_findings", "papers", "passages", "refs", "passage_refs", "passage_figs")),
      "3 rows: its claims, general findings and index rows are gone")
check(n("SELECT count(*) FROM refs WHERE target = ?", GONE) == 0 and n("SELECT count(*) FROM refs WHERE target = ?", KEEP) == 1 and n("SELECT count(*) FROM claim_relations") == 0,
      "so are the citation edges to it and the relations of its claims; other papers' edges stay")
check(n("SELECT count(*) FROM passage_codes") == n("SELECT count(*) FROM passage_vecs") == n("SELECT count(*) FROM passages") == 12 and text_rows()["found"] and not any(p.startswith(f"{GONE}#") for p in text_rows()["found"]),
      "and its embeddings and full-text entries")
check(included(s) and s["work"]["stage"] == "wiki" and not s["work"]["indexed"] and s["work"]["claims"] == 0 and s["work"]["wiki"],
      "the work is included, with a page and nothing behind it: visibly incomplete")
early = T / "early.jsonl"
early.write_text(json.dumps({"openalex": "W2", "decision": "exclude", "reason": "x", "screened_by": "fulltext"}) + "\n", encoding="utf-8")
check("NOT recorded" in decide(early) and stands()["row"][0] == "include", "the exclusion is still refused: the source page stands")

code, out = apply(stop_after="source")
s = stands()
check(code == 2 and s["steps"][-1] == "source" and not src.exists() and s["row"][0] == "include" and s["work"]["stage"] == "fulltext" and not s["out"],
      "4 source: its page is archived; the work is included, with its full text on disk")
ck = lf(CHECKLIST)
check("## Still needed (2)" in ck and f"| [[{GONE}]]" not in ck and f"| [[{THIRD}]]" in ck and f"- `{GONE}` (2026-11-01): `{GONE}.pdf` filed." in ck and f"- [[{GONER}]]" in ck
      and CHECKLIST.read_bytes().count(b"\r\n") == CHECKLIST.read_bytes().count(b"\n"), "its PDF-checklist row is out, the count is lower, and the list of filed PDFs keeps its name without a link")
check("HALF DONE: stopped after source, before finish" in s["said"][1] and b"[[gone-2021-rebound\\|" in (WIKI / "hubs" / "hub-locomotion.md").read_bytes(),
      "status alone can't tell this from a finished removal; the progress file does (the hub still lists it)")

code, out = apply()
s = stands()
check(code == 0 and progress()["finished"] and progress()["left"] == [] and "nothing found." in out, f"5 finish: the run ends and finds nothing left of it ({out.strip()[-600:]})")
check("removed" in s["said"][1] and "the exclusion is NOT recorded" in s["said"][1] and s["said"][0] == 0, "`status`: removed, the exclusion not recorded yet")
check(b"gone-2021-rebound\\|" not in (WIKI / "hubs" / "hub-locomotion.md").read_bytes() and b"[[gone-2021-rebound-model\\|" in (WIKI / "hubs" / "hub-locomotion.md").read_bytes(),
      "the hubs' lists are made again without it")
idx = lf(ROOT / "index.md")
check("- [[tone-suppression]]: Running lowers tone responses in mouse A1 (Keep 2020)." in idx and "3 source pages" in idx and "- [[test-circuit]]: written by hand, from Keep and Gone" in idx,
      "index.md: a page's own summary follows the page, a line written by hand stays")
check("look at this line of index.md, which names Gone: - [[test-circuit]]" in out, "and a line written by hand that names its author is pointed out")
check(b"\r" not in (WIKI / "hubs" / "hub-locomotion.md").read_bytes() and (ROOT / "index.md").read_bytes().count(b"\r\n") == (ROOT / "index.md").read_bytes().count(b"\n"),
      "generated pages keep their line endings")
check(n("SELECT count(*) FROM wiki_pages WHERE page = ?", GONE) == 0 and n("SELECT count(*) FROM wiki_sections WHERE page = ?", GONE) == 0
      and n("SELECT count(*) FROM wiki_sections WHERE text LIKE ?", f"%[[{GONE}|%") == 0 and n("SELECT count(*) FROM wiki_sections WHERE page = 'tone-suppression'") > 0,
      "the wiki's search index holds neither its page nor links to it")
places = re.search(r"Looked for what is left of it in (\d+) places \((.*?)\): nothing found", out)
check(places and all(p in places.group(2) for p in ("source page", "links on wiki pages", "papers", "passages", "claims", "general_findings", "topic_members", "finding_links (a)", "finding_links (b)",
                                                    "refs", "citation edges to it", "passage_figs", "embeddings of its passages", "full-text entries", "wiki's search index")),
      f"the closing check names the places it looked in ({places and places.group(2)})")
out_lint = io.StringIO()
with contextlib.redirect_stdout(out_lint):
    lint.main()
check("broken link" not in out_lint.getvalue() and "broken figure embed" not in out_lint.getvalue(), f"no broken link is left ({out_lint.getvalue()[:400]})")
check({k: v for k, v in files().items() if k.startswith("raw/")} == RAW and files()["log.md"] == START["log.md"], "raw/ and log.md are untouched")
check(rows("candidates") == {"candidates": START_ROWS["candidates"]}, "the candidates table is untouched")
check(run("apply", GONE, "--reason", REASON)[0] == 1 and "is gone already" in run("apply", GONE, "--reason", REASON)[1] and run("plan", GONE)[0] == 1, "a paper that is out can't be taken out again")

print("\n== 7. The exclusion, recorded by discover import")

decision = arch / "decision-exclude.jsonl"
check(str(decision) in out and json.loads(decision.read_text(encoding="utf-8")) == {"openalex": "W2", "decision": "exclude", "reason": f"Full text: {REASON}", "screened_by": "fulltext"},
      "apply writes the decision, and says how to record it")
said = decide(decision)
found = status.read(W)
check("import: 1 decisions" in said and found["removed"] == {"W2": {"citekey": GONE, "fulltext": "xml+pdf", "version": "published"}} and not found["out_of_step"] and "W2" not in found["works"],
      "the exclusion is accepted, and `litwik status` has nothing out of step")
check("the exclusion is recorded" in run("status", GONE)[1], "and `status` here says so")

print("\n== 8. Undo")


def rebuild_here(citekey: str) -> tuple[bool, str]:
    """litwik build without a model, in this process; made-up vectors stand in for the embeddings."""
    quiet(build.build, [citekey], embed=False)
    c = common.connect()
    fake_vectors(c)
    c.close()
    return True, "built"


removal.rebuild = lambda citekey: (False, "CUDA out of memory")
refreshed = []
removal.paperindex.refresh = lambda keys: refreshed.append(list(keys))
before_all, before_db = files(T), common.DB_PATH.read_bytes()
code, out = run("undo", GONE, "--dry-run")
check(code == 0 and files(T) == before_all and common.DB_PATH.read_bytes() == before_db, "a dry run writes nothing")
code, out = run("undo", GONE)
check(code == 1 and "NOT made again" in out and "then undo again" in out and not progress()["undone"] and src.exists() and has("claims") == 3,
      "an index that can't be made again (no GPU free) leaves the undo unfinished, and says so")
removal.rebuild = rebuild_here
rebuild_here(GONE)  # by hand, as it says: the build checks the claims again, by the rules of today
check(n("SELECT verified_span FROM claims WHERE citekey = ? AND cid = 'c003'", GONE) == 0 and n("SELECT verified_evidence FROM general_findings WHERE citekey = ? AND gid = 'G2'", GONE) == 0,
      "(a build flags a claim that today's rules refuse)")
code, out = run("undo", GONE)
check(code == 0 and progress()["undone"] and "back: 3 claims" in out, f"run again, it ends, and the claims are as they were ({out.strip()[-300:]})")
check(refreshed == [[GONE]], f"and its findings go back into the paper index, once everything else is back ({refreshed})")
after = files()
differ = sorted(k for k in set(START) | set(after) if START.get(k) != after.get(k))
check(not differ, f"every page is back byte for byte: source page, topic pages, evidence tables, hubs, index, checklist ({differ})")
now_rows = rows(*[t for t in CONTENT if t != "candidates"])
check(now_rows == {t: v for t, v in START_ROWS.items() if t != "candidates"}, "every row is back as it was: memberships, links on both sides, claims, general findings, relations "
      f"({[t for t in now_rows if now_rows[t] != START_ROWS[t]]})")
now_text = text_rows()
check(now_text == START_TEXT, f"the index rows are made again: passages, references, citation edges, full text, vectors ({[t for t in now_text if now_text[t] != START_TEXT[t]]})")
check((OUT / "tone-suppression.md").exists() and (OUT / "test-method.members.jsonl").exists(), "the integration output that was set aside is back")
check(n("SELECT count(*) FROM wiki_sections WHERE page = ?", GONE) > 0, "its page is in the wiki's search index again")
include = arch / "decision-include.jsonl"
check(status.read(W)["out_of_step"] and str(include) in out, "the record is still excluded, which `litwik status` shows and undo says")
decide(include)
found = status.read(W)
check(found["works"]["W2"]["stage"] == "wiki" and found["works"]["W2"]["indexed"] and not found["out_of_step"] and found["removed"] == {}, "with the inclusion recorded, the work stands as before")
sql("UPDATE candidates SET reason = 'already ingested', screened_by = 'corpus', status = 'screened', updated = NULL WHERE openalex = 'W2'")
check(run("undo", GONE)[0] == 1 and "no removal to undo" in run("undo", GONE)[1] and "an earlier removal was undone" in run("status", GONE)[1], "there is nothing left to undo")
p = arch / "progress.json"
was = p.read_bytes()
p.write_text(json.dumps(json.loads(was) | {"undone": ""}), encoding="utf-8")
check("back since with a new source page" in run("status", GONE)[1] and run("undo", GONE)[0] == 0, "`status` tells a paper that has come back (undo finds everything in place already)")
p.write_bytes(was)
check(files() == START and rows(*[t for t in CONTENT if t != "candidates"]) == {t: v for t, v in START_ROWS.items() if t != "candidates"}, "(nothing has changed)")

print("\n== 9. Undo of a run that stopped, and what undo refuses")
for stop in ("archive", "pages", "links", "rows", "source"):
    run("plan", GONE)
    edit_all()
    time.sleep(0.01)
    code, out = apply(stop_after=stop)
    assert code == 2, out
    code, out = run("undo", GONE)
    differ = sorted(k for k in set(START) | set(files()) if START.get(k) != files().get(k))
    same = rows(*CONTENT) == START_ROWS and text_rows() == START_TEXT
    check(code == 0 and not differ and same and not removal.unfinished(GONE) and ("made again by litwik build" in out) == (stop in ("rows", "source")), f"stopped after {stop}: undone, everything is as it was ({differ}, {same}, {out.strip()[-200:] if code else ''})")
run("plan", GONE)
edit_all()
code, out = apply()
assert code == 0, out
was = TONES.read_bytes()
later_text = was.replace(b"Deep layers differ", b"Integrated since: deep layers differ")
TONES.write_bytes(later_text)
was_all, was_rows = files(), rows(*CONTENT)
code, out = run("undo", GONE)
check(code == 1 and "pages changed since the removal: tone-suppression" in out and files() == was_all and rows(*CONTENT) == was_rows, "a page changed since: refused, nothing written")
src.write_bytes(b"---\ntype: source\n---\n\n# Came back another way\n")
check("has come back another way" in run("undo", GONE)[1], "a source page that is not the archived one: refused")
src.unlink()
sql(f"INSERT INTO claims (citekey, cid, claim) VALUES ('{GONE}', 'c001', 'read again')")
check("it has been read again" in run("undo", GONE)[1], "claims that are not the archived ones: refused")
sql(f"DELETE FROM claims WHERE citekey = '{GONE}'")
flagged = WIKI / "sources" / f"{THIRD}.md"
flagged.write_bytes(flagged.read_bytes().replace(b"One claim.", b"Two claims by now."))
# the other paper of a link is read again in the meantime; another paper takes an id that was freed; the checklist moves on
sql(f"UPDATE general_findings SET statement = 'Another finding altogether.' WHERE citekey = '{THIRD}' AND gid = 'G1'",
    f"INSERT INTO finding_links (id, citekey_a, gid_a, citekey_b, gid_b, relation) VALUES (1, '{KEEP}', 'G1', '{GONER}', 'G1', 'extends')")
CHECKLIST.write_bytes(lf(CHECKLIST).replace("## Still needed (2)", "## Still needed (3)").replace(f"| [[{THIRD}]] |", f"| [[{GONER}]] | XML | PDF | doi | PMC |\n| [[{THIRD}]] |").replace("\n", "\r\n").encode())
code, out = run("undo", GONE, "--keep-changed")
check(code == 0 and TONES.read_bytes().split(b"<!-- litwik")[0] == later_text.split(b"<!-- litwik")[0] and b"[[gone-2021-rebound\\|" in TONES.read_bytes() and "left as they are: tone-suppression" in out,
      "--keep-changed: the changed page keeps its text (its table lists the paper again), the rest is restored")
check(flagged.read_bytes() == START[f"wiki/sources/{THIRD}.md"].replace(b"One claim.", b"Two claims by now."), "a restored page keeps the generated regions it has by now")
check(CIRCUIT.read_bytes() == START["wiki/circuits/test-circuit.md"] and src.read_bytes() == START[f"wiki/sources/{GONE}.md"], "the other pages are back as they were")
check(n("SELECT count(*) FROM finding_links WHERE citekey_a = ? AND citekey_b = ?", GONE, THIRD) == 0 and "links left out, because the other paper's finding is gone or is another one now: third-2022-null G1" in out
      and has("finding_links", "citekey_a") + has("finding_links", "citekey_b") == 2, "a link to a finding that is another one by now is left out, and named")
check(n("SELECT count(*) FROM finding_links WHERE id = 1 AND citekey_b = ?", GONER) == 1 and n("SELECT count(DISTINCT id) FROM finding_links") == n("SELECT count(*) FROM finding_links") == 4,
      "a row whose id has been given away comes back under a new one")
ck = lf(CHECKLIST)
check("## Still needed (4)" in ck and ck.index(f"| [[{GONER}]]") < ck.index(f"| [[{THIRD}]]") < ck.index(f"| [[{GONE}]]") < ck.index("## Filed from the inbox") and f"- [[{GONE}]] (2026-11-01)" in ck,
      "a checklist that has changed since gets the row back where it stood, and the count")
# put the fixture back
for k, v in START.items():
    (ROOT / k).write_bytes(v)
sql("DELETE FROM finding_links", f"UPDATE general_findings SET statement = 'Deep A1 neurons do not change with running.' WHERE citekey = '{THIRD}'")
c = common.connect()
c.executemany("INSERT INTO finding_links VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", START_ROWS["finding_links"])
c.commit()
c.close()
check(rows(*CONTENT) == START_ROWS and files() == START, "(the fixture is as it was)")
run("plan", GONE)
edit_all()
apply()
TONES.write_bytes(TONES.read_bytes().replace(b"Deep layers differ", b"Integrated since: deep layers differ"))
present = TONES.read_bytes()
code, out = run("undo", GONE, "--force")
saved = list(sorted(HOME.glob("*/progress.json"))[-1].parent.glob("before-undo-*/wiki/concepts/tone-suppression.md"))
check(code == 0 and files() == START and len(saved) == 1 and saved[0].read_bytes() == present, "--force: the archived page replaces the changed one, which is kept in the archive")
check(run("undo", GONE, "--force", "--keep-changed")[0] == 2, "the two can't be asked for together")

print("\n== 10. A run can't go on over what has changed since")
run("plan", GONE)
edit_all()
apply(stop_after="pages")
was = CIRCUIT.read_bytes()
CIRCUIT.write_bytes(was.replace(b"A1 and running", b"A1 and a run"))
code, out = apply()
check(code == 1 and "wiki/circuits/test-circuit.md changed since the run was archived" in out and list(progress()["steps"]) == ["archive", "pages"], "a page changed by someone else: refused")
CIRCUIT.write_bytes(was)
sql(f"INSERT INTO topic_members VALUES ('test-method', '{GONE}', 'G2', '', '')")
code, out = apply()
check(code == 1 and "topic_members holds rows of the paper that the archive does not" in out, "a row added since: refused")
sql(f"DELETE FROM topic_members WHERE page = 'test-method' AND citekey = '{GONE}' AND gid = 'G2'")
left = removal.leftovers(removal.unfinished(GONE), common.connect())
by_place = {where: what for where, what in left if what}
check(by_place.get("source page") == "still there" and by_place.get("topic_members") == "4 rows" and by_place.get("passages") == "4 rows" and by_place.get("embeddings of its passages") is None
      and "hub-locomotion" in by_place.get("links on wiki pages and in index.md", "") and by_place.get("citation edges to it") == "3 rows" and by_place.get("its page in the wiki's search index"),
      f"the closing check sees what a half-done removal has left ({sorted(by_place)})")
code, out = run("undo", GONE)
check(code == 0 and files() == START and rows(*CONTENT) == START_ROWS, "undone")
run("plan", GONE)
edit_all()
real_archive = removal.archive


def meanwhile(*a):
    made = real_archive(*a)
    CIRCUIT.write_bytes(START["wiki/circuits/test-circuit.md"].replace(b"A1 and running", b"A1 and a run"))  # another session, just now
    return made


removal.archive = meanwhile
code, out = apply()
removal.archive = real_archive
check(code == 1 and "wiki/circuits/test-circuit.md changed while the removal ran" in out and b"A1 and a run" in CIRCUIT.read_bytes() and list(progress()["steps"]) == ["archive"],
      f"a page changed between the archive and its turn is not written over ({out.strip()[-200:]})")
CIRCUIT.write_bytes(START["wiki/circuits/test-circuit.md"])
check(run("undo", GONE)[0] == 0 and files() == START and rows(*CONTENT) == START_ROWS, "and the run can be undone")
run("plan", GONE)
edit_all()
apply(stop_after="rows")
real_without = removal.checklist_without
removal.checklist_without = lambda *a: (_ for _ in ()).throw(PermissionError("the file is open in another program"))
try:
    apply()
    raised = False
except PermissionError:
    raised = True
removal.checklist_without = real_without
check(raised and not src.exists() and f"| [[{GONE}]]" in lf(CHECKLIST) and list(progress()["steps"])[-1] == "rows" and "HALF DONE: stopped after rows, before source" in run("status", GONE)[1],
      "stopped between the source page and the checklist: the step is not done, and shows as not done")
code, out = apply()
check(code == 0 and f"| [[{GONE}]]" not in lf(CHECKLIST) and progress()["finished"], "run again, it takes the row out and ends")
check(run("undo", GONE)[0] == 0 and files() == START and rows(*CONTENT) == START_ROWS, "undone")
run("plan", GONE)
edit_all()
apply(stop_after="links")
rebuild_here(GONE)  # a build in between: its passages have other ids by now, and its claims have been checked again
c = common.connect()
built = {r[0] for r in c.execute("SELECT id FROM passages WHERE citekey = ?", (GONE,))}
c.close()
code, out = apply()
check(code == 0 and progress()["finished"] and progress()["left"] == [] and len(built) == 4 and built <= set(progress()["passage_ids"]),
      f"a build in between does not stop it, and the closing check knows the passages it made ({out.strip()[-200:]})")
check(run("undo", GONE)[0] == 0 and files() == START and rows(*CONTENT) == START_ROWS, "undone: the claims are as they were archived")

print("\n== 11. --force, and a paper no page cites")
src.write_bytes(START[f"wiki/sources/{GONE}.md"].replace(b"human_reviewed: false", b"human_reviewed: true"))
run("plan", GONE)
edit_all()
(HOME / "review" / "tone-suppression.json").write_text(json.dumps({"approve": False}), encoding="utf-8")
(HOME / "review" / "test-circuit.json").unlink()
code, out = apply()
check(code == 1 and src.exists() and "a human has reviewed its source page" in out and "did not approve the edited page" in out
      and "no blind check has approved the edited pages as they stand: test-circuit (" in out,
      "a human-reviewed source page, a disapproved page and a page no checker has seen are refused without --force")
code, out = apply(force=True)
check(code == 0 and not src.exists() and not status.read(W)["out_of_step"], "--force takes it out")
check("note: --force: no blind check has approved test-circuit, tone-suppression" in out
      and removal.runs(GONE)[-1].manifest["unapproved"] == ["test-circuit", "tone-suppression"],
      f"and says which pages went in without an approval, in what it prints and in the archive ({out.strip()[:120]})")
run("undo", GONE)
for k, v in START.items():  # (index.md counts the human-reviewed pages)
    (ROOT / k).write_bytes(v)
check(set(files()) == set(START) and rows(*CONTENT) == START_ROWS, "(undone)")
(HOME / "out" / "tone-suppression.md").unlink()
check(apply(force=True)[0] == 1, "--force does not pass over a page without its edited version")
idx_path, hub_path = ROOT / "index.md", WIKI / "hubs" / "hub-other.md"
idx_path.write_bytes(START["index.md"].replace(b"written by hand, from Keep and Gone", f"written by hand, from [[{GONE}]]".encode()))
hub_path.write_bytes(START["wiki/hubs/hub-other.md"].replace(b"**Scope:** The rest.", f"**Scope:** The rest, with [[{GONE}]].".encode()))
WITH_LINKS = files()
code, out = run("plan", GONE)
edit_all()
check([e["page"] for e in json.loads((HOME / "plan.json").read_text(encoding="utf-8"))["pages"] if e["kind"] == "other"] == ["hub-other", "index", "overview", THIRD]
      and "other wiki pages still link to it, and have no edited version in out/: hub-other, index" in apply()[1] and files() == WITH_LINKS,
      "a hub's scope and a line of index.md that link to it are pages to edit too")
(HOME / "out" / "index.md").write_bytes(lf(idx_path).replace(f", from [[{GONE}]]", "").encode())
(HOME / "out" / "hub-other.md").write_bytes(lf(hub_path).replace(f", with [[{GONE}]]", "").encode())
approve("index", "hub-other")
code, out = apply(stop_after="source")
code, out = apply()
check(code == 0 and "- [[test-circuit]]: written by hand\n" in lf(idx_path) and "**Scope:** The rest." in lf(hub_path) and GONE + "\\|" not in lf(hub_path),
      f"edited, they go in, and their lists are made again ({out.strip()[-200:] if code else ''})")
code, out = run("undo", GONE)
check(code == 0 and files() == WITH_LINKS, f"and come back as they were ({[k for k in WITH_LINKS if files().get(k) != WITH_LINKS[k]]})")
for k, v in START.items():
    (ROOT / k).write_bytes(v)
# THIRD's page is cited by others; GONER is cited once. Take the sentence away, and no page cites GONER.
for p in (TONES,):
    p.write_bytes(p.read_bytes().replace(f"- A model rebounds too ([[{GONER}|Model 2021]]).\r\n".encode(), b"").replace(f", {GONER}]".encode(), b"]"))
code, out = run("plan", GONER, "--reason", "x")
check(code == 0 and "No page has to be edited. Next: apply." in out and "topic pages that cite it (0)" in out, f"a paper no page cites has nothing to edit ({out.strip()[-200:]})")
out_buf = io.StringIO()
with contextlib.redirect_stdout(out_buf):
    code = removal.cmd_apply(GONER, "no page cites it")
check(code == 0 and not (WIKI / "sources" / f"{GONER}.md").exists() and (WIKI / "sources" / f"{GONE}.md").exists() and has("claims") == 3
      and n("SELECT count(*) FROM claims WHERE citekey = ?", GONER) == 0, f"it is taken out, and the paper whose citekey begins its name is untouched ({out_buf.getvalue()[-300:]})")
check(b"| [[gone-2021-rebound]]" in CHECKLIST.read_bytes() and f"- `{GONER}`".encode() in CHECKLIST.read_bytes() and b"## Still needed (3)" in CHECKLIST.read_bytes(), "on the checklist too")
run("undo", GONER)
for k, v in START.items():
    (ROOT / k).write_bytes(v)

run("plan", GONE)
edit_all()
wikiindex.index = lambda pages=None, **how: index_for_real(pages=pages, embed=False) if pages == [GONE] else (_ for _ in ()).throw(RuntimeError("CUDA out of memory"))
code, out = apply(force=True)
check(code == 1 and "STILL THERE" in out and "links in the wiki's search index: " in out and "tone-suppression" in out and "search index not updated (RuntimeError" in out
      and "made again; the wiki's search index still links to it (run litwik wikiindex)" in out
      and n("SELECT count(*) FROM wiki_pages WHERE page = ?", GONE) == 0 and progress()["left"] and "left behind: links in the wiki's search index" in run("status", GONE)[1],
      "with no model to be had, the paper's own page still leaves the search, and the sections to be indexed again are named")
wikiindex.index = lambda pages=None, **how: index_for_real(pages=pages, embed=False)
quiet(wikiindex.index)
check(all(not what for _, what in removal.leftovers(removal.runs(GONE)[-1], common.connect())), "after litwik wikiindex nothing is left")
run("undo", GONE)
for k, v in START.items():
    (ROOT / k).write_bytes(v)
check(rows(*CONTENT) == START_ROWS, "(undone)")
sql("CREATE TABLE paper_notes (citekey TEXT, vec BLOB)", f"INSERT INTO paper_notes VALUES ('{GONE}', x'00FF10')")  # a layer that a later version of litwik adds
run("plan", GONE)
edit_all()
code, out = apply(force=True)
check(code == 1 and "  - paper_notes: 1 row" in out and "left behind: paper_notes: 1 row" in run("status", GONE)[1]
      and removal.runs(GONE)[-1].rows["paper_notes"] == [{"citekey": GONE, "vec": bytes([0, 255, 16])}],
      f"a table the tool does not know: its rows are archived, bytes and all, and the closing check names what is left in it ({out.strip()[-200:]})")
sql("DROP TABLE paper_notes")
check(run("undo", GONE)[0] == 0 and rows(*CONTENT) == START_ROWS, "(undone)")
for k, v in START.items():
    (ROOT / k).write_bytes(v)

print("\n== 11b. The helpers")
P = removal.Page
bom = P(chr(0xFEFF).encode() + b"---\r\ntitle: x\r\nsources:\r\n  - a-2020-b\r\n  - c-2021-d\r\nupdated: 2026-01-01\r\n---\r\n\r\n# x\r\n")
check(bom.without_source("a-2020-b").encode(bom.without_source("a-2020-b").text) == chr(0xFEFF).encode() + b"---\r\ntitle: x\r\nsources:\r\n  - c-2021-d\r\nupdated: 2026-01-01\r\n---\r\n\r\n# x\r\n"
      and bom.with_field("updated", "2026-02-02").fm["updated"] == "2026-02-02" and bom.with_field("parent", "y").text == bom.text,
      "a page's byte-order mark, line endings and list style are kept; a field it does not have is not added")
R = "<!-- litwik:generated start: findings -->\n{}\n<!-- litwik:generated end -->"
new_text, now_text_ = f"---\nupdated: x\n---\n\nNew prose.\n\n{R.format('old table')}\n\nMore.", f"---\r\nupdated: x\r\n---\r\n\r\nOld prose.\r\n\r\n{R.format('new table')}\r\n\r\nMore.\r\n\r\n"
made = removal.composed(P(new_text.encode()), P(now_text_.replace("\r\n", "\n").replace("\n", "\r\n").encode()), "2026-11-23")
check(made == f"---\nupdated: 2026-11-23\n---\n\nNew prose.\n\n{R.format('new table')}\n\nMore.\n\n".replace("\n", "\r\n").encode(),
      "an edited page goes in with the current page's generated regions, line endings and end of file")
try:
    removal.composed(P(b"No region."), P(R.format("x").encode()))
    raised = False
except removal.Stopped:
    raised = True
check(raised, "and not at all when the generated regions are no longer the same")
HEAD = "| Citekey | What |\n|---|---|\n"
ck_text = f"## Still needed (1)\n\n{HEAD}| [[a-2020-b\\|A]] | x |\n| [[c-2021-d]] | see [[a-2020-b]] |\n\n## Filed\n\n{HEAD}| [[a-2020-b]] | filed |\n"
ck_new, ck_rows, ck_lines = removal.checklist_without(ck_text, "a-2020-b")
check(ck_new == f"## Still needed (0)\n\n{HEAD}| [[c-2021-d]] | see `a-2020-b` |\n\n## Filed\n\n{HEAD}" and len(ck_rows) == 2 and len(ck_lines) == 1
      and removal.checklist_with(ck_new, ck_text, ck_rows, ck_lines) == (ck_text, []),
      "the checklist: only its own rows go, the count falls by those still needed, another row that links to it is kept; and all of it can be put back")
check(removal.checklist_without("no row here\n", "a-2020-b") == ("no row here\n", [], []) and removal.checklist_with("# Another page\n", ck_text, ck_rows[:1], [])[1] == ck_rows[:1],
      "no row, nothing changed; a row whose section is gone is named")
check(finder.hits(f"![[{GONE}-fig1.jpg]]") == {"figure"} and finder.hits(f"![[{GONE}-preprint-edfig2.jpg]]") == {"figure"}
      and not finder.hits(f"![[{GONER}-fig1.jpg]]") and not finder.hits(f"[[{GONER}]] {GONER} [[{GONE}x]]"), "a figure or a name that begins with its citekey may be another paper's")
check(all(finder.hits(x) == {"link"} for x in (f"[[{GONE}]]", f"[[{GONE}|a]]", f"[[{GONE}\\|a]]", f"[[{GONE}#Key findings|a]]", f"[[sources/{GONE}]]", f"[[{GONE}.md|a]]")),
      "every form of a link to its page is found")
check([u["text"] for u in removal.units(P(b"A (Fig. 2, e.g. X) and B et al. Y. Second one. See [[a]]! [[b]] next.\n"))]
      == ["A (Fig. 2, e.g. X) and B et al. Y.", "Second one.", "See [[a]]!", "[[b]] next."], "sentences are not cut at abbreviations")
check(removal.main(["status"]) == 0 if not removal.unfinished(GONE) else True, "`status` without a citekey lists every removal")

print("\n== 12. The command that rebuilds, and the wiki named on the command line")
asked = {}
real_run = subprocess.run
subprocess.run = lambda cmd, **how: asked.update(cmd=cmd, **how) or subprocess.CompletedProcess(cmd, 0, "  x: 4 passages\n{\"papers\": 4}\n", "")
import importlib.util  # noqa: E402

fresh = importlib.util.spec_from_file_location("litwik.removal_again", removal.__file__)
again = importlib.util.module_from_spec(fresh)
sys.modules["litwik.removal_again"] = again
fresh.loader.exec_module(again)
got = again.rebuild(GONE)
subprocess.run = real_run
check(got == (True, '{"papers": 4}') and asked["cmd"][1:] == ["-X", "utf8", "-m", "litwik", "build", GONE] and asked["cwd"] == ROOT and asked["env"]["LITWIK_WIKI"] == str(W.config_path),
      f"undo runs `litwik build <citekey>` on this wiki ({asked.get('cmd')})")
env = {k: v for k, v in os.environ.items() if not k.startswith("LITWIK_")} | {"PYTHONPATH": str(SRC), "LITWIK_HOME": str(T / "home")}
r = subprocess.run([sys.executable, "-X", "utf8", "-m", "litwik.removal", "--wiki", str(ROOT / "wiki.toml"), "status"], capture_output=True, text=True, encoding="utf-8", cwd=T, env=env)
check(r.returncode == 0 and f"{GONE}: " in r.stdout and f"{GONER}: " in r.stdout, f"python -m litwik.removal --wiki <wiki.toml> status, from another folder ({(r.stdout + r.stderr).strip()[:200]})")

print("\n== 13. A paper that comes back is fetched over its own files, which stay as they are")
from litwik import batch, fetch_paper, jats_text  # noqa: E402

REMOTE = {f"{fetch_paper.S3}/PMC2.1/PMC2.1.xml": jats(GONE, (KEEP,), said="The publisher's later text, which must not replace the filed one."),
          f"{fetch_paper.S3}/PMC2.1/PMC2.1.pdf": b"%PDF-1.7 another copy\n%%EOF\n", f"{fetch_paper.S3}/PMC2.1/fig-{GONE}.jpg": b"another copy of the figure"}
asked_for = []


def network(url: str, method: str = "GET") -> tuple[int, bytes]:
    """Stands in for fetch_paper's requests: OpenAlex, NCBI's listing, and the files, all different from those in raw/."""
    asked_for.append(url)
    if url.startswith(fetch_paper.OPENALEX):
        return 200, json.dumps({"doi": f"https://doi.org/{DOI[GONE]}", "type": "article", "ids": {"pmcid": "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC2"}, "locations": []}).encode()
    if "list-type=2" in url:
        return 200, "".join(f"<Contents><Key>{u.split('.com/')[1]}</Key><Size>{len(b)}</Size></Contents>" for u, b in REMOTE.items()).encode()
    return (200, REMOTE[url]) if url in REMOTE else (404, b"")


def litwik_here(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    tool = {"fetch_paper": fetch_paper, "jats_text": jats_text}[args[0]]
    o, argv = io.StringIO(), sys.argv
    sys.argv = [f"litwik {args[0]}", *args[1:]]
    try:
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o):
            code = tool.main()
    finally:
        sys.argv = argv
    fetch_log.append((args[0], o.getvalue()))
    return subprocess.CompletedProcess(args, code, o.getvalue(), "")


fetch_log: list[tuple[str, str]] = []
fetch_paper.request, batch.litwik = network, litwik_here
b = batch.bdir("back")
(b / "keys.tsv").write_text(f"{GONE}\t{DOI[GONE]}\t{PMCID[GONE]}\n", encoding="utf-8")
code = quiet(batch.cmd_fetch, "back")
got = json.loads((b / "fetch.json").read_text(encoding="utf-8"))[GONE]
check(asked_for and {k: v for k, v in files().items() if k.startswith("raw/")} == RAW, "`batch fetch` over files already in raw/ leaves every one of them as it was")
check(code == 0 and got["exit"] == 0 and got["xml"] and got["pdf"] and got["images"] == 1 and got["text"], f"and counts them as fetched ({got})")
text = (b / "text" / f"{GONE}.txt").read_text(encoding="utf-8")
check(SAID[GONE] in text and "later text" not in text, "the reader's text comes from the file in raw/")
check("already in raw/, kept" in fetch_log[0][1] and [t for t, _ in fetch_log] == ["fetch_paper", "jats_text"], f"fetch_paper says that it kept them ({fetch_log[0][1].strip()[:200]})")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)
