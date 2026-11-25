"""Tests for screening from the likeliest paper down (litwik.screen): the blocks, when reading stops, the sample of the
rest, what happens when that sample finds too much, and later rounds.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki (its in-scope question is read):  python tests/test_screen.py
Everything happens in a temp folder, with no network and no model. Nothing in the real wiki or its knowledge base is
written. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_screen_test_"))
os.environ["LITWIK_KB_DIR"] = str(T / "kb")
os.environ["LITWIK_DB"] = str(T / "kb" / "ac.sqlite")
sys.path.insert(0, str(SRC))
from litwik import common, discover, facets, screen  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
(T / "kb" / "decisions").mkdir(parents=True)
screen.BLOCK_MIN, screen.CHECK_MIN, screen.FILE_SIZE = 20, 30, 10
MODEL = "test-model"
RESULTS: list[tuple[bool, str]] = []
TRUE: dict[str, bool] = {}  # what a perfect reader would say


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg)


def fresh_wiki():
    """An empty knowledge base."""
    global conn
    with contextlib.suppress(NameError):
        conn.close()
    for f in (T / "kb").glob("ac.sqlite*"):
        f.unlink()
    for d in ("batches", "decisions"):
        shutil.rmtree(T / "kb" / d, ignore_errors=True)
    (T / "kb" / "decisions").mkdir()
    conn = common.connect()
    conn.executescript(common.CANDIDATES_DDL + facets.DDL + screen.DDL)
    TRUE.clear()
    return conn


def add(name: str, p: float | None, in_scope: bool, status: str = "harvested"):
    conn.execute("INSERT INTO candidates (openalex, title, abstract, year, venue, type, status) VALUES (?, ?, ?, 2020, 'J', 'article', ?)",
                 (name, f"Title {name}", f"Abstract {name}", status))
    if p is not None:
        answer(name, p)
    TRUE[name] = in_scope


def answer(name: str, p: float):
    q, h = screen.question()
    conn.execute("INSERT OR REPLACE INTO facet_qa VALUES (?, ?, ?, ?, ?, 'x')", (name, q, h, MODEL, json.dumps({"type": "noul", "noul": p})))


def judge(batches, leave_out=(), borderline=(), second_pass=True):
    """What the screening agents would write for these batch files."""
    for b in batches:
        ids = [json.loads(x)["openalex"] for x in Path(b["file"]).read_text(encoding="utf-8").splitlines()]
        first = [{"openalex": i, "decision": "borderline" if i in borderline else "include" if TRUE[i] else "exclude", "reason": "r", "screened_by": "s"}
                 for i in ids if i not in leave_out]
        (T / "kb" / "decisions" / f"{b['name']}.jsonl").write_text("".join(json.dumps(d) + "\n" for d in first), encoding="utf-8")
        unsure = [i for i in ids if i in borderline and i not in leave_out]
        if unsure and second_pass:
            (T / "kb" / "decisions" / f"{b['name']}-adjudicated.jsonl").write_text(
                "".join(json.dumps({"openalex": i, "decision": "include" if TRUE[i] else "exclude", "reason": "r", "screened_by": "a"}) + "\n" for i in unsure),
                encoding="utf-8")


def run(limit: int = 200) -> list[dict]:
    """Every step to the end, with perfect readers."""
    out = []
    for _ in range(limit):
        s = screen.step(conn, MODEL)
        out.append(s)
        if s["do"] not in ("read", "check"):
            break
        judge(s["batches"])
    return out


def value(sql: str, *args):
    return conn.execute(sql, args).fetchone()[0]


def pool(n: int, seed: int = 1, good: bool = True, share: float = 0.15, prefix: str = "W"):
    """n candidates; in a good ranking the chance of being in scope falls steeply with the probability."""
    rng = random.Random(seed)
    for i in range(n):
        p = round(rng.random(), 4)
        add(f"{prefix}{i:04d}", p, rng.random() < (min(0.95, 6.4 * share * p ** 5) if good else share))
    conn.commit()


print("\n== 1. candidates without a probability are asked about first")
fresh_wiki()
add("A1", 0.9, True)
add("A2", None, False)
conn.commit()
s = screen.step(conn, MODEL)
check(s["do"] == "ask" and s["n"] == 1 and "facets ask" in s["command"] and not s["batches"], f"one lacks a probability: ask ({s['note']})")
s = screen.step(conn, MODEL, go_on=True)
check(s["do"] == "read" and s["n"] == 1, "--go-on reads the others")
judge(s["batches"])
s = screen.step(conn, MODEL, go_on=True)
check(s["do"] == "done" and "1 have no probability" in s["note"] and value("SELECT status FROM candidates WHERE openalex = 'A2'") == "harvested",
      f"and says how many were left out, untouched ({s['note']})")

print("\n== 2. blocks from the top, as batch files")
fresh_wiki()
pool(1000)
s = screen.step(conn, MODEL)
top = [r[0] for r in conn.execute("SELECT openalex FROM facet_qa ORDER BY json_extract(answer, '$.noul') DESC, openalex LIMIT 20")]
handed = [json.loads(x)["openalex"] for b in s["batches"] for x in Path(b["file"]).read_text(encoding="utf-8").splitlines()]
check(s["do"] == "read" and s["n"] == 20 and [b["n"] for b in s["batches"]] == [10, 10] and handed == top, "a block is the 20 likeliest, in files of 10")
line = json.loads(Path(s["batches"][0]["file"]).read_text(encoding="utf-8").splitlines()[0])
check(set(line) == {"openalex", "title", "year", "venue", "type", "abstract"} and line["abstract"] == f"Abstract {top[0]}",
      "a batch line has the fields the screening agents read, as discover batches writes them")
check(value("SELECT count(*) FROM candidates WHERE status = 'pending' AND score IS NOT NULL AND audit = 0") == 20, "its papers are pending, with the probability as score")
same = screen.step(conn, MODEL)
check([b["file"] for b in same["batches"]] == [b["file"] for b in s["batches"]] and same["n"] == 20, "asked again before any answer, the same files come back")

print("\n== 3. what the agents leave out is handed out again, and skipped in the end")
lost, unsure = handed[3], handed[14]
judge(s["batches"], leave_out=[lost], borderline=[unsure], second_pass=False)
s2 = screen.step(conn, MODEL)
again = [json.loads(x)["openalex"] for b in s2["batches"] for x in Path(b["file"]).read_text(encoding="utf-8").splitlines()]
check(s2["do"] == "read" and sorted(again) == sorted([lost, unsure]) and "-again1-" in s2["batches"][0]["name"] and s2["took_in"] == 18,
      "a paper without a line, and a borderline one without its second pass, go out again in a new file")
judge(s2["batches"], leave_out=[lost], borderline=[unsure])
s3 = screen.step(conn, MODEL)
check([json.loads(x)["openalex"] for x in Path(s3["batches"][0]["file"]).read_text(encoding="utf-8").splitlines()] == [lost] and "-again2-" in s3["batches"][0]["name"],
      "the second pass settles the borderline one; the other is tried a third time")
judge(s3["batches"], leave_out=[lost])
s4 = screen.step(conn, MODEL)
check(s4["do"] == "read" and s4["n"] == 20 and value("SELECT kind FROM screen_items WHERE openalex = ?", lost) == "skipped"
      and value("SELECT status FROM candidates WHERE openalex = ?", lost) == "parked", "after three tries it is left without a decision, and reading goes on")
check(value("SELECT count(*) FROM candidates WHERE decision IS NOT NULL") == 19, "the block's other papers are decided")
bad = Path(T / "kb" / "decisions" / f"{s4['batches'][0]['name']}.jsonl")
bad.write_text('{"openalex": "W1", "decision"\n', encoding="utf-8")
try:
    screen.step(conn, MODEL)
    stopped = ""
except SystemExit as e:
    stopped = str(e)
check(bad.name in stopped and "line 1" in stopped, f"a line that is not JSON stops with the file's name ({stopped[:80]})")
bad.unlink()

print("\n== 4. reading stops when it runs dry, and a random sample of the rest is read")
fresh_wiki()
pool(1000)
steps = run()
kinds = [x["do"] for x in steps]
check(kinds[-2:] == ["check", "done"] and set(kinds[:-2]) == {"read"}, f"read, then one check, then done ({len(kinds)} steps)")
seen = screen.status(conn, MODEL)[0]
check(all(b["found"] >= 0.05 * b["n"] for b in seen["blocks"][:-2]) or len(seen["blocks"]) > 2, "blocks are counted one by one")
check(all(b["found"] < 0.05 * b["n"] for b in seen["blocks"][-2:]) and not any(
    all(b["found"] < 0.05 * b["n"] for b in seen["blocks"][i:i + 2]) for i in range(len(seen["blocks"]) - 2)), "it stopped at the first two dry blocks in a row, not before")
check(steps[-2]["n"] == 30 and value("SELECT count(*) FROM candidates WHERE audit = 1 AND audit_of = 'stop'") == 30, "the check is a sample of 30, marked as one")
floor = seen["floor"]
check(floor == seen["blocks"][-1]["to"] and value("SELECT count(*) FROM screen_items i JOIN candidates c USING (openalex) WHERE i.kind = 'left' AND "
                                                  "(c.status != 'parked' OR c.decision IS NOT NULL OR i.p > ? OR c.score != i.p)", floor) == 0,
      f"the floor is where it stopped ({floor}); the rest is parked below it, with its probability as score")
found, real = value("SELECT count(*) FROM candidates WHERE decision = 'include'"), sum(TRUE.values())
check(found >= 0.9 * real and seen["read"] + seen["left"] == 1000 and seen["read"] < 700, f"{found} of {real} in scope found with {seen['read']} of 1000 read")
check(seen["found"] == found and seen["missed_low"] <= real - found <= seen["missed_high"] + 1, f"what it says it missed holds the truth ({real - found} in {seen['missed_low']}-{seen['missed_high']})")
n = len(list((T / "kb" / "batches").glob("*.jsonl")))
s = screen.step(conn, MODEL)
check(s["do"] == "done" and len(list((T / "kb" / "batches").glob("*.jsonl"))) == n and len(screen.status(conn, MODEL)) == 1, "asked again, it is done and starts nothing")

print("\n== 5. a later round reads no further down than the floor")
pool(400, seed=7, prefix="N")
before = value("SELECT count(*) FROM screen_items WHERE kind = 'left'")
steps = run()
later = screen.status(conn, MODEL)[1]
check(all(b["to"] >= floor for b in later["blocks"]) and later["floor"] == floor, "only new papers at or above the floor are read")
below = value("SELECT count(*) FROM candidates c WHERE openalex LIKE 'N%' AND (SELECT json_extract(answer, '$.noul') FROM facet_qa q WHERE q.openalex = c.openalex) < ?", floor)
check(steps[-2]["do"] == "check" and steps[-2]["n"] == -(-below * 2 // 100), f"and 2% of the new ones below it ({steps[-2]['n']} of {below})")
check(value("SELECT count(*) FROM screen_items WHERE kind = 'left' AND round = 1") == before, "what the first round left is not read again")
add("N9999", 0.99, True)
conn.commit()
steps = run()
check([x["do"] for x in steps] == ["read", "done"] and steps[0]["n"] == 1 and value("SELECT decision FROM candidates WHERE openalex = 'N9999'") == "include", "a round can be one paper")

print("\n== 6. a model that ranks badly: the sample sees it, and reading goes on (blocks and samples at their real sizes)")
screen.BLOCK_MIN, screen.CHECK_MIN, screen.FILE_SIZE = 200, 300, 100
fresh_wiki()
pool(4000, seed=3, good=False, share=0.03)
steps = run()
s = screen.status(conn, MODEL)[0]
rnd = screen.last_round(conn, MODEL)
real, found = sum(TRUE.values()), value("SELECT count(*) FROM candidates WHERE decision = 'include'")
checked = [i for i, x in enumerate(steps) if x["do"] == "check"]
check(len(checked) == 1 and checked[0] < len(steps) - 2, f"after the check it read on ({len(steps) - checked[0] - 2} more blocks)")
check(rnd["read_to"] is not None and rnd["floor"] == rnd["read_to"] and value("SELECT count(*) FROM screen_items WHERE kind = 'left' AND p >= ?", rnd["read_to"]) == 0,
      f"down to the probability the sample asks for ({rnd['read_to']})")
early = sum(b["found"] for b in s["blocks"][:checked[0]])
check(s["share_missed"] <= screen.MISSED and found >= 0.6 * real and found > 4 * early,
      f"by the sample at most a tenth is missed then (truly {found} of {real} found, where the dry rule alone stopped at {early})")
fresh_wiki()
pool(3000, seed=3, good=False, share=0.12)
steps = run()
check(value("SELECT count(*) FROM candidates WHERE decision IS NULL") == 0 and screen.last_round(conn, MODEL)["floor"] is None and steps[-1]["do"] == "done",
      "where it never runs dry everything is read, and that sets no floor")
fresh_wiki()
pool(4000, seed=9, share=0.004)
steps = run()
real, found = sum(TRUE.values()), value("SELECT count(*) FROM candidates WHERE decision = 'include'")
s = screen.status(conn, MODEL)[0]
check(found >= 0.85 * real and s["read"] < 2400, f"on a rare topic it stops early too ({found} of {real} found, {s['read']} of 4000 read)")
screen.BLOCK_MIN, screen.CHECK_MIN, screen.FILE_SIZE = 20, 30, 10

print("\n== 7. small pools, a reworded question, another model")
fresh_wiki()
pool(25, seed=5)
steps = run()
check([x["do"] for x in steps] == ["read", "read", "done"] and [x["n"] for x in steps[:2]] == [20, 5] and screen.last_round(conn, MODEL)["floor"] is None,
      "a small pool is read whole, and sets no floor")
fresh_wiki()
pool(1000)
run()
left = value("SELECT count(*) FROM candidates WHERE decision IS NULL")
real_question = screen.question
screen.question = lambda: (real_question()[0], "reworded0000")
s = screen.step(conn, MODEL)
check(s["do"] == "ask" and s["n"] == left, "reworded, the question is asked again of every undecided candidate")
for (oa,) in conn.execute("SELECT openalex FROM candidates WHERE decision IS NULL").fetchall():
    conn.execute("INSERT INTO facet_qa VALUES (?, ?, 'reworded0000', ?, '{\"type\": \"noul\", \"noul\": 0.5}', 'x')", (oa, real_question()[0], MODEL))
conn.commit()
s = screen.step(conn, MODEL)
check(s["do"] == "read" and s["round"] == 2 and screen.last_round(conn, MODEL)["floor"] is None and s["n"] == 20, "and starts over, with no floor, on what was left unread")
screen.question = real_question
check(screen.last_round(conn, "another-model") is None and screen.step(conn, "another-model")["do"] == "ask", "so does another decision model")

print("\n== 8. a wiki that was screened with a cut")
fresh_wiki()
pool(600, seed=11)
q, h = real_question()
p = screen.probabilities(conn, MODEL)
rng = random.Random(4)
for oa, x in p.items():
    if x >= 0.4:
        conn.execute("UPDATE candidates SET status = 'screened', decision = ? WHERE openalex = ?", ("include" if TRUE[oa] else "exclude", oa))
    elif rng.random() < 0.1:
        conn.execute("UPDATE candidates SET status = 'screened', decision = ?, audit = 1, audit_of = 'jev' WHERE openalex = ?", ("include" if TRUE[oa] else "exclude", oa))
    else:
        conn.execute("UPDATE candidates SET status = 'parked' WHERE openalex = ?", (oa,))
check("no shortlist" in screen.adopt(conn, MODEL), "without a shortlist there is nothing to adopt")
conn.execute("INSERT INTO meta VALUES ('jev_shortlist', ?)", (json.dumps({"cut": 0.4, "scored": 600, "question": q, "model": "other", "at": "2026-11-20 12:00:00"}),))
check("not adopted" in screen.adopt(conn, MODEL) and screen.last_round(conn, MODEL) is None, "a cut on another model's probabilities is not adopted")
conn.execute("UPDATE meta SET value = ? WHERE key = 'jev_shortlist'", (json.dumps({"cut": 0.4, "scored": 600, "question": q, "model": MODEL, "at": "2026-11-20 12:00:00"}),))
conn.commit()
said = screen.adopt(conn, MODEL)
rnd = screen.last_round(conn, MODEL)
check(rnd["floor"] == 0.4 and rnd["state"] == "done" and "floor 0.4" in said, f"the cut becomes the floor ({said})")
check(screen.step(conn, MODEL)["do"] == "done", "and nothing is read that the cut left unread")
add("N1", 0.45, True)
add("N2", 0.35, True)
conn.commit()
s = screen.step(conn, MODEL)
ids = [json.loads(x)["openalex"] for b in s["batches"] for x in Path(b["file"]).read_text(encoding="utf-8").splitlines()]
check(s["do"] == "read" and ids == ["N1"], "a new paper above the cut is read; one below it is not, but for the sample")
check("already has rounds" in screen.adopt(conn, MODEL), "adopting twice does nothing")

print("\n== 9. the model's word, and a re-read of it")
fresh_wiki()
pool(400, seed=21)
add("Q0", None, True)
conn.execute("INSERT INTO candidates (openalex, title, status, decision, screened_by) VALUES ('Q1', 'decided before', 'screened', 'exclude', 'snow3')")
answer("Q1", 0.99)
conn.commit()
p = screen.probabilities(conn, MODEL)
high = [oa for oa, x in p.items() if x >= 0.5 and oa != "Q1"]
dry = screen.accept(conn, MODEL, dry_run=True)
check(dry["in"] == len(high) and value("SELECT count(*) FROM candidates WHERE decision = 'include'") == 0, "a dry run counts and changes nothing")
check(dry["at"]["0.5"] == len(high) and dry["at"]["0.9"] == sum(p[oa] >= 0.9 for oa in p if oa != "Q1") and dry["at"]["0.1"] > dry["at"]["0.5"], f"and says what other cuts would take in ({dry['at']})")
real_qset = facets.load_qset
asked = screen.question()[0]
facets.load_qset = lambda *a: {**real_qset(), "thresholds": {asked: 0.8}}
check(screen.wiki_cut() == 0.8 and screen.accept(conn, MODEL, dry_run=True)["in"] == sum(p[oa] >= 0.8 for oa in p if oa != "Q1")
      and screen.accept(conn, MODEL, 0.6, dry_run=True)["cut"] == 0.6, "the wiki's own cut is used where its question file sets one; --cut wins over it")
facets.load_qset = real_qset
s = screen.accept(conn, MODEL)
check(s["in"] == len(high) and s["parked"] == 400 - len(high) and s["without"] == 1 and "at" not in s, "0.5 or more is in scope, the rest parked, one has no probability")
row = conn.execute("SELECT decision, status, reason, screened_by, score FROM candidates WHERE openalex = ?", (high[0],)).fetchone()
check(row["decision"] == "include" and row["status"] == "screened" and row["screened_by"] == f"model:{MODEL}" and row["reason"] == f"{MODEL}: {p[high[0]]:.2f}",
      f"with the model and its probability as the reason ({row['reason']})")
check(value("SELECT count(*) FROM candidates WHERE status = 'parked' AND decision IS NULL AND score < 0.5") == s["parked"]
      and value("SELECT decision FROM candidates WHERE openalex = 'Q1'") == "exclude", "a parked paper stays undecided; one decided before is left alone")
check(screen.accept(conn, MODEL)["in"] == 0, "asked again it takes in nothing more")
add("Q2", 0.8, True)
conn.commit()
check(screen.accept(conn, MODEL)["in"] == 1, "and later a new paper")
conn.execute("UPDATE candidates SET citekey = 'in-the-wiki' WHERE openalex = ?", (high[1],))
conn.commit()
first = screen.step(conn, MODEL, go_on=True)
ids = [json.loads(x)["openalex"] for b in first["batches"] for x in Path(b["file"]).read_text(encoding="utf-8").splitlines()]
check(first["do"] == "read" and all(p.get(i, 0.8) >= 0.5 for i in ids) and high[1] not in ids, "a re-read starts with what the model let in, but for a paper with a citekey")
check(screen.accept(conn, MODEL)["waiting"] == len(ids), "papers out with the agents wait for them")
for _ in range(100):
    judge(first["batches"])
    first = screen.step(conn, MODEL, go_on=True)
    if first["do"] not in ("read", "check"):
        break
read = [r[0] for r in conn.execute("SELECT openalex FROM screen_items WHERE kind IN ('read', 'check')")]
check(all((value("SELECT decision FROM candidates WHERE openalex = ?", i) == "include") == TRUE[i] for i in read), "the agents' decisions replace the model's")
kept = [oa for oa in high if oa not in read and oa != high[1]]
check(value("SELECT count(*) FROM candidates WHERE decision = 'include' AND screened_by LIKE 'model:%' AND status = 'screened'") == len(kept) + 1,
      f"what the re-read did not reach keeps the model's ({len(kept)} papers)")

print("\n== 9b. a work with several records")
fresh_wiki()


def record(name, p, kept=None, decision=None, by=None, citekey=None, reason=None):
    add(name, p, True, "screened" if decision else "harvested")
    conn.execute("UPDATE candidates SET duplicate_of = ?, decision = ?, screened_by = ?, citekey = ?, reason = ? WHERE openalex = ?", (kept, decision, by, citekey, reason, name))


def states(*names):
    return [tuple(conn.execute("SELECT decision, status, screened_by, reason FROM candidates WHERE openalex = ?", (n,)).fetchone()) for n in names]


record("K1", 0.2)                # the kept record is below the cut, its preprint above
record("K1p", 0.9, kept="K1")
record("K2", 0.9)                # the other way round
record("K2p", 0.2, kept="K2")
record("K3", 0.2, decision="exclude", by="screen-1")  # an agent decided the kept record
record("K3p", 0.9, kept="K3")
record("K4", 0.3, reason="out of focus: 2 ties to the auditory system, of 8")
record("K5", 0.3, reason="something else")
conn.commit()
check(screen.accept(conn, MODEL, dry_run=True)["in"] == 4, "a dry run counts the record that comes in with another")
screen.accept(conn, MODEL)
check(states("K1", "K1p") == [("include", "screened", f"model:{MODEL}", f"{MODEL}: 0.90")] * 2, "the record kept for a work comes in with its other record, on that record's answer")
check(states("K2p")[0][0] is None and states("K3")[0][:3] == ("exclude", "screened", "screen-1"), "a record below the cut does not come in with the kept one; a decided one is left")
check(states("K4", "K5") == [(None, "parked", None, None), (None, "parked", None, "something else")], "one parked as out of focus that is below the cut loses that reason, and only that")

fresh_wiki()
record("A1", 0.9, decision="include", by="model:old")                       # on its own
record("B1", 0.3, decision="include", by="dedupe")                          # kept record by the merge, its preprint taken in
record("B1p", 0.8, kept="B1", decision="include", by="model:old")
record("C1", 0.3, decision="include", by="model:old")                       # both below the cut now
record("C1p", 0.2, kept="C1", decision="include", by="dedupe")
record("C1q", None, kept="C1")                                              # a third record, undecided
record("D1", 0.3, decision="include", by="model:old")                       # an agent decided its other record
record("D1p", 0.2, kept="D1", decision="include", by="screen-1")
record("E1", 0.3, decision="include", by="dedupe")                          # the merge of two records, neither the model's
record("E1p", 0.2, kept="E1", decision="include", by="screen-1")
record("F1", 0.1, decision="include", by="model:old", citekey="f-2020-paper")  # in the wiki
record("G1", None, decision="include", by="model:old")                      # not asked under this wording
record("H1", 0.1, decision="include", by="dedupe-adjudicated")              # checkers decided
record("I1", None, decision="include", by="model:old")                      # its preprint was asked, the kept record not yet
record("I1p", 0.2, kept="I1", decision="include", by="model:old")
conn.commit()
check(screen.model_works(conn) == {"A1": ["A1"], "B1": ["B1", "B1p"], "C1": ["C1", "C1p", "C1q"], "G1": ["G1"], "I1": ["I1", "I1p"]}, "the works in scope on the model's word alone, with their records")
before = states("A1", "B1", "B1p", "C1", "C1p", "D1", "E1", "F1", "G1", "H1", "I1", "I1p")
s = screen.rejudge(conn, MODEL, dry_run=True)
check(s == {"works": 5, "parked": 1, "stay": 2, "unanswered": 2, "cut": 0.5, "model": MODEL, "at": {"0.1": 0, "0.2": 0, "0.3": 0, "0.4": 1, "0.5": 1, "0.6": 1, "0.7": 1, "0.8": 1, "0.9": 2}} and states("A1", "B1", "B1p", "C1", "C1p", "D1", "E1", "F1", "G1", "H1", "I1", "I1p") == before,
      f"judged again, counted by work, and a dry run changes nothing ({s})")
screen.rejudge(conn, MODEL)
check(states("C1", "C1p", "C1q") == [(None, "parked", None, None)] * 3, "a work below the cut is parked with all its records")
check(states("A1") == [("include", "screened", f"model:{MODEL}", f"{MODEL}: 0.90")] and states("B1")[0][:3] == ("include", "screened", "dedupe")
      and states("B1p") == [("include", "screened", f"model:{MODEL}", f"{MODEL}: 0.80")], "a work stays by the best answer among its records, and the model's records say so")
check(states("D1", "E1", "F1", "G1", "H1", "I1", "I1p") == before[5:], "an agent's, a checker's and the wiki's own works, and those not asked yet or in part, are left as they are")
check(screen.rejudge(conn, MODEL)["parked"] == 0 and screen.accept(conn, MODEL)["in"] == 0, "judged once more nothing changes, and accept does not take them back")
check(screen.rejudge(conn, MODEL, cut=0.85)["parked"] == 1 and states("B1", "B1p") == [(None, "parked", None, None)] * 2, "a raised cut")

fresh_wiki()
record("P1", 0.9)
record("P2", 0.9, decision="include", by="model:old")
for n, (h, model) in enumerate((("other-wording", MODEL), (screen.question()[1], "other-model")), 1):
    conn.execute("INSERT INTO screen_rounds (round, qhash, model, state) VALUES (?, ?, ?, 'reading')", (n, h, model))
conn.execute("INSERT INTO screen_items VALUES ('P1', 1, 'read', 1, 0.9, 'b', 1)")
conn.execute("INSERT INTO screen_items VALUES ('P2', 2, 'read', 1, 0.9, 'b', 1)")
conn.commit()
check(screen.out_with_agents(conn, MODEL) == set() and screen.rejudge(conn, MODEL, dry_run=True)["works"] == 1 and screen.accept(conn, MODEL)["in"] == 1,
      "papers of a round under an earlier wording, or another model, wait for nobody")
conn.execute("INSERT INTO screen_rounds (round, qhash, model, state) VALUES (3, ?, ?, 'reading')", (screen.question()[1], MODEL))
conn.execute("UPDATE screen_items SET round = 3 WHERE openalex = 'P2'")
conn.commit()
check(screen.out_with_agents(conn, MODEL) == {"P2"} and screen.rejudge(conn, MODEL)["works"] == 1 and states("P2")[0][2] == "model:old",
      "those of the round that is open now do (P1, taken in above, is judged; P2 is left)")

print("\n== 10. the command line")
fresh_wiki()
pool(60, seed=2)
out = io.StringIO()
with contextlib.redirect_stdout(out):
    screen.main(["next", "--json", "--model", MODEL])
s = json.loads(out.getvalue())
check(s["do"] == "read" and len(s["batches"]) == 2 and Path(s["batches"][0]["file"]).exists(), "next --json prints the step")
judge(s["batches"])
out = io.StringIO()
with contextlib.redirect_stdout(out):
    screen.main(["status", "--model", MODEL])
    screen.main(["next", "--model", MODEL])
check("round 1 (reading): 60 candidates" in out.getvalue() and "block 1: 20 papers" in out.getvalue() and "read: round 1, block 2" in out.getvalue(), "status and next in words")

conn.close()
failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED: " + m)
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)
