"""An update: one chain, in a fixed order, that does what is due and skips what has nothing to do.

Build (a wiki's first build) and Refresh (its Database and Wiki pages) run this chain on the wiki, and so does `litwik
service` at the wiki's set times (schedule.py):

  Find new papers          seed, query (when a search is due, or asked for), links, fetch, abstracts, authors
  Screen them              the in-scope question, then the decision model's word on it (`litwik.screen accept`);
                           for a wiki with a focus, ties collect, the tags, and ties apply (below); embed;
                           duplicates: links, score, plan, apply; tags: ask, assign
  Make them searchable     ahead fetch, ahead fetch --pdf, ahead index, ahead tidy, calibrate, status sync
  Read them into the wiki  wikiindex (the reading itself is an agent's work: below)
  Check the result         discover report, eval, lint

Each entry is a step of jobs.STEPS, started as its own process exactly as from a terminal. Before each one the
chain asks whether it is due, from what the knowledge base holds; a step with nothing to do is skipped, and the
record says why. Previews and estimates are not steps: a billed tool estimates for itself and does what the
month's limit has room for (spend.py). A full `litwik build` and `litwik snowball rank` are never in the chain.
A rebuild is the one exception, and only on the person's yes (the Database page's "Rebuild from scratch"): the update
then starts with `litwik build` and `litwik ahead index --all`, and goes on with the chain as always.

The update does not ask. Every judgement is made by rule and recorded with its reason. What only the person can
supply (a key, a sign-in, a PDF, money past the limit) is listed under "Needs you" and never stops the rest: the
steps that need it are skipped or do part, and the update goes on. A step that fails stops the update; the page
names the line and the reason in words, and "Try again" goes on from that step.

The screening needs no agent: the decision model in the wiki's seat settles it, and duplicate records are merged where
the rules and the model are sure (the unsure ones stay apart). A search-only wiki's update is therefore whole. What an
agent does is not started from here (Part 1): reading papers into the wiki, and, where someone began one, a
re-read of titles and abstracts. It waits for the wiki's scheduled run, or goes into the chat as one
request (`agent_work`).

A wiki can name a core topic and let other work in only where the core literature is tied to it ("focus" in its scope
file, ties.py). Its update then goes: the model's word; the reference lists of the works in scope (`ties collect`, when
they have changed); the tag questions and the tags, because a work's tags say whether it is core (a new paper has none
until it is asked, and the words of its title are too thin to park it on); and `ties apply`, which parks again what the
model took in that is out of focus. Only what is left is compared, freed of duplicates and fetched; the tag steps come
round once more after the duplicates, for what those changed. While a work the model took in still lacks its tag
answers (no key, or the month's limit), nothing is parked. `screen accept` takes the parked ones in again whenever it
runs, so they are looked at again each time; and it runs for them alone when the focus, or what is in scope, has
changed.

The model's word follows the scope as it is now. `accept` judges only the undecided, so the works the model took in
itself are judged once more (`litwik.screen rejudge`) when the in-scope question was reworded, the decision model changed,
or the cut was raised, since an update last recorded them (marks.json: `accept_under`, `rejudge_cut`): they are asked the
question as now worded, as many as the month's limit has room for, and each one that has its new answer stays or is
parked by it. One that is not asked yet keeps its verdict, so nothing leaves scope, or the search, for want of an
answer. The first update with this only records the wording and the cut. What agents or a person decided is left alone.

Files, in <kb dir>/updates/:
  state.json      the update that is running, or the last one: its steps, each with its state and what it said
  history.jsonl   one line per update that has ended
  lines.json      for each of the five lines, the last time it did something and what
  marks.json      what the knowledge base looked like when a step last ran, so that it runs again only on a change

This module reads the knowledge base and never imports the wiki-bound tools: it lives in the service.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

from . import builder, jobs as jobs_mod, pdfs, runs, schedule as schedule_mod, spend
from .config import Wiki

KEPT = "decision = 'include' AND duplicate_of IS NULL"  # one record per included work (status.py)
POOL = "decision IS NULL AND status IN ('harvested', 'parked', 'pending')"  # every undecided candidate (facets.py)
OPEN = "(c.decision IS NULL OR c.decision = 'borderline' OR c.screened_by LIKE 'model:%')"  # a paper the agents have not settled (screen.py)
PARKED = "decision IS NULL AND status = 'parked'"  # judged and left out by the decision model (or left unread by a re-read)
UNFOCUSED = "decision IS NULL AND status = 'parked' AND reason LIKE 'out of focus:%'"  # taken in by the model, parked by `ties apply` (ties.py)
# every record the decision model took in itself (facets.SAMPLES["model"]): what is asked again after a rewording. A
# preprint whose published version is kept is among them.
MODEL_IN = "decision = 'include' AND screened_by LIKE 'model:%' AND coalesce(citekey, '') = ''"
# a work in scope on the model's word alone, by its kept record (screen.MODEL_WORK, word for word): what `litwik.screen
# rejudge` judges once more, and what `ties apply` parks when it is out of focus, each with all the work's records
MODEL_WORK = ("decision = 'include' AND duplicate_of IS NULL AND coalesce(citekey, '') = '' AND (screened_by LIKE 'model:%' OR (screened_by = 'dedupe' AND "
              "openalex IN (SELECT duplicate_of FROM candidates WHERE decision = 'include' AND screened_by LIKE 'model:%'))) AND openalex NOT IN (SELECT "
              "duplicate_of FROM candidates WHERE duplicate_of IS NOT NULL AND decision IS NOT NULL AND coalesce(screened_by, '') != 'dedupe' AND "
              "coalesce(screened_by, '') NOT LIKE 'model:%')")
LINKS_AGAIN = dt.timedelta(days=28)  # snowball.cmd_links, again_days: when who cites a paper is looked up again
DEFAULT_CUT = 0.5  # screen.CUT: the probability at which the model's word takes a paper in, unless the wiki sets its own
NO_XML = ("no-xml", "mismatch", "failed")  # ahead.py: PMC's XML is not to be had
# The chain, in order. "screening" is two steps (ask the in-scope question, take the model's word); the others are steps of jobs.STEPS.
CHAIN = [("find", "seed"), ("find", "query"), ("find", "links"), ("find", "fetch"), ("find", "abstracts"), ("find", "authors"),
         ("screen", "screening"), ("screen", "ties-collect"), ("screen", "focus-tags-ask"), ("screen", "focus-tags"), ("screen", "ties-apply"),
         ("screen", "embed"), ("screen", "dedupe-links"), ("screen", "dedupe-score"), ("screen", "dedupe-plan"),
         ("screen", "dedupe-apply"), ("screen", "tags-ask"), ("screen", "tags"),
         ("search", "ahead-fetch"), ("search", "ahead-pdf"), ("search", "ahead-index"), ("search", "ahead-tidy"), ("search", "cutoff"),
         ("search", "status"),
         ("wiki", "wikiindex"),
         ("check", "report"), ("check", "eval"), ("check", "lint")]
NEVER = ("build", "rank")  # never part of an update, whatever is due
assert not any(step in NEVER for _, step in CHAIN)
# Entries of the chain that run a step which has an entry of its own further on: the step, and what the record calls it.
# A wiki with a focus tags its works before the focus is applied; the same two steps come round again after the duplicates.
ENTRY_STEP = {"focus-tags-ask": ("tags-ask", "Ask the tag questions, before the focus is applied"),
              "focus-tags": ("tags", "Assign the tags, before the focus is applied")}
# What an update starts with when the person asked for a rebuild, and only then: every paper parsed and indexed again.
REBUILD = [("search", "build"), ("search", "ahead-reindex")]
SCREENING_LABEL = "Take the decision model's word"
ENDED = ("done", "failed", "stopped", "interrupted")
SETTLED = ("done", "skipped", "partial", "waiting")  # states a resumed update does not go back to
FAILURES = [
    (r"database is locked", "the knowledge base was busy: another program was writing to it. Try again when that has finished"),
    (r"no TypeSafe key|no key for the agent", "the decision model has no key on this computer (Agents)"),
    (r"CUDA out of memory|OutOfMemoryError", "the graphics card ran out of memory: close other programs that use it, then try again"),
    (r"HTTP 40[13]\b", "a service refused the request (a key that is not accepted, or no access)"),
    (r"HTTP 429\b", "a service asked for fewer requests: try again in a few minutes"),
    (r"connection failed|could not be reached|getaddrinfo|timed out|URLError|ConnectionError", "a service could not be reached (is this computer online?)"),
    (r"No module named", "a part of litwik's Python is missing"),
]


def chain_of(wiki: Wiki, state: dict | None) -> list[tuple[str, str]]:
    """The entries one update goes through, in order: the chain, without the wiki's line for a search-only wiki, and
    with the two steps of a rebuild in front when the person asked for one."""
    chain = [(line, step) for line, step in CHAIN if line != "wiki" or wiki.builds_wiki()]
    return (REBUILD if (state or {}).get("rebuild") else []) + chain


class UpdateError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def folder(wiki: Wiki) -> Path:
    return wiki.kb_dir / "updates"


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    runs._write_bytes(path, (json.dumps(data, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))


@contextlib.contextmanager
def _db(wiki: Wiki):
    """The knowledge base, read only; None when there is none yet."""
    if not wiki.db_path.is_file():
        yield None
        return
    conn = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _one(conn, sql: str, args: tuple = (), default=0):
    """One value; `default` when the table or column is not there yet."""
    if conn is None:
        return default
    try:
        row = conn.execute(sql, args).fetchone()
    except sqlite3.OperationalError:
        return default
    return default if row is None or row[0] is None else row[0]


def _tables(conn) -> set[str]:
    return set() if conn is None else {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


# ---------------------------------------------------------------------------------------------- what the wiki holds
def snapshot(wiki: Wiki) -> dict:
    """The few numbers an update moves, to say afterwards what came in."""
    c = builder.counts(wiki)
    decision = c.get("by_decision", {})
    parked = builder.one_count(wiki, f"SELECT count(*) FROM candidates WHERE {PARKED}")
    return {"candidates": c.get("candidates", 0), "in_scope": c.get("included", 0), "left_out": decision.get("exclude", 0) + parked,
            "out_of_focus": builder.one_count(wiki, f"SELECT count(*) FROM candidates WHERE {UNFOCUSED}"),
            "undecided": max(decision.get("undecided", 0) - parked, 0), "merged": c.get("duplicates", 0),
            "searchable": c.get("papers", 0), "passages": c.get("passages", 0), "pages": len(pdfs.papers(wiki)) if wiki.builds_wiki() else 0}


def decision_model(wiki: Wiki) -> str:
    """The model whose answers the tools use (as facets.MODEL works it out)."""
    seat = wiki.seat("decision")
    if (seat.get("provider") or "typesafe") == "typesafe":
        return seat.get("model") or "jev-1.14.0"
    return wiki.seats.get("decision", {}).get("model") or ""


def decision_ready(wiki: Wiki) -> tuple[bool, str]:
    """Whether the decision model can be asked: (True, "") or (False, why not)."""
    seat = wiki.seat("decision")
    provider = seat.get("provider") or "typesafe"
    if provider != "typesafe" and not decision_model(wiki):
        return False, "the decision seat names no model (Build)"
    for slot in jobs_mod.needed_keys(wiki):
        if slot["id"] != "openalex" and not (slot["present"] or slot["in_environment"]):
            return False, f"the decision model ({slot['label']}) has no key yet (Agents)"
    if provider != "typesafe":
        from . import agents

        if seat.get("agent") not in agents.agents():
            return False, "the decision seat names no connection (Build)"
    return True, ""


def _questions(wiki: Wiki, set_name: str) -> list[tuple[str, str]]:
    """(name, wording hash) of the questions in one set of the wiki's question file."""
    if "facets" not in wiki.files or not wiki.file("facets").is_file():
        return []
    try:
        data, _ = builder._read_json(wiki.file("facets"))
    except builder.BuilderError:
        return []
    questions = data.get("questions", {})
    return [(n, builder.qhash(questions[n])) for n in data.get("sets", {}).get(set_name, []) if n in questions]


def _unanswered(conn, wiki: Wiki, where: str, questions: list[tuple[str, str]]) -> int:
    """Candidates matching `where` that lack an answer to at least one of the questions, by the wiki's decision model."""
    if conn is None or not questions or "facet_qa" not in _tables(conn):
        return _one(conn, f"SELECT count(*) FROM candidates WHERE {where}") if questions else 0
    lacks = " OR ".join("NOT EXISTS (SELECT 1 FROM facet_qa q WHERE q.openalex = c.openalex AND q.question = ? AND q.qhash = ? AND q.model = ?)"
                        for _ in questions)
    args = tuple(x for name, h in questions for x in (name, h, decision_model(wiki)))
    return _one(conn, f"SELECT count(*) FROM candidates c WHERE {where} AND ({lacks})", args)


def wiki_cut(wiki: Wiki) -> float:
    """The probability at which the decision model's word takes a paper in: the wiki's own (the in-scope question's entry
    under "thresholds" in its question file), else 0.5. As screen.wiki_cut reads it."""
    questions = _questions(wiki, "screen")
    if not questions:
        return DEFAULT_CUT
    try:
        data, _ = builder._read_json(wiki.file("facets"))
        return float((data.get("thresholds") or {}).get(questions[0][0], DEFAULT_CUT))
    except (builder.BuilderError, TypeError, ValueError):
        return DEFAULT_CUT


def _out(wiki: Wiki) -> str:
    """SQL that says of a candidate `c`: it is out with agents for a re-read, in a round of the in-scope question as now
    worded and the wiki's decision model (screen.out_with_agents). A round of an earlier wording, or another model, that
    was left open is never gone on with, so its papers are not waited for."""
    questions = _questions(wiki, "screen")
    h, model = (questions[0][1] if questions else ""), decision_model(wiki).replace("'", "''")
    return ("EXISTS (SELECT 1 FROM screen_items i JOIN screen_rounds r USING (round) WHERE i.openalex = c.openalex AND r.state != 'done' "
            f"AND i.kind IN ('read', 'check') AND r.qhash = '{h}' AND r.model = '{model}')")


def _judgeable(conn, wiki: Wiki, where: str) -> int:
    """Undecided candidates matching `where` that the decision model has answered and that are not out with agents."""
    questions, tables = _questions(wiki, "screen"), _tables(conn)
    if not questions or "facet_qa" not in tables or "candidates" not in tables:
        return 0
    name, h = questions[0]
    out = f" AND NOT {_out(wiki)}" if "screen_items" in tables else ""
    return _one(conn, f"SELECT count(*) FROM candidates c WHERE {where}{out} AND EXISTS (SELECT 1 FROM facet_qa q WHERE q.openalex = c.openalex "
                      "AND q.question = ? AND q.qhash = ? AND q.model = ?)", (name, h, decision_model(wiki)))


def focus_of(wiki: Wiki) -> dict | None:
    """The wiki's focus: a core topic, and how many ties to it let other work in. None when its scope file sets none
    (every work in scope is then in focus). As ties.settings reads it."""
    if "scope" not in wiki.files:
        return None
    try:
        data, _ = builder._read_json(wiki.file("scope"))
    except builder.BuilderError:
        return None
    focus = data.get("focus")
    return focus if isinstance(focus, dict) and focus.get("ties") else None


def _focus_works(conn) -> str:
    """Which works the focus looks at: those in scope, and those it parked. `ties apply` moves works from the first to
    the second and `screen accept` moves them back, so this is the same before and after either."""
    if conn is None:
        return "0:0"
    try:
        ids = [r[0] for r in conn.execute(f"SELECT openalex FROM candidates WHERE ({KEPT}) OR ({UNFOCUSED}) ORDER BY openalex")]
    except sqlite3.OperationalError:
        return "0:0"
    return f"{len(ids)}:{zlib.crc32(chr(10).join(ids).encode('utf-8')):08x}"


def _focus_sig(conn, wiki: Wiki) -> str:
    """What `ties apply` goes by: the focus as it is set, and the works it looks at. "" for a wiki without a focus."""
    focus = focus_of(wiki)
    if not focus:
        return ""
    return f"{zlib.crc32(json.dumps(focus, sort_keys=True, ensure_ascii=False).encode('utf-8')):08x}|{_focus_works(conn)}"


def _waiting(conn, wiki: Wiki, marks: dict) -> tuple[int, int, int]:
    """Candidates the decision model has answered whose turn it is to be judged by its word: new ones; parked ones, when
    the cut has changed; and works parked as out of focus, when the focus or what is in scope has changed since an
    update last looked at them (a focus that was taken off counts as changed)."""
    fresh = _judgeable(conn, wiki, "decision IS NULL AND status IN ('harvested', 'pending')")
    recut = _judgeable(conn, wiki, PARKED) if marks.get("accept_cut") not in (None, wiki_cut(wiki)) else 0
    again = _judgeable(conn, wiki, UNFOCUSED) if _focus_sig(conn, wiki) != (marks.get("ties") or "") else 0
    return fresh, recut, again


def _wording(wiki: Wiki) -> str:
    """What the decision model's word stands under: the in-scope question's name, the hash of its wording, the model.
    "" for a wiki without an in-scope question."""
    questions = _questions(wiki, "screen")
    return f"{questions[0][0]}:{questions[0][1]}:{decision_model(wiki)}" if questions else ""


def _rejudge(conn, wiki: Wiki, marks: dict) -> dict:
    """Whether the works the decision model took in itself are to be judged once more: the in-scope question was reworded
    (or the model changed), or the cut was raised, since an update recorded them. `works`: how many such works there are;
    `records`: their records the model took in (a work can have a preprint and a published version); `lacking`: how many
    of those records have no answer to the question as now worded."""
    wording, cut = _wording(wiki), wiki_cut(wiki)
    reworded = bool(wording) and marks.get("accept_under") not in (None, wording)
    raised = isinstance(marks.get("rejudge_cut"), (int, float)) and cut > marks["rejudge_cut"]
    works = _one(conn, f"SELECT count(*) FROM candidates WHERE {MODEL_WORK}") if reworded or raised else 0
    records = _one(conn, f"SELECT count(*) FROM candidates WHERE {MODEL_IN}") if works else 0
    lacking = _unanswered(conn, wiki, MODEL_IN, _questions(wiki, "screen")) if reworded and works else 0
    return {"reworded": reworded, "raised": raised, "works": works, "records": records, "lacking": lacking, "cut": cut, "wording": wording}


def _rejudge_words(rej: dict) -> str:
    """Why the works the model took in are judged again, for the record."""
    if not rej["works"]:
        return ""
    why = [x for x in ("the in-scope question was reworded" if rej["reworded"] else "", f"the cut was raised to {rej['cut']:g}" if rej["raised"] else "") if x]
    return f"{' and '.join(why)}: {rej['works']} works the decision model took in are judged again"


def note_screening(run: Run) -> None:
    """Record what the model's word stands under, where nothing has to be judged for it: the first time (so that a later
    change is seen, and a wiki screened before this was written is not asked again by surprise), and after a change while
    no work in scope is the model's own."""
    wiki, marks = run.wiki, run.marks
    with _db(wiki) as conn:
        rej = _rejudge(conn, wiki, marks)
    before = (marks.get("accept_under"), marks.get("rejudge_cut"))
    if rej["wording"] and ("accept_under" not in marks or (rej["reworded"] and not rej["works"])):
        marks["accept_under"] = rej["wording"]
    if "rejudge_cut" not in marks or (rej["raised"] and not rej["works"]):
        marks["rejudge_cut"] = rej["cut"]
    if before != (marks.get("accept_under"), marks.get("rejudge_cut")):
        _write(folder(wiki) / "marks.json", marks)


def _tag_answered(conn, tables: set[str]) -> int:
    """Works with a stored answer to a tag question. (`litwik facets tags` reads every question but the in-scope one, and
    ends with an error when there is none: the answers to the in-scope question alone give it nothing to do.)"""
    return _one(conn, "SELECT count(DISTINCT openalex) FROM facet_qa WHERE question != 'holistic_in_scope'") if "facet_qa" in tables else 0


def _again_words(wiki: Wiki, again: int) -> str:
    """Why works parked as out of focus are judged again, for the record."""
    if not again:
        return ""
    return (f"the focus, or what is in scope, has changed: {again} works parked as out of focus are looked at again" if focus_of(wiki) else
            f"the wiki has no focus any more: {again} works parked as out of focus are judged again")


def _pages_sig(wiki: Wiki) -> str:
    """How many pages the wiki has and when the newest was changed: what the page checks go by."""
    files = list((wiki.root / "wiki").rglob("*.md")) if (wiki.root / "wiki").is_dir() else []
    return f"{len(files)}:{max((int(f.stat().st_mtime) for f in files), default=0)}"


def _scope_sig(conn) -> str:
    """Which works are included, to see whether that has changed: their number and the latest change among them."""
    n = _one(conn, "SELECT count(*) FROM candidates WHERE decision = 'include'")
    return f"{n}:{_one(conn, 'SELECT max(updated) FROM candidates WHERE decision = ' + repr('include'), default='')}"


def _dedupe_waiting(wiki: Wiki) -> tuple[int, int]:
    """Batch files of uncertain pairs and of conflicting decisions that no checker has answered yet."""
    where = wiki.kb_dir / "dedupe"
    if not where.is_dir():
        return 0, 0
    pairs = [f for f in where.glob("pairs-[0-9][0-9][0-9].jsonl")
             if not ((where / f"{f.stem}-a.jsonl").exists() and (where / f"{f.stem}-b.jsonl").exists())]
    conflicts = [f for f in where.glob("conflicts-[0-9][0-9][0-9].jsonl") if not (where / f"{f.stem}-adjudicated.jsonl").exists()]
    return len(pairs), len(conflicts)


def _dedupe_sig(conn, wiki: Wiki) -> str:
    """What the grouping of records goes by: the included works, and the checkers' batches and verdicts on file."""
    pairs, conflicts = _dedupe_waiting(wiki)
    where = wiki.kb_dir / "dedupe"
    answered = len(list(where.glob("*-[ab].jsonl")) + list(where.glob("*-adjudicated.jsonl"))) if where.is_dir() else 0
    return f"{_scope_sig(conn)}|{pairs}:{conflicts}:{answered}"


def _lines_in(files: list[Path]) -> int:
    n = 0
    for f in files:
        with contextlib.suppress(OSError):
            n += sum(1 for line in f.read_text(encoding="utf-8").splitlines() if line.strip())
    return n


# ---------------------------------------------------------------------------------------------- is a step due?
class Run:
    """What one update knows while it goes: the wiki, what was asked for, the steps so far, the marks."""

    def __init__(self, wiki: Wiki, state: dict, marks: dict):
        self.wiki, self.state, self.marks = wiki, state, marks

    def ran(self, *steps: str) -> bool:
        """Whether one of these steps did its work in this update (also before a resume)."""
        return any(s["step"] in steps and s["state"] in ("done", "partial") for s in self.state["steps"])

    def since(self, step: str, other: str) -> bool:
        """Whether `step` did its work in this update after `other` last did (or `other` has not run in it)."""
        done = [s["step"] for s in self.state["steps"] if s["state"] in ("done", "partial")]
        last = max((i for i, s in enumerate(done) if s == other), default=-1)
        return step in done[last + 1:]

    def did_something(self, *lines: str) -> bool:
        """Whether a step that changes what the wiki holds did its work in this update (looking and reporting do not count)."""
        looks = ("status", "report", "eval", "lint")
        return any(s["state"] in ("done", "partial") and s["step"] not in looks for s in self.state["steps"] if not lines or s["line"] in lines)


def due(step: str, run: Run) -> tuple[bool, str, dict]:
    """Whether a step of the chain has something to do now: (due, why or what, options for the step). A step that is
    not due is skipped, and `why` goes into the record."""
    wiki = run.wiki
    with _db(wiki) as conn:
        tables = _tables(conn)
        has = "candidates" in tables
        included = _one(conn, f"SELECT count(*) FROM candidates WHERE {KEPT}") if has else 0
        if step == "build":  # only ever asked about in a rebuild
            pages = len(pdfs.papers(wiki)) if wiki.builds_wiki() else 0
            return (True, f"a rebuild was asked for: {pages} papers with a source page", {}) if pages else (False, "no paper has a source page", {})
        if step == "ahead-reindex":
            n = _one(conn, "SELECT count(*) FROM ahead WHERE file IS NOT NULL") if "ahead" in tables else 0
            return (True, f"a rebuild was asked for: {n} papers fetched ahead of the wiki", {}) if n else (False, "no paper was fetched ahead of the wiki", {})
        if step == "seed":
            if not wiki.builds_wiki():
                return False, "a search-only wiki has no pages to take in", {}
            pages = {p["citekey"] for p in pdfs.papers(wiki)}
            known = {r[0] for r in conn.execute("SELECT citekey FROM candidates WHERE coalesce(citekey, '') != ''")} if has else set()
            new = len(pages - known)
            return (True, f"{new} source pages are not among the candidates yet", {}) if new else (False, "every source page is among the candidates", {})
        if step == "query":
            searches = sum(len(s["queries"]) for s in builder.scope(wiki)["sources"])
            if not searches:
                return False, "no search is set up yet", {}
            settings = runs.read(wiki)["settings"]
            if run.state.get("search") or runs.discovery_due(settings, dt.date.today()):
                return True, f"{searches} searches", {}
            d = settings["discovery"]
            nxt = dt.date.fromisoformat(d["last_run"]) + dt.timedelta(weeks=d["every_weeks"]) - runs.DUE_SLACK
            return False, f"searched on {d['last_run']}; the next search is due from {nxt.isoformat()} (every {d['every_weeks']} weeks)", {}
        if step == "links":
            n = _one(conn, "SELECT count(*) FROM candidates WHERE decision = 'include' AND expanded = 0 AND pmid != ''") if has else 0
            # and those to look up again, by the rule of snowball.cmd_links; before the dates were kept, every one followed
            dated = has and any(r[1] == "links_checked" for r in conn.execute("PRAGMA table_info(candidates)"))
            old = (dt.date.today() - LINKS_AGAIN).isoformat()
            m = _one(conn, f"SELECT count(*) FROM candidates WHERE {KEPT} AND expanded = 1 AND pmid != ''"
                     + (" AND (links_checked IS NULL OR links_checked <= ?)" if dated else ""), (old,) if dated else ()) if has else 0
            if not (n or m):
                return False, "no included paper is waiting to have its citations followed", {}
            return True, f"{n} included papers whose citations have not been followed; {m} to look up again", {}
        if step == "fetch":
            return (True, "the works the new citation links name", {}) if run.ran("links") else (False, "no new citation links", {})
        if step == "abstracts":
            n = _one(conn, "SELECT count(*) FROM candidates WHERE (abstract IS NULL OR abstract = '') AND status IN ('pending', 'parked', 'harvested') "
                           "AND (coalesce(pmid, '') != '' OR coalesce(doi, '') != '')") if has else 0
            if not n:
                return False, "no undecided candidate lacks an abstract", {}
            if n == run.marks.get("abstracts") and not run.ran("query", "fetch", "seed"):
                return False, f"{n} candidates have no abstract, and Europe PMC was asked about them already", {}
            return True, f"{n} candidates without an abstract", {}
        if step == "authors":
            if not included:
                return False, "no work is in scope yet", {}
            if "work_authors" not in tables:
                return True, f"{included} works in scope without an author list", {}
            n = _one(conn, f"SELECT count(*) FROM candidates c WHERE {KEPT} AND NOT EXISTS (SELECT 1 FROM work_authors a WHERE a.openalex = c.openalex)")
            return (True, f"{n} works in scope without an author list", {}) if n else (False, "every work in scope has its authors", {})
        if step == "screening":
            if not _questions(wiki, "screen"):
                return False, "the wiki has no in-scope question", {}
            lacking = _unanswered(conn, wiki, POOL, _questions(wiki, "screen")) if has else 0
            fresh, recut, again = _waiting(conn, wiki, run.marks)
            rej = _rejudge(conn, wiki, run.marks)
            cut = wiki_cut(wiki)
            if not (lacking or fresh or recut or again or rej["works"]):
                return False, "no candidate is waiting to be screened", {}
            said = [f"{lacking} candidates have no probability yet" if lacking else "", f"{fresh} have one and are not judged yet" if fresh else "",
                    f"the cut is now {cut:g}, and {recut} parked candidates are judged by it again" if recut else "",
                    _again_words(wiki, again), _rejudge_words(rej)]
            return True, "; ".join(x for x in said if x), {}
        if step in ("ties-collect", "ties-apply"):
            focus = focus_of(wiki)
            if not focus:
                return False, "the wiki's scope names no core topic, so every work in scope is in focus", {}
            if not included:
                return False, "no work is in scope yet", {}
            if step == "ties-collect":
                if "work_links" in tables and run.marks.get("ties_collect") == _focus_works(conn):
                    return False, "the works in scope have not changed since their reference lists were read", {}
                return True, f"the reference lists of {included:,} works in scope", {}
            core = focus.get("core") or "the core topic"
            if not (run.ran("screen-accept", "ties-collect") or run.marks.get("ties") != _focus_sig(conn, wiki)):
                return False, "neither the focus nor the works in scope have changed since they were last looked at", {}
            questions = _questions(wiki, "tags") if focus.get("tags") or focus.get("questions") else []
            untagged = _unanswered(conn, wiki, MODEL_WORK, questions) if questions else 0
            if untagged:  # a work's tags and answers say whether it is core: one that was never asked is not parked for lack of them
                return False, (f"{untagged} works the decision model took in have no tag answers yet, and those say whether a work is on "
                               f"{core}: nothing is parked until they have them (Needs you says what is missing)"), {}
            return True, f"what the decision model took in stays when it is on {core}, or has {focus['ties']} ties to it or more", {}
        if step in ENTRY_STEP:  # the tag steps as a wiki with a focus runs them first: before the focus is applied
            if not focus_of(wiki):
                return False, "the wiki has no focus, so its works are tagged once, after their duplicate records are merged", {}
            step = ENTRY_STEP[step][0]
        if step == "embed":
            if not included:
                return False, "no work is in scope yet", {}
            n = (_one(conn, f"SELECT count(*) FROM candidates c WHERE {KEPT} AND NOT EXISTS (SELECT 1 FROM cand_emb e WHERE e.openalex = c.openalex)")
                 if "cand_emb" in tables else included)
            return (True, f"{n} works in scope to make comparable", {}) if n else (False, "every work in scope can be compared already", {})
        if step.startswith("dedupe-"):
            if not _one(conn, "SELECT count(*) FROM candidates WHERE decision = 'include'") if has else True:
                return False, "no work is in scope yet", {}
            if run.marks.get("dedupe") == _dedupe_sig(conn, wiki) and not run.ran("dedupe-links", "dedupe-score", "dedupe-plan"):
                return False, "the works in scope have not changed since their records were last grouped", {}
            if step == "dedupe-score":
                ready, why = decision_ready(wiki)
                if not ready:
                    return False, f"{why}: pairs of records that may be one work are not scored, and go to the checkers unscored", {"needs": "decision"}
            return True, "the works in scope have changed since their records were last grouped", {}
        if step == "tags-ask":
            questions = _questions(wiki, "tags")
            if not questions:
                return False, "no tag questions are set up", {}
            n = _unanswered(conn, wiki, KEPT, questions) if has else 0
            if not n:
                return False, "every work in scope has its tag answers", {}
            ready, why = decision_ready(wiki)
            return (True, f"{n} works in scope without tag answers", {}) if ready else (False, f"{why}: {n} works in scope are not tagged", {"needs": "decision"})
        if step == "tags":
            facets = builder.facets(wiki)
            if not facets["tag_map"]:
                return False, "no tags are set up", {}
            answered = _tag_answered(conn, tables)
            sig = f"{included}:{answered}:{facets['version']}:{_pages_sig(wiki)}"
            if not included or not (answered or pdfs.papers(wiki)):
                return False, "no work in scope has a tag answer yet", {}
            return (True, "the tag answers have changed", {}) if run.since("tags-ask", "tags") or sig != run.marks.get("tags") else (False, "the tags are up to date", {})
        if step == "ahead-fetch":
            n = (_one(conn, f"SELECT count(*) FROM candidates c WHERE {KEPT} AND coalesce(pmcid, '') != '' AND coalesce(citekey, '') = ''"
                      + (" AND NOT EXISTS (SELECT 1 FROM ahead a WHERE a.openalex = c.openalex)" if "ahead" in tables else "")) if has else 0)
            return (True, f"{n} works in scope with a PMC copy not tried yet", {}) if n else (False, "no work in scope has a PMC copy that was not tried", {})
        if step == "ahead-pdf":
            if not has:
                return False, "no work is in scope yet", {}
            base = f"SELECT count(*) FROM candidates c WHERE {KEPT} AND coalesce(oa_pdf, '') != '' AND coalesce(citekey, '') = ''"
            if "ahead" in tables:
                marks = ", ".join(repr(s) for s in NO_XML)
                n = _one(conn, base + f" AND ((coalesce(pmcid, '') = '' AND NOT EXISTS (SELECT 1 FROM ahead a WHERE a.openalex = c.openalex)) "
                                      f"OR EXISTS (SELECT 1 FROM ahead a WHERE a.openalex = c.openalex AND a.state IN ({marks})))")
            else:
                n = _one(conn, base + " AND coalesce(pmcid, '') = ''")
            return (True, f"{n} works in scope with an open PDF and no XML", {}) if n else (False, "no work in scope has an open PDF that was not tried", {})
        if step == "ahead-index":
            n = _one(conn, "SELECT count(*) FROM ahead WHERE state = 'fetched' AND file IS NOT NULL") if "ahead" in tables else 0
            staged = len(pdfs.staged(wiki))
            said = ", ".join(x for x in (f"{n} fetched papers" if n else "", f"{staged} PDFs handed over" if staged else "") if x)
            return (True, f"{said} to index", {}) if n or staged else (False, "nothing was fetched that is not indexed", {})
        if step == "ahead-tidy":
            n = _one(conn, "SELECT count(*) FROM ahead a LEFT JOIN candidates c USING (openalex) WHERE c.openalex IS NULL OR c.decision IS NOT 'include' "
                           "OR c.duplicate_of IS NOT NULL OR coalesce(c.citekey, '') != ''") if "ahead" in tables and has else 0
            return (True, f"{n} papers indexed ahead whose work has left scope or is in the wiki", {}) if n else (False, "nothing indexed ahead has left scope", {})
        if step == "cutoff":
            papers = _one(conn, "SELECT count(*) FROM papers") if "papers" in tables else 0
            statements = _read(wiki.file("calibration"), {}) if "calibration" in wiki.files else {}
            if not (isinstance(statements, dict) and statements.get("covered") and statements.get("not_covered")):
                return False, "the wiki has no calibration statements, so the search's cutoff stays as it is", {}
            if not papers:
                return False, "no paper is searchable yet", {}
            return (True, f"the corpus has grown to {papers} papers", {}) if papers != run.marks.get("cutoff") else (False, "no paper has come in since the cutoff was set", {})
        if step == "status":
            if not has:
                return False, "no candidate yet", {}
            if run.did_something("find", "screen", "search") or "work_status" not in tables:
                return True, "where each work stands has changed", {}
            return False, "nothing has changed since each work's status was written", {}
        if step == "wikiindex":
            if not wiki.builds_wiki():
                return False, "a search-only wiki has no pages", {}
            sig = _pages_sig(wiki)
            if sig.startswith("0:"):
                return False, "the wiki has no pages yet", {}
            return (True, "pages have changed since they were last indexed", {}) if sig != run.marks.get("wikiindex") else (False, "no page has changed since they were indexed", {})
        if step == "report":
            if not has:
                return False, "no candidate yet", {}
            if run.did_something() or not (wiki.root / "discovery" / "candidates.jsonl").is_file():
                return True, "the candidates have changed", {}
            return False, "nothing has changed since the last report", {}
        if step == "eval":
            gold = wiki.file("gold") if "gold" in wiki.files else None
            if gold is None or not gold.is_file() or not gold.read_text(encoding="utf-8").strip():
                return False, "the wiki has no gold questions to measure the search with", {}
            passages = _one(conn, "SELECT count(*) FROM passages") if "passages" in tables else 0
            if not passages:
                return False, "no paper is searchable yet", {}
            sig = f"{passages}:{int(gold.stat().st_mtime)}"
            return (True, "the search has changed since it was last measured", {}) if sig != run.marks.get("eval") else (False, "the search has not changed since it was measured", {})
        if step == "lint":
            if not wiki.builds_wiki():
                return False, "a search-only wiki has no pages", {}
            sig = _pages_sig(wiki)
            if sig.startswith("0:"):
                return False, "the wiki has no pages yet", {}
            return (True, "pages have changed since they were last checked", {}) if sig != run.marks.get("lint") else (False, "no page has changed since the last check", {})
    raise UpdateError(f"the chain has no step '{step}'", 500)


def mark(step: str, run: Run) -> None:
    """Note what the knowledge base looks like after a step did its work, for the next update's `due`."""
    wiki, step = run.wiki, ENTRY_STEP.get(step, (step,))[0]
    with _db(wiki) as conn:
        tables = _tables(conn)
        if step == "abstracts":
            run.marks["abstracts"] = _one(conn, "SELECT count(*) FROM candidates WHERE (abstract IS NULL OR abstract = '') AND status IN "
                                                "('pending', 'parked', 'harvested') AND (coalesce(pmid, '') != '' OR coalesce(doi, '') != '')")
        elif step == "screen-accept":
            cut = wiki_cut(wiki)
            run.marks["accept_cut"] = cut
            # the lowest cut the model's word has taken works in under since they were last judged again: a cut above it is a raise
            run.marks["rejudge_cut"] = min(run.marks["rejudge_cut"], cut) if isinstance(run.marks.get("rejudge_cut"), (int, float)) else cut
            if not focus_of(wiki):  # the model's word has taken in again what a focus, since taken off, had parked
                run.marks.pop("ties", None)
        elif step == "screen-rejudge":
            run.marks["rejudge_cut"] = wiki_cut(wiki)
            if not _unanswered(conn, wiki, MODEL_IN, _questions(wiki, "screen")):  # every work of the model's has been judged under this wording
                run.marks["accept_under"] = _wording(wiki)
        elif step == "ties-collect":
            run.marks["ties_collect"] = _focus_works(conn)
        elif step == "ties-apply":
            run.marks["ties"] = _focus_sig(conn, wiki)
        elif step == "dedupe-apply":
            run.marks["dedupe"] = _dedupe_sig(conn, wiki)
        elif step == "tags":
            answered = _tag_answered(conn, tables)
            run.marks["tags"] = f"{_one(conn, f'SELECT count(*) FROM candidates WHERE {KEPT}')}:{answered}:{builder.facets(wiki)['version']}:{_pages_sig(wiki)}"
        elif step == "cutoff":
            run.marks["cutoff"] = _one(conn, "SELECT count(*) FROM papers")
        elif step == "eval":
            run.marks["eval"] = f"{_one(conn, 'SELECT count(*) FROM passages')}:{int(wiki.file('gold').stat().st_mtime)}"
        elif step in ("wikiindex", "lint"):
            run.marks[step] = _pages_sig(wiki)
        elif step == "query":
            runs.searched(wiki, dt.date.today())
            return
        else:
            return
    _write(folder(wiki) / "marks.json", run.marks)


# ---------------------------------------------------------------------------------------------- what a step said
def read_log(path: str, most: int = 200_000) -> str:
    try:
        return jobs_mod._tail(Path(path), most)
    except OSError:
        return ""


def said(log: str) -> str:
    """A tool's closing words: its last line that is not the command or the spending record."""
    lines = [line.strip() for line in log.splitlines() if line.strip() and not line.startswith(("$ ", "spend: ", "spending: "))]
    return lines[-1][:400] if lines else ""


def why_failed(log: str, code) -> str:
    """Why a step failed, in words."""
    last = said(log)
    for pattern, words in FAILURES:
        if re.search(pattern, log[-6000:], re.IGNORECASE):
            return f"{words}. It said: {last}" if last and last.lower() not in words.lower() else words
    return last or f"it ended with code {code} and said nothing"


def json_in(log: str) -> dict | None:
    """The JSON object a tool printed (`litwik.screen next --json`), or None."""
    for line in reversed(log.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if isinstance(found, dict):
                return found
    return None


def _told(rec: dict) -> None:
    """Put what a step printed as JSON into its record, and say it in words (`litwik.ties apply --json`)."""
    out = json_in(rec.get("output") or "") or {}
    if rec["step"] == "ties-apply" and rec["state"] == "done" and "parked" in out:
        rec["result"] = {k: out.get(k) for k in ("focus", "parked", "kept")}
        rec["said"] = (f"{out['parked']:,} of the works the decision model took in are out of focus and parked; {out.get('kept', 0):,} stay"
                       if out.get("focus") else "the wiki has no focus: nothing to do")


def rounds_in(log: str) -> list[dict]:
    """The rounds `litwik.screen status --json` printed."""
    for line in reversed(log.splitlines()):
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            try:
                found = json.loads(line)
            except ValueError:
                continue
            return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []
    return []


# ---------------------------------------------------------------------------------------------- the runner
class Updates:
    """The updates of this run of the service: at most one per wiki at a time, each on a thread of its own that starts
    the steps through `jobs`, one after the other."""

    def __init__(self, jobs: jobs_mod.Jobs, poll: float = 0.4):
        self.jobs, self.poll = jobs, poll
        self._lock = threading.RLock()
        self._live: dict[str, dict] = {}  # wiki name -> {"thread", "stop", "job"}

    # ---- state on disk
    def state(self, wiki: Wiki) -> dict | None:
        found = _read(folder(wiki) / "state.json", None)
        return found if isinstance(found, dict) else None

    def running(self, name: str) -> bool:
        with self._lock:
            live = self._live.get(name)
            return bool(live and live["thread"].is_alive())

    def current(self, name: str, wiki: Wiki) -> dict | None:
        """The update that is running or the last one. One marked running that no thread is carrying was cut off (the
        service stopped): it is shown as interrupted, and Try again goes on from where it was."""
        state = self.state(wiki)
        if state and state.get("state") == "running" and not self.running(name):
            state = state | {"state": "interrupted", "ended": state.get("ended") or ""}
            for s in state["steps"]:
                if s["state"] == "running":
                    s["state"], s["why"] = "stopped", "the service stopped while this step was running"
        return state

    # ---- starting and stopping
    def start(self, name: str, wiki: Wiki, resume: bool = False, search: bool = False, rebuild: bool = False) -> dict:
        """Start an update. `resume`: go on from the step the last one failed or was stopped at. `search`: look for new
        papers now, whether or not a search is due. `rebuild`: parse and index every paper again first (the person's
        own yes: the route asks for it)."""
        with self._lock:
            live = self._live.get(name)
            if live and live["thread"].is_alive():
                raise UpdateError("an update is already running on this wiki", 409)
            if self.jobs.running(name):
                raise UpdateError("a step is running on this wiki: an update starts when it has finished", 409)
            last = self.current(name, wiki)
            builder.forget_counts(wiki.db_path)  # what the wiki holds now, not what the page was last shown
            kept, done = [], []
            if resume and last and last.get("state") in ("failed", "stopped", "interrupted"):
                done = [e for e in last.get("done", [])]
                kept = [s for s in last["steps"] if s.get("entry") in done]
                search = search or bool(last.get("search"))
                rebuild = rebuild or bool(last.get("rebuild"))
            state = {"id": time.strftime("%Y%m%d-%H%M%S"), "started": now(), "ended": "", "state": "running", "search": bool(search),
                     "rebuild": bool(rebuild),
                     "resumed": last["id"] if done and last else "", "steps": kept, "done": done, "failed": None,
                     "before": (last.get("before") if done and last else None) or snapshot(wiki), "after": None, "from": len(kept)}
            _write(folder(wiki) / "state.json", state)
            stop = threading.Event()
            thread = threading.Thread(target=self._run, args=(name, wiki, state, stop), daemon=True, name=f"update-{name}")
            self._live[name] = {"thread": thread, "stop": stop, "job": ""}
            self.jobs.held[name] = "an update is running on this wiki"
            thread.start()
            return state

    def stop(self, name: str, wiki: Wiki) -> dict | None:
        with self._lock:
            live = self._live.get(name)
            if not live or not live["thread"].is_alive():
                raise UpdateError("no update is running on this wiki", 409)
            live["stop"].set()
            job = live["job"]
        if job:
            with contextlib.suppress(jobs_mod.JobError):
                self.jobs.stop(job)
        live["thread"].join(timeout=15)
        return self.current(name, wiki)

    def stop_all(self) -> None:
        with self._lock:
            for live in self._live.values():
                live["stop"].set()

    # ---- one step
    def _job(self, name: str, wiki: Wiki, step: str, options: dict, stop: threading.Event) -> tuple[dict, str]:
        """Run one step to its end: (the job as it ended, its output)."""
        job = self.jobs.start(name, wiki, step, options, confirmed=True, by="update")
        with self._lock:
            self._live[name]["job"] = job["id"]
        try:
            while True:
                job = self.jobs.get(job["id"])
                if not job["running"]:
                    break
                if stop.is_set():
                    with contextlib.suppress(jobs_mod.JobError):
                        job = self.jobs.stop(job["id"])
                    break
                time.sleep(self.poll)
        finally:
            with self._lock:
                self._live[name]["job"] = ""
        return job, read_log(job["log_file"])

    def _step(self, name: str, wiki: Wiki, run: Run, line: str, step: str, options: dict, why: str, stop: threading.Event,
              label: str = "", entry: str = "") -> dict:
        """Run a step and record how it went. Returns its record, already in the state. `entry`: the entry of the chain
        it belongs to, when that is not the step itself (the screening loop's steps). An entry that runs another entry's
        step (ENTRY_STEP) is recorded under that step, with its own label."""
        entry = entry or step
        step, label = ENTRY_STEP.get(step, (step, label))
        spec = jobs_mod.STEP[step]
        rec = {"line": line, "step": step, "entry": entry, "label": label or spec["label"], "state": "running", "why": why, "said": "",
               "job": "", "log": "", "started": now(), "ended": "", "spend": None}
        run.state["steps"].append(rec)
        self._save(wiki, run.state)
        try:
            job, log = self._job(name, wiki, step, {k: v for k, v in options.items() if k != "needs"}, stop)
        except jobs_mod.JobError as exc:
            rec |= {"state": "failed", "said": str(exc), "ended": now()}
            self._save(wiki, run.state)
            return rec
        rec |= {"job": job["id"], "log": Path(job["log_file"]).name, "ended": now(), "said": said(log), "spend": spend.read_report(log), "output": log}
        if job["stopped"] or (stop.is_set() and not job["ok"]):
            rec["state"] = "stopped"
        elif not job["ok"]:
            rec |= {"state": "failed", "said": why_failed(log, job["returncode"])}
        elif rec["spend"] and rec["spend"].get("left") and rec["spend"].get("limit_reached"):
            rec["state"] = "partial"
        else:
            rec["state"] = "done"
        return rec

    def _save(self, wiki: Wiki, state: dict) -> None:
        _write(folder(wiki) / "state.json", {k: v for k, v in state.items()} | {
            "steps": [{k: v for k, v in s.items() if k != "output"} for s in state["steps"]]})

    def _skip(self, wiki: Wiki, run: Run, line: str, step: str, why: str, label: str = "", needs: str = "", entry: str = "") -> None:
        """Note in the record that a step was not run, and why."""
        entry = entry or step
        step, label = ENTRY_STEP.get(step, (step, label))
        run.state["steps"].append({"line": line, "step": step, "entry": entry, "label": label or jobs_mod.STEP[step]["label"],
                                   "state": "skipped", "why": why, "said": "", "job": "", "log": "", "started": now(), "ended": now(), "spend": None,
                                   **({"needs": needs} if needs else {})})
        self._save(wiki, run.state)

    # ---- the screening loop
    def _screening(self, name: str, wiki: Wiki, run: Run, why: str, stop: threading.Event) -> str:
        """The in-scope question for every undecided candidate that lacks an answer (as many as the month's limit has
        room for); then the decision model's word on those it has answered (`litwik.screen accept`): in scope at the
        wiki's cut or more, parked below it. After a rewording of the question or a raised cut, the works the model took
        in itself are asked and judged once more (`litwik.screen rejudge`). No agent reads anything. Returns "" to go on
        with the chain, or the state that ends the update (failed, stopped)."""
        ready, not_ready = decision_ready(wiki)
        with _db(wiki) as conn:
            lacking = _unanswered(conn, wiki, POOL, _questions(wiki, "screen")) if "candidates" in _tables(conn) else 0
        if lacking and ready:
            ask = self._step(name, wiki, run, "screen", "screen", {}, f"{lacking} candidates have no probability yet", stop, "", "screening")
            ask.pop("output", None)
            if ask["state"] in ("failed", "stopped"):
                return ask["state"]
        elif lacking:
            self._skip(wiki, run, "screen", "screen", f"{not_ready}: {lacking} candidates have no probability and are not screened", "", "decision", "screening")
        cut = wiki_cut(wiki)
        with _db(wiki) as conn:
            fresh, recut, again = _waiting(conn, wiki, run.marks)
            rej = _rejudge(conn, wiki, run.marks)
        # the works the model took in itself, after a rewording: asked the question as it is now worded, while they stay in scope
        if rej["lacking"] and ready:
            ask = self._step(name, wiki, run, "screen", "screen-rejudge-ask", {}, f"the in-scope question was reworded: {rej['lacking']} papers the decision "
                             "model took in have no answer under the new wording", stop, "", "screening")
            ask.pop("output", None)
            if ask["state"] in ("failed", "stopped"):
                return ask["state"]
        elif rej["lacking"]:
            self._skip(wiki, run, "screen", "screen-rejudge-ask", f"{not_ready}: {rej['lacking']} papers the decision model took in are not asked under the "
                       "new wording, and keep their verdict", "", "decision", "screening")
        waiting = fresh + max(recut, again)  # the parked ones a new cut judges again include those parked as out of focus
        if waiting:
            rec = self._step(name, wiki, run, "screen", "screen-accept", {}, "; ".join(x for x in (
                f"{waiting} candidates with a probability; a paper is in at {cut:g} or more", _again_words(wiki, again)) if x), stop, "", "screening")
            if rec["state"] in ("failed", "stopped"):
                return rec["state"]
            out = json_in(rec.pop("output", "")) or {}
            rec["result"] = {k: out.get(k) for k in ("in", "parked", "without", "waiting", "cut", "model") if k in out}
            if "in" in out:
                rec["said"] = (f"{out['in']:,} in scope by {out.get('model')}'s word (a probability of {out.get('cut'):g} or more), {out.get('parked', 0):,} parked"
                               + (f"; {out['without']:,} have no probability yet" if out.get("without") else "")
                               + (f"; {out['waiting']:,} are out with agents for a re-read" if out.get("waiting") else ""))
            with contextlib.suppress(sqlite3.Error, OSError):
                mark("screen-accept", run)
        else:
            self._skip(wiki, run, "screen", "screen-accept", "no candidate has a probability that is not judged yet", "", "", "screening")
        if rej["works"]:  # the model's word once more on its own works: each one that has its new answer stays or is parked by it
            with _db(wiki) as conn:
                unasked = _unanswered(conn, wiki, MODEL_IN, _questions(wiki, "screen")) if rej["reworded"] else 0
            if rej["reworded"] and not rej["raised"] and unasked >= rej["records"]:  # no record of theirs has a new answer
                self._skip(wiki, run, "screen", "screen-rejudge", f"none of the {rej['works']} works the decision model took in has an answer under the new "
                           "wording yet: they keep their verdict until they are asked", "", "", "screening")
            else:
                rec = self._step(name, wiki, run, "screen", "screen-rejudge", {}, _rejudge_words(rej), stop, "", "screening")
                if rec["state"] in ("failed", "stopped"):
                    return rec["state"]
                out = json_in(rec.pop("output", "")) or {}
                rec["result"] = {k: out.get(k) for k in ("works", "parked", "stay", "unanswered", "cut", "model") if k in out}
                if "parked" in out:
                    rec["said"] = (f"of {out.get('works', 0):,} works {out.get('model')} took in, {out['parked']:,} are parked again (under "
                                   f"{out.get('cut'):g} by the question as now worded) and {out.get('stay', 0):,} stay"
                                   + (f"; {out['unanswered']:,} are not asked yet and keep their verdict" if out.get("unanswered") else ""))
                with contextlib.suppress(sqlite3.Error, OSError):
                    mark("screen-rejudge", run)
        self._save(wiki, run.state)
        return ""

    # ---- the chain
    def _run(self, name: str, wiki: Wiki, state: dict, stop: threading.Event) -> None:
        run = Run(wiki, state, _read(folder(wiki) / "marks.json", {}))
        if not isinstance(run.marks, dict):
            run.marks = {}
        ended, failed = "done", None
        try:
            for line, step in chain_of(wiki, state):
                if step in state["done"]:  # finished in the update this one goes on from
                    continue
                if stop.is_set():
                    ended = "stopped"
                    break
                label = SCREENING_LABEL if step == "screening" else ""
                if step == "screening":
                    with contextlib.suppress(sqlite3.Error, OSError):
                        note_screening(run)
                try:
                    is_due, why, options = due(step, run)
                except (sqlite3.Error, OSError) as exc:
                    is_due, why, options = False, f"it could not be seen whether this is due ({type(exc).__name__}: {exc})", {}
                if not is_due:
                    self._skip(wiki, run, line, "screen-accept" if step == "screening" else step, why, label, str(options.get("needs", "")), step)
                    state["done"].append(step)
                    self._save(wiki, state)
                    continue
                if step == "screening":
                    how = self._screening(name, wiki, run, why, stop)
                    rec = state["steps"][-1]
                else:
                    rec = self._step(name, wiki, run, line, step, options, why, stop)
                    _told(rec)
                    rec.pop("output", None)
                    how = rec["state"] if rec["state"] in ("failed", "stopped") else ""
                    if not how:
                        with contextlib.suppress(sqlite3.Error, OSError, runs.RunsError):
                            mark(step, run)
                if not how:
                    state["done"].append(step)
                self._save(wiki, state)
                if how:
                    ended = how
                    if how == "failed":
                        title = next(x["title"] for x in jobs_mod.LINES if x["id"] == rec["line"])
                        failed = {"line": rec["line"], "line_title": title, "step": rec["step"], "label": rec["label"], "reason": rec["said"]}
                    break
        except Exception as exc:  # noqa: BLE001  (the page must say what happened, whatever it was)
            ended, failed = "failed", {"line": "", "line_title": "The update itself", "step": "", "label": "the update",
                                       "reason": f"{type(exc).__name__}: {exc}"}
        finally:
            for s in state["steps"]:
                s.pop("output", None)
            with contextlib.suppress(Exception):
                builder.forget_counts(wiki.db_path)
                state |= {"state": ended, "ended": now(), "failed": failed, "after": snapshot(wiki)}
                self._save(wiki, state)
                self._close(wiki, state)
            with self._lock:
                self.jobs.held.pop(name, None)

    def _close(self, wiki: Wiki, state: dict) -> None:
        """Keep the ended update in the history, and note what each line last did."""
        where = folder(wiki)
        with (where / "history.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({k: state[k] for k in ("id", "started", "ended", "state", "resumed", "failed", "before", "after")}
                               | {"steps": [{k: s.get(k) for k in ("line", "step", "label", "state", "said", "why", "spend", "result")}
                                            for s in state["steps"][state.get("from", 0):]]},
                               ensure_ascii=False) + "\n")
        lines = _read(where / "lines.json", {})
        lines = lines if isinstance(lines, dict) else {}
        for line in jobs_mod.LINE_IDS:
            mine = [s for s in state["steps"][state.get("from", 0):] if s["line"] == line]
            if any(s["state"] not in ("skipped", "pending") for s in mine):
                lines[line] = {"when": state["ended"], "update": state["id"], "summary": line_summary(line, state, mine)}
        _write(where / "lines.json", lines)


# ---------------------------------------------------------------------------------------------- in words
def _n(n: int, one: str, many: str = "") -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def line_state(steps: list[dict]) -> str:
    states = [s["state"] for s in steps]
    for state in ("running", "failed", "stopped", "waiting", "partial"):
        if state in states:
            return state
    return "done" if "done" in states else "skipped" if states else "never"


def line_summary(line: str, state: dict, steps: list[dict]) -> str:
    """What a line did in an update, in a sentence, from what the update moved and what its steps said."""
    before, after = state.get("before") or {}, state.get("after") or state.get("before") or {}
    d = {k: after.get(k, 0) - before.get(k, 0) for k in after}
    parts: list[str] = []
    if line == "find":
        parts.append(f"{_n(d.get('candidates', 0), 'new candidate')} ({after.get('candidates', 0):,} in all)" if d.get("candidates") else "no new candidates")
    elif line == "screen":
        if d.get("in_scope"):
            parts.append(f"{d['in_scope']:+,} in scope ({after.get('in_scope', 0):,} in all)")
        if d.get("left_out"):
            parts.append(f"{d['left_out']:+,} left out")
        if any(s.get("step") == "ties-apply" and s.get("state") == "done" for s in steps):
            parts.append(f"{after.get('out_of_focus', 0):,} of those left out are out of focus")
        if d.get("merged"):
            parts.append(f"{_n(d['merged'], 'record')} merged into another")
        without = next(((s.get("result") or {}).get("without") for s in reversed(steps) if s.get("step") == "screen-accept"), 0)
        if without:
            parts.append(f"{_n(without, 'candidate')} still without a probability")
        if not parts:
            parts.append("nothing new in or out")
    elif line == "search":
        parts.append(f"{_n(d.get('searchable', 0), 'more paper')} searchable ({after.get('searchable', 0):,} in all)" if d.get("searchable") else
                     f"no new paper searchable ({after.get('searchable', 0):,} in all)")
    elif line == "wiki":
        indexed = next((s.get("said") for s in steps if s.get("step") == "wikiindex" and s.get("state") == "done"), "")
        parts.append(f"{_n(after.get('pages', 0), 'source page')}" + (f"; {indexed}" if indexed else ""))
    else:
        if any(s.get("step") == "report" and s.get("state") == "done" for s in steps):
            parts.append(f"{_n(after.get('candidates', 0), 'candidate')}: {after.get('in_scope', 0):,} in scope, {after.get('left_out', 0):,} left out, "
                         f"{after.get('undecided', 0):,} undecided")
        parts += [s["said"] for s in steps if s.get("state") == "done" and s.get("said") and s.get("step") != "report"][:2]
    left = [s for s in steps if s.get("state") == "partial" and s.get("spend")]
    if left:
        usd = sum((s["spend"].get("left_usd") or 0) for s in left)
        parts.append(f"the month's limit was reached: the rest would cost about ${usd:,.2f}")
    failed = next((s for s in steps if s.get("state") == "failed"), None)
    if failed:
        parts.append(f"{failed.get('label') or failed.get('step')} failed: {failed.get('said', '')}")
    return "; ".join(p for p in parts if p)


# ---------------------------------------------------------------------------------------------- what waits for whom
def held(wiki: Wiki) -> list[dict]:
    """Papers the full-text readers could not place (they could go either way): left out, and listed. One click takes
    one in: it is queued, and the next run reads it into the wiki whatever the readers said."""
    path = wiki.kb_dir / "ingest" / "held.jsonl"
    if not path.is_file():
        return []
    queued = {i["openalex"]: i for i in runs.queue(wiki)["items"]}
    out, seen = [], set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            h = json.loads(line)
        except ValueError:
            continue
        if not isinstance(h, dict) or not h.get("openalex") or h["openalex"] in seen:
            continue
        seen.add(h["openalex"])
        in_wiki = bool(h.get("citekey")) and (wiki.root / "wiki" / "sources" / f"{h['citekey']}.md").is_file()
        q = queued.get(h["openalex"])
        out.append({"openalex": h["openalex"], "citekey": h.get("citekey") or "", "title": h.get("title") or "", "why": h.get("why") or "",
                    "when": h.get("when") or "", "batch": str(h.get("batch") or ""),
                    "state": "in the wiki" if in_wiki else "taken in" if q and q["state"] in ("queued", "selected") else "left out"})
    return out


def take_in(wiki: Wiki, openalex: str) -> dict:
    """Take a held paper in: queue it for the next run, which then reads it as the person's own choice."""
    if not any(h["openalex"] == openalex for h in held(wiki)):
        raise UpdateError("that paper is not among the ones left out for you", 404)
    try:
        runs.queue_add(wiki, openalex, "taken in from the papers that could go either way")
    except runs.RunsError as exc:
        raise UpdateError(str(exc), exc.status)
    return {"held": held(wiki)}


def coming(wiki: Wiki) -> dict:
    """What is coming in, and what is left out, by kind of paper, with example titles: a view, not a question."""
    def read() -> dict:
        out = {"in": [], "out": [], "in_scope": 0, "left_out": 0}
        with _db(wiki) as conn:
            if "candidates" not in _tables(conn):
                return out
            kind = "coalesce(nullif(paper_kind, ''), nullif(type, ''), 'not said')"
            for side, where, order in (("in", KEPT, "cited_by DESC"), ("out", f"(decision = 'exclude' OR ({PARKED}))", "score DESC")):
                for name, n in conn.execute(f"SELECT {kind}, count(*) FROM candidates WHERE {where} GROUP BY 1 ORDER BY 2 DESC LIMIT 8").fetchall():
                    examples = [{"openalex": r["openalex"], "title": r["title"] or "", "year": r["year"], "venue": r["venue"] or "",
                                 "reason": "" if side == "in" else
                                 (r["reason"] or "") if r["decision"] == "exclude" or (r["reason"] or "").startswith("out of focus:") else
                                 f"the decision model gave it {r['score']:.2f}" if r["score"] is not None else "parked"}
                                for r in conn.execute(f"SELECT openalex, title, year, venue, reason, decision, score FROM candidates WHERE {where} "
                                                      f"AND {kind} = ? ORDER BY {order} LIMIT 3", (name,))]
                    out[side].append({"kind": name, "n": n, "examples": examples})
            out["in_scope"] = _one(conn, f"SELECT count(*) FROM candidates WHERE {KEPT}")
            out["left_out"] = _one(conn, f"SELECT count(*) FROM candidates WHERE decision = 'exclude' OR ({PARKED})")
        return out
    return builder._kept("coming", wiki, read)


def agent_work(wiki: Wiki) -> dict:
    """What waits for an agent, and the one request that covers it all."""
    items, parts = [], []
    with _db(wiki) as conn:
        tables = _tables(conn)
        if "screen_items" in tables:
            n, files = conn.execute(f"SELECT count(*), count(DISTINCT i.batch) FROM screen_items i JOIN candidates c USING (openalex) "
                                    f"WHERE i.kind IN ('read', 'check') AND {OPEN}").fetchone()
            if n:
                items.append({"id": "screen", "text": f"A re-read of titles and abstracts is going on: {_n(n, 'paper')} in {_n(files, 'batch file')} "
                                                      "are out to be read, and more follow until it runs dry."})
                parts.append(jobs_mod.AGENT_REQUESTS["screen"])
        if wiki.builds_wiki() and "candidates" in tables:
            unread = max(_one(conn, f"SELECT count(*) FROM candidates WHERE {KEPT}") - len(pdfs.papers(wiki)), 0)
            if unread:
                items.append({"id": "wiki", "text": f"{_n(unread, 'work')} in scope {'has' if unread == 1 else 'have'} no page in the wiki yet."})
                parts.append(jobs_mod.AGENT_REQUESTS["wiki"])
    if not parts:
        request = ""
    elif len(parts) == 1:
        request = parts[0]
    else:
        request = ("Do the agent work that waits on this wiki, in this order, and give me one digest at the end. Decide by the rules; do not "
                   "ask me questions along the way.\n\n" + "\n\n".join(f"{i}. {p}" for i, p in enumerate(parts, 1)))
    return {"items": items, "request": request}


_SLOW: dict[tuple[str, str], tuple[float, object]] = {}


def _slow(what: str, wiki: Wiki, seconds: float, make):
    """A value that takes a moment to work out, kept for a while: the page asks every few seconds."""
    key, hit = (what, str(wiki.config_path)), None
    hit = _SLOW.get(key)
    if hit and time.time() - hit[0] < seconds:
        return hit[1]
    value = make()
    _SLOW[key] = (time.time(), value)
    return value


def forget_slow() -> None:
    _SLOW.clear()


def needs_you(name: str, wiki: Wiki, state: dict | None, loaded: dict | None = None) -> list[dict]:
    """What only the person can supply. It never stops an update: the steps that need it are skipped or do part."""
    out: list[dict] = []
    ready, why = decision_ready(wiki)
    if not ready:
        out.append({"id": "decision", "kind": "key", "text": f"{why[0].upper()}{why[1:]}. Until it is there, new papers are not screened or tagged.",
                    "to": "agents" if "key" in why else "models"})
    slots = {k["id"]: k for k in jobs_mod.needed_keys(wiki)}
    searches = sum(len(s["queries"]) for s in builder.scope(wiki)["sources"])
    if "openalex" in slots and not (slots["openalex"]["present"] or slots["openalex"]["in_environment"]) and searches:
        out.append({"id": "openalex", "kind": "key", "to": "setup",
                    "text": "No OpenAlex key: each search stops at its first 200 hits. A key is free at openalex.org; paste it in under Build."})

    def signed_in() -> str:
        from . import agents

        seats = [wiki.seat("chat")] + ([wiki.seat("reading")] if wiki.builds_wiki() else [])
        specs = agents.agents()
        used = [spec for spec in (specs.get(s.get("agent") or "", {}) for s in seats) if spec.get("kind") == "claude-code"]
        if not used:
            return ""
        if any(agents.on_key(spec) and not agents.api_key(spec) for spec in used):
            return "Claude has no API key yet, and this wiki's chat or reading is given to it (Agents)."
        if all(agents.on_key(spec) for spec in used):
            return ""
        if agents.claude_cli() is None:
            return ("Claude Code, Anthropic's own program, is not installed on this computer, and this wiki's chat or reading works through it "
                    "(Agents).")
        # Claude Code's own answer about its sign-in takes a moment to get: the page shows the last one, and asks again in the background
        if time.time() - agents._CLAUDE_STATUS[0] >= 60:
            threading.Thread(target=agents.claude_status, daemon=True).start()
        return "The Claude Code on this computer is not signed in (Agents)." if agents._CLAUDE_STATUS[1].get("loggedIn") is False else ""

    sign = _slow("sign-in", wiki, 60, signed_in)
    if sign:
        out.append({"id": "sign-in", "kind": "sign-in", "to": "agents", "text": sign})

    def missing_setup() -> list[str]:
        return [i["label"] for i in builder.setup(wiki, loaded)["items"] if i["state"] == "missing" and i["group"] != "Keys"]

    missing = _slow("setup", wiki, 60, missing_setup)
    if missing:
        out.append({"id": "setup", "kind": "setup", "to": "setup",
                    "text": f"Missing on this computer: {', '.join(missing)}."})
    if wiki.builds_wiki():
        missing_pdfs = sum(p["status"] == "missing" for p in pdfs.papers(wiki))  # the pages' own state; the inbox is not read for this
        if missing_pdfs:
            out.append({"id": "pdfs", "kind": "pdfs", "to": "library",
                        "text": f"{_n(missing_pdfs, 'paper')} of the wiki {'has' if missing_pdfs == 1 else 'have'} no PDF on file, and only "
                                "you can get them: the Library lists them (Missing PDFs), each one a click."})
    money = spend.state(name)
    partial = [s for s in (state or {}).get("steps", []) if s["state"] == "partial" and s.get("spend")]
    if partial:
        usd = sum((s["spend"].get("left_usd") or 0) for s in partial)
        what = "; ".join(f"{s['spend']['left']:,} {s['spend'].get('what', 'calls')} ({s['label'].lower()})" for s in partial)
        raise_to = max(5 * int((money["spent_usd"] + usd) / 5 + 1), int(money["monthly_limit_usd"]) + 5)
        out.append({"id": "money", "kind": "money", "to": "limit", "raise_to": raise_to, "left_usd": round(usd, 2),
                    "text": f"The month's limit for services billed by use (${money['monthly_limit_usd']:,.2f}) was reached. Left undone: {what}. "
                            f"They would cost about ${usd:,.2f}. Everything that is free went on."})
    elif money["reached"]:
        out.append({"id": "money", "kind": "money", "to": "limit", "raise_to": int(money["monthly_limit_usd"]) + 5, "left_usd": None,
                    "text": f"The month's limit for services billed by use (${money['monthly_limit_usd']:,.2f}) is reached: ${money['spent_usd']:,.2f} "
                            f"spent in {money['month']}. Nothing billed is sent until it is raised or the month ends; everything that is free goes on."})
    return out


def _pages_at_work(wiki: Wiki, name: str, jobs: jobs_mod.Jobs | None) -> dict:
    """The pages job at work on the wiki served as `name`, whoever started it, and the stage it is at; "" without one."""
    from . import pages

    job = jobs.running(name) if jobs else None
    if not job or job["step"] != "pages":
        return {"job": "", "stage": ""}
    state = pages.state(wiki) or {}
    began, since = runs._when(state.get("started")), runs._when(job.get("started"))
    its_own = state.get("state") == "running" and not (began and since and began < since)  # else an earlier run's, cut off
    return {"job": job["id"], "stage": str(state.get("stage") or "") if its_own else ""}


def schedule(wiki: Wiki, state: dict | None = None, jobs: jobs_mod.Jobs | None = None, name: str = "") -> dict:
    """The wiki's outside run, when it has one (`scheduled`: its record holds a run that litwik did not do), and litwik's
    own two schedules, under "library" and "pages". `state`: the wiki's latest update as Updates.current gives it, which
    knows one that was cut off; without it, the update as it is on disk. `jobs`: the service's, which know whether a pages
    run it started is at work; without them, the run's own state file says how it ended. `name`: the name the wiki is
    served by, when that is not its own. "pages" also has `job`, the id of the pages job at work whoever started it, and
    `stage`, what that is doing; "" without one; and `spent_usd`, what the weekly cap counts since the present slot (None
    when that cannot be read)."""
    from . import flows

    at_work = _pages_at_work(wiki, name or wiki.name, jobs) | {"spent_usd": None}
    try:
        o, at = runs.overview(wiki), runs._now()
        state = state or _read(folder(wiki) / "state.json", None)
        latest = {"library": state if isinstance(state, dict) else None, "pages": schedule_mod.pages_job(wiki, jobs, at) if jobs else None}
        own = {kind: schedule_mod.shown(wiki, kind, at, latest[kind]) for kind in schedule_mod.KINDS}
        chosen = o["settings"]["schedule"]
        with contextlib.suppress(OSError):
            at_work["spent_usd"] = flows.spent(wiki, schedule_mod.slot(at, chosen["pages_day"], chosen["pages_time"]).replace(tzinfo=None))
        own["pages"] |= at_work
    except runs.RunsError as exc:
        return {"scheduled": False, "problem": str(exc), "paused": False,
                **{kind: {"on": False, "next": None, "why": str(exc), "outside": ""} | (at_work if kind == "pages" else {}) for kind in schedule_mod.KINDS}}
    scheduled = any(run.get("by") != "litwik" for run in o["history"])
    return {"scheduled": scheduled, "next_run": o["next_run"] if scheduled else None, "paused": o["settings"]["runs"]["paused"],
            "every_weeks": o["settings"]["discovery"]["every_weeks"], "last_search": o["settings"]["discovery"]["last_run"],
            "search_due": o["discovery"]["due_today"],
            "latest": {k: o["latest"].get(k) for k in ("started", "ended", "state", "papers_ingested", "stopped_on")} if o["latest"] else None, **own}


# ---------------------------------------------------------------------------------------------- what the page shows
def overview(updates: Updates, name: str, wiki: Wiki, loaded: dict | None = None) -> dict:
    """Everything the app shows of an update (Build, Database, the Wiki page): whether one is running, how far it is, the five lines with the last result of each,
    what needs the person, what waits for an agent, the limits, the papers left out for the person, what is coming in."""
    state = updates.current(name, wiki)
    running = updates.running(name)
    kept = _read(folder(wiki) / "lines.json", {})
    kept = kept if isinstance(kept, dict) else {}
    counted = jobs_mod.numbers(wiki)
    builds = wiki.builds_wiki()
    lines = []
    for line in jobs_mod.LINES:
        if line["id"] == "wiki" and not builds:
            continue
        steps = [s for s in (state or {}).get("steps", []) if s["line"] == line["id"]]
        active = any(s["state"] not in ("skipped", "running") for s in steps)
        last = kept.get(line["id"]) or {}
        lines.append({"id": line["id"], "title": line["title"], "about": line["about"], "state": line_state(steps) if state else "never",
                      "steps": steps, "summary": line_summary(line["id"], state, steps) if state and active else "",
                      "last": {"when": last.get("when", ""), "summary": last.get("summary", "")},
                      "numbers": [{"label": k, "value": v} for k, v in counted[line["id"]]]})
    sched = schedule(wiki, state, updates.jobs, name)
    c = builder.counts(wiki)
    questions = _questions(wiki, "screen")
    return {"wiki": name, "title": wiki.title, "builds_wiki": builds, "has_kb": wiki.db_path.is_file(), "running": running,
            "progress": progress(wiki, state), "cut": {"value": wiki_cut(wiki), "question": questions[0][0] if questions else "", "default": DEFAULT_CUT},
            "history": came_in(wiki),
            "update": ({k: v for k, v in state.items() if k != "steps"} | {"steps": len(state["steps"])}) if state else None,
            "can_resume": bool(state and not running and state["state"] in ("failed", "stopped", "interrupted")),
            "lines": lines, "needs": needs_you(name, wiki, state, loaded), "agent": agent_work(wiki), "spend": spend.state(name),
            "schedule": sched, "held": held(wiki) if builds else [], "coming": coming(wiki) if c.get("included") else None,
            "searches": sum(len(s["queries"]) for s in builder.scope(wiki)["sources"]), "folder": str(folder(wiki))}


def progress(wiki: Wiki, state: dict | None) -> dict:
    """How far the update that is running, or the last one, has come: entries of its chain finished, of how many, in
    all and for each line, and the step in hand. An entry is finished when it did its work or had none to do. An
    update that ended well is whole, also when the chain has gained entries since it ran."""
    chain = chain_of(wiki, state)
    done = {step for _, step in chain} if (state or {}).get("state") == "done" else set((state or {}).get("done", []))
    at = next((s for s in reversed((state or {}).get("steps", [])) if s["state"] == "running"), None)
    rebuild = bool((state or {}).get("rebuild"))
    first = [step for _, step in REBUILD] if rebuild else []  # a rebuild's two steps come first, and are shown as a stretch of their own
    lines = [{"id": "rebuild", "title": "Rebuild", "done": sum(step in done for step in first), "total": len(first)}] if first else []
    for line in jobs_mod.LINES:
        mine = [step for of, step in chain if of == line["id"] and step not in first]
        if mine:
            lines.append({"id": line["id"], "title": line["title"], "done": sum(step in done for step in mine), "total": len(mine)})
    return {"done": sum(step in done for _, step in chain), "total": len(chain), "lines": lines,
            "line": ("rebuild" if at["step"] in first else at["line"]) if at else "", "label": at["label"] if at else "", "rebuild": rebuild}


def came_in(wiki: Wiki, most: int = 50) -> list[dict]:
    """The updates that have ended, newest first, each as one line (when, how it ended, what it moved) that opens to
    what each line of the update did."""
    path = folder(wiki) / "history.jsonl"
    if not path.is_file():
        return []
    titles = {line["id"]: line["title"] for line in jobs_mod.LINES}
    out = []
    for text in reversed(path.read_text(encoding="utf-8").splitlines()):
        try:
            u = json.loads(text)
        except ValueError:
            continue
        if not isinstance(u, dict):
            continue
        before, after = u.get("before") or {}, u.get("after") or u.get("before") or {}
        steps = [s for s in u.get("steps", []) if isinstance(s, dict)]
        did = [{"id": line, "title": titles[line], "summary": line_summary(line, u, [s for s in steps if s.get("line") == line])}
               for line in jobs_mod.LINE_IDS if any(s.get("line") == line and s.get("state") not in ("skipped", "pending") for s in steps)]
        out.append({"id": u.get("id"), "ended": u.get("ended") or u.get("started") or "", "state": u.get("state"),
                    "moved": {k: after.get(k, 0) - before.get(k, 0) for k in ("candidates", "in_scope", "searchable", "pages")},
                    "now": {k: after.get(k, 0) for k in ("candidates", "in_scope", "searchable", "pages")}, "lines": did})
        if len(out) >= most:
            break
    return out


def record(updates: Updates, name: str, wiki: Wiki, line: str) -> dict:
    """The record a line opens to: what came in, what was left out and why."""
    if line not in jobs_mod.LINE_IDS:
        raise UpdateError(f"there is no line '{line}'", 404)
    out: dict = {"line": line}
    c = builder.counts(wiki)
    with _db(wiki) as conn:
        tables = _tables(conn)
        if line == "find":
            d = runs.read(wiki)["settings"]["discovery"]
            out |= {"by_source": c.get("by_source", {}), "candidates": c.get("candidates", 0), "no_abstract": c.get("no_abstract", 0),
                    "last_search": d["last_run"], "every_weeks": d["every_weeks"],
                    "searches": {s["label"]: len(s["queries"]) for s in builder.scope(wiki)["sources"] if s["queries"]}}
        elif line == "screen":
            decision = c.get("by_decision", {})
            rounds = _slow("rounds", wiki, 30, lambda: reread_rounds(wiki)) if _one(conn, "SELECT count(*) FROM screen_rounds") else []
            parked = _one(conn, f"SELECT count(*) FROM candidates WHERE {PARKED}") if "candidates" in tables else 0
            pairs, conflicts = _dedupe_waiting(wiki)
            focus = focus_of(wiki)
            unfocused = _one(conn, f"SELECT count(*) FROM candidates WHERE {UNFOCUSED}") if "candidates" in tables else 0
            out |= {"in_scope": c.get("included", 0), "parked": parked, "excluded_n": decision.get("exclude", 0),
                    # the wiki's focus, and the works the model took in that it parked: they are among `parked`, and not in `near`
                    "focus": {"on": bool(focus), "core": (focus or {}).get("core", ""), "ties": (focus or {}).get("ties", 0), "parked": unfocused, "works": []},
                    "undecided": max(decision.get("undecided", 0) - parked, 0), "merged": c.get("duplicates", 0), "rounds": rounds, "cut": wiki_cut(wiki),
                    "model": decision_model(wiki), "pairs_apart": pairs, "conflicts_apart": conflicts,
                    "out_now": _one(conn, f"SELECT count(*) FROM candidates c WHERE {_out(wiki)}") if "screen_items" in tables else 0,
                    "excluded": [], "included": [], "near": [], "report": str(wiki.root / "discovery" / "candidates.jsonl")}
            if "candidates" in tables:
                cols = "openalex, title, year, reason, score, screened_by, updated"
                out["excluded"] = [dict(r) for r in conn.execute(f"SELECT {cols} FROM candidates WHERE decision = 'exclude' ORDER BY updated DESC LIMIT 40")]
                out["included"] = [dict(r) for r in conn.execute(f"SELECT {cols} FROM candidates WHERE {KEPT} ORDER BY updated DESC, score DESC LIMIT 40")]
                out["near"] = [dict(r) for r in conn.execute(f"SELECT {cols} FROM candidates WHERE {PARKED} AND coalesce(reason, '') NOT LIKE 'out of focus:%' "
                                                             "ORDER BY score DESC LIMIT 40")]
                out["focus"]["works"] = [dict(r) for r in conn.execute(f"SELECT {cols} FROM candidates WHERE {UNFOCUSED} ORDER BY score DESC LIMIT 40")]
        elif line == "search":
            states = dict(conn.execute("SELECT state, count(*) FROM ahead GROUP BY state").fetchall()) if "ahead" in tables else {}
            why = {"no-xml": "PMC's open dataset has no XML for them", "no-pdf": "no open PDF could be had, or it was another paper's",
                   "mismatch": "the PMC record is another article", "no-text": "the file has no body text", "failed": "the download did not come through"}
            out |= {"in_scope": c.get("included", 0), "searchable": c.get("papers", 0), "passages": c.get("passages", 0),
                    "left": [{"state": k, "n": v, "why": why[k]} for k, v in states.items() if k in why and v],
                    "waiting": states.get("fetched", 0),
                    "untried": (_one(conn, f"SELECT count(*) FROM candidates c WHERE {KEPT} AND coalesce(citekey, '') = '' AND coalesce(pmcid, '') = '' "
                                           "AND coalesce(oa_pdf, '') = ''" + (" AND NOT EXISTS (SELECT 1 FROM ahead a WHERE a.openalex = c.openalex)"
                                                                               if "ahead" in tables else "")) if "candidates" in tables else 0)}
        elif line == "wiki":
            out |= {"in_scope": c.get("included", 0), "pages": len(pdfs.papers(wiki)), "held": held(wiki)}
        else:
            out |= {"files": {k: str(p) for k, p in (("candidates", wiki.root / "discovery" / "candidates.jsonl"),) if p.is_file()}}
    out["history"] = history(wiki, line)
    return out


def history(wiki: Wiki, line: str = "", most: int = 12) -> list[dict]:
    """The updates that have ended, newest first; with `line`, what that line did in each."""
    path = folder(wiki) / "history.jsonl"
    if not path.is_file():
        return []
    out = []
    for text in reversed(path.read_text(encoding="utf-8").splitlines()):
        try:
            u = json.loads(text)
        except ValueError:
            continue
        steps = [s for s in u.get("steps", []) if not line or s.get("line") == line]
        if line and not any(s.get("state") not in ("skipped",) for s in steps):
            continue
        out.append({"id": u.get("id"), "started": u.get("started"), "ended": u.get("ended"), "state": u.get("state"),
                    "summary": line_summary(line, u, steps) if line else "", "steps": steps})
        if len(out) >= most:
            break
    return out


def _screen(wiki: Wiki, *argv: str) -> tuple[int, str]:
    """Run `python -m litwik.screen ...` on the wiki and return (exit code, output). Used for what only reads."""
    env = {k: v for k, v in os.environ.items() if k != "LITWIK_WIKI"} | {"LITWIK_WIKI": str(wiki.config_path), "PYTHONIOENCODING": "utf-8"}
    try:
        done = subprocess.run([sys.executable, "-m", "litwik.screen", *argv], capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(wiki.root),
                              timeout=180, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    return done.returncode, done.stdout + done.stderr


def reread_rounds(wiki: Wiki) -> list[dict]:
    """The rounds of an optional re-read, as `litwik.screen status --json` gives them; [] when there was none."""
    code, out = _screen(wiki, "status", "--json")
    return rounds_in(out) if code == 0 else []


def cut_preview(wiki: Wiki) -> dict:
    """What the wiki's cut does, as `litwik.screen accept --dry-run --json` counts it: how many undecided candidates the
    decision model has answered would come in and be parked at the wiki's cut, and how many would come in at each cut
    from 0.1 to 0.9. Nothing is changed and nothing is sent."""
    questions = _questions(wiki, "screen")
    out = {"question": questions[0][0] if questions else "", "cut": wiki_cut(wiki), "default": DEFAULT_CUT, "model": decision_model(wiki), "counted": False}
    if not questions or not wiki.db_path.is_file():
        return out | {"note": "No paper has a probability yet: the first update asks the decision model."}
    code, printed = _screen(wiki, "accept", "--dry-run", "--json")
    found = json_in(printed)
    if code != 0 or not found:
        return out | {"note": f"The count could not be made: {said(printed) or 'the tool said nothing'}"}
    out |= {k: found.get(k) for k in ("in", "parked", "without", "waiting", "at")} | {"cut": found.get("cut", out["cut"]), "counted": True, "note": ""}
    # the works the model took in itself: how many would stay and how many would be parked again at this cut (`rejudge --dry-run`)
    with _db(wiki) as conn:
        mine = _one(conn, f"SELECT count(*) FROM candidates WHERE {MODEL_WORK}")
    if mine:
        code, printed = _screen(wiki, "rejudge", "--dry-run", "--json")
        found = json_in(printed) if code == 0 else None
        if found:
            # "at": how many of them would be parked again at each other cut, once the tool's dry run counts that
            out["taken_in"] = {k: found[k] for k in ("works", "parked", "stay", "unanswered", "at") if k in found}
    return out


def log_of(wiki: Wiki, name: str) -> dict:
    """The output of one step, by its log file's name under <kb dir>/jobs."""
    if not re.fullmatch(r"[\w.-]+\.log", name or ""):
        raise UpdateError("no such log", 404)
    path = wiki.kb_dir / "jobs" / name
    if not path.is_file():
        raise UpdateError("that step's output is no longer on file", 404)
    return {"file": str(path), "log": jobs_mod._tail(path, 24_000)}
