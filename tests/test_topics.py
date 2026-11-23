"""Tests for finding links (litwik findings) and topic pages, hubs and the root index (litwik topics).

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_topics.py
Everything happens in a temp folder: the knowledge base, the working folders and a small wiki. Nothing in the real
wiki or its knowledge base is read or written. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_topics_test_"))
os.environ["LITWIK_KB_DIR"] = str(T / "kb")
os.environ["LITWIK_DB"] = str(T / "kb" / "ac.sqlite")
os.environ["LITWIK_NO_WIKIINDEX"] = "1"  # never index wiki pages for search from a test
sys.path.insert(0, str(SRC))
from litwik import build, claims, common, findings, topics  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
WIKI = T / "vault" / "wiki"
for d in ("concepts", "hubs", "sources"):
    (WIKI / d).mkdir(parents=True, exist_ok=True)
(T / "kb").mkdir(parents=True, exist_ok=True)
findings.WORK = T / "kb" / "findings"
topics.WORK = T / "kb" / "topics"
topics.WIKI_DIR = WIKI
topics.INDEX = T / "vault" / "index.md"
topics.SOURCES = WIKI / "sources"
findings._cosines = lambda texts: None  # word overlap instead of the GPU model
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg)


def run(module, argv: list[str]):
    sys.argv = argv
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            code = module.main()
        except SystemExit as e:
            code = e.code
    return code, out.getvalue()


def page(path: Path, fm: dict, body: str) -> Path:
    lines = ["---", *[f"{k}: {v}" for k, v in fm.items()], "---", "", body]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


print(f"temp folder: {T}")
conn = common.connect()
conn.executescript(build.SCHEMA)
build.migrate_papers(conn)
claims.migrate(conn)
findings.migrate(conn)
topics.migrate(conn)
A, B = "alpha-2020-running", "beta-2021-running"
gf = [(A, "G1", "Locomotion reduces tone-evoked responses of L2/3 neurons in mouse A1.", "mouse", "A1", "locomotion",
       "decrease", "c001"),
      (B, "G1", "Running decreases sound-evoked firing of neurons in mouse auditory cortex.", "mouse",
       "auditory cortex", "locomotion", "decrease", "c001"),
      (B, "G2", "Pupil dilation increases visual responses of V1 neurons.", "mouse", "V1", "arousal", "increase", "c002")]
for key, gid, st, sp, area, sv, d, ev in gf:
    conn.execute("INSERT INTO general_findings (citekey, gid, statement, species, area, layer, cell_type, state_variable,"
                 " direction, figure, other_states, evidence, check_note, verified_evidence, verified_support) VALUES "
                 "(?,?,?,?,?,'','',?,?,'','pupil not measured',?,'',1,1)", (key, gid, st, sp, area, sv, d, ev))
for key, cid in ((A, "c001"), (B, "c001"), (B, "c002")):
    conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, figure, verified_span, verified_support) "
                 "VALUES (?, ?, 'finding', 'a claim', 'a quoted sentence', ?, 'Fig. 1b', 1, 1)", (key, cid, f"{key}#p3"))
conn.commit()

print("\n== 1. findings: candidates, import, show")
code, out = run(findings, ["litwik findings", "candidates", A, "nobody-1999-x"])
data = json.loads((findings.WORK / "input" / f"{A}.json").read_text(encoding="utf-8"))
cands = [(c["citekey"], c["gid"]) for c in data["findings"][0]["candidates"]]
check(code == 1 and "nobody-1999-x" in out, "a paper without verified general findings is named")
check(cands == [(B, "G1")], f"the candidate shares the state variable; the arousal finding is left out ({cands})")
check(data["findings"][0]["evidence"][0]["span"] == "a quoted sentence", "candidates carry their evidence quotes")
args = json.loads((findings.WORK / "args.json").read_text(encoding="utf-8"))
check(args["papers"][0]["pairs"] == 1 and args["papers"][0]["out"].endswith(f"{A}.links.jsonl"), "workflow args")
(findings.WORK / "out").mkdir(parents=True, exist_ok=True)
(findings.WORK / "out" / f"{A}.links.jsonl").write_text(
    json.dumps({"gid": "G1", "other": B, "other_gid": "G1", "relation": "replicates", "confidence": 0.9,
                "note": "same direction, A1 vs auditory cortex", "evidence": ["c001"], "other_evidence": ["c001"]}) + "\n"
    + json.dumps({"gid": "G1", "other": B, "other_gid": "G2", "relation": "agrees", "confidence": 0.5}) + "\n",
    encoding="utf-8")
code, out = run(findings, ["litwik findings", "import", A])
rows = conn.execute("SELECT relation, confidence, evidence_a FROM finding_links WHERE citekey_a = ?", (A,)).fetchall()
check(code == 1 and len(rows) == 1 and rows[0]["relation"] == "replicates" and "1 lines refused" in out,
      f"import stores valid links and refuses the rest ({out.strip()[:120]})")
code, out = run(findings, ["litwik findings", "candidates", A])
data = json.loads((findings.WORK / "input" / f"{A}.json").read_text(encoding="utf-8"))
check(data["findings"][0]["candidates"] == [], "a linked pair is not asked again")
code, out = run(findings, ["litwik findings", "show", B])
check(f"G1 replicates {A} G1" in out, "show lists links from either side")

print("\n== 2. topics: route, import, compile, publish, index")
page(WIKI / "concepts" / "locomotion-suppression.md",
     {"type": "concept", "title": "Locomotion suppression", "created": "2026-11-01", "updated": "2026-11-01",
      "tags": "[state/locomotion]", "topic_tags": "[state/locomotion]", "sources": "[]"},
     "# Locomotion suppression\n\n**Summary:** Running lowers sound responses.\n\n## Evidence\nText.\n\n## Related\n")
page(WIKI / "concepts" / "pupil-gain.md",
     {"type": "concept", "title": "Pupil gain", "created": "2026-11-01", "updated": "2026-11-01",
      "tags": "[state/arousal]", "topic_tags": "[state/arousal]"}, "# Pupil gain\n\n**Summary:** Arousal and gain.\n")
page(WIKI / "hubs" / "locomotion-and-movement.md",
     {"type": "hub", "title": "Locomotion and movement", "created": "2026-11-22", "updated": "2026-11-22",
      "hub_tags": "[state/locomotion, state/movement]"},
     "# Locomotion and movement\n\n**Scope:** Running and other movement.\n")
for key, year in ((A, 2020), (B, 2021)):
    page(WIKI / "sources" / f"{key}.md",
         {"type": "source", "title": key, "created": "2026-11-22", "updated": "2026-11-22", "citekey": key,
          "authors": f"[{key.split('-')[0].capitalize()} A, Other B, Third C]", "year": year,
          "tags": "[state/locomotion, area/a1, species/mouse]", "species": "[mouse]", "areas": "[A1]",
          "state_variables": "[locomotion]"}, f"# {key}\n")
topics.INDEX.write_text("# Test index\n\nPreamble line.\n\nStats (2026-11-01): old.\n\n## Overview\n- [[overview]]: start\n\n"
                        "## Concepts\n- [[locomotion-suppression]]: a hand-written summary\n\n## Sources\n"
                        f"- [[{A}]]: alpha (2020, mouse)\n", encoding="utf-8")
code, out = run(topics, ["litwik topics", "route", A, B])
inp = json.loads((topics.WORK / "input" / "locomotion-suppression.json").read_text(encoding="utf-8"))
check(sorted((c["citekey"], c["gid"]) for c in inp["candidates"]) == [(A, "G1"), (B, "G1")],
      "routing sends the locomotion findings to the locomotion page")
check(not (topics.WORK / "input" / "pupil-gain.json").exists(), "and nothing to a page whose tags the papers lack")
check(len(inp["links"]) == 1 and inp["links"][0]["relation"] == "replicates", "the page input carries the links")
(topics.WORK / "out" / "locomotion-suppression.members.jsonl").write_text(
    "".join(json.dumps(d) + "\n" for d in ({"citekey": A, "gid": "G1", "note": "sub-claim 1"},
                                            {"citekey": B, "gid": "G1", "note": "sub-claim 1"},
                                            {"citekey": "gamma-2022-x", "gid": "G9"})), encoding="utf-8")
code, out = run(topics, ["litwik topics", "import", "locomotion-suppression"])
check(code == 1 and conn.execute("SELECT count(*) FROM topic_members").fetchone()[0] == 2,
      f"import stores members and refuses a finding that is not verified ({out.strip()[:100]})")
code, out = run(topics, ["litwik topics", "route", A])
check(not (topics.WORK / "input" / "locomotion-suppression.json").read_text(encoding="utf-8").count('"G1"') > 2
      or "routed to 0" in out, "members are not routed again")
code, out = run(topics, ["litwik topics", "compile"])
text = (WIKI / "concepts" / "locomotion-suppression.md").read_text(encoding="utf-8")
check("<!-- litwik:generated start: findings -->" in text and f"[[{A}\\|" in text and text.count("| mouse |") == 2,
      "compile writes the evidence table, two rows, with escaped links")
check(text.index("## Evidence table") < text.index("## Related"), "the table goes before Related")
code, out = run(topics, ["litwik topics", "compile"])
check("unchanged" in out and (WIKI / "concepts" / "locomotion-suppression.md").read_text(encoding="utf-8") == text,
      "compiling again changes nothing")
(topics.WORK / "out" / "locomotion-suppression.md").write_text(text.replace("Text.", "Rewritten text."), encoding="utf-8")
code, out = run(topics, ["litwik topics", "publish", "locomotion-suppression"])
new = (WIKI / "concepts" / "locomotion-suppression.md").read_text(encoding="utf-8")
check(code == 0 and "Rewritten text." in new and list((topics.WORK / "archive").glob("*/locomotion-suppression.md")),
      "publish installs the rewritten page and archives the old one")
(topics.WORK / "out" / "pupil-gain.md").write_text("---\ntype: source\n---\n", encoding="utf-8")
code, out = run(topics, ["litwik topics", "publish", "pupil-gain"])
check(code == 1 and "type" in out, "publish refuses a page whose type changed")
code, out = run(topics, ["litwik topics", "index"])
hub = (WIKI / "hubs" / "locomotion-and-movement.md").read_text(encoding="utf-8")
check("[[locomotion-suppression]]" in hub and "[[pupil-gain]]" not in hub, "the hub lists its topic pages only")
check(f"[[{A}\\|" in hub and f"[[{B}\\|" in hub and "| 2020 |" in hub, "the hub's paper table lists both papers")
idx = topics.INDEX.read_text(encoding="utf-8")
check(idx.startswith("# Test index\n\nPreamble line.") and "- [[locomotion-suppression]]: a hand-written summary" in idx,
      "index.md keeps its preamble and written summaries")
check("## Hubs\n- [[locomotion-and-movement]]: Running and other movement." in idx, "hubs are listed, from their scope")
check(f"[[{A}]]" not in idx and "2 source pages" in idx and "Stats (" in idx and "1 hubs" in idx,
      "source pages leave the root index; the stats line is regenerated")
code, out = run(topics, ["litwik topics", "index"])
check(topics.INDEX.read_text(encoding="utf-8") == idx, "regenerating the index changes nothing")
build.drop_claims(conn, A)
conn.commit()

print("\n== 3. routing by state and area")
AUD = ["state/locomotion", "area/a1", "area/aud-secondary", "area/mgb", "area/ic"]
f = lambda area, sv="locomotion": {"statement": "x", "area": area, "state_variable": sv, "cell_type": "",  # noqa: E731
                                   "other_states": ""}
check(topics.offered(AUD, f("A1 L2/3"), ["state/locomotion", "area/a1"]), "state and area both match: offered")
check(not topics.offered(AUD, f("V1"), ["state/locomotion", "area/v1"]), "the state matches in another area: not offered")
check(not topics.offered(AUD, f("A1", "arousal"), ["state/arousal", "area/a1"]), "the area matches without the state: not offered")
check(topics.offered(AUD, f("temporal lobe auditory cortices"), []), "human auditory-cortex names count as the area")
check(topics.offered(AUD, f("scalp EEG"), ["state/locomotion", "area/a1"]), "an unplaced area falls back to the paper's area tags")
check(not topics.offered(AUD, f("scalp EEG"), ["state/locomotion", "area/v1"]), "and is left out when the paper's areas are others")
check(topics.offered(AUD, f("model"), ["state/locomotion"]), "a paper with no area tags is not held to an area")
check(topics.offered(["state/locomotion"], f("V1"), ["state/locomotion", "area/v1"]), "a state-only page is unchanged")
check(topics.offered(["area/basal-forebrain", "mod/acetylcholine"], {**f("A1"), "statement": "cholinergic axons"},
                     ["area/a1"]), "area and neuromodulator tags stay alternatives")

print("\n== 4. flagged items on source pages")
from litwik import wikiindex  # noqa: E402
claims.SOURCES = WIKI / "sources"
src = WIKI / "sources" / f"{B}.md"
src.write_text(src.read_text(encoding="utf-8") + "\n## Caveats and limits\nSmall n.\n\n## Figures\n- Fig. 1\n", encoding="utf-8")
before = src.read_text(encoding="utf-8")
conn.execute("INSERT INTO general_findings (citekey, gid, statement, species, area, state_variable, direction, evidence, "
             "check_note, verified_evidence, verified_support, support_verdict, support_problems, support_note) VALUES "
             "(?, 'G3', 'Running   suppresses NE axons in A1.', 'mouse', 'A1', 'locomotion', 'decrease', 'c003', '', 1, 0, "
             "'partly', '[\"wrong-scope\"]', 'NE axons were imaged in V1 only.')", (B,))
conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, figure, verified_span, verified_support, "
             "support_verdict, support_problems, support_note) VALUES (?, 'c003', 'finding', 'Responses did not change.', "
             "'a quote', ?, 'Fig. 7b', 1, 0, 'partly', '[\"missing-qualifier\"]', 'p = 0.88: no significant difference.')",
             (B, f"{B}#p14"))
conn.commit()
changed = claims.write_flagged(conn, [B, "nobody-1999-x"])
text = src.read_text(encoding="utf-8")
check(changed == {B: 2} and "## Flagged by the reviewer\n<!-- litwik:generated start: flagged -->" in text,
      f"the section is written as a generated region ({changed})")
check("- **G3** (wrong scope): Running suppresses NE axons in A1. *Reviewer:* NE axons were imaged in V1 only." in text
      and "- **c003** (missing qualifier; p14; Fig. 7b): Responses did not change." in text,
      "each item carries its reason, location and the reviewer's note")
check(text.index("## Caveats and limits") < text.index("## Flagged by the reviewer") < text.index("## Figures"),
      "it goes after Caveats and limits, before Figures")
check("Running suppresses" not in wikiindex.GENERATED.sub("", text), "wiki search skips it (a generated region)")
check(claims.write_flagged(conn, [B]) == {}, "writing again changes nothing")
conn.execute("UPDATE general_findings SET verified_support = 1 WHERE citekey = ? AND gid = 'G3'", (B,))
conn.execute("UPDATE claims SET verified_support = 1 WHERE citekey = ? AND cid = 'c003'", (B,))
conn.commit()
check(claims.write_flagged(conn, [B]) == {B: 0} and src.read_text(encoding="utf-8") == before,
      "once nothing is flagged the section is removed and the page is as before")

print("\n== 5. split pages: a parent is not offered what its child pages take")
for d in ("circuits",):
    (WIKI / d).mkdir(parents=True, exist_ok=True)
page(WIKI / "circuits" / "auditory-circuit.md",
     {"type": "circuit", "title": "Auditory circuit", "created": "2026-11-22", "updated": "2026-11-22",
      "tags": "[area/a1]", "topic_tags": "[area/a1]"}, "# Auditory circuit\n")
page(WIKI / "concepts" / "a1-running.md",
     {"type": "concept", "title": "A1 running", "created": "2026-11-22", "updated": "2026-11-22", "tags": "[area/a1]",
      "topic_tags": "[state/locomotion, area/a1]", "parent": "auditory-circuit"}, "# A1 running\n")
for f_ in (topics.WORK / "input").glob("*.json"):
    f_.unlink()
code, out = run(topics, ["litwik topics", "route", B, "--pages", "auditory-circuit", "a1-running"])
kid = json.loads((topics.WORK / "input" / "a1-running.json").read_text(encoding="utf-8"))
check(sorted(c["gid"] for c in kid["candidates"]) == ["G1", "G3"], "the child page gets the A1 running findings")
check(not (topics.WORK / "input" / "auditory-circuit.json").exists(), "and its parent is not offered them")
(WIKI / "concepts" / "a1-running.md").write_text(
    (WIKI / "concepts" / "a1-running.md").read_text(encoding="utf-8").replace("parent: auditory-circuit\n", ""),
    encoding="utf-8")
code, out = run(topics, ["litwik topics", "route", B, "--pages", "auditory-circuit", "a1-running"])
par = json.loads((topics.WORK / "input" / "auditory-circuit.json").read_text(encoding="utf-8"))
check(sorted(c["gid"] for c in par["candidates"]) == ["G1", "G3"], "without the parent field both pages are offered them")

conn.close()
failed = [m for ok_, m in RESULTS if not ok_]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)
