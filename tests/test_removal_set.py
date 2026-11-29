"""Tests for taking a set of papers out of the wiki together, each page edited once (removal_set.py).

Run:  litwik's Python:  python tests/test_removal_set.py

Everything happens in one small wiki and knowledge base built in a temp folder, with no network and no model: index
rows are built from small JATS files without embeddings (made-up vectors stand in for them), and a script
(removal_set_script.py) stands in for the workflow's editors. No real wiki or database is read or written. Exit code 0
when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))
T = Path(tempfile.mkdtemp(prefix="litwik_removal_set_test_")).resolve()
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
ROOT, KB = T / "vault", T / "kb"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_HOME": str(T / "home"), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


WIKI = ROOT / "wiki"
for sub in ("raw/papers", "raw/inbox", "wiki/sources", "wiki/concepts", "wiki/circuits", "wiki/methods", "wiki/debates", "wiki/hubs", "config", "discovery"):
    (ROOT / sub).mkdir(parents=True)
KB.mkdir()
(ROOT / "wiki.toml").write_text(f'name = "rs"\ntitle = "Removal set test"\n[kb]\ndir = "{KB.as_posix()}"\n[files]\nscope = "config/scope.json"\n'
                                'gold = "config/gold.jsonl"\n', encoding="utf-8")

# Three auditory papers (the core). Of the others, VIS, MODEL (whose citekey begins with VIS's) and OLF have fewer than two
# ties to them and leave; TIED has three ties and stays; KEPT has none and stays on the human's word.
A1, A2, A3 = "aud-2019-tones", "aud-2020-pupil", "aud-2021-run"
VIS, MODEL, OLF, TIED, KEPT = "vis-2018-gain", "vis-2018-gain-model", "olf-2017-sniff", "vis-2016-running", "som-2015-whisk"
ALL = (A1, A2, A3, VIS, MODEL, OLF, TIED, KEPT)
GOING = sorted((VIS, MODEL, OLF))
DOI = {k: f"10.6000/{k}" for k in ALL}
OPENALEX = {k: f"W{i}" for i, k in enumerate(ALL, 1)}
AUTHORS = {A1: "[Aud AB, Other C]", A2: "[Pup D, Other C]", A3: "[Run E, Other C]", VIS: "[Vis AB, Other C]", MODEL: "[Model E, Vis AB]",
           OLF: "[Olf F, More G]", TIED: "[Tied H, More G]", KEPT: "[Kept J, More G]"}
AREA = {A1: "a1", A2: "a1", A3: "a1", VIS: "v1", MODEL: "v1", OLF: "olfactory", TIED: "v1", KEPT: "s1"}
SAID = {k: f"Running changed sensory responses in the {k} study of mice." for k in ALL}
CITES = {A1: (VIS, TIED, OLF), A2: (TIED, A1), A3: (TIED,), VIS: (MODEL,), MODEL: (VIS,), OLF: (A1,), TIED: (), KEPT: (VIS,)}
(ROOT / "config" / "scope.json").write_text(json.dumps({"rules": "test", "focus": {"core": "the auditory system", "tags": ["area/a1"], "ties": 2, "keep": [KEPT]}}),
                                            encoding="utf-8")


def jats(key: str) -> bytes:
    refs = "".join(f'<ref id="R{i}"><element-citation><article-title>{c}</article-title><pub-id pub-id-type="doi">{DOI[c]}</pub-id></element-citation></ref>'
                   for i, c in enumerate(CITES[key], 1))
    xref = "".join(f'<xref ref-type="bibr" rid="R{i}">{i}</xref>' for i in range(1, len(CITES[key]) + 1))
    return (f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta><article-id pub-id-type="doi">{DOI[key]}</article-id>'
            f"<title-group><article-title>The {key} paper</article-title></title-group><abstract><p>An abstract of {key}.</p></abstract></article-meta></front>"
            f"<body><sec><title>Results</title><p>{SAID[key]} {xref}</p><p>Pupil size was not measured in this study of {key}.</p></sec>"
            f'<fig id="F1"><label>Figure 1</label><caption><p>Responses of {key}.</p></caption><graphic xlink:href="fig-{key}.jpg"/></fig></body>'
            f"<back><ref-list>{refs}</ref-list></back></article>").encode()


for key in ALL:
    (ROOT / "raw" / "papers" / f"{key}.xml").write_bytes(jats(key))


def page(path: str, fm: dict, body: str, nl: str = "\r\n") -> Path:
    text = "\n".join(["---", *[f"{k}: {v}" for k, v in fm.items()], "---", "", body.strip("\n"), ""])
    out = WIKI / path
    out.write_bytes(text.replace("\n", nl).encode("utf-8"))
    return out


def source(key: str, body: str = "", **more) -> Path:
    return page(f"sources/{key}.md", {
        "type": "source", "title": f"The {key} paper", "created": "2026-11-01", "updated": "2026-11-01",
        "tags": f"[state/locomotion, area/{AREA[key]}, species/mouse]", "citekey": key, "authors": AUTHORS[key], "year": key.split("-")[1],
        "journal": "Test Journal", "doi": DOI[key], "pmid": "null", "pmcid": "null", "openalex": OPENALEX[key], "source_kind": "primary", "species": "[mouse]",
        "areas": "[A1]", "state_variables": "[locomotion]", "methods": "[ephys]", "raw": f"raw/papers/{key}.xml", "evidence_basis": "full-text",
        "figures": "none", "human_reviewed": "false"} | more, f"# The {key} paper\n\n{body}")


SOURCE = {A1: source(A1, f"Tones.\n\n## Connections\n- Supports: [[{A2}]]\n- Conflicts with: [[{OLF}]] (sniffing)\n- Concepts: [[state-gain]]"),
          A2: source(A2, "Pupil.\n\n## Connections\n- Concepts: [[state-gain]]"), A3: source(A3, "Running.\n\n## Connections\n- Concepts: [[state-gain]]"),
          VIS: source(VIS, f"Gain.\n\n## Connections\n- Extends: [[{MODEL}]]\n- Concepts: [[state-gain]]"),
          MODEL: source(MODEL, f"A model.\n\n## Connections\n- Supports: [[{VIS}]]"), OLF: source(OLF, "Sniffing.\n\n## Connections\n- Concepts: [[state-gain]]"),
          TIED: source(TIED, "Running in V1.\n\n## Connections\n- Concepts: [[state-gain]]"),
          KEPT: source(KEPT, f"Whisking.\n\n## Connections\n- Supports: [[{VIS}]]\n- Concepts: [[state-gain]]")}
GAIN = page("concepts/state-gain.md", {
    "type": "concept", "title": "State gain", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[state/locomotion, area/a1]",
    "sources": f"[{A1}, {A2}, {VIS}, {MODEL}, {OLF}, {TIED}]", "topic_tags": "[state/locomotion]"}, f"""
# State gain

**Summary:** Running lowers tone responses in mouse A1 ([[{A1}|Aud 2019]]; [[{VIS}|Vis 2018]], Fig. 2c) and raises gain in V1 ([[{TIED}|Tied 2016]]).

## Definition / scope

Running and sensory responses.

## Evidence

### In auditory cortex

Tone responses fall with running ([[{A1}|Aud 2019]], Fig. 1a). Pupil tracks the fall ([[{A2}|Pup 2020]]; [[{VIS}|Vis 2018]]; [[{MODEL}|Model 2018]]).

- A model reproduces the gain ([[{MODEL}|Model 2018]]).
- Deep neurons did not change ([[{A2}|Pup 2020]]).

| Paper | Direction |
|---|---|
| [[{A1}\\|Aud 2019]] | down |
| [[{VIS}\\|Vis 2018]] | up |

### In visual cortex and the bulb

Gain rises in V1 ([[{VIS}|Vis 2018]], Fig. 3). Sniffing does the same in the bulb ([[{OLF}|Olf 2017]]).

![[{VIS}-fig1.jpg]]

### Across areas

Gain rises with running in V1 ([[{TIED}|Tied 2016]]). Unlike in A1 ([[{A1}|Aud 2019]]), the bulb follows sniffing ([[{OLF}|Olf 2017]]; [[{TIED}|Tied 2016]]).

## Evidence table
<!-- litwik:generated start: findings -->
<!-- litwik:generated end -->

## Contradictions and open questions

> [!warning] Contradiction
> A1 falls and V1 rises ([[{A1}|Aud 2019]]; [[{VIS}|Vis 2018]]; [[{TIED}|Tied 2016]]).

> [!warning] Contradiction
> The model and the data differ ([[{VIS}|Vis 2018]]; [[{MODEL}|Model 2018]]).

> [!question] Open question
> Does pupil explain it ([[{A2}|Pup 2020]])?

> [!question] Open question
> Is sniffing a movement ([[{OLF}|Olf 2017]])?

> [!note] Confound
> Arousal was not measured.

## Related

- [[visual-path]]
""")
PATH = page("circuits/visual-path.md", {
    "type": "circuit", "title": "Visual path", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[area/v1]",
    "sources": f"[{VIS}, {TIED}]", "topic_tags": "[area/v1]"}, f"""
# Visual path

**Summary:** V1 and running ([[{TIED}|Tied 2016]]).

## Evidence

Running raises V1 gain ([[{TIED}|Tied 2016]]; [[{VIS}|Vis 2018]]).

## Evidence table
<!-- litwik:generated start: findings -->
<!-- litwik:generated end -->

## Related

- [[state-gain]]
""", nl="\n")  # a page with LF line endings among pages with CRLF
METHOD = page("methods/test-method.md", {  # its evidence table holds a leaving paper; its text cites none
    "type": "method", "title": "Test method", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[method/ephys]", "sources": f"[{A1}]",
    "topic_tags": "[method/ephys]"}, f"""
# Test method

**Summary:** Recording while running ([[{A1}|Aud 2019]]).

## Evidence table
<!-- litwik:generated start: findings -->
<!-- litwik:generated end -->

## Related

- [[visual-path]]
""", nl="\n")
DEBATE = page("debates/debate-gain.md", {  # lists leaving papers in `sources` alone
    "type": "debate", "title": "Is it gain", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[status/contested]",
    "sources": f"[{A1}, {VIS}, {OLF}]", "topic_tags": "[state/arousal]"}, f"""
# Is it gain

**Current verdict:** insufficient evidence. One study ([[{A1}|Aud 2019]]).

## Related

- [[state-gain]]
""")
page("hubs/hub-locomotion.md", {"type": "hub", "title": "Locomotion", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]", "hub_tags": "[state/locomotion]"},
     "# Locomotion\n\n**Scope:** Running.\n\n## Topic pages\n<!-- litwik:generated start: topics -->\n<!-- litwik:generated end -->\n## Papers\n"
     "<!-- litwik:generated start: papers -->\n<!-- litwik:generated end -->", nl="\n")
OVERVIEW = page("overview.md", {"type": "overview", "title": "Overview", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]", "sources": f"[{A1}, {VIS}]"},
                f"# Overview\n\nRunning changes responses ([[{A1}|Aud 2019]]; [[{VIS}|Vis 2018]]).\n\nSee [[state-gain]], [[debate-gain]], [[test-method]], "
                "[[pdf-checklist]], [[reading-queue]].")
page("reading-queue.md", {"type": "meta", "title": "Reading queue", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]"},
     "# Reading queue\n\n- [ ] Follows up Vis 2018.")  # names it without a link: nothing breaks
CHECKLIST = page("pdf-checklist.md", {"type": "meta", "title": "PDF checklist", "created": "2026-11-01", "updated": "2026-11-01", "tags": "[]"}, f"""
# PDF checklist

## Still needed (4)

| Citekey | What's filed | What's missing | Publisher (DOI) | Free copy |
|---|---|---|---|---|
| [[{A1}]] | XML | PDF (figures) | doi | PMC |
| [[{VIS}]] | XML | PDF (figures) | doi | PMC |
| [[{OLF}]] | XML | PDF (figures) | doi | PMC |
| [[{TIED}]] | XML | PDF (figures) | doi | PMC |

## Filed from the inbox

- [[{VIS}]] and [[{MODEL}]] (2026-11-01): two files filed.
- [[{A2}]] (2026-11-01): one file filed.
""")
(ROOT / "index.md").write_bytes(b"# Index\r\n\r\nStats (2026-11-01): old.\r\n\r\n## Overview\r\n- [[overview]]: start\r\n\r\n## Concepts\r\n\r\n## Circuits\r\n"
                                b"- [[visual-path]]: written by hand, from Tied and Vis\r\n")
(ROOT / "config" / "gold.jsonl").write_text(json.dumps({"q": "Does gain rise?", "citekey": VIS, "must": "gain"}) + "\n", encoding="utf-8")

import numpy as np  # noqa: E402
import removal_set_script as script  # noqa: E402

from litwik import build, claims, common, discover, findings, topics, vectors, wikiindex  # noqa: E402
from litwik import removal as R  # noqa: E402
from litwik import removal_set as RS  # noqa: E402

assert common.VAULT == ROOT and common.DB_PATH.is_relative_to(T) and RS.WORK == KB / "removal" / "sets", (common.VAULT, common.DB_PATH)
index_for_real = wikiindex.index
wikiindex.index = lambda pages=None, **how: index_for_real(pages=pages, embed=False)  # no model


def quiet(fn, *args, **how):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **how)


def fake_vectors(conn) -> None:
    """Made-up embeddings for the passages that have none (the model is never loaded)."""
    missing = [i for (i,) in conn.execute("SELECT p.id FROM passages p LEFT JOIN passage_codes c ON c.id = p.id WHERE c.id IS NULL")]
    if missing:
        vectors.put(conn, "passage", missing, np.ones((len(missing), common.EMBED_DIM)))
    conn.commit()


quiet(build.build, list(ALL), embed=False)
conn = common.connect()
claims.migrate(conn)
findings.migrate(conn)
topics.migrate(conn)
fake_vectors(conn)
for key in ALL:
    for gid in ("G1", "G2"):
        conn.execute("INSERT INTO general_findings (citekey, gid, statement, species, area, layer, cell_type, state_variable, direction, figure, other_states, "
                     "evidence, interpretations, check_note, verified_evidence, verified_support, model) VALUES (?, ?, ?, 'mouse', 'A1', '', '', 'locomotion', "
                     "'decrease', 'Fig. 1', 'pupil not measured', 'c001', '', '', 1, 1, 'test')", (key, gid, f"{gid} of {key}: running changes responses."))
    conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, figure, direction, state_variable, verified_span, verified_support, support_verdict, "
                 "version, context_pids, gid, role) VALUES (?, 'c001', 'finding', ?, ?, ?, '', 'decrease', 'locomotion', 1, 1, 'supported', 'published', '', 'G1', "
                 "'main')", (key, SAID[key], SAID[key], f"{key}#p1"))
ids = {k: conn.execute("SELECT id FROM claims WHERE citekey = ?", (k,)).fetchone()[0] for k in ALL}
conn.execute("INSERT INTO claim_relations VALUES (?, ?, 'supports', 0.9, 'e', 's', '2026-11-01')", (ids[VIS], ids[A1]))
conn.execute("INSERT INTO claim_relations VALUES (?, ?, 'supports', 0.9, 'e', 's', '2026-11-01')", (ids[MODEL], ids[VIS]))
# links: staying-leaving, leaving-leaving (either order), staying-staying
LINKS = [(A1, "G1", VIS, "G1", "conflicts"), (VIS, "G1", MODEL, "G1", "extends"), (MODEL, "G2", OLF, "G1", "unrelated"), (OLF, "G2", VIS, "G2", "qualifies"),
         (A1, "G1", TIED, "G1", "conflicts"), (TIED, "G1", VIS, "G1", "replicates")]
for a, ga, b, gb, how in LINKS:
    conn.execute("INSERT INTO finding_links (citekey_a, gid_a, citekey_b, gid_b, relation, confidence, note, evidence_a, evidence_b, model, created) VALUES "
                 "(?, ?, ?, ?, ?, 0.83, 'a note', 'c001', 'c001', 'test', '2026-11-01 10:00')", (a, ga, b, gb, how))
MEMBERS = [("state-gain", A1, "G1"), ("state-gain", A2, "G1"), ("state-gain", VIS, "G1"), ("state-gain", VIS, "G2"), ("state-gain", MODEL, "G1"),
           ("state-gain", OLF, "G1"), ("state-gain", TIED, "G1"), ("visual-path", VIS, "G1"), ("visual-path", VIS, "G2"), ("visual-path", MODEL, "G1"),
           ("visual-path", TIED, "G1"), ("test-method", A1, "G1"), ("test-method", OLF, "G2")]
conn.executemany("INSERT INTO topic_members VALUES (?, ?, ?, 'why it is here', '2026-11-01 10:00')", MEMBERS)
conn.executescript(common.CANDIDATES_DDL)
for key in ALL:
    conn.execute("INSERT INTO candidates (openalex, doi, title, year, type, paper_kind, cited_by, status, decision, citekey, screened_by, reason) VALUES "
                 "(?, ?, ?, ?, 'article', 'primary', 10, 'screened', 'include', ?, 'corpus', 'already ingested')",
                 (OPENALEX[key], DOI[key], f"The {key} paper", int(key.split("-")[1]), key))
conn.commit()
for key in ALL:
    claims.recheck(conn, key)  # (as a build leaves them)
quiet(topics.cmd_compile, conn, [])
quiet(topics.cmd_index, conn)
LF_PAGES = (PATH, METHOD, WIKI / "hubs" / "hub-locomotion.md")
for path in (GAIN, DEBATE, OVERVIEW, ROOT / "index.md", *LF_PAGES):  # (written with this machine's line endings just now)
    data = path.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(data if path in LF_PAGES else data.replace(b"\n", b"\r\n"))
quiet(wikiindex.index)
conn.close()
OUT = KB / "topics" / "out"  # an earlier integration's output of one of the pages, already published
OUT.mkdir(parents=True)
(OUT / GAIN.name).write_bytes(GAIN.read_bytes())


# ------------------------------------------------------------------------------------------------------------ what there is
def files(root: Path = ROOT) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


CONTENT = ("topic_members", "finding_links", "claims", "general_findings", "claim_relations", "candidates")


def rows(*tables: str) -> dict[str, list[tuple]]:
    c = common.connect()
    out = {t: sorted((tuple(r) for r in c.execute(f"SELECT * FROM {t}")), key=repr) for t in tables}
    c.close()
    return out


def text_rows() -> dict[str, list[tuple]]:
    """The index rows as they read: without row ids and build times, which a rebuild gives anew."""
    c = common.connect()
    out = {"papers": sorted(tuple(r) for r in c.execute("SELECT citekey, title, cite, doi, version, parsed_file FROM papers")),
           "passages": sorted(tuple(r) for r in c.execute("SELECT pid, citekey, kind, section, label, text, image, ord FROM passages")),
           "refs": sorted(tuple(map(str, r)) for r in c.execute("SELECT * FROM refs")),
           "vectors": [(c.execute("SELECT count(*) FROM passage_codes").fetchone()[0], c.execute("SELECT count(*) FROM passages").fetchone()[0])],
           "found": sorted(r[0] for r in c.execute("SELECT p.pid FROM passages_fts f JOIN passages p ON p.id = f.rowid WHERE passages_fts MATCH 'running'"))}
    c.close()
    return out


def n(sql: str, *args) -> int:
    c = common.connect()
    got = c.execute(sql, args).fetchone()[0]
    c.close()
    return got


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = RS.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue()


def apply(**how) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            code = RS.cmd_apply(NAME, **how)
        except KeyboardInterrupt:
            code = "interrupted"
    return code, out.getvalue()


def lf(path: Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def progress() -> dict:
    return json.loads(sorted(HOME.glob("*/progress.json"))[-1].read_text(encoding="utf-8"))


def rebuild_here(citekey: str) -> tuple[bool, str]:
    """litwik build without a model, in this process; made-up vectors stand in for the embeddings."""
    quiet(build.build, [citekey], embed=False)
    c = common.connect()
    fake_vectors(c)
    c.close()
    return True, "built"


R.rebuild = rebuild_here
R.paperindex.refresh = RS.paperindex.refresh = lambda keys: None
NAME, REASON = "focus-test", "out of focus: fewer than 2 citation ties to auditory papers in scope"
HOME = KB / "removal" / "sets" / NAME
START, START_ROWS, START_TEXT = files(), rows(*CONTENT), text_rows()
DB = common.DB_PATH.read_bytes()

print("== 1. Plan: the set, the pages, the rows; nothing in the wiki or the database changes")
code, out = run("plan", NAME, "--out-of-focus", "--reason", REASON)
plan = json.loads((HOME / "plan.json").read_text(encoding="utf-8"))
check(code == 0 and plan["keys"] == GOING, f"the papers out of focus are the set: {plan['keys']} (the one with three ties and the human's keep stay)")
check(plan["papers"][VIS]["ties"] == 1 and plan["papers"][MODEL]["ties"] == 0 and plan["papers"][OLF]["ties"] == 1, "each with its ties")
by = {e["page"]: e for e in plan["pages"]}
check(sorted(by) == sorted(["state-gain", "visual-path", "overview", A1, KEPT]), f"pages to edit: two topic pages, the overview and two source pages that link to them ({sorted(by)})")
check(by["state-gain"]["papers"] == {MODEL: 3, OLF: 3, VIS: 7} and by["state-gain"]["kind"] == "topic", f"each page with its papers and places ({by['state-gain']['papers']})")
check(all(VIS in m["papers"] and MODEL not in m["papers"] for m in by["overview"]["mentions"]), "a citekey that begins with another's is not taken for it")
check([e["page"] for e in plan["sources_only"]] == ["debate-gain"], "a page that lists them in `sources` alone needs no edit")
check(plan["evidence"] == {"state-gain": {"going": 4, "total": 7}, "visual-path": {"going": 3, "total": 4}, "test-method": {"going": 1, "total": 2}},
      f"evidence rows that go, per page ({plan['evidence']})")
check(plan["nearly_emptied"] == ["visual-path", "state-gain", "test-method"] and "visual-path 3 of 4" in out, "the pages that lose half or more of their rows are named, the emptiest first")
check(plan["tables"] == ["state-gain", "test-method", "visual-path"], "evidence tables to compile, also on a page that needs no edit")
check([x["page"] for x in plan["named"]] == ["reading-queue"], "a page that names one without a link is listed, not edited")
args = json.loads((HOME / "args.json").read_text(encoding="utf-8"))
check(args["name"] == NAME and [p["page"] for p in args["pages"]] == ["state-gain", "visual-path", A1, "overview", KEPT] and not any(p["edited"] for p in args["pages"])
      and len(json.dumps(args)) < 2000, "args.json lists the pages for the workflow, and is short")
told = json.loads((HOME / "in" / "state-gain.json").read_text(encoding="utf-8"))
check([p["citekey"] for p in told["papers"]] == GOING and told["papers"][1]["its_findings_on_this_page"][0]["statement"].startswith("G1 of vis-2018-gain:")
      and told["evidence_table_rows"] == {"of_the_leaving_papers": 4, "in_all": 7} and len(told["callouts_that_cite_them"]) == 3,
      "in/<page>.json tells the editor the papers, their findings on the page, the places and the callouts")
check((HOME / "in" / "state-gain.md").read_bytes() == GAIN.read_bytes(), "in/<page>.md is the page as it is")
check(files() == START and common.DB_PATH.read_bytes() == DB, "nothing in the wiki and not a byte of the database changed")
keyfile = T / "keys.txt"
keyfile.write_text(f"{VIS}\n{OLF}  # a comment\nnot-in-the-wiki-2020\n", encoding="utf-8")
code, out = run("plan", "by-keys", "--keys", str(keyfile), "--reason", "two by name")
check(code == 0 and json.loads((KB / "removal" / "sets" / "by-keys" / "plan.json").read_text(encoding="utf-8"))["keys"] == [OLF, VIS]
      and "not-in-the-wiki-2020" in out, "a set can be named in a file; a key with no source page is left out and named")
shutil.rmtree(KB / "removal" / "sets" / "by-keys")
approved = T / "approved.json"
approved.write_text(json.dumps({"keys": [VIS, OLF, TIED]}), encoding="utf-8")
code, out = run("plan", "within-test", "--out-of-focus", "--within", str(approved), "--reason", REASON)
w = json.loads((KB / "removal" / "sets" / "within-test" / "plan.json").read_text(encoding="utf-8"))
check(code == 0 and w["keys"] == sorted([VIS, OLF]) and w["chosen"] == "out-of-focus" and w["waiting"] == [MODEL] and w["not_out_of_focus"] == [TIED]
      and "wait for the human" in out, "--within: only the approved papers out of focus; one out of focus but not approved waits, one approved but in focus stays")
check(run("plan", "within-keys", "--keys", str(keyfile), "--within", str(approved))[0] == 1 and not (KB / "removal" / "sets" / "within-keys").exists(),
      "--within goes with --out-of-focus only")
shutil.rmtree(KB / "removal" / "sets" / "within-test")
check(files() == START and common.DB_PATH.read_bytes() == DB, "and planning changed nothing in the wiki or the database")

print("\n== 2. Check")
code, out = run("check", NAME)
check(code == 1 and out.count("no out/") == 5, "without edited pages the check fails for each")
done = script.edit_all(R, RS, NAME)
code, out = run("check", NAME)
check(code == 0 and "all pass" in out, f"the script's pages pass ({[x for x in out.splitlines() if 'problem' in x or x.startswith('  -')]})")
check(f"blind checks: 0 of {len(done)} edited pages approved; no verdict on the page as it stands: {', '.join(sorted(done))} (`apply` refuses these)" in out,
      "the check of the whole plan ends with what `apply` will ask of the blind checks: none has approved these pages yet")
new = lf(HOME / "out" / "state-gain.md")
check(not any(k in new.split("litwik:generated start")[0] for k in (VIS, OLF)) and "Model 2018" not in new, "the leaving papers are gone from the edited page")
check(f"([[{A1}|Aud 2019]]) and raises gain in V1 ([[{TIED}|Tied 2016]])." in new and f"Pupil tracks the fall ([[{A2}|Pup 2020]])." in new,
      "a sentence that others support keeps them, without the leaving papers and their figure panel")
check("### In visual cortex and the bulb" not in new and "### Across areas" in new and "The model and the data differ" not in new
      and "Is sniffing a movement" not in new and f"> A1 falls and V1 rises ([[{A1}|Aud 2019]]; [[{TIED}|Tied 2016]])." in new
      and "> Does pupil explain it" in new, "a heading, a callout and a question that rested on them alone went; the others stayed")
check(f"sources: [{A1}, {A2}, {TIED}]" in new, "`sources` lost them")
check("cited less often" not in out, "and no citation of a staying paper was lost")
good = (HOME / "out" / "state-gain.md").read_bytes()


def tampered(old: str, new_: str, expect: str, label: str, fails: int = 1) -> None:
    text = good.decode("utf-8")
    assert old in text, old
    (HOME / "out" / "state-gain.md").write_bytes(text.replace(old, new_, 1).encode("utf-8"))
    code, out = run("check", NAME, "--pages", "state-gain")
    check(code == fails and expect in out, f"{label} ({[x.strip() for x in out.splitlines() if x.startswith('  -') or expect in x][:2]})")


tampered("Tone responses fall with running", f"Gain rises ([[{VIS}|Vis 2018]]). Tone responses fall with running", "still links to it", "a link to a leaving paper left behind fails")
tampered("- Deep neurons did not change", "- Vis 2018 says otherwise.\n- Deep neurons did not change", "still names it", "and so does its name without a link")
tampered(f"Tone responses fall with running ([[{A1}|Aud 2019]], Fig. 1a).", "Tone responses fall with running.", f"names no leaving paper, and its citation of {A1} is lost",
         "a citation of a staying paper lost from a sentence that named no leaving paper fails")
tampered(f"- Deep neurons did not change ([[{A2}|Pup 2020]]).\n", "", f"went though it names no leaving paper, with its citation of {A2}",
         "one lost with a sentence that went whole is noted for the checker, who judges whether it rested on a leaving paper", 0)
tampered("- Deep neurons did not change", "- Deep neurons stayed the same", "though it does not name the paper", "a sentence reworded though it names no leaving paper is noted for the checker", 0)
tampered(f"; [[{TIED}|Tied 2016]]).\n\n> [!question]", ").\n\n> [!question]", f"{TIED} (1 fewer)", "a citation lost where a leaving paper was named is noted too", 0)
tampered(f"> [!question] Open question\n> Does pupil explain it ([[{A2}|Pup 2020]])?\n\n", "", "open question lost or changed", "an open question that names none of them lost fails")
tampered("## Related", f"A new claim ([[{A3}|Run 2021]]).\n\n## Related", f"cites {A3}, which the page did not", "a paper newly cited fails")
tampered("<!-- litwik:generated end -->", "| a row |\n<!-- litwik:generated end -->", "a generated region was changed", "a generated region changed fails")
tampered(f"sources: [{A1}, {A2}, {TIED}]", f"sources: [{A1}, {TIED}]", "`sources` changed beyond", "`sources` without a staying paper fails")
(HOME / "out" / "state-gain.md").write_bytes(good)

print("\n== 3. Apply refuses what it should, and changes nothing")
BEFORE_APPLY = files(T)


def refused(label: str, expect: str, but: tuple[str, ...] = (), **how) -> None:
    code, out = apply(**how)
    same = {k: v for k, v in files(T).items() if "/review/" not in k and k not in but} == {k: v for k, v in BEFORE_APPLY.items() if "/review/" not in k and k not in but}
    check(code == 1 and expect in out and same and not list(HOME.glob("*/progress.json")), f"{label}: refused, nothing changed ({out.strip().splitlines()[-1][:110]})")


UNSEEN = "no blind check has approved the edited pages as they stand: "
refused("pages no blind check has ruled on", UNSEEN + ", ".join(sorted(done)) + " (")
check(apply(dry_run=True)[0] == 1 and apply(dry_run=True, force=True)[0] == 0 and files(T) == BEFORE_APPLY, "a dry run refuses them too, and --force passes over it")
check(script.approve_all(RS, NAME) == done, "(the script approves every page, in place of the blind checkers)")
check(run("check", NAME)[1].rstrip().endswith(f"blind checks: {len(done)} of {len(done)} edited pages approved"), "(and the check says that every page is approved)")
BEFORE_APPLY = files(T)
code, out = apply(dry_run=True)
check(code == 0 and "dry run" in out and files(T) == BEFORE_APPLY, "a dry run says what would happen and writes nothing")
verdict, edited_page = HOME / "review" / "visual-path.json", HOME / "out" / "visual-path.md"
verdict.write_text('{"approve": false, "problems": []}', encoding="utf-8")
refused("a page the blind checker did not approve", "did not approve")
script.approve_all(RS, NAME, ["visual-path"])
later = time.time() + 5
os.utime(edited_page, (later, later))
code, out = apply()
check(code == 1 and UNSEEN + "visual-path (" in out and "did not approve" not in out, "a page edited again after its approval: the approval no longer counts")
verdict.unlink()
refused("a page whose verdict is gone", UNSEEN + "visual-path (")
verdict.write_text('{"approve": tru', encoding="utf-8")
os.utime(verdict, (later, later))
refused("a page whose verdict can't be read", UNSEEN + "visual-path (")
script.approve_all(RS, NAME, ["visual-path"])
(HOME / "out" / "overview.md").unlink()
refused("a page with no edited version", "no edited version in out/: overview", but=(f"kb/removal/sets/{NAME}/out/overview.md",))
script.edit_all(R, RS, NAME, ["overview"])
script.approve_all(RS, NAME, ["overview"])
scope = ROOT / "config" / "scope.json"
kept_scope = scope.read_bytes()
scope.write_text(kept_scope.decode().replace(f'"keep": ["{KEPT}"]', f'"keep": ["{KEPT}", "{OLF}"]'), encoding="utf-8")
discover.scope.cache_clear()  # (the scope file is read once per process)
refused("a paper that is in focus again", "in focus now", but=("vault/config/scope.json",))
scope.write_bytes(kept_scope)
discover.scope.cache_clear()
kept_page = PATH.read_bytes()
PATH.write_bytes(kept_page.replace(b"V1 and running", b"V1 and running, again"))
refused("a page that changed since the plan", "run plan again", but=("vault/wiki/circuits/visual-path.md",))
PATH.write_bytes(kept_page)
c = common.connect()
c.execute("UPDATE claims SET claim = claim || ' More.' WHERE citekey = ?", (OLF,))
c.commit()
refused("a paper read again since the plan", "rows changed since the plan", but=(common.DB_PATH.relative_to(T).as_posix(),))
c.execute("UPDATE claims SET claim = substr(claim, 1, length(claim) - 6) WHERE citekey = ?", (OLF,))
c.commit()
c.close()
BEFORE_APPLY = files(T)
check(rows(*CONTENT) == START_ROWS and files() == START, "(the wiki and the rows are as at the start)")

print("\n== 4. Apply, stopped after every step and among the papers, then gone on with")


def state() -> dict:
    return {"sources": sorted(k for k in GOING if SOURCE[k].is_file()), "members": n("SELECT count(*) FROM topic_members WHERE citekey IN (?, ?, ?)", *GOING),
            "claims": n("SELECT count(*) FROM claims WHERE citekey IN (?, ?, ?)", *GOING), "papers": n("SELECT count(*) FROM papers WHERE citekey IN (?, ?, ?)", *GOING),
            "included": n("SELECT count(*) FROM candidates WHERE decision = 'include' AND citekey IN (?, ?, ?)", *GOING)}


code, out = apply(stop_after="archive")
run_dir = sorted(HOME.glob("*/progress.json"))[-1].parent
kept = json.loads((run_dir / "rows.json").read_text(encoding="utf-8"))
check(code == 2 and files() == START and rows(*CONTENT) == START_ROWS, "after the archive nothing has changed yet")
check(sorted(kept) == GOING and len(kept[VIS]["claims"]) == 1 and len(kept[VIS]["finding_links"]) == 4 and all((run_dir / "files" / "wiki" / "sources" / f"{k}.md").is_file() for k in GOING)
      and (run_dir / "files" / "wiki" / "concepts" / "state-gain.md").read_bytes() == GAIN.read_bytes(), "the archive holds every paper's rows, the source pages and the pages as they were")
check(run("status", NAME)[0] == 1 and "HALF DONE" in run("status", NAME)[1] and run("plan", NAME, "--out-of-focus")[0] == 1, "status says half done, and plan refuses meanwhile")
code, out = apply(stop_after="pages")
s = state()
check(code == 2 and VIS not in lf(GAIN).split("litwik:generated start")[0] and GAIN.read_bytes().count(b"\r\n") > 20 and b"\r\n" not in PATH.read_bytes()
      and "updated: " + R.time.strftime("%Y-%m-%d") in lf(GAIN), "1 pages: the edited pages are in the wiki, each with its own line endings and today's date")
check(f"[[{VIS}" in lf(GAIN) and s == {"sources": GOING, "members": 8, "claims": 3, "papers": 3, "included": 3}, "their evidence rows, source pages and records still stand")
check(f"sources: [{A1}]" in lf(DEBATE) and f"[[{VIS}]]" not in lf(SOURCE[KEPT]) and f"[[{OLF}]]" not in lf(SOURCE[A1]) and f"[[{A2}]]" in lf(SOURCE[A1]),
      "the `sources` list of the debate page and the links on two source pages lost them")
code, out = apply(stop_after="links")
check(code == 2 and state()["members"] == 0 and n("SELECT count(*) FROM finding_links") == 1 and not any(k in lf(p) for k in GOING for p in (GAIN, PATH, METHOD))
      and A1 in lf(METHOD) and b"\r\n" not in METHOD.read_bytes(), "2 links: memberships and links dropped, the evidence tables compiled without them")
check(not (OUT / GAIN.name).exists() and (run_dir / "topics-out" / GAIN.name).is_file(), "the page's earlier integration output is set aside")
code, out = apply(stop_at=1)
check(code == "interrupted" and state()["papers"] == 2 and progress()["rows_done"] == [GOING[0]] and "rows" not in progress()["steps"], "3 rows: cut short after one paper")
check("1 of 3 papers dropped" in run("status", NAME)[1], "status says how far it got")
code, out = apply(stop_after="rows")
check(code == 2 and state() | {"sources": 0, "included": 0} == {"sources": 0, "members": 0, "claims": 0, "papers": 0, "included": 0} and progress()["rows_done"] == GOING
      and n("SELECT count(*) FROM refs WHERE target IN (?, ?, ?)", *GOING) == 0 and n("SELECT count(*) FROM claim_relations") == 0,
      "gone on with: all three dropped from the knowledge base, with the citation edges to them")
check(state()["sources"] == GOING and state()["included"] == 3, "the source pages and the records still stand: the works are included, and visibly incomplete")
code, out = apply(stop_after="source")
ck = lf(CHECKLIST)
check(code == 2 and state()["sources"] == [] and "## Still needed (2)" in ck and f"[[{VIS}]]" not in ck and f"- `{VIS}` and `{MODEL}` (2026-11-01)" in ck and f"[[{A2}]] (2026" in ck,
      "4 source: the source pages are gone, their checklist rows too, and a line that linked two of them names them in plain text")
code, out = apply()
check(code == 0 and "nothing found" in out and progress()["finished"], f"5 finish: nothing of them is left ({[x for x in out.splitlines() if x.startswith('  -')]})")
index = lf(ROOT / "index.md")
hub = lf(WIKI / "hubs" / "hub-locomotion.md")
check(not any(k in hub for k in GOING) and A1 in hub and "- [[visual-path]]: written by hand, from Tied and Vis" in index, "the hub lists them no more; a hand-written index line stays")
check(n("SELECT count(*) FROM wiki_pages WHERE page IN (?, ?, ?)", *GOING) == 0, "their pages left the wiki's search index")
decision = sorted(run_dir.glob("decision-exclude.jsonl"))
lines = [json.loads(x) for x in decision[0].read_text(encoding="utf-8").splitlines()] if decision else []
check(len(decision) == 1 and sorted(d["openalex"] for d in lines) == sorted(OPENALEX[k] for k in GOING) and all(d["screened_by"].startswith("fulltext") and d["decision"] == "exclude"
      and REASON in d["reason"] for d in lines) and "(1 ties, of 2)" in lines[0]["reason"], "ONE decisions file, a line per work, with the reason and the ties")
check(state()["included"] == 3, "the records are still included: the exclusion is the last step, and not this tool's")
c, o = discover.connect(), io.StringIO()
with contextlib.redirect_stdout(o):
    discover.cmd_import(c, [str(decision[0])])
c.close()
check(state()["included"] == 0 and n("SELECT count(*) FROM candidates WHERE decision = 'exclude' AND citekey IN (?, ?, ?)", *GOING) == 3,
      f"`litwik discover import` records the three exclusions, and the records keep their citekeys ({o.getvalue().strip().splitlines()[0]})")
check(run("status", NAME)[0] == 0 and "3 papers removed" in run("status", NAME)[1], "status: removed")
check({k: v for k, v in files().items() if k.startswith("raw/")} == {k: v for k, v in START.items() if k.startswith("raw/")}, "raw/ was never touched")

print("\n== 5. Undo")


def same_as_start(label: str, but_candidates: bool = False) -> None:
    now_files, now_rows = files(), rows(*CONTENT)
    differ = sorted(k for k in set(START) | set(now_files) if START.get(k) != now_files.get(k))
    tables = [t for t in CONTENT if now_rows[t] != START_ROWS[t] and not (but_candidates and t == "candidates")]
    check(not differ and not tables and text_rows() == START_TEXT, f"{label}: every file, row and index row is as at the start ({differ[:4]} {tables})")


code, out = run("undo", NAME, "--dry-run")
check(code == 0 and "dry run" in out and state()["sources"] == [], "a dry run of undo writes nothing")
code, out = run("undo", NAME)
check(code == 0 and "decision-include.jsonl" in out, f"undo puts it back, and writes the decision that includes the works again ({out.strip().splitlines()[-1][:100]})")
same_as_start("after undo", but_candidates=True)
check((OUT / GAIN.name).is_file(), "the integration output is back")
c, o = discover.connect(), io.StringIO()
with contextlib.redirect_stdout(o):
    discover.cmd_import(c, [str(run_dir / "decision-include.jsonl")])
c.execute("UPDATE candidates SET screened_by = 'corpus', reason = 'already ingested', updated = NULL WHERE citekey IN (?, ?, ?)", GOING)
c.execute("UPDATE candidates SET updated = NULL")
c.commit()
c.close()
START_ROWS = rows(*CONTENT)
check(state()["included"] == 3, "and `litwik discover import` includes them again")
check(run("undo", NAME)[0] == 1, "nothing is left to undo")

print("\n== 6. Stopped at every point and undone from there")
for stop in ({"stop_after": "archive"}, {"stop_after": "pages"}, {"stop_after": "links"}, {"stop_at": 2}, {"stop_after": "rows"}, {"stop_after": "source"}, {}):
    code, out = run("plan", NAME, "--out-of-focus", "--reason", REASON)
    edited_kept = "edited already" in out or "edited and approved already" in out
    code1, out1 = apply(**stop)
    code2, out2 = run("undo", NAME)
    label = f"stopped at {stop or 'the end'}" + (", the edited pages kept by the new plan" if edited_kept else ", NO EDITED PAGE KEPT")
    check(code == 0 and code1 in (0, 2, "interrupted") and code2 == 0 and edited_kept, f"{label}: planned, applied so far and undone ({out2.strip().splitlines()[-1][:60]})")
    same_as_start("  then")

print("\n== 7. A page changed after the removal; a plan after one of the papers has left")
run("plan", NAME, "--out-of-focus", "--reason", REASON)
apply()
PATH.write_bytes(PATH.read_bytes().replace(b"V1 and running", b"V1 and running, as a later edit has it"))
code, out = run("undo", NAME)
check(code == 1 and "pages changed since the removal: visual-path" in out and state()["sources"] == [], "undo refuses over a page changed since, and changes nothing")
code, out = run("undo", NAME, "--keep-changed")
check(code == 0 and b"as a later edit has it" in PATH.read_bytes() and state()["sources"] == GOING and state()["members"] == 8, "--keep-changed leaves that page and restores the rest")
PATH.write_bytes(START["wiki/circuits/visual-path.md"])
quiet(topics.cmd_compile, common.connect(), ["visual-path"])
PATH.write_bytes(PATH.read_bytes().replace(b"\r\n", b"\n"))
same_as_start("with the page put back by hand")
quiet(R.cmd_plan, OLF, "one paper on its own")
(R.WORK / OLF / "out" / "state-gain.md").write_bytes(script.edited(R, R.load(GAIN), RS.finder({OLF: {}}), {OLF}))
(R.WORK / OLF / "out" / f"{A1}.md").write_bytes(script.edited(R, R.load(SOURCE[A1]), RS.finder({OLF: {}}), {OLF}))
check(quiet(R.cmd_apply, OLF, "one paper on its own") == 1 and SOURCE[OLF].is_file(), "(litwik.removal refuses its pages too while no blind check has approved them)")
script.approve_all(R, OLF)
code = quiet(R.cmd_apply, OLF, "one paper on its own")
check(code == 0 and not SOURCE[OLF].is_file(), "(one of the three is taken out on its own, by litwik.removal)")
code, out = apply()
check(code == 1 and "run plan again" in out, "the set's plan is stale then, and apply refuses")
code, out = run("plan", NAME, "--out-of-focus", "--reason", REASON)
plan = json.loads((HOME / "plan.json").read_text(encoding="utf-8"))
check(code == 0 and plan["keys"] == sorted((VIS, MODEL)) and "set aside" in out and not (HOME / "out" / "state-gain.md").exists() and (HOME / "out" / "overview.md").is_file(),
      "planned again, the set is the two that are left; the edited pages whose page or papers changed are set aside, the others kept")
check(plan["evidence"]["state-gain"] == {"going": 3, "total": 6}, f"and the rows are counted again ({plan['evidence']})")
script.edit_all(R, RS, NAME, ["state-gain"])
code, out = apply()
check(code == 1 and UNSEEN + "state-gain (" in out, "the page edited again has to be approved again; the pages the new plan kept keep their approvals")
script.approve_all(RS, NAME, ["state-gain"])
code, out = apply()
check(code == 0 and "nothing found" in out and not SOURCE[VIS].is_file() and SOURCE[A1].is_file() and SOURCE[TIED].is_file() and SOURCE[KEPT].is_file(),
      "and the rest of the set is taken out")
check(not any(k in lf(p) for k in GOING for p in WIKI.rglob("*.md") if p.name not in ("reading-queue.md", "pdf-checklist.md")), "no page of the wiki holds any of the three any more")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)
