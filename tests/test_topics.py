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


def relink(relation):
    """Import A's link to B again, judged as `relation`; returns the stored row."""
    (findings.WORK / "out" / f"{A}.links.jsonl").write_text(
        json.dumps({"gid": "G1", "other": B, "other_gid": "G1", "relation": relation, "confidence": 0.9,
                    "note": "same direction, A1 vs auditory cortex", "evidence": ["c001"], "other_evidence": ["c001"]}) + "\n",
        encoding="utf-8")
    run(findings, ["litwik findings", "import", A])
    return conn.execute("SELECT * FROM finding_links WHERE citekey_a = ?", (A,)).fetchone()


link = relink("conflicts")
code, out = run(findings, ["litwik findings", "conflicts"])
check(f"== {link['id']} " in out and "a quoted sentence" in out and "Running decreases sound-evoked firing" in out,
      "conflicts lists each conflict with both statements and their quoted evidence")
code, out = run(findings, ["litwik findings", "check", str(link["id"]), "maybe", "--note", "x"])
check(code == 1 and not (findings.WORK / "checks.jsonl").exists(), "a verdict that is no relation is refused")
code, out = run(findings, ["litwik findings", "check", str(link["id"]), "confirmed", "--note", "same prep", "--by", "test"])
row = conn.execute("SELECT * FROM finding_links WHERE citekey_a = ?", (A,)).fetchone()
check(row["relation"] == "conflicts" and row["checked"].startswith("confirmed") and "(test): same prep" in row["checked"],
      f"a confirmed conflict is recorded on the link ({row['checked']})")
check("0 conflict links not checked" in run(findings, ["litwik findings", "conflicts"])[1]
      and f"== {link['id']} " in run(findings, ["litwik findings", "conflicts", "--all"])[1], "a checked conflict is listed only with --all")
run(findings, ["litwik findings", "check", str(link["id"]), "qualifies", "--note", "different layers", "--by", "test"])
row = conn.execute("SELECT * FROM finding_links WHERE citekey_a = ?", (A,)).fetchone()
check(row["relation"] == "qualifies" and row["checked"].startswith("conflicts -> qualifies"), "a check can change the relation, and says from what")
row = relink("conflicts")
check(row["relation"] == "qualifies" and row["checked"].startswith("conflicts -> qualifies"), "a recorded check survives a new import of the same judgment")
row = relink("extends")
check(row["relation"] == "extends" and row["checked"] is None, "a link judged differently since is unchecked again")
(findings.WORK / "checks.jsonl").unlink()
check(relink("replicates")["relation"] == "replicates", "without recorded checks the judgment stands as imported")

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
adds = T / "adds.jsonl"
adds.write_text("".join(json.dumps(d) + "\n" for d in (
    {"page": "pupil-gain", "citekey": B, "gid": "G2", "note": "pupil and gain", "accept": True},
    {"page": "pupil-gain", "citekey": A, "gid": "G1", "note": "another question", "accept": False},
    {"page": "locomotion-suppression", "citekey": A, "gid": "G1", "note": "already there"},
    {"page": "no-such-page", "citekey": A, "gid": "G1"},
    {"page": "pupil-gain", "citekey": "gamma-2022-x", "gid": "G9"})), encoding="utf-8")
code, out = run(topics, ["litwik topics", "add", str(adds)])
held = [tuple(r) for r in conn.execute("SELECT page, citekey, gid, note FROM topic_members ORDER BY page, citekey")]
check(code == 1 and ("pupil-gain", B, "G2", "pupil and gain") in held and len(held) == 3
      and "1 memberships added on 1 pages; 1 rejected, 1 already there; 2 lines refused" in out,
      f"add stores an accepted membership, keeps the others, and refuses an unknown page or finding ({out.strip()[:120]})")
check(("locomotion-suppression", A, "G1", "sub-claim 1") in held, "and leaves an existing member's note as it was")
conn.execute("DELETE FROM topic_members WHERE page = 'pupil-gain'")
conn.commit()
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
                     ["area/a1"]), "without a state tag, area and neuromodulator tags stay alternatives")
HUM = ["state/learning", "species/human"]
check(topics.offered(HUM, f("STG", "learning"), ["state/learning", "species/human"]), "state and species both match: offered")
check(not topics.offered(HUM, f("STG", "attention"), ["state/attention", "species/human"]),
      "a human paper's finding without the state is not offered")
check(not topics.offered(HUM, f("A1", "learning"), ["state/learning", "species/mouse"]),
      "the state in another species is not offered")
GATE = ["state/learning", "mod/acetylcholine", "cell/vip"]
check(topics.offered(GATE, {**f("A1", "learning"), "statement": "VIP cells gate plasticity"}, ["state/learning"]),
      "state and one of the cell or neuromodulator tags: offered")
check(not topics.offered(GATE, {**f("A1", "arousal"), "statement": "VIP cells fire with arousal"}, ["state/arousal"]),
      "a cell-type finding without the state is not offered")
check(topics.offered(["state/learning", "area/a1", "species/songbird"], f("NCM", "learning"), ["species/songbird"]),
      "with areas and another kind, either narrows the state")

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

print("\n== 6. split: an oversized page into child pages")
topics.FACETS = T / "vault" / "config" / "facets.json"
topics.FACETS.parent.mkdir(parents=True, exist_ok=True)
topics.FACETS.write_text(json.dumps({"tag_map": {t: [] for t in (
    "state/locomotion", "state/movement", "state/arousal", "state/learning", "state/sleep-anesthesia", "area/a1",
    "area/ic", "area/v1", "species/mouse")}}), encoding="utf-8")
K1, K2, K3, K4 = "kappa-2018-tones", "lambda-2019-motor", "mu-2020-pupil", "nu-2021-training"
K5, K6, K7, K8 = "xi-2022-sleep", "omicron-2017-midbrain", "pi-2016-visual-gain", "rho-2023-running"
K9 = "sigma-2024-running-arousal"  # cited in both children's blocks; its finding fits both
for key, gid, area, sv, d in ((K1, "G1", "A1", "locomotion", "decrease"), (K1, "G2", "A1", "locomotion", "decrease"),
                              (K2, "G1", "A1", "movement", "decrease"), (K3, "G1", "A1", "arousal", "mixed"),
                              (K3, "G2", "A1", "sleep-anesthesia", "decrease"),  # cited by a child, fits none
                              (K4, "G1", "A1", "learning", "increase"), (K5, "G1", "A1", "sleep-anesthesia", "decrease"),
                              (K6, "G1", "IC", "locomotion", "decrease"), (K7, "G1", "V1", "locomotion", "increase"),
                              (K8, "G1", "A1", "locomotion", "decrease"), (K9, "G1", "A1", "locomotion; arousal", "mixed")):
    conn.execute("INSERT INTO general_findings (citekey, gid, statement, species, area, layer, cell_type, state_variable,"
                 " direction, figure, other_states, evidence, check_note, verified_evidence, verified_support) VALUES "
                 "(?,?,?,'mouse',?,'','',?,?,'','pupil not measured','c001','',1,1)",
                 (key, gid, f"{sv} changes responses in {area} ({key} {gid}).", area, sv, d))
for key in (K1, K2, K3, K4, K5, K6, K7, K8, K9):
    area = {K6: "ic", K7: "v1"}.get(key, "a1")
    page(WIKI / "sources" / f"{key}.md",
         {"type": "source", "title": key, "created": "2026-11-22", "updated": "2026-11-22", "citekey": key,
          "authors": f"[{key.split('-')[0].capitalize()} A, Other B, Third C]", "year": key.split("-")[1],
          "tags": f"[state/locomotion, state/movement, area/{area}, species/mouse]"}, f"# {key}\n")
CORTEX = WIKI / "circuits" / "test-cortex.md"
CORTEX.write_text(f"""---
type: circuit
title: Test cortex and state
created: 2026-11-01
updated: 2026-11-01
tags: [area/a1, species/mouse]
topic_tags: [area/a1]
sources: [{K1}, {K2}, {K3}, {K4}, {K5}]
---

# Test cortex and state

**Summary:** Running lowers tone responses in this cortex ([[{K1}|Kappa 2018]]).

## Definition / scope

Everything about a test A1.

## Evidence

### State effects by layer

| Layer | Finding | Source |
|---|---|---|
| L2/3 | Lower responses during running | [[{K1}\\|Kappa 2018]] |

### Locomotion suppresses tone responses in L2/3

Running reduced tone-evoked responses ([[{K1}|Kappa 2018]], Fig. 2c). Motor input carried part of it ([[{K2}|Lambda 2019]]). Running and arousal changed responses together ([[{K9}|Sigma 2024]]).

> [!question] Open question
> Does motor input explain all of it?

### Pupil-linked arousal

Arousal changed gain non-monotonically ([[{K3}|Mu 2020]]). Arousal rose with running ([[{K9}|Sigma 2024]]).

> [!warning] Contradiction
> Mu 2020 found a mixed effect where the running studies found a decrease ([[{K3}|Mu 2020]]).

### Learning adds non-sensory signals

Training added choice signals ([[{K4}|Nu 2021]]).

#### Within learning

More on training ([[{K4}|Nu 2021]]).

## Evidence table
<!-- litwik:generated start: findings -->
| old row | [[{K1}\\|Kappa 2018]] |
**Bold line inside the table region**
<!-- litwik:generated end -->

## Contradictions and open questions

> [!warning] Contradiction
> Sleep and running differ ([[{K1}|Kappa 2018]]; [[{K5}|Xi 2022]]).

> [!question] Open question
> Does sleep matter here?

## Related

- [[locomotion-suppression]]
""", encoding="utf-8", newline="\r\n")
MODAL = WIKI / "concepts" / "test-modalities.md"
MODAL.write_text(f"""---
type: concept
title: Locomotion across test modalities
created: 2026-11-01
updated: 2026-11-01
tags: [state/locomotion, area/a1, area/v1, area/ic]
topic_tags: [state/locomotion]
sources: [{K1}, {K6}, {K7}]
---

# Locomotion across test modalities

**Summary:** Running lowers auditory responses and raises visual ones ([[{K1}|Kappa 2018]]; [[{K7}|Pi 2016]]).

## Definition / scope

Running in several senses.

## Evidence

**Auditory cortex: evoked responses fall.**

Running lowers A1 responses ([[{K1}|Kappa 2018]]).

A second paragraph on A1.

**Auditory midbrain (IC).** IC responses fall during running ([[{K6}|Omicron 2017]]).

**Visual cortex: gain rises.** V1 responses rise ([[{K7}|Pi 2016]]).

> [!note] Confound
> Arousal was not measured.

**Behaviour: detection.** Detection falls for tones ([[{K1}|Kappa 2018]]).

## Evidence table
<!-- litwik:generated start: findings -->
<!-- litwik:generated end -->

## Mechanisms

**Noradrenaline route.** Blocking noradrenaline abolished the V1 gain ([[{K7}|Pi 2016]]).

## Contradictions and open questions

> [!warning] Contradiction
> Auditory and visual signs differ ([[{K1}|Kappa 2018]]; [[{K7}|Pi 2016]]).

## Related

- [[test-cortex]]
""", encoding="utf-8", newline="\n")
conn.executemany("INSERT INTO topic_members (page, citekey, gid, note, created) VALUES (?, ?, ?, ?, '2026-11-01 10:00')",
                 [("test-cortex", K1, "G1", "layers"), ("test-cortex", K1, "G2", "movement"),
                  ("test-cortex", K2, "G1", "movement"), ("test-cortex", K3, "G1", "arousal"),
                  ("test-cortex", K3, "G2", "sleep, in the arousal paper"), ("test-cortex", K4, "G1", "learning"),
                  ("test-cortex", K5, "G1", "sleep"), ("test-cortex", K9, "G1", "running and arousal"),
                  ("test-modalities", K1, "G1", "auditory"), ("test-modalities", K6, "G1", "midbrain"),
                  ("test-modalities", K7, "G1", "visual")])
conn.commit()
PLANS = T / "plans"
PLANS.mkdir()
PLAN1 = {"page": "test-cortex", "date": "2026-11-22", "children": [
    {"name": "test-cortex-movement", "type": "concept", "title": "Movement suppression in test cortex",
     "topic_tags": ["state/locomotion", "state/movement", "area/a1"],
     "tags": ["state/locomotion", "state/movement", "area/a1", "species/mouse"],
     "blocks": ["### Locomotion suppresses tone responses in L2/3"],
     "summary": f"Running lowers L2/3 tone responses ([[{K1}|Kappa 2018]]), partly through motor input "
                f"([[{K2}|Lambda 2019]]).",
     "scope": "Locomotion and other movement in test A1.",
     "parent_summary": f"Running suppresses L2/3 tone responses ([[{K1}|Kappa 2018]])."},
    {"name": "test-cortex-arousal-learning", "type": "circuit", "title": "Arousal and learning in test cortex",
     "topic_tags": ["state/arousal", "state/learning", "area/a1"], "tags": ["state/arousal", "state/learning", "area/a1"],
     "blocks": ["### Pupil-linked arousal", "### Learning adds non-sensory signals"],
     "summary": f"Arousal sets gain ([[{K3}|Mu 2020]]) and training adds choice signals ([[{K4}|Nu 2021]]).",
     "scope": "Arousal and learning in test A1.", "parent_summary": "Arousal and training change test A1 responses."}]}


def plan_file(plan: dict, label: str) -> str:
    path = PLANS / f"{label}.json"
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    return str(path)


def variant(base: dict, child: int, **change) -> dict:
    plan = json.loads(json.dumps(base))
    plan["children"][child].update(change)
    return plan


def snapshot():
    files = {p.relative_to(T).as_posix(): p.read_bytes() for p in (T / "vault").rglob("*.md")}
    members = sorted(tuple(r) for r in conn.execute("SELECT page, citekey, gid, note, created FROM topic_members"))
    arch = sorted(p.name for p in (topics.WORK / "archive").iterdir()) if (topics.WORK / "archive").exists() else []
    return files, members, arch


code, out = run(topics, ["litwik topics", "blocks", "test-cortex"])
check(code == 0 and '"### Locomotion suppresses tone responses in L2/3"' in out and '"#### Within learning"' in out
      and f"{K1}, {K2}" in out, "blocks lists each block's exact text and the papers it cites")
check("## Contradictions and open questions" in out.split("Protected")[1] and "Bold line inside" not in out,
      "blocks names the protected sections and leaves out the generated region")
code, out = run(topics, ["litwik topics", "blocks", "test-modalities"])
check('"**Auditory cortex: evoked responses fall.**"' in out and '"**Noradrenaline route.**"' in out,
      "blocks gives a bold-lead block by its bold words")

(T / "vault" / "raw" / "notes").mkdir(parents=True, exist_ok=True)
(T / "vault" / "raw" / "notes" / "Lab-Meeting.md").write_text("# Lab meeting\n", encoding="utf-8")
before = snapshot()
refusals = [
    ("missing", variant(PLAN1, 0, blocks=["### Not on this page"]), "is not on the page"),
    ("protected", variant(PLAN1, 0, blocks=["## Contradictions and open questions"]), "protected section"),
    ("lead", variant(PLAN1, 0, blocks=["**Summary:**"]), "page's head"),
    ("whole", variant(PLAN1, 0, blocks=["## Evidence"]), "whole evidence section"),
    ("region", variant(PLAN1, 0, blocks=["**Bold line inside the table region"]), "inside the generated region"),
    ("summary", variant(PLAN1, 1, summary=f"Arousal and sleep interact ([[{K5}|Xi 2022]])."),
     f"its summary cites {K5}, which its blocks do not"),
    ("claimed", variant(PLAN1, 1, blocks=["### Pupil-linked arousal", "### Locomotion suppresses tone responses in L2/3"]),
     "also claimed by child 'test-cortex-movement'"),
    ("nested", variant(PLAN1, 1, blocks=["### Learning adds non-sensory signals", "#### Within learning"]), "lies inside block"),
    ("existing", variant(PLAN1, 0, name="locomotion-suppression"), "already exists in the vault"),
    ("vault-wide, any case", variant(PLAN1, 0, name="lab-meeting"), "already exists in the vault"),
    ("debate", variant(PLAN1, 0, type="debate"), "a debate page's tags include status/contested"),
    ("vocabulary", variant(PLAN1, 0, topic_tags=["state/locomotor"]), "not in the controlled vocabulary"),
]
for label, plan, expect in refusals:
    code, out = run(topics, ["litwik topics", "split", plan_file(plan, label)])
    said = next((line.strip() for line in out.splitlines() if expect in line), out.strip()[-100:])
    check(code == 1 and expect in out and "nothing written" in out and snapshot() == before,
          f"refused, nothing written: {label} ({said[:110]})")
real_child_page = topics._child_page
topics._child_page = lambda *a: real_child_page(*a).replace("> [!warning] Contradiction", "> [!note] Contradiction")
code, out = run(topics, ["litwik topics", "split", plan_file(PLAN1, "plan1")])
topics._child_page = real_child_page
check(code == 1 and "Contradiction callouts would fall from 2 to 1" in out and snapshot() == before,
      "a callout lost on the way is caught by the counts check, and nothing is written")
code, out = run(topics, ["litwik topics", "split", plan_file(PLAN1, "plan1"), "--dry-run"])
check(code == 0 and "The plan passes" in out and snapshot() == before, "--dry-run passes the plan and writes nothing")
check("Contradiction callouts 2 -> 2; open questions 2 -> 2; cited papers 6 -> 6" in out
      and "members: 8 -> 2" in out and "new wiki/concepts/test-cortex-movement.md" in out,
      "--dry-run prints the counts and what would be written")

(topics.WORK / "out" / "test-cortex.members.jsonl").write_text("{}\n", encoding="utf-8")  # an earlier integration's
code, out = run(topics, ["litwik topics", "split", plan_file(PLAN1, "plan1")])
MOVE = WIKI / "concepts" / "test-cortex-movement.md"
AL = WIKI / "circuits" / "test-cortex-arousal-learning.md"
par, mov, al = (p.read_text(encoding="utf-8") for p in (CORTEX, MOVE, AL))
check(code == 0 and "Split done: 2 child pages written, 3 blocks moved" in out, f"the split is applied ({code})")
check(par.count("### Locomotion suppresses") == 0 and "#### Within learning" not in par
      and "### State effects by layer" in par and "Does sleep matter here?" in par,
      "the moved blocks leave the parent; the rest of it stays")
check("### Movement suppression in test cortex\n\nRunning suppresses L2/3 tone responses "
      f"([[{K1}|Kappa 2018]]). See [[test-cortex-movement]].\n\n### Arousal and learning in test cortex\n\nArousal and "
      "training change test A1 responses. See [[test-cortex-arousal-learning]].\n\n## Evidence table" in par,
      "each child's summary and link take its first block's place, as a heading of that block's level")
check("updated: 2026-11-22" in par and f"sources: [{K1}, {K5}]" in par and "created: 2026-11-01" in par,
      "the parent's updated date and sources are recomputed")
check(mov.startswith("---\ntype: concept\ntitle: Movement suppression in test cortex\ncreated: 2026-11-22\nupdated: "
                     "2026-11-22\ntags: [state/locomotion, state/movement, area/a1, species/mouse]\n"
                     f"sources: [{K1}, {K2}, {K9}]\ntopic_tags: [state/locomotion, state/movement, area/a1]\n"
                     "parent: test-cortex\n---\n\n# Movement suppression in test cortex\n\n**Summary:** Running lowers"),
      "the child's frontmatter: type, title, dates, tags, sources from its blocks, topic_tags, parent")
check("## Definition / scope\n\nLocomotion and other movement in test A1.\n\nSplit from [[test-cortex]] on 2026-11-22."
      in mov and "## Evidence\n\n### Locomotion suppresses tone responses in L2/3\n\nRunning reduced tone-evoked "
      f"responses ([[{K1}|Kappa 2018]], Fig. 2c)." in mov and "> Does motor input explain all of it?\n\n## Evidence table"
      in mov, "the child's scope, then its blocks verbatim under ## Evidence, a ### block still ###")
check("[[test-cortex#Contradictions and open questions]]" in mov and "- [[test-cortex]]: the page this one was split "
      "from\n- [[test-cortex-arousal-learning]]: also split from it" in mov,
      "the child points to the parent's contradictions and links the parent and its sibling")
check("type: circuit" in al and "### Pupil-linked arousal" in al and "#### Within learning" in al
      and "> [!warning] Contradiction" in al, "the second child takes both its blocks, with what lies under them")
mem = lambda p: sorted((r[0], r[1], r[2]) for r in conn.execute(  # noqa: E731
    "SELECT citekey, gid, note FROM topic_members WHERE page = ?", (p,)))
BOTH = (K9, "G1", "running and arousal")
check(mem("test-cortex-movement") == [(K1, "G1", "layers"), (K1, "G2", "movement"), (K2, "G1", "movement"), BOTH]
      and mem("test-cortex-arousal-learning") == [(K3, "G1", "arousal"), (K4, "G1", "learning"), BOTH]
      and not {(K1, "G1"), (K2, "G1"), (K3, "G1"), (K4, "G1")} & {r[:2] for r in mem("test-cortex")},
      "a finding that fits a child moves to it with its note, and leaves the parent")
check((K3, "G2", "sleep, in the arousal paper") in mem("test-cortex")
      and (K3, "G2") not in {r[:2] for r in mem("test-cortex-arousal-learning")},
      "a finding whose paper a child's blocks cite, but which fits none of its topic_tags, stays on the parent")
check(BOTH in mem("test-cortex-movement") and BOTH in mem("test-cortex-arousal-learning")
      and (K9, "G1") not in {r[:2] for r in mem("test-cortex")},
      "a finding that fits two children joins both and leaves the parent")
check(mem("test-cortex") == [(K3, "G2", "sleep, in the arousal paper"), (K5, "G1", "sleep")]
      and f"([[{K1}|Kappa 2018]])" in par,
      "the parent keeps only what joined no child: Kappa 2018's findings left, though the parent still cites it")
check(par.count("| mouse |") == 2 and mov.count("| mouse |") == 4 and al.count("| mouse |") == 3,
      "the evidence tables of the parent and both children are compiled")
data = CORTEX.read_bytes() + MOVE.read_bytes()
check(data.count(b"\r\n") == data.count(b"\n"), "a CRLF page and its children are written with CRLF")
arch = [p for p in (topics.WORK / "archive").iterdir() if (p / "test-cortex.md").exists()]
check(len(arch) == 1 and (arch[0] / "test-cortex.split-plan.json").exists()
      and (arch[0] / "test-cortex.md").read_bytes() == before[0]["vault/wiki/circuits/test-cortex.md"]
      and len((arch[0] / "test-cortex.members.jsonl").read_text(encoding="utf-8").splitlines()) == 8,
      "the old parent, the plan and the parent's membership are archived")
check(not (topics.WORK / "out" / "test-cortex.members.jsonl").exists() and (arch[0] / "out" / "test-cortex.members.jsonl").exists(),
      "the parent's earlier integration output moves to the archive, so it can't undo the split")
code, out = run(topics, ["litwik topics", "split", plan_file(PLAN1, "plan1")])
check(code == 1 and "already exists in the vault" in out, "the same plan can't run twice")

print("\n== 7. split by bold-lead paragraphs, and routing after a split")
PLAN2 = {"page": "test-modalities", "date": "2026-11-22", "children": [
    {"name": "test-locomotion-auditory", "type": "concept", "title": "Locomotion in the test auditory system",
     "topic_tags": ["state/locomotion", "area/a1", "area/ic"], "tags": ["state/locomotion", "area/a1", "area/ic"],
     "blocks": ["**Auditory cortex: evoked", "**Auditory midbrain (IC).**"],
     "summary": f"Running lowers responses in A1 ([[{K1}|Kappa 2018]]) and IC ([[{K6}|Omicron 2017]]).",
     "scope": "Running in the auditory system.", "parent_summary": f"Running lowers IC responses ([[{K6}|Omicron 2017]])."},
    {"name": "test-locomotion-visual", "type": "concept", "title": "Locomotion in test V1",
     "topic_tags": ["state/locomotion", "area/v1"], "tags": ["state/locomotion", "area/v1"],
     "blocks": ["**Visual cortex: gain rises.**", "**Noradrenaline route.**"],
     "summary": f"Running raises V1 responses through noradrenaline ([[{K7}|Pi 2016]]).",
     "scope": "Running in V1.", "parent_summary": "Running raises V1 responses."}]}
before = snapshot()
code, out = run(topics, ["litwik topics", "split", plan_file(variant(PLAN2, 0, blocks=["**Auditory"]), "twice")])
check(code == 1 and "'**Auditory' matches 2 bold-lead paragraphs" in out and snapshot() == before,
      "refused, nothing written: a block found twice")
code, out = run(topics, ["litwik topics", "split", plan_file(PLAN2, "plan2")])
par = MODAL.read_text(encoding="utf-8")
vis = (WIKI / "concepts" / "test-locomotion-visual.md").read_text(encoding="utf-8")
aud = (WIKI / "concepts" / "test-locomotion-auditory.md").read_text(encoding="utf-8")
check(code == 0 and "Contradiction callouts 1 -> 1; open questions 0 -> 0; cited papers 3 -> 3" in out,
      f"a page with LF line endings splits by bold-lead blocks ({code})")
check("## Evidence\n\n**Locomotion in the test auditory system.** Running lowers IC responses "
      f"([[{K6}|Omicron 2017]]). See [[test-locomotion-auditory]].\n\n**Locomotion in test V1.** Running raises V1 "
      "responses. See [[test-locomotion-visual]].\n\n**Behaviour: detection.**" in par,
      "for bold-lead blocks the summary is a bold-lead paragraph")
check("## Mechanisms" not in par and "emptied headings dropped: '## Mechanisms'" in out and "Arousal was not" not in par,
      "a heading the split leaves empty is dropped from the parent")
check("## Evidence\n\n**Auditory cortex: evoked responses fall.**\n\nRunning lowers A1 responses" in aud
      and "A second paragraph on A1.\n\n**Auditory midbrain (IC).**" in aud,
      "a bold-lead block runs to the next bold lead, with its following paragraphs")
check(vis.index("## Evidence\n\n**Visual cortex: gain rises.**") < vis.index("> Arousal was not measured.")
      < vis.index("## Evidence table") < vis.index("## Mechanisms\n\n**Noradrenaline route.**")
      < vis.index("## Contradictions and open questions"),
      "blocks keep their section: Evidence before the table, Mechanisms after it")
check(mem("test-locomotion-auditory") == [(K1, "G1", "auditory"), (K6, "G1", "midbrain")]
      and mem("test-locomotion-visual") == [(K7, "G1", "visual")] and mem("test-modalities") == [],
      "on a bold-lead split each finding goes to the child it fits, and the parent keeps none of them")
for f_ in (topics.WORK / "input").glob("*.json"):
    f_.unlink()
SPLIT_PAGES = ["--pages", "test-cortex", "test-cortex-movement", "test-cortex-arousal-learning"]
code, out = run(topics, ["litwik topics", "route", K2, *SPLIT_PAGES])
check((K2, "G1") not in [(r[0], r[1]) for r in mem("test-cortex")]
      and not (topics.WORK / "input" / "test-cortex.json").exists(),
      "the parent is not offered again a finding that moved to a child page")
code, out = run(topics, ["litwik topics", "route", K8, *SPLIT_PAGES])
kid = json.loads((topics.WORK / "input" / "test-cortex-movement.json").read_text(encoding="utf-8"))
check([(c["citekey"], c["gid"]) for c in kid["candidates"]] == [(K8, "G1")]
      and not (topics.WORK / "input" / "test-cortex.json").exists(),
      "a new A1 running finding goes to the movement child, not to the parent")

print("\n== Line endings: compile and index leave each page its own")
# Written as text, a page took this system's line endings: a CRLF page came out LF on Linux, an LF page CRLF on Windows.
for path, nl, name in ((CORTEX, b"\r\n", "CRLF"), (MODAL, b"\n", "LF")):
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", nl))
    run(topics, ["litwik topics", "compile", path.stem])  # its table is there and up to date
    was = path.read_bytes()
    a = was.index(b"<!-- litwik:generated start: findings -->")
    emptied = was[:a] + b"<!-- litwik:generated start: findings -->" + nl + was[was.index(b"<!-- litwik:generated end -->", a):]
    path.write_bytes(emptied)  # its table emptied by hand, so that compile writes the page again
    run(topics, ["litwik topics", "compile", path.stem])
    now = path.read_bytes()
    check(now != emptied and now == was and now.count(b"\r\n") == (now.count(b"\n") if nl == b"\r\n" else 0),
          f"compile writes a {name} page with {name} line endings")
HUB = WIKI / "hubs" / "locomotion-and-movement.md"
for hub_nl, index_nl, said in ((b"\r\n", b"\n", "index writes a CRLF hub with CRLF and an LF index.md with LF"), (b"\n", b"\r\n", "and the other way round")):
    for path, nl in ((HUB, hub_nl), (topics.INDEX, index_nl)):
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", nl))
    run(topics, ["litwik topics", "index"])
    kept = [data.count(b"\r\n") == (data.count(b"\n") if nl == b"\r\n" else 0) and b"\n" in data
            for data, nl in ((HUB.read_bytes(), hub_nl), (topics.INDEX.read_bytes(), index_nl))]
    check(all(kept), f"{said} ({kept})")

print("\n== 8. check a rewritten page, suggest new pages")
PROSE = "Running lowers the sound responses of most neurons in this area, and the effect grows with speed."
TABLE = "\n".join([topics.START.format("findings"), "| Paper | Finding |", "|---|---|",
                   *[f"| [[p{i}]] G1 | Running lowers response {i}. |" for i in range(4)], topics.END])
OLD = f"""---
type: concept
title: Checked page
---

# Checked page

**Summary:** {PROSE}

## Evidence
{PROSE}

### In   layer 2/3
{PROSE}

## Evidence table
{TABLE}

## Contradictions and open questions

> [!warning] Contradiction
> One paper finds an increase.

> [!warning] Contradiction
> Another finds no change.

> [!question] Open question
> Does the layer matter?

## Related
"""


def small_wiki(name: str) -> Path:
    """A wiki of its own for one test, so that the pages above do not count; topics reads it until `real_wiki`."""
    root = T / name / "wiki"
    for d in ("concepts", "sources"):
        (root / d).mkdir(parents=True)
    topics.WIKI_DIR, topics.WORK = root, T / name / "topics"
    (topics.WORK / "out").mkdir(parents=True)
    return root


def real_wiki() -> None:
    topics.WIKI_DIR, topics.WORK = WIKI, T / "kb" / "topics"


def add_findings(key: str, count: int, first: int = 1, verified: int = 1) -> None:
    for i in range(first, first + count):
        conn.execute("INSERT INTO general_findings (citekey, gid, statement, species, area, state_variable, direction, "
                     "evidence, check_note, verified_evidence, verified_support) VALUES (?,?,'x','mouse','A1','locomotion',"
                     "'decrease','c001','',1,?)", (key, f"G{i}", verified))
    conn.commit()


def test_worse_each_loss() -> None:
    more = OLD.replace("## Related\n", f"## Related\n{PROSE}\n")  # words added, so that only one rule is broken
    check(topics.worse(OLD, OLD) == [] and topics.worse(OLD, more) == [], "a page that lost nothing: no line")
    check(topics.worse(OLD, more.replace("### In   layer 2/3", "### In layer 2/3").replace("\n", "\r\n")) == [],
          "other spacing in a heading, or other line ends, are no loss")
    cut = OLD.replace("Running lowers the sound responses of most neurons in this area, ", "", 1)
    for what, new, names in (
            ("a heading", more.replace("### In   layer 2/3\n", ""), "### In layer 2/3"),
            ("a heading's level", more.replace("### In ", "#### In "), "### In layer 2/3"),
            ("a contradiction", more.replace("> [!warning] Contradiction\n> Another", "> Another"), "Contradiction"),
            ("an open question", more.replace("> [!question] Open question\n", ""), "Open question"),
            ("an open question made another question callout",
             more.replace("[!question] Open question", "[!question] Background context"), "Open question"),
            ("words", cut, "words"),
            ("the type", more.replace("type: concept", "type: debate"), "debate")):
        got = topics.worse(OLD, new)
        check(len(got) == 1 and names in got[0], f"{what} lost: one line that names it ({got})")
    ten = OLD.replace("Running lowers the sound responses of most neurons in this ", "", 1)
    check(topics.worse(OLD, ten) == ["10 fewer words"], f"ten words fewer ({topics.worse(OLD, ten)})")
    twice = OLD.replace("## Related", "### In layer 2/3\n\n## Related")
    check(topics.worse(twice, more) == ["heading lost: ### In layer 2/3"], "one of two equal headings lost: one line")
    for what, head, want in (("an indented", "  ## Layers", "## Layers"), ("a closed", "## Layers ##", "## Layers"),
                             ("an underlined", "Layers\n------", "## Layers"),
                             ("a two-line underlined", "Layers and\ncells\n===", "# Layers and cells")):
        with_head = OLD.replace("## Related", f"{head}\n\n## Related")
        got = topics.worse(with_head, more)
        check(got == [f"heading lost: {want}"], f"{what} heading lost: one line ({got})")
        check(topics.worse(with_head, more.replace("## Related", f"{want}\n\n## Related")) == [],
              f"{what} heading written as '{want}' is no loss")
    for what, text in (("a rule after a blank line", "Text.\n\n---"), ("a rule after a list", "- one\ntwo\n---"),
                       ("a rule after a callout", "> one\n---"), ("a rule after a table", "| a |\n|---|\n| b |\n---"),
                       ("code", "```\n## Not one\n~~~\nNor this\n---\n```"), ("indented code", "    ## Not one")):
        got = topics.worse(OLD.replace("## Related", f"{text}\n\n## Related"), more)
        check(got == [], f"{what} is no heading ({got})")
    notes = "\n".join([topics.START.format("notes"), "## Notes", PROSE, topics.END, ""])
    got = topics.worse(OLD.replace("## Related", notes + "\n## Related"), OLD)
    check(len(got) == 2 and "fewer words" in got[0] and got[1] == "heading lost: ## Notes",
          f"a generated region other than the evidence table counts ({got})")


def test_worse_ignores_table() -> None:
    short = OLD.replace("| [[p2]] G1 | Running lowers response 2. |\n", "").replace("| [[p3]] G1 | Running lowers response 3. |\n", "")
    check(short.count("[[p") == 2 and topics.worse(OLD, short) == [], "an evidence table two rows shorter is no loss")


def test_check_command() -> None:
    root = small_wiki("checked")
    add_findings("checked-2020-a", 1)
    add_findings("checked-2020-a", 1, first=2, verified=0)
    out_dir = topics.WORK / "out"
    member = lambda gid: json.dumps({"citekey": "checked-2020-a", "gid": gid, "note": "x"}) + "\n"  # noqa: E731
    for name in ("good", "headless", "unverified", "unwritten", "memberless", "garbled"):
        (root / "concepts" / f"{name}.md").write_text(OLD, encoding="utf-8")
        (out_dir / f"{name}.md").write_text(OLD, encoding="utf-8")
        (out_dir / f"{name}.members.jsonl").write_text(member("G1"), encoding="utf-8")
    page(root / "sources" / "checked-2020-a.md", {"type": "source"}, "# Checked 2020")
    (out_dir / "headless.md").write_text(OLD.replace("### In   layer 2/3", PROSE), encoding="utf-8")
    (out_dir / "unverified.members.jsonl").write_text(member("G1") + member("G2"), encoding="utf-8")
    code, out = run(topics, ["litwik topics", "check", "good", "headless", "unverified"])
    lines = out.splitlines()
    check(code == 1 and len(lines) == 3 and lines[0] == "good: ok" and lines[1].startswith("headless: ")
          and "### In layer 2/3" in lines[1] and lines[2].startswith("unverified: ") and "checked-2020-a G2" in lines[2],
          f"check passes the good page and names the problem of the two others ({lines})")
    code, out = run(topics, ["litwik topics", "check", "good"])
    check(code == 0 and out == "good: ok\n", "exit 0 when every page is good")
    (out_dir / "unwritten.md").unlink()
    (out_dir / "memberless.members.jsonl").unlink()
    (out_dir / "garbled.members.jsonl").write_text("{not json\n[1]\n", encoding="utf-8")
    for name in ("unwritten", "memberless", "garbled", "no-such-page", "checked-2020-a"):
        code, out = run(topics, ["litwik topics", "check", name])
        check(code == 1 and out.startswith(f"{name}: ") and len(out.splitlines()) == 1 and out != f"{name}: ok\n",
              f"exit 1 with the reason ({out.strip()})")
    # an import of a file that is no membership file leaves the page's saved members alone
    saved = lambda: [tuple(r) for r in conn.execute(  # noqa: E731
        "SELECT citekey, gid, note FROM topic_members WHERE page = 'garbled'")]
    (out_dir / "garbled.members.jsonl").write_text(member("G1"), encoding="utf-8")
    run(topics, ["litwik topics", "import", "garbled"])
    before = saved()
    for text in ("[]\n", member("G1") + "null\n"):
        (out_dir / "garbled.members.jsonl").write_text(text, encoding="utf-8")
        code, out = run(topics, ["litwik topics", "import", "garbled"])
        check(code == 1 and "NOT imported" in out and len(before) == 1 and saved() == before,
              f"a line that is no JSON object: nothing imported, the members stay ({out.strip()})")
    real_wiki()


def test_check_members() -> None:
    root = small_wiki("held")
    add_findings("held-2020-a", 4)
    add_findings("held-2020-a", 1, first=5, verified=0)
    (root / "concepts" / "held.md").write_text(OLD, encoding="utf-8")
    (topics.WORK / "out" / "held.md").write_text(OLD, encoding="utf-8")
    conn.executemany("INSERT INTO topic_members (page, citekey, gid) VALUES ('held', 'held-2020-a', ?)",
                     [("G1",), ("G2",), ("G3",)])
    conn.commit()
    path = topics.WORK / "out" / "held.members.jsonl"
    for gids, want in (((), "3 fewer members"), ((1, 2), "1 fewer member"), ((1, 2, 4), "ok"), ((1, 2, 3, 4), "ok"),
                       ((1, 2, 2), "1 fewer member")):  # one finding named twice is one member
        path.write_text("".join(json.dumps({"citekey": "held-2020-a", "gid": f"G{i}"}) + "\n" for i in gids), encoding="utf-8")
        code, out = run(topics, ["litwik topics", "check", "held"])
        check(out == f"held: {want}\n" and code == (want != "ok"), f"3 members, a file naming {gids}: {out.strip()}")
    conn.execute("UPDATE topic_members SET gid = 'G5' WHERE page = 'held' AND gid = 'G3'")
    conn.commit()
    path.write_text("".join(json.dumps({"citekey": "held-2020-a", "gid": g}) + "\n" for g in ("G1", "G2")), encoding="utf-8")
    code, out = run(topics, ["litwik topics", "check", "held"])
    check(code == 1 and out == "held: 1 fewer member\n", f"a member that is no longer verified counts too ({out.strip()})")
    conn.execute("DELETE FROM topic_members WHERE page = 'held'")
    conn.commit()
    path.write_text("", encoding="utf-8")
    code, out = run(topics, ["litwik topics", "check", "held"])
    check(code == 0 and out == "held: ok\n", f"a page without members passes with an empty file ({out.strip()})")
    real_wiki()


def test_suggestions() -> None:
    root = small_wiki("suggested")
    for tag, counts in (("state/first", (4, 2, 2)), ("state/two-papers", (4, 4)), ("state/seven", (3, 2, 2)),
                        ("species/mouse", (8, 6, 6)), ("state/has-page", (3, 3, 3))):
        for i, count in enumerate(counts):
            key = f"{tag.split('/')[1]}-202{i}-x"
            page(root / "sources" / f"{key}.md", {"type": "source", "tags": f"[{tag}]"}, f"# {key}")
            add_findings(key, count)
    add_findings("seven-2020-x", 1, first=50, verified=0)  # not verified: does not count
    page(root / "concepts" / "has-page.md", {"type": "concept", "topic_tags": "[state/has-page]"}, "# Has a page")
    want = [{"tag": "state/first", "papers": 3, "findings": 8}]
    check(topics.suggestions(conn) == want, f"one suggestion, the first tag ({topics.suggestions(conn)})")
    code, out = run(topics, ["litwik topics", "suggest", "--json"])
    check(code == 0 and json.loads(out) == want, "suggest --json prints them as JSON")
    code, out = run(topics, ["litwik topics", "suggest"])
    check(code == 0 and out == "state/first: 8 findings, 3 papers\n", f"suggest prints a line each ({out.strip()})")
    (root / "concepts" / "has-page.md").unlink()
    check([s["tag"] for s in topics.suggestions(conn)] == ["state/has-page", "state/first"], "most findings first")
    real_wiki()


test_worse_each_loss()
test_worse_ignores_table()
test_check_command()
test_check_members()
test_suggestions()

conn.close()
failed = [m for ok_, m in RESULTS if not ok_]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)
