"""Tests for claim extraction's deterministic side (litwik claims; a wiki's CLAUDE.md, Ingest step 6 and section 9).

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_claims.py

One real JATS XML from that wiki's raw/papers is read as a fixture. Everything else happens in a temp folder: the
knowledge base, the claims working folder and the claims settings are temp files, and module paths are patched there.
Nothing in the wiki or its real knowledge base is written. Exit code 0 when every check passes.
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
T = Path(tempfile.mkdtemp(prefix="litwik_claims_test_"))
os.environ["LITWIK_KB_DIR"] = str(T / "kb")
os.environ["LITWIK_DB"] = str(T / "kb" / "ac.sqlite")
os.environ["LITWIK_NO_WIKIINDEX"] = "1"  # never index wiki pages for search from a test
sys.path.insert(0, str(SRC))
from litwik import build, claims, common, figures, parse  # noqa: E402

REAL = common.VAULT / "raw" / "papers"
PAPERS, ASSETS, SOURCES = T / "raw" / "papers", T / "raw" / "assets", T / "wiki" / "sources"
for d in (PAPERS, ASSETS, SOURCES, T / "kb"):
    d.mkdir(parents=True, exist_ok=True)
assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
for mod in (figures, parse):
    mod.PAPERS, mod.ASSETS = PAPERS, ASSETS
parse.SOURCES = build.SOURCES = SOURCES
claims.WORK = T / "kb" / "claims"
claims.CONFIG = T / "claims.json"
CONFIG_TEXT = json.dumps({
    "kinds": ["finding", "method", "interpretation"], "directions": ["increase", "decrease", "no change", "mixed"],
    "state_variables": ["arousal", "locomotion"], "span_words": [5, 80]})
claims.CONFIG.write_text(CONFIG_TEXT, encoding="utf-8")
CFG = claims.settings()

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg)


def run(argv: list[str]):
    sys.argv = argv
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            code = claims.main()
        except SystemExit as e:
            code = e.code
    return code, out.getvalue()


def jsonl(path: Path, rows: list, raw: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw or "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def verdicts(path: Path, rows: list[dict]) -> Path:
    time.sleep(0.02)  # a verdicts file is written after its claims file
    return jsonl(path, rows)


def ok(**kw):
    return {"verdict": "supported", "problems": [], "note": ""} | kw


print(f"temp folder: {T}")

print("\n== 1. Normalizing and finding spans")
check(claims.normalize("“A” ‘b’ – c d  e­f") == '"A" \'b\' - c d ef', "quotes, dashes, spaces, soft hyphen")
check(claims.normalize("10 µm, Ca²⁺") == claims.normalize("10 μm, Ca2+"), "NFKC: micro sign, superscripts")
text = "Locomotion suppressed tone-evoked responses in L2/3 (n = 17 cells; Fig. 2g). Thalamic responses were unchanged."
check(claims.find_span("Locomotion suppressed tone‑evoked responses in L2/3", text) == (
    "exact", "Locomotion suppressed tone-evoked responses in L2/3"), "exact match across a non-breaking hyphen")
check(claims.find_span("locomotion suppressed tone-evoked responsesin L2/3", text) == (
    "loose", "Locomotion suppressed tone-evoked responses in L2/3"), "loose match returns the passage's own words")
check(claims.find_span("Locomotion enhanced tone-evoked responses", text) is None, "a changed word is not found")
check(claims.locate("ocomotion suppressed tone-evoked", text)[3] is False, "a span starting inside a word is caught")
check(claims.locate("Thalamic responses were unchanged.", text)[3] is True, "a whole sentence is on word edges")
typo = "The “A” state reduced L1–mediated input by −64 mV with 5 µM TTX."
hit = claims.find_span('The "A" state reduced L1-mediated input by -64 mV with 5 μM TTX.', typo)
check(hit == ("exact", typo), f"the stored span is the passage's own characters ({hit and hit[1]!r})")
check(claims.locate("the rate fell", "Overall the rate fell; in L4 the rate fell sharply.")[3],
      "a later whole-word occurrence is found when an earlier one is inside a word")

print("\n== 2. Figure fields and figure IDs")
cases = {
    "Fig. 2c": ["fig2"], "Fig. 2c-e; Fig. 3a": ["fig2", "fig3"], "Extended Data Fig. 3a": ["edfig3"],
    "Supplementary Fig. 4": ["figS4"], "Fig. S4b": ["figS4"], "Figure 1—figure supplement 2": ["fig1-supp2"],
    "Table 1": ["table1"], "Fig. 2c (left, inset)": ["fig2"], "Table S1": ["tableS1"],
    "Supplementary Table 2": ["tableS2"], "Extended Data Table 1": ["edtable1"], "Figure 1S": ["figS1"],
    "Figures 1A–1C": ["fig1"], "Figures 2A and 2D": ["fig2"],
}
for field, want in cases.items():
    got = claims.figure_ids(field)
    check(got == (want, []), f"figure field {field!r} -> {want} (got {got})")
ids, odd = claims.figure_ids("Figs. 2c and 3d")
check(odd == ["3"], "a second figure without its own 'Fig.' is not read silently")
ids, odd = claims.figure_ids("Movie S1")
check(not ids or odd, "a movie is not a figure")
check(claims.figure_ids("KEY RESOURCES TABLE", {"key-resources-table": "KEY RESOURCES TABLE"}) == (["key-resources-table"], []),
      "a field naming a listed figure's label or ID is read")
for label, fid in {"Table S1": "tableS1", "Supplementary Table 2": "tableS2", "Extended Data Table 1": "edtable1",
                   "Table 3": "table3", "Figure 2": "fig2", "Supplementary Fig. 4": "figS4"}.items():
    check(figures.slug(label) == fid, f"figures.slug({label!r}) == {fid!r} (got {figures.slug(label)!r})")

print("\n== 3. A synthetic paper: passages, windows and the span check")
conn = common.connect()
conn.executescript(build.SCHEMA)
build.migrate_papers(conn)
claims.migrate(conn)
CK = "test-2020-synthetic"
long_words = [f"w{i}" for i in range(820)]
long_text = " ".join(long_words)
windows = parse.windows(long_text)
straddle = " ".join(long_words[240:306])  # words 240-305: windows are words 0-299 and 250-549, so neither holds it
check(len(windows) == 4, f"an 820-word paragraph becomes 4 windows (got {len(windows)})")
check(all(claims.find_span(straddle, w) is None for w in windows), "the test span is in no single window")
rows = [(f"{CK}#a1", "abstract", "Abstract", "", "We recorded from mouse auditory cortex during running."),
        (f"{CK}#p1", "body", "Results > State", "", "In awake head-fixed mice, locomotion reduced tone-evoked firing "
                                                    "of L2/3 neurons (n = 17 cells; Fig. 2g)."),
        *[(f"{CK}#p2.{i}", "body", "Results > Long", "", w) for i, w in enumerate(windows, 1)],
        (f"{CK}#p3", "body", "Acknowledgments", "", "We thank the funding agency for the support of this work."),
        (f"{CK}#p4", "body", "Results > Typography", "", typo),
        (f"{CK}#fig2", "figure", "Figures", "Figure 2", "Locomotion suppresses responses. g, Evoked rates, n = 17."),
        (f"{CK}#edfig1", "figure", "Figures", "Extended Data Figure 1", "Pupil diameter during running.")]
conn.execute("INSERT INTO papers (citekey, title, cite, journal, year, version) VALUES (?, 'Synthetic', 'Test 2020', "
             "'J', 2020, 'published')", (CK,))
conn.executemany("INSERT INTO passages (pid, citekey, kind, section, label, text, ord) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 [(pid, CK, kind, sec, lab, txt, n) for n, (pid, kind, sec, lab, txt) in enumerate(rows)])
conn.commit()
paras = claims.paragraphs(conn, CK)
check(paras[f"{CK}#p2"]["text"] == long_text, "windows rebuild the paragraph word for word")
check(list(paras)[:4] == [f"{CK}#a1", f"{CK}#p1", f"{CK}#p2", f"{CK}#p3"], "document order")
figs = claims.figure_set(conn, CK)
check(set(figs) == {"fig2", "edfig1"}, "figure IDs from the legends")


def problems(claim):
    return claims.check_claim(claim, CK, paras, figs, CFG)["problems"]


good = {"id": "c001", "kind": "finding", "claim": "In awake head-fixed mice, locomotion reduced tone-evoked firing of "
        "L2/3 neurons (n = 17 cells).", "span": "In awake head-fixed mice, locomotion reduced tone-evoked firing of L2/3 "
        "neurons (n = 17 cells; Fig. 2g).", "pid": f"{CK}#p1", "figure": "Fig. 2g", "state_variable": "locomotion",
        "direction": "decrease", "context_pids": [f"{CK}#a1"]}
res = claims.check_claim(good, CK, paras, figs, CFG)
check(res["problems"] == [] and res["match"] == "exact" and res["context_pids"] == [f"{CK}#a1"], f"a correct claim passes ({res})")
cross = dict(good, id="c002", claim="A long paragraph runs across a window edge.", span=straddle, pid=f"{CK}#p2.1", figure="",
             context_pids=[])
res = claims.check_claim(cross, CK, paras, figs, CFG)
check(res["problems"] == [] and res["pid"] == f"{CK}#p2", f"a span across a window edge passes, stored by its anchor ({res['problems']})")
check(any("not found in" in p and f"{CK}#p1" in p for p in problems(dict(good, id="c003", pid=f"{CK}#a1"))),
      "a span under the wrong pid names where it is")
for bad, expect in [
    (dict(good, kind="result"), "kind 'result'"), (dict(good, direction="up"), "direction 'up'"),
    (dict(good, state_variable="mood"), "state_variable mood"), (dict(good, figure="Fig. 7c"), "no fig7"),
    (dict(good, figure="Movie 1"), "figure 'Movie 1' not read"), (dict(good, span="locomotion reduced"), "quote at least"),
    (dict(good, span=" ".join(["word"] * 81)), "quote at most"),
    (dict(good, span="In awake head-fixed mice ... neurons (n = 17 cells; Fig. 2g)."), "ellipsis"),
    (dict(good, pid="other-2019-x#p1"), "is not a passage of"), (dict(good, pid=f"{CK}#p9"), "no passage"),
    (dict(good, claim=""), "missing claim"), (dict(good, pid=""), "missing pid"), (dict(good, pid=None), "missing pid"),
    (dict(good, span="wake head-fixed mice, locomotion reduced tone-evoked firing"), "inside a word"),
    (dict(good, context_pids=[f"{CK}#p99"]), "context pid"), (dict(good, context_pids=["other-2019-x#p1"]), "context pid"),
]:
    probs = problems(bad)
    check(any(expect in p for p in probs), f"rejected: {expect} ({'; '.join(probs)[:90]})")
check(problems(dict(good, state_variable="locomotion; arousal", figure="Fig. 2g; Extended Data Fig. 1")) == [],
      "two state variables and two figures pass")
short = dict(good, span="In awake head-fixed mice, locomotion reduced tone-evoked firing of L2/3 neurons", context_pids=[])
check(problems(short) == [], "a number from the cited figure's legend passes (n = 17 is in the fig2 legend)")
check(any("numbers not in" in p for p in problems(dict(short, figure=""))), "the same number with no figure cited fails")
for claim, source, missing in [
    ("tones of 100 ms at 900 ms intervals", "pure tones (100ms duration, 900ms inter-stimulus interval)", []),
    ("a craniotomy 2.3 mm posterior, 4.2 mm lateral", "(coordinates, 2.3mm posterior and 4.2mm lateral to bregma)", []),
    ("a craniotomy 2 mm posterior", "(coordinates, 2.3mm posterior)", ["2"]),
    ("174 of 329 neurons", "(n = 174/329 AC neurons)", []), ("174 of 392 neurons", "(n = 174/329 AC neurons)", ["392"]),
    ("24 sites and 26 sites", "4247, 4383 24,26 19,23", []), ("1,050 axons", "1,050 axons", []), ("1050 axons", "1,050 axons", []),
    ("50 axons", "1,050 axons", ["50"]), ("r = 0.80-0.92", "r=0.8±0.02 and r=0.92±0.01", []), ("p < 0.05", "p < .05", []), ("p < 0.05", "p < 0·05", []),
    ("p = 8.9e-5", "p = 8.9×10−5 KS test", []), ("p = 8.9e-4", "p = 8.9×10−5 KS test", ["4"]), ("p < 1e-5", "p<10−5", []),
    ("p = 5.47e-4", "(paired t-test, P = 5.47.10−4)", []), ("p = 7.58e-4", "p=7.58e- 4", []),
    ("5 mice and 25 cells", "five mice, twenty-five cells", []), ("6 mice", "five mice", ["6"]), ("20 mice", "twenty-five mice", ["20"]),
    ("about 1 s", "for approximately one second", []), ("1 mouse", "one of the factors", ["1"]),
    ("a 16-channel probe", "(NeuroNexus A1x16-100-177-3mm)", []), ("100 x 100 voxels", "100x100 voxels", []),
    ("only the first 565ms", "the full duration of each motif", ["565"]), ("0.32π ± 0.05π radians", "0.32π ± 0.05π radians", []),
    ("2P imaging of L2/3 in C57BL/6 with AAV2/1, GCaMP6s and 5xFAD", "imaging", []), ("trials lasted 1.5secs", "trials lasted 1.5secs", []),
    ("the pattern (Fig. 3e vs 3a)", "the pattern", []), ("1,603/14,172 cells", "1,603/14,172 cells", []), ("layers 2/3 neurons", "layers 2/3", [])]:
    got = claims.numbers_not_in(claim, source)
    check(got == missing, f"numbers of {claim!r} not in {source!r}: {missing}" + ("" if got == missing else f", not {got}"))
res = claims.check_claim(dict(short, figure=""), CK, paras, figs, CFG)
check(res["numbers"] == ["17"] and claims.check_claim(short, CK, paras, figs, CFG)["numbers"] == [], "the check names the numbers that are missing")
res = claims.check_claim(dict(cross, pid=f" {CK}#p2.1 "), CK, paras, figs, CFG)
check(res["problems"] == [] and res["pid"] == f"{CK}#p2", "a pid with stray spaces is stored as its clean anchor")
res = claims.check_claim(dict(good, kind=["finding"], claim="The A state reduced L1-mediated input by 64 mV with 5 μM TTX.", span='The "A" state reduced L1-mediated input by -64 mV with 5 μM TTX.',
                              pid=f"{CK}#p4", figure=""), CK, paras, figs, CFG)
check(res["problems"] == [] and res["span"] == typo, "a kind given as a list is read; the span is stored as the passage has it")

print("\n== 4. prepare, check, import, show, report")
code, out = run(["litwik claims", "prepare", "nobody-1999-x"])
check(code == 1 and "build them first" in out, "prepare refuses a paper that is not in the knowledge base")
out_dir = claims.WORK / "out"
jsonl(out_dir / f"{CK}.claims.jsonl", [good])  # an earlier run's file: prepare must archive it, not overwrite it
code, out = run(["litwik claims", "prepare", CK])
text_file = claims.WORK / "input" / f"{CK}.txt"
check(code == 0 and text_file.exists(), "prepare writes the paper text")
body = text_file.read_text(encoding="utf-8")
check(f"=== {CK}#p2 | body | Results > Long" in body and f"{CK}#p2.1" not in body, "the text cites paragraphs, not windows")
check("We thank the funding agency" not in body and "p3" in out, "back matter is skipped, and named")
check("fig2 = Figure 2" in body and "edfig1 = Extended Data Figure 1" in body, "the figure list is at the top")
block = body.split(f"=== {CK}#p2 |", 1)[1].split("\n\n", 1)[0].splitlines()[1:]
check(len(block) > 5 and max(len(line) for line in block) <= 110, "passage text is wrapped for reading")
check(claims.normalize(" ".join(block)) == long_text, "and the wrapped text is the passage, word for word")
prepared = json.loads((claims.WORK / "input" / f"{CK}.prepared.json").read_text(encoding="utf-8"))
check(prepared["version"] == "published" and prepared["digest"] == claims.passages_digest(paras), "prepare records version and text")
args = json.loads((claims.WORK / "args.json").read_text(encoding="utf-8"))
check(args["papers"][0]["claims"].endswith(f"{CK}.claims.jsonl") and "checker" not in args and "figures" not in args,
      "workflow args: every path in full, and no command line (the agents run litwik's commands through its own tool)")
check(not (out_dir / f"{CK}.claims.jsonl").exists() and list((claims.WORK / "archive").glob(f"*/{CK}.claims.jsonl")),
      "the earlier claims file was archived")

partly = dict(good, id="c004", claim="Locomotion abolished all tone-evoked firing in every layer.")
bad_span = dict(good, id="c005", span="Locomotion increased firing in L4 neurons strongly.")
cfile = jsonl(out_dir / f"{CK}.claims.jsonl", [good, cross, partly, bad_span])
code, out = run(["litwik claims", "check", str(cfile)])
failing = {line.split(":")[0].strip() for line in out.splitlines() if line.startswith("  c")}
check(code == 1 and failing == {"c005"}, f"check names only the failing claim ({failing})")
code, out = run(["litwik claims", "check", str(jsonl(T / f"{CK}.claims.jsonl", [good, cross, dict(cross, id="c001")]))])
check(code == 1 and "duplicate id" in out, "check reports a repeated id")
code, out = run(["litwik claims", "check", str(jsonl(T / f"{CK}.claims.jsonl", [good, cross]))])
check(code == 0 and "all pass" in out, "check exits 0 when every claim passes")
vfile = out_dir / f"{CK}.verdicts.jsonl"
verdicts(vfile, [ok(id="c001", claim_start="In awake head-fixed mice, locomotion reduced"),
                 ok(id="c002", verdict="Supported"),  # no claim_start: accepted, the file being newer
                 ok(id="c004", verdict="partly", problems=["overstated"], note="span says reduced, not abolished"),
                 ok(id="c005", verdict="unsupported", problems=["not-in-span"], note="not in the span"),
                 ok(id="c999")])
code, out = run(["litwik claims", "import", CK, "--model", "m-x", "--verifier", "m-y"])
check(code == 0 and "4 claims; span ok 3" in out and "verified 2" in out and "1 verdicts for unknown ids" in out,
      f"import counts ({out.strip()[:200]})")
stored = {r["cid"]: dict(r) for r in conn.execute("SELECT * FROM claims WHERE citekey = ?", (CK,))}
check(stored["c001"]["verified_span"] == 1 and stored["c001"]["verified_support"] == 1, "c001 verified")
check(stored["c001"]["context_pids"] == f"{CK}#a1", "context passages stored")
check(stored["c002"]["pid"] == f"{CK}#p2", "a window ID is stored as its paragraph anchor")
check(stored["c004"]["verified_span"] == 1 and stored["c004"]["verified_support"] == 0
      and "abolished" in stored["c004"]["support_note"] + stored["c004"]["claim"], "c004 flagged by the support reader")
check(stored["c005"]["verified_span"] == 0 and "not found" in stored["c005"]["span_note"], "c005 flagged by the span check")
check(stored["c001"]["model"] == "m-x" and stored["c001"]["verifier"] == "m-y" and stored["c001"]["version"] == "published",
      "model, verifier and version recorded")
view = [r[0] for r in conn.execute("SELECT cid FROM verified_claims WHERE citekey = ? ORDER BY cid", (CK,))]
check(view == ["c001", "c002"], f"the verified_claims view holds only claims passing both checks ({view})")
ids_before = [r[0] for r in conn.execute("SELECT id FROM claims WHERE citekey = ? ORDER BY id", (CK,))]
code, out = run(["litwik claims", "import"])
ids_after = [r[0] for r in conn.execute("SELECT id FROM claims WHERE citekey = ? ORDER BY id", (CK,))]
check(code == 0 and "skipped: unchanged" in out and ids_after == ids_before, "an unchanged paper is skipped, its rows kept")
code, out = run(["litwik claims", "import", CK, "--force"])
check(code == 0 and conn.execute("SELECT count(*) FROM claims WHERE citekey = ?", (CK,)).fetchone()[0] == 4,
      "--force re-imports, replacing rather than adding")
code, out = run(["litwik claims", "show", CK])
check("c001" in out and "c004" not in out and "2 verified claims (of 4)" in out, "show lists verified claims only")
code, out = run(["litwik claims", "show", CK, "--all"])
check("c004" in out and "FLAGGED" in out and "support partly" in out, "show --all marks the flagged ones")
code, out = run(["litwik claims", "show", CK, "--json"])
check(len(json.loads(out)) == 2, "show --json")
md = T / "report.md"
code, out = run(["litwik claims", "report", CK, "--md", str(md)])
check(md.exists() and "Flagged claims (2)" in md.read_text(encoding="utf-8"), "report lists the flagged claims")

print("\n== 5. Verdicts count only for the claim they judged")


def verified_after(claim_rows, verdict_rows, *extra):
    jsonl(out_dir / f"{CK}.claims.jsonl", claim_rows)
    verdicts(vfile, verdict_rows)
    code, out = run(["litwik claims", "import", CK, *extra])
    return code, out, {r["cid"]: (r["verified_span"], r["verified_support"], r["support_note"]) for r in
                       conn.execute("SELECT * FROM claims WHERE citekey = ?", (CK,))}


overstated = dict(good, id="c007", claim="Locomotion abolished tone-evoked firing in every L2/3 neuron recorded.")
code, out, got = verified_after([overstated, dict(cross, id="c007")],
                                [ok(id="c007", verdict="unsupported"), ok(id="c007")])
check(got["c007"][1] == 0 and "c007" not in [r[0] for r in conn.execute("SELECT cid FROM verified_claims")],
      "a repeated claim id verifies neither copy")
code, out, got = verified_after([good, cross], [ok(id="c001"), ok(id="c001", verdict="unsupported"), ok(id="c002")])
check(got["c001"][1] == 0 and "several verdicts" in got["c001"][2] and got["c002"][1] == 1,
      "a repeated verdict id judges nothing")
code, out, got = verified_after([good, dict(cross, claim="Locomotion abolished all L4 responses in mice.")],
                                [ok(id="c001", claim_start="In awake head-fixed mice, locomotion reduced"),
                                 ok(id="c002", claim_start="Locomotion reduced L2/3 firing by eighty percent")])
check(got["c001"][1] == 1 and got["c002"][1] == 0 and "does not match" in got["c002"][2],
      "a verdict naming another claim does not count")
jsonl(vfile, [ok(id="c001"), ok(id="c002")])
time.sleep(0.05)
jsonl(out_dir / f"{CK}.claims.jsonl", [good, cross])  # claims rewritten after the verdicts: stale verdicts
code, out = run(["litwik claims", "import", CK])
got = {r["cid"]: (r["verified_support"], r["support_note"]) for r in conn.execute("SELECT * FROM claims WHERE citekey = ?", (CK,))}
check(got["c001"][0] == 0 and "older than the claims file" in got["c001"][1], "verdicts older than their claims do not count")
code, out, got = verified_after([good], [ok(id="c001", problems=["wrong-figure"], note="figure is 2c")])
check(got["c001"][1] == 0 and "lists problems" in got["c001"][2], "'supported' with problems listed counts as partly")
code, out, got = verified_after([good, dict(cross, id="")], [ok(id="c001"), ok(id="")])
check(got[""][0] == 0 and got[""][1] == 0, "a claim without an id is flagged and carries no verdict")
n, failing = claims.recheck(conn, CK, CFG)
check(conn.execute("SELECT verified_span FROM claims WHERE citekey = ? AND cid = ''", (CK,)).fetchone()[0] == 0,
      "recheck keeps the id problem")
code, out, got = verified_after([good, dict(cross, id="c001")], [ok(id="c001")])
claims.recheck(conn, CK, CFG)
check(conn.execute("SELECT count(*) FROM verified_claims WHERE citekey = ?", (CK,)).fetchone()[0] == 0,
      "recheck does not clear a duplicate id")

print("\n== 6. import refuses unusable, unprepared or mismatched files")
verified_after([good, cross], [ok(id="c001"), ok(id="c002")])
kept = conn.execute("SELECT count(*) FROM verified_claims WHERE citekey = ?", (CK,)).fetchone()[0]
jsonl(out_dir / f"{CK}.claims.jsonl", [], raw=json.dumps([good, cross], indent=1))
code, out = run(["litwik claims", "import", CK])
check(code == 1 and "NOT imported" in out and conn.execute(
    "SELECT count(*) FROM verified_claims WHERE citekey = ?", (CK,)).fetchone()[0] == kept,
      "a claims file with bad lines is refused and the stored claims stay")
jsonl(out_dir / f"{CK}.claims.jsonl", [good, cross])
vfile.unlink()
code, out = run(["litwik claims", "import", CK])
check(code == 1 and "verdicts file unusable" in out, "a missing verdicts file is refused")
verdicts(vfile, [ok(id="c001"), ok(id="c002")])
pfile = claims.WORK / "input" / f"{CK}.prepared.json"
pfile.write_text(json.dumps(prepared | {"version": "preprint"}), encoding="utf-8")
code, out = run(["litwik claims", "import", CK])
check(code == 1 and "read the preprint version" in out, "claims read from another version are refused")
pfile.unlink()
code, out = run(["litwik claims", "import", CK])
check(code == 1 and "no record of what the extractors read" in out, "claims never prepared are refused")
code, out = run(["litwik claims", "import", CK, "--force"])
check(code == 0 and "forced past" in out, "--force imports them, and says so")
pfile.write_text(json.dumps(prepared), encoding="utf-8")

print("\n== 7. recheck: a passage that changes text fails its claims' span check")
verified_after([good, cross], [ok(id="c001"), ok(id="c002")])
conn.execute("UPDATE passages SET text = replace(text, 'reduced', 'increased') WHERE pid = ?", (f"{CK}#p1",))
conn.commit()
n, failing = claims.recheck(conn, CK, CFG)
row = conn.execute("SELECT verified_span, span_note FROM claims WHERE citekey = ? AND cid = 'c001'", (CK,)).fetchone()
check(failing >= 1 and row["verified_span"] == 0 and "not found" in row["span_note"], "c001 now fails its span check")
check("c001" not in [r[0] for r in conn.execute("SELECT cid FROM verified_claims")], "and leaves the verified view")
conn.execute("UPDATE passages SET text = replace(text, 'increased', 'reduced') WHERE pid = ?", (f"{CK}#p1",))
conn.commit()
claims.recheck(conn, CK, CFG)
check(conn.execute("SELECT verified_span FROM claims WHERE cid = 'c001' AND citekey = ?", (CK,)).fetchone()[0] == 1,
      "and passes again when restored")
conn.execute("UPDATE papers SET version = 'preprint' WHERE citekey = ?", (CK,))
conn.commit()
claims.recheck(conn, CK, CFG)
check(conn.execute("SELECT count(*) FROM verified_claims WHERE citekey = ?", (CK,)).fetchone()[0] == 0,
      "claims from another version leave the verified view")
conn.execute("UPDATE papers SET version = 'published' WHERE citekey = ?", (CK,))
conn.commit()

print("\n== 8. build: a re-index rechecks spans; a version change drops claims for good")
REAL_CK = "shimaoka-2018-arousal-modality"
shutil.copy(REAL / f"{REAL_CK}.xml", PAPERS / f"{REAL_CK}.xml")
(SOURCES / f"{REAL_CK}.md").write_text(
    f"---\ntype: source\ntitle: Test\ncitekey: {REAL_CK}\nauthors: [Shimaoka D]\nyear: 2018\njournal: X\n"
    f"raw: raw/papers/{REAL_CK}.xml\nsource_kind: primary\nevidence_basis: full-text\nfigures: none\n---\n\n# Test\n",
    encoding="utf-8")
with contextlib.redirect_stdout(io.StringIO()):
    build.build([REAL_CK], embed=False)
real = claims.paragraphs(conn, REAL_CK)
body_pid = next(a for a, p in real.items() if p["kind"] == "body" and len(p["text"].split()) > 40)
sentence = " ".join(real[body_pid]["text"].split()[:20])
run(["litwik claims", "prepare", REAL_CK])
jsonl(out_dir / f"{REAL_CK}.claims.jsonl", [{"id": "c001", "kind": "finding", "claim": "A test claim about this paper.",
                                             "span": sentence, "pid": body_pid, "figure": ""}])
verdicts(out_dir / f"{REAL_CK}.verdicts.jsonl", [ok(id="c001", claim_start="A test claim about this paper.")])
code, out = run(["litwik claims", "import", REAL_CK])
check("verified 1" in out, f"a span from the real paper verifies ({out.strip()[:120]})")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    build.build([REAL_CK], embed=False)
check(conn.execute("SELECT verified_span FROM claims WHERE citekey = ?", (REAL_CK,)).fetchone()[0] == 1
      and "no longer pass" not in out.getvalue(), "an unchanged re-index keeps the claim verified")
first_word = sentence.split()[0]
real_parse = build.parse


def altered(key, strict=False):
    paper = real_parse(key)
    for p in paper.passages:
        if p.pid == body_pid or p.pid.startswith(body_pid + "."):
            p.text = p.text.replace(first_word, "Altered", 1)
    return paper


build.parse = altered
out = io.StringIO()
with contextlib.redirect_stdout(out):
    build.build([REAL_CK], embed=False)
build.parse = real_parse
check("1 of 1 claims no longer pass the span check" in out.getvalue(), "a re-index that changes the text says so")
check(conn.execute("SELECT verified_span FROM claims WHERE citekey = ?", (REAL_CK,)).fetchone()[0] == 0,
      "and the claim leaves the verified set")
claims.CONFIG.write_text(CONFIG_TEXT[:-1] + ",,}", encoding="utf-8")
n_passages = conn.execute("SELECT count(*) FROM passages WHERE citekey = ?", (REAL_CK,)).fetchone()[0]
try:
    with contextlib.redirect_stdout(io.StringIO()):
        build.build([REAL_CK], embed=False)
    raised = False
except json.JSONDecodeError:
    raised = True
check(raised and conn.execute("SELECT count(*) FROM passages WHERE citekey = ?", (REAL_CK,)).fetchone()[0] == n_passages,
      "a broken claims file stops build before any paper is touched")
claims.CONFIG.write_text(CONFIG_TEXT, encoding="utf-8")
shutil.move(PAPERS / f"{REAL_CK}.xml", PAPERS / f"{REAL_CK}-preprint.xml")
page = SOURCES / f"{REAL_CK}.md"
page.write_text(page.read_text(encoding="utf-8").replace(f"{REAL_CK}.xml", f"{REAL_CK}-preprint.xml")
                .replace("source_kind: primary", "source_kind: preprint"), encoding="utf-8")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    build.build([REAL_CK], embed=False)
check("1 claims dropped" in out.getvalue() and
      conn.execute("SELECT count(*) FROM claims WHERE citekey = ?", (REAL_CK,)).fetchone()[0] == 0,
      "a version change drops the paper's claims")
code, out = run(["litwik claims", "import"])
check(code == 1 and "read the published version" in out and
      conn.execute("SELECT count(*) FROM claims WHERE citekey = ?", (REAL_CK,)).fetchone()[0] == 0,
      "and a later default import cannot bring them back")

print("\n== 9. overrides: a human's or an audit's decision on one claim")
verified_after([good, partly], [ok(id="c001"), ok(id="c004", verdict="partly", problems=["overstated"])])
ofile = claims.WORK / "overrides.jsonl"
jsonl(ofile, [{"citekey": CK, "cid": "c001", "claim_start": "In awake head-fixed mice, locomotion reduced",
               "verdict": "partly", "problems": ["paper-inconsistent"], "note": "the legend gives another n", "by": "audit"},
              {"citekey": CK, "cid": "c004", "claim_start": "Locomotion abolished all tone-evoked firing",
               "verdict": "supported", "problems": [], "note": "two judges agree", "by": "audit"},
              {"citekey": "other-2019-x", "cid": "c001", "claim_start": "x y z", "verdict": "supported"}])
code, out = run(["litwik claims", "import", CK])
got = {r["cid"]: dict(r) for r in conn.execute("SELECT * FROM claims WHERE citekey = ?", (CK,))}
check(code == 0 and "2 verdicts overridden" in out, f"changed overrides re-import an otherwise unchanged paper ({out.strip()[:140]})")
check(got["c001"]["verified_support"] == 0 and got["c001"]["support_note"].startswith("override (audit)"), "an override demotes a claim")
check(got["c004"]["verified_support"] == 1 and got["c004"]["verified_span"] == 1, "an override promotes a claim")
code, out = run(["litwik claims", "import", CK])
check("skipped: unchanged" in out, "unchanged overrides: the paper is skipped")
jsonl(ofile, [{"citekey": CK, "cid": "c001", "claim_start": "Locomotion increased L4 firing in all mice",
               "verdict": "unsupported", "by": "audit"}])
code, out = run(["litwik claims", "import", CK])
got = {r["cid"]: dict(r) for r in conn.execute("SELECT * FROM claims WHERE citekey = ?", (CK,))}
check("1 overrides no longer match" in out and got["c001"]["verified_support"] == 1,
      "an override naming another claim is ignored, and said so")
jsonl(ofile, [{"citekey": CK, "cid": "c001", "claim_start": "In awake head-fixed mice, locomotion reduced",
               "verdict": "supported", "problems": ["wrong-figure"], "by": "human"}])
code, out = run(["litwik claims", "import", CK])
check(conn.execute("SELECT verified_support FROM claims WHERE citekey = ? AND cid = 'c001'", (CK,)).fetchone()[0] == 0,
      "an override saying supported while listing problems counts as partly")
ofile.unlink()

print("\n== 10. migrate: an older claims table gains the new columns and the view")
old = T / "old.sqlite"
c2 = common.connect(old)
c2.execute("CREATE TABLE claims (id INTEGER PRIMARY KEY, citekey TEXT, claim TEXT, span TEXT, pid TEXT, figure TEXT, "
           "species TEXT, area TEXT, layer TEXT, cell_type TEXT, state_variable TEXT, direction TEXT, "
           "verified_span INTEGER, verified_support INTEGER, model TEXT, created TEXT)")
claims.migrate(c2)
cols = {r[1] for r in c2.execute("PRAGMA table_info(claims)")}
check(set(claims.COLUMNS) <= cols, "new columns added")
check(c2.execute("SELECT count(*) FROM verified_claims").fetchone()[0] == 0, "view created")
claims.migrate(c2)
check(True, "migrate is safe to rerun")
c2.close()

print("\n== 11. lean ingest: general findings, a recheck after repair, publish")
claims.SOURCES = SOURCES
l_main = dict(good, gid="G1", role="main")
l_ctrl = dict(cross, gid="G1", role="control")
l_meth = {"id": "c003", "kind": "method", "claim": "Mouse auditory cortex was recorded during running.",
          "span": "We recorded from mouse auditory cortex during running.", "pid": f"{CK}#a1", "figure": "",
          "context_pids": [], "gid": "", "role": ""}
l_interp = dict(good, id="c004", kind="interpretation", claim="The authors propose that running lowers L2/3 firing.",
                direction="", gid="G1", role="")
g1 = {"gid": "G1", "statement": "In awake head-fixed mice, locomotion reduces tone-evoked firing of L2/3 neurons.",
      "species": "mouse", "area": "auditory cortex", "layer": "L2/3", "cell_type": "", "state_variable": "locomotion",
      "direction": "decrease", "figure": "Fig. 2g", "other_states": "arousal: not measured",
      "other_states_pids": [f"{CK}#a1"], "evidence": ["c001", "c002"], "interpretations": ["c004"]}
lean = [l_main, l_ctrl, l_meth, l_interp]
gp, cp = claims.check_findings([g1], lean, CK, paras, figs, CFG)
check(gp == {"G1": []} and cp == {}, f"a well-formed general finding passes ({gp}, {cp})")
for fs, cl, expect in [
    ([dict(g1, evidence=["c009"])], lean, "evidence c009 is not a claim id"),
    ([dict(g1, evidence=["c003"])], lean, "evidence c003 is a method"),
    ([dict(g1, evidence=[])], lean, "no evidence items"),
    ([dict(g1, interpretations=["c001"])], lean, "interpretation c001 is not"),
    ([dict(g1, other_states_pids=[f"{CK}#p99"])], lean, "other_states pid"),
    ([dict(g1, figure="Fig. 9a")], lean, "figure 'Fig. 9a'"),
    ([dict(g1, direction="up")], lean, "direction 'up'"),
    ([g1, dict(g1)], lean, "duplicate gid"),
    ([dict(g1, gid="X1")], lean, "is not G1, G2"),
    ([g1], [dict(l_main, gid="G7"), l_ctrl, l_meth, l_interp], "names no general finding"),
    ([g1], [dict(l_main, role="core"), l_ctrl, l_meth, l_interp], "role 'core'"),
    ([g1], [dict(l_main, gid=""), l_ctrl, l_meth, l_interp], "a finding without a gid"),
]:
    gp, cp = claims.check_findings(fs, cl, CK, paras, figs, CFG)
    found = [p for ps in [*gp.values(), *cp.values()] for p in ps]
    check(any(expect in p for p in found), f"structure rejected: {expect} ({'; '.join(found)[:100]})")
cfile = jsonl(out_dir / f"{CK}.claims.jsonl", lean)
ffile = jsonl(out_dir / f"{CK}.findings.jsonl", [g1])
code, out = run(["litwik claims", "check", str(cfile)])
check(code == 0 and "1 general findings, 0 with problems" in out, f"check passes a lean paper ({out.strip()[-120:]})")
jsonl(ffile, [dict(g1, evidence=["c009"])])
code, out = run(["litwik claims", "check", str(cfile)])
check(code == 1 and "G1: evidence c009 is not a claim id" in out, "check reports a broken general finding")
ffile.unlink()
code, out = run(["litwik claims", "check", str(cfile)])
check(code == 1 and "does not exist" in out, "check flags claims naming general findings without a findings file")
page = out_dir / f"{CK}.page.md"
page.write_text(f"---\ntype: source\ncitekey: {CK}\nhuman_reviewed: false\n---\n\n# Synthetic (Test 2020)\n",
                encoding="utf-8")
jsonl(ffile, [g1])
starts = {"c001": "In awake head-fixed mice, locomotion reduced", "c002": "A long paragraph runs across a window",
          "c003": "Mouse auditory cortex was recorded during", "c004": "The authors propose that running lowers"}
verdicts(vfile, [ok(id=i, claim_start=s) for i, s in starts.items()])
gvfile = verdicts(out_dir / f"{CK}.gverdicts.jsonl",
                  [ok(gid="G1", statement_start="In awake head-fixed mice, locomotion reduces")])
code, out = run(["litwik claims", "import", CK])
gf = conn.execute("SELECT * FROM general_findings WHERE citekey = ?", (CK,)).fetchall()
check(code == 0 and "general findings 1, verified 1" in out, f"import stores general findings ({out.strip()[:220]})")
check(len(gf) == 1 and gf[0]["verified_evidence"] == 1 and gf[0]["verified_support"] == 1
      and gf[0]["evidence"] == "c001; c002" and gf[0]["other_states_pids"] == f"{CK}#a1", "G1 stored and verified")
check(conn.execute("SELECT gid, role FROM claims WHERE citekey = ? AND cid = 'c002'", (CK,)).fetchone()[:] ==
      ("G1", "control"), "claims keep their gid and role")
check([r[0] for r in conn.execute("SELECT gid FROM verified_findings WHERE citekey = ?", (CK,))] == ["G1"],
      "the verified_findings view")
verdicts(gvfile, [ok(gid="G1", statement_start="Locomotion increases firing in L4 everywhere")])
code, out = run(["litwik claims", "import", CK])
check(conn.execute("SELECT verified_support FROM general_findings WHERE citekey = ?", (CK,)).fetchone()[0] == 0,
      "a general-finding verdict naming another statement does not count")
verdicts(gvfile, [ok(gid="G1", verdict="partly", problems=["overgeneralized"],
                     statement_start="In awake head-fixed mice, locomotion reduces")])
verdicts(vfile, [ok(id="c001", claim_start=starts["c001"], verdict="partly", problems=["missing-qualifier"]),
                 *[ok(id=i, claim_start=s) for i, s in starts.items() if i != "c001"]])
code, out = run(["litwik claims", "import", CK])
row = conn.execute("SELECT verified_evidence, verified_support FROM general_findings WHERE citekey = ?", (CK,)).fetchone()
check(row[:] == (1, 0), "flagged by the reviewer: the evidence (c002) still stands, the statement does not")
verdicts(out_dir / f"{CK}.recheck-verdicts.jsonl", [ok(id="c001", claim_start=starts["c001"])])
verdicts(out_dir / f"{CK}.recheck-gverdicts.jsonl",
         [ok(gid="G1", statement_start="In awake head-fixed mice, locomotion reduces")])
code, out = run(["litwik claims", "import", CK])
check(conn.execute("SELECT verified_support FROM claims WHERE citekey = ? AND cid = 'c001'", (CK,)).fetchone()[0] == 1
      and conn.execute("SELECT verified_support FROM general_findings WHERE citekey = ?", (CK,)).fetchone()[0] == 1,
      "after a repair, the recheck's verdicts replace the reviewer's for what it judged")
verdicts(out_dir / f"{CK}.recheck-verdicts.jsonl", [ok(id="c001", claim_start=starts["c001"]),
                                                     ok(id="c001", claim_start=starts["c001"])])
code, out = run(["litwik claims", "import", CK])
check(conn.execute("SELECT support_note FROM claims WHERE citekey = ? AND cid = 'c001'", (CK,)).fetchone()[0]
      == "several verdicts for this id", "an id repeated in the recheck file gets no verdict")
(out_dir / f"{CK}.recheck-verdicts.jsonl").unlink()
(out_dir / f"{CK}.recheck-gverdicts.jsonl").unlink()
verdicts(vfile, [ok(id=i, claim_start=s) for i, s in starts.items()])
verdicts(gvfile, [ok(gid="G1", statement_start="In awake head-fixed mice, locomotion reduces")])
code, out = run(["litwik claims", "import", CK])
code, out = run(["litwik claims", "show", CK])
check("## General findings" in out and "- [G1]" in out and "  - [c001] (main)" in out and "## Methods" in out
      and "Other findings" not in out, f"show puts the evidence under its general finding ({out[:80]!r})")
md = T / "report-lean.md"
code, out = run(["litwik claims", "report", CK, "--md", str(md)])
check("## General findings" in md.read_text(encoding="utf-8") and "No flagged general findings" in out,
      "report counts general findings")
jsonl(ofile, [{"citekey": CK, "cid": "c001", "claim_start": starts["c001"], "verdict": "unsupported", "problems": ["not-in-span"],
               "note": "rests on a letter", "by": "human"}])
jsonl(ffile, [dict(g1, statement=g1["statement"] + " Cut.")])
with conn:  # a claim that the span check of today would not pass
    conn.execute("UPDATE claims SET span = 'words that stand nowhere' WHERE citekey = ? AND cid = 'c002'", (CK,))
code, out = run(["litwik claims", "override", CK])
got = {r["cid"]: dict(r) for r in conn.execute("SELECT * FROM claims WHERE citekey = ?", (CK,))}
gf = conn.execute("SELECT * FROM general_findings WHERE citekey = ?", (CK,)).fetchone()
check(code == 0 and "1 verdicts overridden (c001); 1 statements" in out and got["c001"]["verified_support"] == 0
      and got["c001"]["support_note"] == "override (human): rests on a letter" and got["c002"]["verified_span"] == 1 and got["c002"]["verified_support"] == 1,
      "override applies a decision to one stored claim, and checks no other")
check(gf["statement"].endswith(" Cut.") and gf["verified_evidence"] == 1 and gf["verified_support"] == 1,
      "a changed statement is taken, and its finding stands on the evidence that is left")
code, out = run(["litwik claims", "import", CK])
check("skipped: unchanged" in out, "the paper then counts as imported with these overrides and findings")
jsonl(ofile, [{"citekey": CK, "cid": "c001", "claim_start": "Locomotion increased L4 firing in all mice", "verdict": "supported", "by": "human"}])
code, out = run(["litwik claims", "override", CK])
check(code == 1 and "no longer match their claim and were ignored (c001)" in out
      and conn.execute("SELECT verified_support FROM claims WHERE citekey = ? AND cid = 'c001'", (CK,)).fetchone()[0] == 0, "one that names another claim is ignored, and said so")
ofile.unlink()
check(run(["litwik claims", "override", CK])[0] == 1, "with no override there is nothing to do, and that is said")
jsonl(ffile, [g1])
run(["litwik claims", "import", CK])
code, out = run(["litwik claims", "stale", CK])
check(code == 0 and out.strip() == "every verified claim passes the span check of today", "stale: nothing to list")
before = [tuple(r) for r in conn.execute("SELECT cid, claim FROM claims WHERE citekey = ? ORDER BY cid", (CK,))]
with conn:  # a claim accepted before the rule on numbers; a flagged one with the same fault is not the list's business
    conn.execute("UPDATE claims SET claim = claim || ' This held in 41 sessions.' WHERE citekey = ? AND cid IN ('c001', 'c002')", (CK,))
    conn.execute("UPDATE claims SET verified_support = 0 WHERE citekey = ? AND cid = 'c002'", (CK,))
code, out = run(["litwik claims", "stale"])
check(code == 0 and "c001 (numbers 41)" in out and "c002" not in out and "1 verified claims in 1 papers" in out, f"stale lists the verified claim and its number ({out.strip()[:120]})")
now = [tuple(r) for r in conn.execute("SELECT verified_span, verified_support FROM claims WHERE citekey = ? AND cid = 'c001'", (CK,))]
check(now == [(1, 1)], "and changes nothing")
found = claims.stale_claims(conn, CK, CFG)
check(found[0]["at"] == [] and found[0]["numbers"] == ["41"], "a number that stands nowhere in the paper has no passage")
with conn:
    conn.execute("UPDATE claims SET claim = replace(claim, '41 sessions', '64 mV') WHERE citekey = ?", (CK,))
found = claims.stale_claims(conn, CK, CFG)
check(len(found) == 1 and found[0]["at"] and all("64" in paras[a]["text"] for a in found[0]["at"]), f"one that stands in the paper comes with its passages ({found[0]['at']})")
n, failing = claims.recheck(conn, CK, CFG)
check(failing >= 1 and claims.stale_claims(conn, CK, CFG) == [], "a recheck flags them, and then none is left")
run(["litwik claims", "import", CK, "--force"])
check([tuple(r) for r in conn.execute("SELECT cid, claim FROM claims WHERE citekey = ? ORDER BY cid", (CK,))] == before, "an import puts the paper's claims back")
with conn:
    conn.execute("UPDATE claims SET verified_support = 0 WHERE citekey = ? AND cid IN ('c001', 'c002')", (CK,))
claims.recheck(conn, CK, CFG)
check(conn.execute("SELECT verified_evidence FROM general_findings WHERE citekey = ?", (CK,)).fetchone()[0] == 0,
      "recheck: a general finding without a verified evidence item is no longer verified")
code, out = run(["litwik claims", "publish", CK])
dest = SOURCES / f"{CK}.md"
installed = dest.read_text(encoding="utf-8")
import re  # noqa: E402
bare = re.sub(r"\n*## Flagged by the reviewer\n<!-- litwik:generated start: flagged -->.*?<!-- litwik:generated end -->\n*",
              "\n\n", installed, flags=re.S)
check(code == 0 and bare.strip() == page.read_text(encoding="utf-8").strip(), "publish installs the page")
check("- **c001**" in installed and "no verified evidence item" in installed,
      "and lists the paper's flagged items on it, from the knowledge base")
dest.write_text(installed.replace("human_reviewed: false", "human_reviewed: false\nfigures: images"), encoding="utf-8")
page.write_text(page.read_text(encoding="utf-8").replace("human_reviewed: false", "human_reviewed: false\nfigures: none"),
                encoding="utf-8")
os.utime(out_dir / f"{CK}.imported.json")  # imported again after the draft changed
code, out = run(["litwik claims", "publish", CK])
check(code == 0 and "\nfigures: images\n" in dest.read_text(encoding="utf-8") and "kept figures: images" in out,
      "publish never downgrades figures: (images filed after the draft was written stay recorded)")
dest.write_text(f"---\ncitekey: {CK}\nhuman_reviewed: true\n---\n\n# Reviewed\n", encoding="utf-8")
code, out = run(["litwik claims", "publish", CK])
check(code == 1 and "human-reviewed" in out and "Reviewed" in dest.read_text(encoding="utf-8"),
      "publish refuses to replace a human-reviewed page")
code, out = run(["litwik claims", "publish", CK, "--force"])
check(code == 0 and list((claims.WORK / "archive" / "pages").glob(f"*/{CK}.md")), "--force replaces it, archiving the old page")
time.sleep(0.02)
page.write_text(page.read_text(encoding="utf-8") + "\nA later edit.\n", encoding="utf-8")
code, out = run(["litwik claims", "publish", CK])
check(code == 1 and "not imported since" in out, "a page changed after the import is not published")
page.write_text(f"---\ncitekey: other-2019-x\n---\n\n# Other\n", encoding="utf-8")
code, out = run(["litwik claims", "publish", CK])
check(code == 1 and "does not name this citekey" in out, "a page naming another citekey is not published")
gone = build.drop_claims(conn, CK)
conn.commit()
check(conn.execute("SELECT count(*) FROM general_findings WHERE citekey = ?", (CK,)).fetchone()[0] == 0,
      "drop_claims also drops the paper's general findings")

conn.close()
failed = [m for ok_, m in RESULTS if not ok_]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)
