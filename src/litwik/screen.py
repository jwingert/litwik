"""Screening: what the decision model lets in, and an optional re-read from the likeliest paper down.

The decision model gives every undecided candidate its probability of being in scope (`litwik facets ask --set screen
--sample pool`). `accept` takes its word: what it gives CUT or more is in scope, the rest is parked. That is the whole
screening of a build (the user, 2026-11-24: "We could maybe just run jev for both with an optional re-read"; a wiki's
papers are judged again when they are read in full). There is no prefilter, no cut to choose and no calibration sample
("I think we can also just accept a tiny bit of noise in the system.").

The optional re-read has agents judge titles and abstracts, from the highest probability down, and stops when it runs
dry. Its decisions replace the model's. What it does not reach keeps the model's decision.

A round, over the candidates that are new since the last one:
  1. They are read from the highest probability down, in blocks of BLOCK_SHARE of them (at least BLOCK_MIN).
  2. After DRY_BLOCKS blocks in a row with fewer than DRY of their papers in scope, reading stops. Where it stopped is the
     wiki's floor: later rounds read no further down than that.
  3. A random sample of the rest is read (CHECK_SHARE; at least CHECK_MIN while there is no floor), to see what was missed.
  4. If that sample (of CHECK_MIN papers or more) says that more than MISSED of the in-scope papers would be lost,
     reading goes on, down to where it leaves no more than that. This catches a topic the decision model ranks badly.
What is left unread is parked. A reworded in-scope question, or another decision model, starts over without a floor.

Each `next` takes in what the agents have decided and says the one thing to do now, from what the database holds, so
that a run can stop anywhere and go on later:

  python -m litwik.screen accept [--cut X] [--dry-run]     the model's decisions, for every undecided candidate it has answered.
                                                           The cut is the in-scope question's in the question file
                                                           ("thresholds"), else 0.5. A dry run also counts other cuts
  python -m litwik.screen rejudge [--cut X] [--dry-run]    the model's word once more on the works it took in itself, after
                                                           the in-scope question was reworded or the cut raised: by its
                                                           answer to the question as now worded, a work below the cut is
                                                           parked again with all its records, and one it has not answered
                                                           yet is left as it is. A dry run also counts other cuts
  python -m litwik.screen next [--json] [--go-on]          the re-read:
      ask     candidates lack a probability: run the command it names (billed), then next again. --go-on leaves out
              those that still lack one
      read    have these batch files screened (the screen-adjudicate workflow), then next again
      check   the same, for the random sample of the rest
      done    nothing is left to read
  python -m litwik.screen status [--json]   each round: the blocks read and their share in scope, and what the check found
  python -m litwik.screen adopt             a wiki screened with a cut before (`litwik facets shortlist --apply`): the cut
                                            becomes its floor, and the sample below the cut its check

Run from inside the wiki, or with LITWIK_WIKI naming its wiki.toml. Nothing is sent anywhere and no model is loaded:
the probabilities are the decision model's and the decisions the agents'. Batch files are written to <kb dir>/batches,
and decisions read from <kb dir>/decisions, as `litwik discover batches` and `import` do.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import random
import sqlite3
import sys
import time

from . import discover, facets
from .common import CANDIDATES_DDL, KB_DIR, connect, migrate_candidates

BLOCK_MIN, BLOCK_SHARE = 200, 0.01  # a block is this share of the round's candidates, and at least this many
DRY, DRY_BLOCKS = 0.05, 2           # reading stops after so many blocks in a row with fewer than this share in scope
CHECK_MIN, CHECK_SHARE = 300, 0.02  # the random sample of the rest
MISSED = 0.10                       # the share of the in-scope papers that may be missed, by the sample, before reading goes on
FILE_SIZE = 100                     # papers in a batch file, as the screening agents have had them
TRIES = 3                           # how often a paper is handed out before it is left without a decision
CUT = 0.5                           # accept: at this probability, the model's own "more likely than not", a paper is in scope,
                                    # unless the wiki sets the in-scope question's cut ("thresholds" in its question file)
DECISIONS = KB_DIR / "decisions"
DDL = """
CREATE TABLE IF NOT EXISTS screen_rounds (round INTEGER PRIMARY KEY, qhash TEXT, model TEXT, state TEXT, pool INTEGER,
  block INTEGER, floor REAL, read_to REAL, started TEXT, ended TEXT);
CREATE TABLE IF NOT EXISTS screen_items (openalex TEXT PRIMARY KEY, round INTEGER, kind TEXT, block INTEGER, p REAL,
  batch TEXT, tries INTEGER);
CREATE INDEX IF NOT EXISTS screen_items_round ON screen_items(round, kind);
"""
# screen_rounds.state: reading, checking, going-on, done. floor: the lowest probability read, once reading has run dry
# (or a floor an earlier round found). read_to: where reading goes on to when the check found too much.
# screen_items.kind: read, check (handed out to the agents), left (parked unread), skipped (no decision after TRIES).
OPEN = "(c.decision IS NULL OR c.decision = 'borderline' OR c.screened_by LIKE 'model:%')"  # a paper the agents have not settled
# A work in scope on the decision model's word alone, by its kept record. The merge of duplicate records (`litwik dedupe
# apply`) gives a record its work's decision (screened_by 'dedupe'): that counts as the model's where the model took in
# another record of the work. A work of which agents, a person or the full text decided any record is not the model's.
MODEL_WORK = ("decision = 'include' AND duplicate_of IS NULL AND coalesce(citekey, '') = '' AND (screened_by LIKE 'model:%' OR (screened_by = 'dedupe' AND "
              "openalex IN (SELECT duplicate_of FROM candidates WHERE decision = 'include' AND screened_by LIKE 'model:%'))) AND openalex NOT IN (SELECT "
              "duplicate_of FROM candidates WHERE duplicate_of IS NOT NULL AND decision IS NOT NULL AND coalesce(screened_by, '') != 'dedupe' AND "
              "coalesce(screened_by, '') NOT LIKE 'model:%')")
REREAD = facets.SAMPLES["pool"] + " OR (decision = 'include' AND screened_by LIKE 'model:%' AND citekey IS NULL)"  # what they may read


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def question() -> tuple[str, str]:
    """The wiki's in-scope question: its name, and the hash of its exact wording."""
    qs = facets.select(facets.load_qset(), "screen")
    if not qs:
        sys.exit("screen: the wiki's question file has no in-scope question (its set 'screen' is empty)")
    name, q = next(iter(qs.items()))
    return name, facets.qhash(q)


def probabilities(conn, model: str) -> dict[str, float]:
    name, h = question()
    return {oa: json.loads(a)["noul"] for oa, a in conn.execute(
        "SELECT openalex, answer FROM facet_qa WHERE question = ? AND qhash = ? AND model = ?", (name, h, model))}


def last_round(conn, model: str) -> dict | None:
    """The latest round with this wording of the question and this model."""
    row = conn.execute("SELECT * FROM screen_rounds WHERE qhash = ? AND model = ? ORDER BY round DESC LIMIT 1",
                       (question()[1], model)).fetchone()
    return dict(row) if row else None


def change(conn, rnd: dict, **values) -> dict:
    conn.execute(f"UPDATE screen_rounds SET {', '.join(f'{k} = ?' for k in values)} WHERE round = ?", (*values.values(), rnd["round"]))
    conn.commit()
    return rnd | values


def fresh(conn, model: str, p: dict[str, float]) -> list[tuple[float, str]]:
    """The undecided candidates with a probability that no round with this question has left unread, likeliest first."""
    left = {r[0] for r in conn.execute("SELECT i.openalex FROM screen_items i JOIN screen_rounds r USING (round) WHERE i.kind IN "
                                       "('left', 'skipped') AND r.qhash = ? AND r.model = ?", (question()[1], model))}
    pool = [r[0] for r in conn.execute(f"SELECT openalex FROM candidates WHERE {REREAD}")]
    return sorted(((p[oa], oa) for oa in pool if oa in p and oa not in left), key=lambda x: (-x[0], x[1]))


def waiting(conn, rnd: dict) -> list[sqlite3.Row]:
    """The papers of a round that were handed out and are not settled."""
    return conn.execute(f"SELECT i.* FROM screen_items i JOIN candidates c USING (openalex) WHERE i.round = ? AND i.kind IN "
                        f"('read', 'check') AND {OPEN} ORDER BY i.p DESC, i.openalex", (rnd["round"],)).fetchall()


def decision_files(batch: str) -> list[str]:
    return [str(f) for f in (DECISIONS / f"{batch}.jsonl", DECISIONS / f"{batch}-adjudicated.jsonl") if f.exists()]


def take_in(conn, rnd: dict) -> int:
    """Import the agents' decisions on the batches that are out; returns how many papers that settled."""
    before = waiting(conn, rnd)
    files = [f for b in sorted({r["batch"] for r in before}) for f in decision_files(b)]
    if not files:
        return 0
    for f in files:
        for i, line in enumerate(open(f, encoding="utf-8"), 1):
            try:
                json.loads(line or "{}") if line.strip() else None
            except ValueError:
                sys.exit(f"screen: line {i} of {f} is not JSON. Put it right, or delete the file and have the batch screened again.")
    with contextlib.redirect_stdout(io.StringIO()):
        discover.cmd_import(conn, files)
    return len(before) - len(waiting(conn, rnd))


def write_batch(conn, name: str, ids: list[str]) -> str:
    rows = {r["openalex"]: r for r in conn.execute("SELECT openalex, title, abstract, year, venue, type FROM candidates WHERE openalex IN "
                                                   f"({', '.join('?' * len(ids))})", ids)}
    discover.BATCH_DIR.mkdir(parents=True, exist_ok=True)
    path = discover.BATCH_DIR / f"{name}.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for r in (rows[oa] for oa in ids if oa in rows):
            f.write(json.dumps({"openalex": r["openalex"], "title": r["title"], "year": r["year"], "venue": r["venue"], "type": r["type"],
                                "abstract": (r["abstract"] or "(no abstract available)")[:2500]}) + "\n")
    return str(path)


def hand_out(conn, rnd: dict, kind: str, block: int, rows: list[tuple[float, str]], tries: int = 1) -> list[dict]:
    """Write papers as batch files for the agents and note them as handed out."""
    label = f"screen-r{rnd['round']}-{'check' if kind == 'check' else f'b{block:03d}'}" + (f"-again{tries - 1}" if tries > 1 else "")
    out = []
    for i in range(0, len(rows), FILE_SIZE):
        part, name = rows[i:i + FILE_SIZE], f"{label}-{i // FILE_SIZE + 1:02d}"
        path = write_batch(conn, name, [oa for _, oa in part])
        conn.executemany("INSERT OR REPLACE INTO screen_items VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(oa, rnd["round"], kind, block, p, name, tries) for p, oa in part])
        conn.executemany("UPDATE candidates SET status = 'pending', score = ?, audit = ?, audit_of = ? WHERE openalex = ?",
                         [(p, int(kind == "check"), "stop" if kind == "check" else None, oa) for p, oa in part])
        out.append({"name": name, "file": path, "n": len(part)})
    conn.commit()
    return out


def again(conn, rnd: dict, open_: list[sqlite3.Row]) -> list[dict]:
    """The batch files of papers handed out before and not settled: the same files where no agent has answered yet, new
    files for the papers an answer left out. A paper left out TRIES times is skipped."""
    out, redo = [], {}
    for batch in sorted({r["batch"] for r in open_}):
        mine = [r for r in open_ if r["batch"] == batch]
        if decision_files(batch):
            for r in mine:
                redo.setdefault((r["kind"], r["block"], r["tries"] + 1), []).append((r["p"], r["openalex"]))
            continue
        path = discover.BATCH_DIR / f"{batch}.jsonl"
        if not path.exists():
            write_batch(conn, batch, [r["openalex"] for r in mine])
        out.append({"name": batch, "file": str(path), "n": len(path.read_text(encoding="utf-8").splitlines())})
    for (kind, block, tries), rows in sorted(redo.items()):
        if tries <= TRIES:
            out += hand_out(conn, rnd, kind, block, rows, tries)
        else:
            conn.executemany("UPDATE screen_items SET kind = 'skipped' WHERE openalex = ?", [(oa,) for _, oa in rows])
            conn.executemany("UPDATE candidates SET status = 'parked' WHERE openalex = ? AND decision IS NULL", [(oa,) for _, oa in rows])
            conn.commit()
    return out


def blocks(conn, rnd: dict) -> list[dict]:
    """The blocks read, in order: how many papers, how many in scope, and between which probabilities."""
    return [{"block": b, "n": n, "found": k or 0, "from": hi, "to": lo} for b, n, k, lo, hi in conn.execute(
        "SELECT i.block, count(*), sum(c.decision = 'include'), min(i.p), max(i.p) FROM screen_items i JOIN candidates c USING (openalex) "
        "WHERE i.round = ? AND i.kind = 'read' GROUP BY i.block ORDER BY i.block", (rnd["round"],))]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return 0.0, 1.0
    mid, half = (k / n + z * z / (2 * n)) / (1 + z * z / n), z * math.sqrt(k / n * (1 - k / n) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, mid - half), min(1.0, mid + half)


def estimate(conn, rnd: dict, unread: int) -> dict:
    """What the round found, and what its check says is in scope among the papers left unread."""
    found = conn.execute("SELECT count(*) FROM screen_items i JOIN candidates c USING (openalex) WHERE i.round = ? AND i.kind IN "
                         "('read', 'check') AND c.decision = 'include'", (rnd["round"],)).fetchone()[0]
    sample = [(p, d == "include") for p, d in conn.execute(
        "SELECT i.p, c.decision FROM screen_items i JOIN candidates c USING (openalex) WHERE i.round = ? AND i.kind = 'check' AND "
        "c.decision IS NOT NULL ORDER BY i.p DESC", (rnd["round"],))]
    below = [(p, y) for p, y in sample if rnd["read_to"] is None or p < rnd["read_to"]]  # the part of the sample nobody read past
    n, k = len(below), sum(y for _, y in below)
    lo, hi = wilson(k, n)
    missed = k / n * unread if n else 0.0
    return {"found": found, "checked": n, "check_found": k, "unread": unread, "missed": round(missed), "missed_low": round(lo * unread) if n else 0,
            "missed_high": round(hi * unread) if n else 0, "share_missed": round(missed / (found + missed), 4) if found + missed else 0.0,
            "sample": below}


def read_to(est: dict) -> float:
    """The probability down to which to read so that the sample leaves no more than MISSED of the in-scope papers unread."""
    weight = est["unread"] / est["checked"]  # unread papers one paper of the sample stands for
    may_stay = int(MISSED * (est["found"] + est["check_found"] * weight) / weight)
    return [p for p, y in est["sample"] if y][est["check_found"] - may_stay - 1]


def finish(conn, rnd: dict, new: list[tuple[float, str]], dry: bool) -> dict:
    """Park what is left unread, and keep where reading stopped."""
    conn.executemany("INSERT OR REPLACE INTO screen_items VALUES (?, ?, 'left', NULL, ?, NULL, 0)", [(oa, rnd["round"], p) for p, oa in new])
    conn.executemany("UPDATE candidates SET status = 'parked', score = ? WHERE openalex = ? AND decision IS NULL", [(p, oa) for p, oa in new])
    floor = rnd["floor"]
    if rnd["read_to"] is not None:
        floor = min(x for x in (floor, rnd["read_to"]) if x is not None)
    elif floor is None and dry:  # a round that read everything says nothing about where to stop
        floor = conn.execute("SELECT min(p) FROM screen_items WHERE round = ? AND kind = 'read'", (rnd["round"],)).fetchone()[0]
    return change(conn, rnd, state="done", floor=floor, ended=now())


def is_dry(seen: list[dict]) -> bool:
    return len(seen) >= DRY_BLOCKS and all(b["found"] < DRY * b["n"] for b in seen[-DRY_BLOCKS:])


def step(conn, model: str, go_on: bool = False) -> dict:
    """The one thing to do now (see the module's text)."""
    rnd, took = last_round(conn, model), 0
    if rnd and rnd["state"] != "done":
        took = take_in(conn, rnd)
        open_ = waiting(conn, rnd)
        if open_:
            out = again(conn, rnd, open_)
            if out:
                return said(conn, rnd, open_[0]["kind"], out, took)
    p = probabilities(conn, model)
    without = conn.execute(f"SELECT openalex FROM candidates WHERE {facets.SAMPLES['pool']}").fetchall()
    without = sum(1 for r in without if r[0] not in p)
    if without and not go_on:
        return {"do": "ask", "n": without, "batches": [], "command": "litwik facets ask --set screen --sample pool",
                "note": f"{without} candidates have no probability yet"}
    new = fresh(conn, model, p)
    if rnd is None or rnd["state"] == "done":
        if not new:
            return finished(conn, rnd, took, without)
        n = (conn.execute("SELECT max(round) FROM screen_rounds").fetchone()[0] or 0) + 1
        conn.execute("INSERT INTO screen_rounds VALUES (?, ?, ?, 'reading', ?, ?, ?, NULL, ?, NULL)",
                     (n, question()[1], model, len(new), max(BLOCK_MIN, round(BLOCK_SHARE * len(new))), rnd["floor"] if rnd else None, now()))
        conn.commit()
        rnd = last_round(conn, model)
    while True:
        seen = blocks(conn, rnd)
        dry = is_dry(seen)
        if rnd["state"] == "reading":
            todo = new if rnd["floor"] is None else [x for x in new if x[0] >= rnd["floor"]]
            if todo and not dry:
                return said(conn, rnd, "read", hand_out(conn, rnd, "read", len(seen) + 1, todo[:rnd["block"]]), took)
            rnd = change(conn, rnd, state="checking")
        elif rnd["state"] == "checking":
            drawn = conn.execute("SELECT count(*) FROM screen_items WHERE round = ? AND kind IN ('check', 'skipped') AND batch LIKE '%-check%'",
                                 (rnd["round"],)).fetchone()[0]
            if not drawn and new:
                n = max(math.ceil(CHECK_SHARE * len(new)), CHECK_MIN if rnd["floor"] is None else 0)
                rows = random.Random(f"screen:{rnd['round']}:{len(new)}").sample(new, min(n, len(new)))
                return said(conn, rnd, "check", hand_out(conn, rnd, "check", 0, sorted(rows, key=lambda x: (-x[0], x[1]))), took)
            est = estimate(conn, rnd, len(new))
            if new and est["checked"] >= CHECK_MIN and est["share_missed"] > MISSED:
                rnd = change(conn, rnd, state="going-on", read_to=read_to(est))
            else:
                rnd = finish(conn, rnd, new, dry)
                return finished(conn, rnd, took, without)
        else:  # going on
            todo = [x for x in new if x[0] >= rnd["read_to"]]
            if todo:
                return said(conn, rnd, "read", hand_out(conn, rnd, "read", len(seen) + 1, todo[:rnd["block"]]), took)
            est = estimate(conn, rnd, len(new))
            if new and est["share_missed"] > MISSED:  # fewer were found on the way than the sample promised
                rnd = change(conn, rnd, read_to=read_to(est))
            else:
                rnd = finish(conn, rnd, new, dry)
                return finished(conn, rnd, took, without)


def said(conn, rnd: dict, do: str, batches: list[dict], took: int) -> dict:
    """What to hand to the agents, with how far the round has come."""
    open_ = {r[0] for r in conn.execute(f"SELECT DISTINCT i.block FROM screen_items i JOIN candidates c USING (openalex) WHERE i.round = ? AND "
                                        f"i.kind = 'read' AND {OPEN}", (rnd["round"],))}
    seen = blocks(conn, rnd)
    done = [b for b in seen if b["block"] not in open_]
    last = ", ".join(f"{b['found'] / b['n']:.0%}" for b in done[-DRY_BLOCKS:])
    n = sum(b["n"] for b in batches)
    note = (f"round {rnd['round']}, {'a random sample of the rest' if do == 'check' else 'block ' + str(seen[-1]['block'])}: {n} papers in {len(batches)} "
            f"batch files. Read so far: {sum(b['n'] for b in done)}, in scope {sum(b['found'] for b in done)}"
            + (f" (the last blocks: {last})" if last else ""))
    return {"do": do, "round": rnd["round"], "n": n, "batches": batches, "took_in": took, "note": note}


def finished(conn, rnd: dict | None, took: int, without: int) -> dict:
    if rnd is None:
        return {"do": "done", "n": 0, "batches": [], "took_in": took, "note": "no candidate has a probability yet, or none is undecided"
                + (f" ({without} have no probability)" if without else "")}
    s = summary(conn, rnd)
    note = (f"round {rnd['round']} is done: {s['read']} read and {s['found']} in scope" + (f", down to a probability of {rnd['floor']:.2f}" if rnd["floor"] is not None else "")
            + f"; {s['left']} left unread" + (f", about {s['missed']} of them in scope ({s['missed_low']} to {s['missed_high']}; {s['check_found']} of {s['checked']} checked), "
                                             f"{s['share_missed']:.0%} of all" if s["checked"] else "")
            + (f"; {s['skipped']} got no decision" if s["skipped"] else "") + (f"; {without} have no probability" if without else ""))
    return {"do": "done", "n": 0, "batches": [], "took_in": took, "note": note} | {k: v for k, v in s.items() if k != "blocks"}


def summary(conn, rnd: dict) -> dict:
    """A round as `status` shows it."""
    left = conn.execute("SELECT count(*) FROM screen_items WHERE round = ? AND kind = 'left'", (rnd["round"],)).fetchone()[0]
    skipped = conn.execute("SELECT count(*) FROM screen_items WHERE round = ? AND kind = 'skipped'", (rnd["round"],)).fetchone()[0]
    seen = blocks(conn, rnd)
    est = estimate(conn, rnd, left)
    return {"round": rnd["round"], "state": rnd["state"], "pool": rnd["pool"], "floor": rnd["floor"], "started": rnd["started"], "ended": rnd["ended"],
            "read": sum(b["n"] for b in seen) + conn.execute("SELECT count(*) FROM screen_items WHERE round = ? AND kind = 'check'", (rnd["round"],)).fetchone()[0],
            "left": left, "skipped": skipped, "blocks": seen} | {k: v for k, v in est.items() if k not in ("sample", "unread")}


def status(conn, model: str) -> list[dict]:
    return [summary(conn, dict(r)) for r in conn.execute("SELECT * FROM screen_rounds WHERE qhash = ? AND model = ? ORDER BY round", (question()[1], model))]


def wiki_cut() -> float:
    """The probability at which the model's word takes a paper in: the wiki's, else CUT."""
    return float((facets.load_qset().get("thresholds") or {}).get(question()[0], CUT))


def out_with_agents(conn, model: str) -> set[str]:
    """The papers handed out to agents and not settled, in a round of the question as now worded and this model. A round
    of an earlier wording, or of another model, that was left open is never gone on with, so its papers are not waited for."""
    return {r[0] for r in conn.execute("SELECT i.openalex FROM screen_items i JOIN screen_rounds r USING (round) WHERE r.state != 'done' AND "
                                       "i.kind IN ('read', 'check') AND r.qhash = ? AND r.model = ?", (question()[1], model))}


def model_works(conn) -> dict[str, list[str]]:
    """The works in scope on the model's word alone: each one's kept record, and all its records (it first). Whoever parks
    a work parks them all: a record left in scope brings the others back when duplicates are next merged."""
    works = {r[0]: [r[0]] for r in conn.execute(f"SELECT openalex FROM candidates WHERE {MODEL_WORK} ORDER BY openalex")}
    for oa, kept in conn.execute("SELECT openalex, duplicate_of FROM candidates WHERE duplicate_of IS NOT NULL ORDER BY openalex"):
        if kept in works:
            works[kept].append(oa)
    return works


def accept(conn, model: str, cut: float | None = None, dry_run: bool = False) -> dict:
    """The decision model's word on every undecided candidate it has answered: in scope at `cut` or more, else parked (and
    undecided, so that a re-read can still take it). The record kept for a work comes in with any other record of it. A
    paper out with the agents waits for their decision."""
    cut = wiki_cut() if cut is None else cut
    p = probabilities(conn, model)
    out = out_with_agents(conn, model)
    pool = [r[0] for r in conn.execute(f"SELECT openalex FROM candidates WHERE {facets.SAMPLES['pool']}") if r[0] not in out]
    inside = [(p[oa], oa) for oa in pool if oa in p and p[oa] >= cut]
    of = dict(conn.execute("SELECT openalex, duplicate_of FROM candidates WHERE duplicate_of IS NOT NULL").fetchall())
    with_it: dict[str, float] = {}  # the kept record of a work whose other record is in: the merge would give it that decision
    for q, oa in inside:
        if oa in of:
            with_it[of[oa]] = max(q, with_it.get(of[oa], 0.0))
    undecided = set(pool) - {oa for _, oa in inside}
    inside += [(q, oa) for oa, q in with_it.items() if oa in undecided]
    outside = [(p[oa], oa) for oa in pool if oa in p and p[oa] < cut and oa not in with_it]
    if not dry_run:
        conn.executemany("UPDATE candidates SET status = 'screened', decision = 'include', reason = ?, screened_by = ?, score = ?, updated = ? "
                         "WHERE openalex = ?", [(f"{model}: {q:.2f}", f"model:{model}", q, now(), oa) for q, oa in inside])
        # a work `ties apply` parked as out of focus that the model now gives less than the cut is below the cut, not out of focus
        conn.executemany("UPDATE candidates SET status = 'parked', score = ?, reason = CASE WHEN reason LIKE 'out of focus:%' THEN NULL ELSE reason END "
                         "WHERE openalex = ?", outside)
        conn.commit()
    known = [p[oa] for oa in pool if oa in p]
    return {"in": len(inside), "parked": len(outside), "without": len(pool) - len(known), "waiting": len(out), "cut": cut, "model": model,
            **({"at": {f"{x / 10:.1f}": sum(q >= x / 10 for q in known) for x in range(1, 10)}} if dry_run else {})}


def rejudge(conn, model: str, cut: float | None = None, dry_run: bool = False) -> dict:
    """The decision model's word once more, on the works in scope on its word alone (`model_works`): after the in-scope
    question was reworded, the decision model changed, or the cut was raised. A work goes by the highest answer among its
    records to the question as now worded, as the records it took in settled it the first time. Below `cut` all its
    records are parked again (undecided, as `accept` leaves a paper below the cut); at the cut or more it stays, with the
    new probability as its reason. A work that would be parked while a record the model took in has no answer under this
    wording keeps the verdict it has, so nothing leaves scope for want of an answer. What agents or a person decided, the
    wiki's own papers and works with a record out with the agents are left alone. A dry run also counts, for other cuts,
    the works that would be parked."""
    cut = wiki_cut() if cut is None else cut
    p = probabilities(conn, model)
    out = out_with_agents(conn, model)
    works = {k: rows for k, rows in model_works(conn).items() if not out.intersection(rows)}
    best = {k: max(p[x] for x in rows if x in p) for k, rows in works.items() if any(x in p for x in rows)}
    mine = {r[0] for r in conn.execute(f"SELECT openalex FROM candidates WHERE {facets.SAMPLES['model']}")}
    whole = [k for k in best if not any(x in mine and x not in p for x in works[k])]  # every answer it can go by is there
    stay = {k: q for k, q in best.items() if q >= cut}
    park = [k for k in whole if best[k] < cut]
    if not dry_run:
        said_of = [*stay.items(), *((x, p[x]) for k in stay for x in works[k][1:] if x in p)]
        conn.executemany("UPDATE candidates SET reason = ?, screened_by = ?, score = ? WHERE openalex = ? AND screened_by LIKE 'model:%'",
                         [(f"{model}: {q:.2f}", f"model:{model}", q, oa) for oa, q in said_of])
        conn.executemany("UPDATE candidates SET decision = NULL, status = 'parked', screened_by = NULL, reason = NULL, score = coalesce(?, score) "
                         "WHERE openalex = ?", [(p.get(x), x) for k in park for x in works[k]])
        conn.commit()
    return {"works": len(works), "parked": len(park), "stay": len(stay), "unanswered": len(works) - len(stay) - len(park), "cut": cut, "model": model,
            **({"at": {f"{x / 10:.1f}": sum(best[k] < x / 10 for k in whole) for x in range(1, 10)}} if dry_run else {})}


def adopt(conn, model: str) -> str:
    """Take over a wiki that was screened with a cut on the probability: the cut is its floor."""
    name, h = question()
    if last_round(conn, model):
        return "nothing to adopt: this wiki already has rounds with its in-scope question"
    row = conn.execute("SELECT value FROM meta WHERE key = 'jev_shortlist'").fetchone()
    if row is None:
        return "nothing to adopt: no shortlist was ever applied here. `next` starts a first round"
    note = json.loads(row[0])
    if note.get("question") != name or note.get("model") != model:
        return f"not adopted: the shortlist used the question '{note.get('question')}' and {note.get('model')}, and the wiki now has '{name}' and {model}"
    p = probabilities(conn, model)
    n = (conn.execute("SELECT max(round) FROM screen_rounds").fetchone()[0] or 0) + 1
    conn.execute("INSERT INTO screen_rounds VALUES (?, ?, ?, 'done', ?, 0, ?, NULL, ?, ?)", (n, h, model, note.get("scored"), note["cut"], note.get("at"), note.get("at")))
    rows = conn.execute("SELECT openalex, decision, audit_of, status FROM candidates").fetchall()
    items = []
    for r in rows:
        q = p.get(r["openalex"])
        if q is None:
            continue
        below = q < note["cut"]
        kind = ("left" if below and r["status"] == "parked" else None) if r["decision"] is None else "check" if r["audit_of"] == "jev" else None if below else "read"
        if kind:
            items.append((r["openalex"], n, kind, 1 if kind == "read" else None, q, None, 0))
    conn.executemany("INSERT OR REPLACE INTO screen_items VALUES (?, ?, ?, ?, ?, ?, ?)", items)
    conn.commit()
    kinds = [i[2] for i in items]
    return (f"adopted: floor {note['cut']}; {kinds.count('read')} papers at or above it read, {kinds.count('left')} below it left unread, "
            f"{kinds.count('check')} of the sample below it read")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik screen", description="Screen candidates from the likeliest down, and stop when it runs dry.")
    parser.add_argument("cmd", choices=["accept", "rejudge", "next", "status", "adopt"])
    parser.add_argument("--cut", type=float, help="accept, rejudge: the probability at which a paper is in scope (default: the wiki's)")
    parser.add_argument("--dry-run", action="store_true", help="accept, rejudge: count, and change nothing")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--go-on", action="store_true", help="next: leave out candidates that have no probability")
    parser.add_argument("--model", default=facets.MODEL, help="whose probabilities to use (default: the wiki's decision model)")
    a = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    conn.executescript(CANDIDATES_DDL + facets.DDL + DDL)
    migrate_candidates(conn)
    if a.cmd == "adopt":
        print("screen: " + adopt(conn, a.model))
        return 0
    if a.cmd == "accept":
        s = accept(conn, a.model, a.cut, a.dry_run)
        print(json.dumps(s) if a.json else f"accept{' (dry run)' if a.dry_run else ''}: {s['in']} in scope by {s['model']} (probability {s['cut']} or more), "
              f"{s['parked']} parked" + (f", {s['without']} without a probability" if s["without"] else "") + (f", {s['waiting']} out with the agents" if s["waiting"] else "")
              + (". At other cuts: " + ", ".join(f"{k}: {v}" for k, v in s["at"].items()) if "at" in s else ""))
        return 0
    if a.cmd == "rejudge":
        s = rejudge(conn, a.model, a.cut, a.dry_run)
        print(json.dumps(s) if a.json else f"rejudge{' (dry run)' if a.dry_run else ''}: of {s['works']} works {s['model']} took in, {s['parked']} are parked "
              f"again (under {s['cut']} by the question as now worded) and {s['stay']} stay"
              + (f"; {s['unanswered']} have no answer under this wording yet and are left as they are" if s["unanswered"] else "")
              + (". Parked at other cuts: " + ", ".join(f"{k}: {v}" for k, v in s["at"].items()) if "at" in s else ""))
        return 0
    if a.cmd == "status":
        rounds = status(conn, a.model)
        if a.json:
            print(json.dumps(rounds))
            return 0
        for s in rounds or []:
            print(f"round {s['round']} ({s['state']}): {s['pool']} candidates, {s['read']} read, {s['found']} in scope"
                  + (f", floor {s['floor']:.2f}" if s["floor"] is not None else "") + f"; {s['left']} left unread"
                  + (f", about {s['missed']} of them in scope ({s['missed_low']}-{s['missed_high']})" if s["checked"] else ""))
            for b in s["blocks"]:
                print(f"  block {b['block']}: {b['n']} papers, {b['found'] / b['n']:.0%} in scope, probability {b['from']:.2f} to {b['to']:.2f}")
        if not rounds:
            print("screen: no round yet")
        return 0
    out = step(conn, a.model, a.go_on)
    if a.json:
        print(json.dumps(out))
    else:
        print(f"{out['do']}: {out['note']}")
        for b in out["batches"]:
            print(f"  {b['file']} ({b['n']})")
        if out.get("command"):
            print(f"  {out['command']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
