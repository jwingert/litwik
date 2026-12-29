"""The Build setup as tools for the chat agent.

What shapes a wiki is plain files the Build screens edit: what is in scope, where candidates are searched for, the
questions a decision model answers and the tags they assign, and the statements and questions that check the
search. These tools hand the same to the app's agent. It reads the setup, tries a search against its source, and
fills the setup in.

  setup_status      what the wiki holds so far and what is still to do, in order
  read_scope        the topic, the person's own brief, the rules, each source's searches
  read_questions    the decision model's questions, the sets, the tags and the cuts
  try_search        what one search finds in one source: the count and the first titles; nothing is taken or saved
  save_scope        (a change) topic, brief, rules, searches, limits
  save_questions    (a change) questions, sets, tags, cuts
  save_checks       (a change) the statements and gold questions that check the search
  start_summary     what the wiki will hold, for the person: in and out in plain words, example titles on each side,
                    and at most three open choices, each with its default

Two ways of working. A new wiki is drafted in one run (the start page): the agent saves each part without asking,
since nothing is built yet and every version is kept, and ends with start_summary; the person reads one page and
presses Start. Once a wiki has candidates, a change is put to the person first, in words (`describe`). Either way a
change goes through builder.py, which checks it and keeps the version it replaces. Nothing here starts a pipeline
step, sends a paper anywhere or touches a key.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable

from . import builder
from .config import Wiki

READS = ("setup_status", "read_scope", "read_questions", "try_search")
WRITES = ("save_scope", "save_questions", "save_checks")
FREES = ("start_summary",)  # written without asking: it describes the setup for the person and changes nothing that is built
PAPER_TOKENS = 450  # a title and abstract as the decision model reads them, on average
TRIED_KEPT = 400  # tried searches remembered, the latest
SHOWN = 2400  # characters of one long text (the rules) shown in a request to allow a change
GUIDE = {
    "rules": "One text in the form 'IN SCOPE: ... OUT OF SCOPE: ...'. Say which subjects, which kinds of study and which kinds of paper, "
             "and name the borderline cases with the side each falls on. Screeners apply it to a title and abstract.",
    "searches": "Several narrow searches per source do better than one broad one: a core term for the field AND one facet of the topic "
                "each, in that source's own syntax. Try each one: the first titles should be on topic, and a search that brings "
                "tens of thousands is too loose. OpenAlex is the reference index; PubMed or Europe PMC suit biomedicine; arXiv suits "
                "physics, computing and quantitative fields.",
    "questions": "A yes/no question ('noul') asks one fact a title and abstract can show, with what counts as yes and what as no. A "
                 "'choice' question has named options of which exactly one applies. Word each so that a reader who knows nothing of "
                 "this wiki would answer it the same way.",
    "tags": "A tag is group/name in lowercase (species/mouse, method/fmri, topic/sleep). Each is assigned from a yes/no question, or "
            "from one option of a choice question ('question=option'). Keep the vocabulary small: tags are what the Library and the "
            "search filter by.",
    "checks": "Only once papers are indexed. 'covered' statements are claims this corpus supports (check each with search_papers), "
              "'not_covered' are claims from the same field it does not: about ten each set the cutoff for 'nothing close in the "
              "corpus'. A gold question names its paper and a distinctive string of the passage that answers it, from the body or a "
              "legend and not the abstract.",
    "start": "start_summary ends a first setup. In and out: two to eight short sentences each, in words a newcomer to the field "
             "understands, saying the same as the rules. Examples: titles copied exactly from try_search results, three to eight "
             "the rules take in and two to eight they leave out (a title a broader search returns and the rules exclude). "
             "Questions: at most three, only choices that would change which papers come in and that the person's words do "
             "not settle; each with two to four options and, as its default, the one already built into the rules.",
}


def _lines(items: list[str], most: int = 30) -> str:
    shown = items[:most]
    return "\n".join(shown + ([f"... and {len(items) - most} more"] if len(items) > most else []))


def _unwrap(text: str) -> str:
    """Text a model wrote with lines wrapped at some width, with each sentence back on one line: an indented line
    that carries on the one before is joined to it. Bullets, blank lines and unindented lines stay as they are."""
    return re.sub(r"[ \t]*\n[ \t]+(?![-*\u2022\d])", " ", str(text)).strip()


def _cut(text: str, most: int = SHOWN) -> str:
    text = str(text)
    return text if len(text) <= most else text[:most].rstrip() + f" ... ({len(text) - most} more characters)"


class BuildTools:
    """One wiki's setup, read and changed the way the Build screens do it."""

    def __init__(self, wiki: Wiki):
        self.wiki = wiki
        self.reads: dict[str, Callable[..., Any]] = {name: getattr(self, name) for name in READS}
        self.writes: dict[str, Callable[..., Any]] = {name: getattr(self, name) for name in WRITES}
        self.frees: dict[str, Callable[..., Any]] = {name: getattr(self, name) for name in FREES}

    # ------------------------------------------------------------------------------------------ reading
    def _checks(self) -> dict:
        """The calibration statements and gold questions on file (either file may be missing or empty)."""
        covered, not_covered, gold = [], [], []
        if "calibration" in self.wiki.files and self.wiki.file("calibration").is_file():
            data, _ = builder._read_json(self.wiki.file("calibration"))
            covered, not_covered = list(data.get("covered", [])), list(data.get("not_covered", []))
        if "gold" in self.wiki.files and self.wiki.file("gold").is_file():
            for line in self.wiki.file("gold").read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        gold.append(json.loads(line))
                    except ValueError:
                        continue
        return {"covered": covered, "not_covered": not_covered, "gold": gold}

    def setup_status(self) -> dict:
        """THE WIKI'S SETUP. Where this wiki's setup stands: its topic and the person's own brief (goal and coverage,
        in their words), how much each part holds (scope rules, each source's searches, the decision
        model's questions, tags, the checks of the search), how far the pipeline has come (candidates found, works
        in scope, papers searchable, pages written), and `to_do`: what is still missing, in the order to do it.
        Best for: starting to help someone set a wiki up, and saying what comes next. `guide` says what a good
        version of each part looks like. Read this first, then read_scope or read_questions for the part in hand."""
        from . import jobs

        wiki = self.wiki
        scope, facets, counts, checks = builder.scope(wiki), builder.facets(wiki), builder.counts(wiki), self._checks()
        searches = {s["id"]: len(s["queries"]) for s in scope["sources"] if s["queries"]}
        screen = [q for q in facets["sets"].get("screen", []) if q in facets["questions"]]
        tag_questions = sorted({source.partition("=")[0] for sources in facets["tag_map"].values() for source in sources})
        builds_wiki = wiki.builds_wiki()
        pages = sum(1 for _ in (wiki.root / "wiki" / "sources").glob("*.md")) if (wiki.root / "wiki" / "sources").is_dir() else 0
        status, decision = counts.get("by_status", {}), counts.get("by_decision", {})
        keys = {k["id"]: bool(k["present"] or k["in_environment"]) for k in jobs.needed_keys(wiki)}
        to_do: list[str] = []
        first_draft = scope["rules"].strip() == builder.first_rules(scope["topic"], scope["brief"]).strip() or len(scope["rules"]) < 300
        if not scope["topic"]:
            to_do.append("The wiki has no topic sentence: screeners are told it before the rules (save_scope topic).")
        if first_draft:
            to_do.append("The scope rules are still a first draft from the topic sentence. Make them specific: what is in, what is out, "
                         "and the borderline cases, each decided by what serves the person's stated goal (save_scope rules).")
        if not searches:
            to_do.append("No source has a search yet, so nothing can be found. Draft searches in each source's syntax, try each with "
                         "try_search, and save the ones that bring a workable, on-topic set (save_scope queries).")
        if screen and any(facets["questions"][q]["answered"] == 0 for q in screen) and first_draft:
            to_do.append("The in-scope question is worded from the rules and follows them while it is untouched: settle the rules first.")
        if not facets["tag_map"]:
            to_do.append("No tags are defined. Propose a small vocabulary (for example species/, method/, topic/ groups) and the questions "
                         "whose answers assign each tag (save_questions).")
        if not keys.get("openalex", True):
            to_do.append("No OpenAlex key is on file: a search then stops at its first 200 hits. The person pastes a free key in under "
                         "Build, Setup; you never handle keys.")
        if any(not have for slot, have in keys.items() if slot != "openalex"):
            to_do.append("The decision model has no key or connection yet (Agents, then Build, Models): the verdict and tag steps "
                         "cannot run until it has. The person sets that up.")
        if searches and not first_draft and not counts.get("candidates") and not self._start():
            to_do.append("No start summary yet. When the rules, the searches and the tags are saved, call start_summary: the person "
                         "then sees on one page what the wiki will hold, and starts the build there.")
        if searches and not counts.get("candidates"):
            to_do.append("No candidates have been found yet. The person starts the build on the wiki's Build page.")
        elif counts.get("candidates") and not counts.get("included"):
            to_do.append("Candidates are in and none is decided yet: the screening comes next (Build).")
        elif counts.get("included") and not counts.get("papers"):
            to_do.append("Works are in scope and none is searchable yet: a library update (Manage, Run now) fetches and indexes "
                         "their full text.")
        if counts.get("papers"):
            if len(checks["covered"]) < 5 or len(checks["not_covered"]) < 5:
                to_do.append("The search has papers and too few calibration statements to set its cutoff for 'nothing close in the "
                             "corpus': about ten the corpus covers and ten it does not (save_checks).")
            if len(checks["gold"]) < 10:
                to_do.append(f"Gold questions: {len(checks['gold'])}. Retrieval accuracy is measured on them; twenty or more, each "
                             "answered in a paper's body or a legend, give a usable score (save_checks).")
        return {
            "wiki": {"name": wiki.name, "title": wiki.title, "folder": str(wiki.root),
                     "builds": "search and wiki pages" if builds_wiki else "search only (no pages are written)"},
            "topic": scope["topic"], "brief": scope["brief"],
            "holds": {"rules_characters": len(scope["rules"]), "rules_are_first_draft": first_draft,
                      "searches_by_source": searches, "start_summary": bool(self._start()), "questions": len(facets["questions"]), "in_scope_question": screen,
                      "questions_that_assign_tags": len(tag_questions), "tags": len(facets["tag_map"]),
                      "tag_groups": facets["groups"], "calibration_covered": len(checks["covered"]),
                      "calibration_not_covered": len(checks["not_covered"]), "gold_questions": len(checks["gold"])},
            "pipeline": {"candidates": counts.get("candidates", 0), "not_yet_screened": status.get("harvested", 0),
                         "parked": status.get("parked", 0), "pending_for_the_check": status.get("pending", 0),
                         "in_scope": counts.get("included", 0), "excluded": decision.get("exclude", 0),
                         "searchable_papers": counts.get("papers", 0), "passages": counts.get("passages", 0),
                         **({"source_pages": pages} if builds_wiki else {})},
            "to_do": to_do or ["Nothing is missing from the setup. Changes from here are refinements."],
            "guide": GUIDE,
            "note": "The build is started by the person. You read and fill in the setup.",
        }

    def read_scope(self) -> dict:
        """THE WIKI'S SETUP. The scope as it is saved: the topic sentence, the person's brief, the scope rules
        screeners apply, and for each literature source its searches by name, the most hits a search takes, and
        the query syntax that source reads. Best for: drafting or revising rules and searches. A source with no
        searches is not used."""
        scope = builder.scope(self.wiki)
        recent = dict(sorted(scope["changelog"].items())[-2:])
        return {"topic": scope["topic"], "brief": scope["brief"], "rules": scope["rules"],
                "sources": [{"id": s["id"], "label": s["label"], "syntax": s["syntax"], "note": s["note"], "searches": s["queries"],
                             **({"limit": scope["limits"][s["id"]]} if s["id"] in scope["limits"] else {})} for s in scope["sources"]],
                "recent_changes": recent}

    def read_questions(self, names: list[str] | None = None) -> dict:
        """THE WIKI'S SETUP. The questions a decision model answers about each candidate's title and abstract. Without
        `names`: every question's name, kind (noul = yes/no with a probability, choice = one of named options), the
        start of its wording, how many papers have an answer to that wording, the sets it is asked in, and the
        tags assigned from it; plus the sets, the tag map and the cuts. With `names`: those questions in full. Best
        for: proposing tags and the questions behind them, and checking the in-scope question against the rules.
        An answered question that is reworded is asked again, which costs: say so before rewording one."""
        facets = builder.facets(self.wiki)
        questions, sets, tag_map = facets["questions"], facets["sets"], facets["tag_map"]
        if names:
            missing = [n for n in names if n not in questions]
            return {"questions": {n: questions[n] for n in names if n in questions}, **({"not_found": missing} if missing else {})}
        assigns: dict[str, list[str]] = {}
        for tag, sources in tag_map.items():
            for source in sources:
                assigns.setdefault(source.partition("=")[0], []).append(tag)
        index = [{"name": n, "kind": q["type"], "asks": _cut(q["instructions"], 140), "answered": q["answered"],
                  **({"options": list(q["criteria"])} if q["type"] == "choice" else {}),
                  "sets": [s for s, members in sets.items() if n in members], "tags": sorted(assigns.get(n, []))}
                 for n, q in questions.items()]
        return {"version": facets["version"], "questions": index, "sets": {s: len(m) for s, m in sets.items()},
                "set_notes": {"screen": "the in-scope verdict asked of every candidate", "tags": "asked of works in scope, to assign tags",
                              "facets": "single facts used to check the verdict", "scope": "the verdict and the facts together"},
                "tag_map": tag_map, "cuts": facets["thresholds"]}

    def try_search(self, source: str, query: str) -> dict:
        """THE WIKI'S SETUP. Ask one literature source what a search would find, before it is saved: the number of
        hits, how many a run would take under the limit, the first five titles with year and journal, and (PubMed)
        how the source read the query. `source` is one of openalex, pubmed, europepmc, crossref, arxiv, biorxiv;
        `query` is in that source's own syntax, which read_scope gives. Nothing is taken or saved, and only the
        query is sent. Best for: tuning a search until its first titles are on topic and its count is workable. What
        a try found is remembered: the start page counts the records of the saved searches from it, and the
        example titles of start_summary are checked against it."""
        try:
            found = builder.try_search(self.wiki, str(source).strip().lower(), query)
        except builder.BuilderError as exc:
            return {"error": str(exc)}
        tried = self._tried()
        tried.pop(f"{found['source']}\n{found['query']}", None)  # tried again: it moves to the end
        tried[f"{found['source']}\n{found['query']}"] = {"total": found["total"], "would_take": found["would_take"],
                                                         "titles": [str(i.get("title", "")) for i in found["items"]],
                                                         "at": time.strftime("%Y-%m-%d %H:%M")}
        self.wiki.kb_dir.mkdir(parents=True, exist_ok=True)
        builder._write_json(self._tried_file(), dict(list(tried.items())[-TRIED_KEPT:]), 1)
        return found

    # ------------------------------------------------------------------------------------------ the start page
    def _tried_file(self) -> Path:
        return self.wiki.kb_dir / "tried.json"

    def _tried(self) -> dict:
        """The searches tried so far, by source and query: what each found (count, what a run would take, first titles)."""
        try:
            return json.loads(self._tried_file().read_text(encoding="utf-8")) if self._tried_file().is_file() else {}
        except ValueError:
            return {}

    def _start_file(self) -> Path:
        return self.wiki.file("scope").parent / "start.json"

    def _start(self) -> dict:
        """The start summary on file, or {}."""
        try:
            return json.loads(self._start_file().read_text(encoding="utf-8")) if self._start_file().is_file() else {}
        except ValueError:
            return {}

    def _summary(self, in_scope, out_of_scope, examples_in, examples_out, questions) -> dict:
        """A start summary, checked: what start_summary would write. BuilderError says what is wrong with it."""
        scope = builder.scope(self.wiki)
        if not any(s["queries"] for s in scope["sources"]) or scope["rules"].strip() == builder.first_rules(scope["topic"], scope["brief"]).strip():
            raise builder.BuilderError("save the scope rules and the searches first: the summary describes what is saved")
        norm = lambda text: " ".join(str(text).lower().split()).rstrip(".")  # noqa: E731
        sides = {}
        for side, given in (("in_scope", in_scope), ("out_of_scope", out_of_scope)):
            lines = [" ".join(str(x).split()) for x in given or [] if str(x).strip()]
            if not 2 <= len(lines) <= 8 or any(len(x) > 240 for x in lines):
                raise builder.BuilderError(f"{side}: two to eight short sentences in plain words (under 240 characters each)")
            sides[side] = lines
        seen = {norm(t): t for found in self._tried().values() for t in found.get("titles", []) if str(t).strip()}
        if not seen:
            raise builder.BuilderError("no search has been tried yet: try the searches first, the examples are titles they return")
        for side, given, low in (("examples_in", examples_in, 3), ("examples_out", examples_out, 2)):
            titles = [str(x) for x in given or [] if str(x).strip()]
            unknown = [t for t in titles if norm(t) not in seen]
            if unknown:
                raise builder.BuilderError(f"{side}: '{_cut(unknown[0], 90)}' is not a title a tried search returned; copy titles exactly "
                                           "from try_search results (try a broader search to see titles the rules leave out)")
            if not low <= len(titles) <= 8:
                raise builder.BuilderError(f"{side}: {low} to 8 titles, copied from try_search results")
            sides[side] = [seen[norm(t)] for t in titles]
        if {norm(t) for t in sides["examples_in"]} & {norm(t) for t in sides["examples_out"]}:
            raise builder.BuilderError("a title cannot be an example on both sides")
        asked = []
        for q in questions or []:
            q = dict(q)
            text, options = " ".join(str(q.get("question", "")).split()), [" ".join(str(o).split()) for o in q.get("options") or [] if str(o).strip()]
            default = " ".join(str(q.get("default", "")).split())
            if len(text) < 10 or not 2 <= len(options) <= 4 or len(set(options)) != len(options) or default not in options or any(len(o) > 160 for o in options):
                raise builder.BuilderError('a question is {"question": ..., "options": two to four short answers, "default": the one of them '
                                           'the saved rules already follow}')
            asked.append({"question": text, "options": options, "default": default,
                          **({"why": _cut(" ".join(str(q["why"]).split()), 240)} if str(q.get("why", "")).strip() else {})})
        if len(asked) > 3:
            raise builder.BuilderError("at most three questions: keep the choices that would change the corpus most, and decide the rest")
        return {**sides, "questions": asked}

    def start_summary(self, in_scope: list[str], out_of_scope: list[str], examples_in: list[str], examples_out: list[str],
                      questions: list[dict] | None = None) -> dict:
        """THE WIKI'S SETUP: THE START PAGE. The last step of a first setup, after the rules, the searches and the tags
        are saved: what the wiki will hold, for the person to read on one page before the build starts. `in_scope`
        and `out_of_scope`: two to eight short sentences each, in plain words a newcomer understands, saying what
        the rules say. `examples_in` and `examples_out`: titles copied exactly from try_search results (three to
        eight the rules take in; two to eight they leave out, which a broader search will show you). `questions`:
        at most three open choices that would change which papers come in and that the person's own words do not
        settle, each {"question": ..., "options": two to four short answers, "default": the one the saved rules
        already follow, "why": a line on what hangs on it}; leave it out when nothing is open. Nothing is asked of
        the person before this, and nothing after: they accept the defaults or pick other answers, and press
        Start. Calling it again replaces the summary."""
        try:
            summary = self._summary(in_scope, out_of_scope, examples_in, examples_out, questions)
        except builder.BuilderError as exc:
            return {"error": str(exc)}
        kept = {k: v for k, v in self._start().items() if k == "started"}
        builder._write_json(self._start_file(), {"made": time.strftime("%Y-%m-%d %H:%M"), **summary, **kept}, 1)
        return {"saved": True, "questions": len(summary["questions"]),
                "next": "The build begins when this run ends (the person pressed Build). Ask nothing further; say in two sentences what you set up."}

    def start_state(self) -> dict:
        """What the start page shows: the summary, the searches with the records they would bring, the tags, what
        the first screening would cost at the decision model beside what the month's limit has left, whether that
        model can be asked yet, and whether the build has begun."""
        from . import spend, updates

        wiki = self.wiki
        scope, facets, counts, summary, tried = builder.scope(wiki), builder.facets(wiki), builder.counts(wiki), self._start(), self._tried()
        saved = [(s["id"], s["label"], query) for s in scope["sources"] for query in s["queries"].values()]
        counted = [tried[f"{sid}\n{query}"]["would_take"] for sid, _, query in saved
                   if isinstance(tried.get(f"{sid}\n{query}", {}).get("would_take"), int)]
        records = sum(counted)
        screen = [facets["questions"][q] for q in facets["sets"].get("screen", []) if q in facets["questions"]]
        asked = sum(len(json.dumps({k: q[k] for k in ("instructions", "criteria")})) // 4 for q in screen)
        seat = wiki.seat("decision")
        provider = seat.get("provider") or "typesafe"
        tokens = records * (PAPER_TOKENS + asked)
        rate, month = spend.decision_rate(wiki), spend.state(wiki.name)
        usd = rate.usd(tokens)
        can_ask, why_not = updates.decision_ready(wiki)
        first_draft = scope["rules"].strip() == builder.first_rules(scope["topic"], scope["brief"]).strip()
        drafted = bool(saved) and not first_draft
        return {"wiki": {"name": wiki.name, "title": wiki.title, "builds_wiki": wiki.builds_wiki()},
                "topic": scope["topic"], "brief": scope["brief"],
                "summary": {k: v for k, v in summary.items() if k != "started"} if summary.get("in_scope") else None,
                "searches": {"count": len(saved), "sources": list(dict.fromkeys(label for _, label, _ in saved)), "counted": len(counted),
                             "records": records},
                "tags": len(facets["tag_map"]), "tag_groups": facets["groups"],
                # the first screening: the decision model reads each record's title and abstract with the in-scope question
                # usd is None when the model's price is not known; free: nothing is billed (a model on this computer)
                "cost": {"records": records, "tokens": tokens, "provider": provider, "model": seat.get("model", ""),
                         "usd": None if usd is None else round(usd, 2), "free": rate.free, "basis": rate.basis},
                # the month's limit for everything billed by use (spend.py): an update does what fits and says what is left
                "limit": {"monthly_usd": month["monthly_limit_usd"], "spent_usd": month["spent_usd"], "left_usd": month["left_usd"],
                          "fits": usd is None or usd <= month["left_usd"]},
                "decision": {"ready": can_ask, "why": why_not},
                "drafted": drafted, "ready": drafted and bool(summary.get("in_scope")),
                "started": bool(counts.get("candidates")) or bool(summary.get("started")), "candidates": counts.get("candidates", 0)}

    def mark_started(self) -> None:
        """Note that the person pressed Start: the page then shows the build, not the draft."""
        builder._write_json(self._start_file(), self._start() | {"started": time.strftime("%Y-%m-%d %H:%M")}, 1)

    # ------------------------------------------------------------------------------------------ changing
    def _scope_change(self, topic, brief, rules, queries, limits) -> tuple[dict, list[str]]:
        """What a save_scope call comes to: the data builder.save_scope takes, and the change in words."""
        scope = builder.scope(self.wiki)
        data: dict = {}
        said: list[str] = []
        if topic is not None and " ".join(str(topic).split()).rstrip(".") != scope["topic"]:
            data["topic"] = str(topic)
            said.append(f"Topic: {' '.join(str(topic).split())}")
        if brief is not None and " ".join(str(brief).split()) != scope["brief"]:
            data["brief"] = str(brief)
            said.append(f"Goal and coverage: {_cut(' '.join(str(brief).split()), 600)}")
        if rules is not None and _unwrap(rules) != scope["rules"]:
            data["rules"] = _unwrap(rules)
            said.append(f"Scope rules, rewritten ({len(scope['rules']):,} to {len(data['rules']):,} characters):\n{_cut(data['rules'])}")
        current = {s["id"]: dict(s["queries"]) for s in scope["sources"]}
        if queries:
            merged: dict[str, dict] = {}
            lines = []
            for source, changes in dict(queries).items():
                source = str(source).strip().lower()
                if source not in current:
                    raise builder.BuilderError(f"there is no source '{source}' (sources: {', '.join(current)})")
                now = dict(current[source])
                for name, query in dict(changes or {}).items():
                    name, text = str(name).strip(), " ".join(str(query or "").split())
                    if not text:
                        if name in now:
                            lines.append(f"- {source} / {name}: {now.pop(name)}")
                    elif now.get(name) != text:
                        lines.append(f"{'~' if name in now else '+'} {source} / {name}: {text}")
                        now[name] = text
                if now != current[source]:
                    merged[source] = now
            if merged:
                data["queries"] = merged
                said.append("Searches (+ new, ~ changed, - removed):\n" + _lines(lines, 500))  # every one: they are what is allowed
        if limits:
            now = dict(scope["limits"])
            for source, n in dict(limits).items():
                if n in (None, "", 0):
                    now.pop(str(source), None)
                else:
                    now[str(source)] = n
            if now != scope["limits"]:
                data["limits"] = now
                said.append("Most hits a search takes: " + ", ".join(f"{s} {n}" for s, n in now.items()))
        return data, said

    def save_scope(self, topic: str | None = None, brief: str | None = None, rules: str | None = None,
                   queries: dict | None = None, limits: dict | None = None, note: str = "") -> dict:
        """THE WIKI'S SETUP: A CHANGE, put to the person to allow. Fill in or revise the scope. Give only what changes:
        `topic` (one sentence), `brief` (the person's own account of goal and coverage; change it only on their
        word), `rules` (the whole rules text, 'IN SCOPE: ... OUT OF SCOPE: ...', each point on one line), `queries` ({source: {name: query}}: each named search is added or replaced, one given
        as null is removed, the others stay; a name is lowercase letters, digits and hyphens), `limits` ({source:
        most hits per search}), and `note` (a line on what changed and why, kept in the file's change log). Show
        the person what you propose before calling this, and try a search with try_search before saving it. The
        file it replaces is kept. The in-scope question follows the rules while nobody has reworded or answered
        it."""
        try:
            data, said = self._scope_change(topic, brief, rules, queries, limits)
            if not data:
                return {"saved": False, "note": "Nothing differs from what is saved."}
            before = builder.facets(self.wiki)["version"]
            builder.save_scope(self.wiki, data, note)
            reworded = builder.facets(self.wiki)["version"] != before
        except builder.BuilderError as exc:
            return {"error": str(exc)}
        return {"saved": True, "changed": sorted(data), "status": self.setup_status()["holds"],
                **({"also": "The in-scope question was worded again from the new rules."} if reworded else {})}

    def _questions_change(self, questions, sets, tags, cuts) -> tuple[dict, list[str]]:
        """What a save_questions call comes to: the data builder.save_facets takes, and the change in words."""
        facets = builder.facets(self.wiki)
        have = {n: {"type": q["type"], "instructions": q["instructions"], "criteria": dict(q["criteria"])} for n, q in facets["questions"].items()}
        now_q, now_sets = dict(have), {s: list(m) for s, m in facets["sets"].items()}
        now_tags, now_cuts = {t: list(v) for t, v in facets["tag_map"].items()}, dict(facets["thresholds"])
        said: list[str] = []
        lost = 0
        for name, q in dict(questions or {}).items():
            name = str(name).strip()
            if q is None:
                if name in now_q:
                    lost += facets["questions"][name]["answered"]
                    now_q.pop(name)
                    now_sets = {s: [m for m in members if m != name] for s, members in now_sets.items()}
                    now_tags = {t: kept for t, v in now_tags.items() if (kept := [x for x in v if x.partition("=")[0] != name])}
                    now_cuts.pop(name, None)
                    said.append(f"- question {name} (with the tags and cuts that rest on it)")
                continue
            clean = builder._check_question(name, dict(q))
            if have.get(name) == clean:
                continue
            if name in have:
                lost += facets["questions"][name]["answered"]
            options = "; ".join(f"{k}: {_cut(v, 160)}" for k, v in clean["criteria"].items())
            said.append(f"{'~' if name in have else '+'} question {name} ({'yes/no' if clean['type'] == 'noul' else 'choice'}): "
                        f"{_cut(clean['instructions'], 400)}\n    {options}")
            now_q[name] = clean
        for tag, sources in dict(tags or {}).items():
            tag = str(tag).strip()
            if not sources:
                if now_tags.pop(tag, None) is not None:
                    said.append(f"- tag {tag}")
                continue
            new = [str(s).strip() for s in sources]
            if now_tags.get(tag) != new:
                said.append(f"{'~' if tag in now_tags else '+'} tag {tag}, from {', '.join(new)}")
                now_tags[tag] = new
        for set_name, members in dict(sets or {}).items():
            new = [str(m) for m in members or []]
            if now_sets.get(str(set_name)) != new:
                said.append(f"Set '{set_name}': {len(now_sets.get(str(set_name), []))} to {len(new)} questions")
                now_sets[str(set_name)] = new
        # a question a tag is assigned from is asked with the tag questions
        asked = now_sets.setdefault("tags", [])
        for source in sorted({x.partition("=")[0] for v in now_tags.values() for x in v}):
            if source in now_q and source not in asked:
                asked.append(source)
        for name, cut in dict(cuts or {}).items():
            if cut in (None, ""):
                if now_cuts.pop(str(name), None) is not None:
                    said.append(f"- cut for {name}")
            elif now_cuts.get(str(name)) != cut:
                said.append(f"Cut for {name}: {cut}")
                now_cuts[str(name)] = cut
        data: dict = {}
        if now_q != have:
            data["questions"] = now_q
        if now_sets != facets["sets"]:
            data["sets"] = now_sets
        if now_tags != facets["tag_map"]:
            data["tag_map"] = now_tags
        if now_cuts != facets["thresholds"]:
            data["thresholds"] = now_cuts
        if lost:
            said.append(f"Stored answers that stop being used (the question is asked again, which the decision model bills): {lost:,}")
        return data, said

    def save_questions(self, questions: dict | None = None, tags: dict | None = None, sets: dict | None = None,
                       cuts: dict | None = None, note: str = "") -> dict:
        """THE WIKI'S SETUP: A CHANGE, put to the person to allow. Add or revise the decision model's questions and the
        tags they assign. Give only what changes: `questions` ({name: {"type": "noul" or "choice", "instructions":
        the question as asked, "criteria": {"true": what counts as yes, "false": what counts as no} or, for a
        choice, {option: its description, ...}}}; a question given as null is removed with the tags that rest on
        it; question and option names are lowercase letters, digits and underscores, as in non_mammalian), `tags` ({"group/name": ["question"] for a yes/no question or
        ["question=option"] for one option of a choice}; null removes a tag), `sets` ({set: [question names]},
        replacing that set; a question a tag is assigned from joins the 'tags' set on its own), `cuts` ({question:
        probability from which its tag is assigned}), and `note` (what changed and why). Answers are stored per
        wording: rewording or removing a question that already has answers means asking it again, so read
        read_questions first and say what it would cost. The version of the file it replaces is kept."""
        try:
            data, said = self._questions_change(questions, sets, tags, cuts)
            if not data:
                return {"saved": False, "note": "Nothing differs from what is saved."}
            saved = builder.save_facets(self.wiki, data, note)
        except builder.BuilderError as exc:
            return {"error": str(exc)}
        return {"saved": True, "changed": sorted(data), "version": saved["version"], "questions": len(saved["questions"]),
                "tags": len(saved["tag_map"]), "asked_with_the_tags": saved["sets"].get("tags", [])}

    def _passages(self, citekey: str) -> list[tuple[str, str]] | None:
        """(kind, text) of one indexed paper's passages that are searched; None when the paper is not indexed."""
        if not self.wiki.db_path.is_file():
            return None
        conn = sqlite3.connect(f"file:{self.wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=10)
        try:
            rows = conn.execute(f"SELECT kind, text FROM passages WHERE citekey = ? AND {self.wiki.searched()}", (citekey,)).fetchall()
        except sqlite3.Error:
            return None
        finally:
            conn.close()
        return rows or None

    def _checks_change(self, covered, not_covered, gold, remove) -> tuple[dict, list[str]]:
        """What a save_checks call comes to: the lists as they would be saved, and the change in words."""
        have = self._checks()
        norm = lambda text: re.sub(r"\s+", " ", str(text).replace("−", "-").replace("–", "-")).strip().lower()  # noqa: E731
        drop = {norm(x) for x in remove or []}
        new = {"covered": [s for s in have["covered"] if norm(s) not in drop], "not_covered": [s for s in have["not_covered"] if norm(s) not in drop],
               "gold": [g for g in have["gold"] if norm(g.get("q", "")) not in drop]}
        said = [f"- {x}" for x in remove or [] if any(norm(x) == norm(y) for y in have["covered"] + have["not_covered"] + [g.get("q", "") for g in have["gold"]])]
        for kind, given in (("covered", covered), ("not_covered", not_covered)):
            for statement in given or []:
                text = " ".join(str(statement).split())
                if len(text) < 15:
                    raise builder.BuilderError(f"a calibration statement is a whole sentence: '{text}'")
                if norm(text) not in {norm(s) for s in new[kind]}:
                    new[kind].append(text)
                    said.append(f"+ {'covered' if kind == 'covered' else 'not covered'}: {text}")
        for item in gold or []:
            q, citekey = " ".join(str(dict(item).get("q", "")).split()), str(dict(item).get("citekey", "")).strip()
            must = dict(item).get("must")
            musts = [str(m) for m in ([must] if isinstance(must, str) else must or []) if str(m).strip()]
            if len(q) < 15 or not citekey or not musts:
                raise builder.BuilderError('a gold question is {"q": the question, "citekey": its paper, "must": a distinctive string of the passage that answers it}')
            passages = self._passages(citekey)
            if passages is None:
                raise builder.BuilderError(f"'{citekey}' is not a paper of this wiki's search index, so its gold question cannot be checked")
            found = [kind for kind, text in passages if any(norm(m) in norm(text) for m in musts)]
            if not found:
                raise builder.BuilderError(f"gold question on {citekey}: no passage of the paper contains {musts[0]!r}; copy the string from the passage itself")
            if all(kind == "abstract" for kind in found):
                raise builder.BuilderError(f"gold question on {citekey}: {musts[0]!r} is only in the abstract; ask about the body or a legend")
            if len(found) > 3 * len(musts):
                raise builder.BuilderError(f"gold question on {citekey}: {musts[0]!r} is in {len(found)} passages; choose a more distinctive string")
            if norm(q) not in {norm(g.get("q", "")) for g in new["gold"]}:
                extra = {k: str(v) for k, v in dict(item).items() if k in ("set", "kind") and str(v).strip()}
                new["gold"].append({"q": q, "citekey": citekey, "must": musts[0] if len(musts) == 1 else musts, **extra})
                said.append(f"+ gold question on {citekey}: {q} (answer holds: {musts[0]})")
        return (new if new != have else {}), said

    def save_checks(self, covered: list[str] | None = None, not_covered: list[str] | None = None, gold: list[dict] | None = None,
                    remove: list[str] | None = None, note: str = "") -> dict:
        """THE WIKI'S SETUP: A CHANGE, put to the person to allow. Add to what checks the search, once papers are
        indexed. `covered`: statements this corpus supports, each a sentence you have confirmed with search_papers.
        `not_covered`: statements from the same field that it does not cover. About ten of each set the cutoff
        below which the writer's Check says nothing in the corpus is close (the next library update then sets the
        cutoff; Run now on Manage starts one). `gold`: questions that measure retrieval, each {"q": a question that says which
        study it means, "citekey": its paper, "must": a short distinctive string copied from the passage that
        answers it, optional "kind": results, methods or legend}; the answer must be in the body or a figure legend,
        not the abstract, and the string is checked against the paper's passages before it is saved. `remove`: the
        exact statements or questions to take out. What is on file stays unless removed."""
        try:
            have = self._checks()
            new, said = self._checks_change(covered, not_covered, gold, remove)
            if not new:
                return {"saved": False, "note": "Nothing differs from what is saved."}
            if (have["covered"], have["not_covered"]) != (new["covered"], new["not_covered"]):
                path = self.wiki.file("calibration")
                data, indent = builder._read_json(path)
                self._keep(path)
                builder._write_json(path, data | {"covered": new["covered"], "not_covered": new["not_covered"]}, indent)
            if have["gold"] != new["gold"]:
                self._keep(self.wiki.file("gold"))
                builder._write(self.wiki.file("gold"), "".join(json.dumps(g, ensure_ascii=False) + "\n" for g in new["gold"]))
        except builder.BuilderError as exc:
            return {"error": str(exc)}
        return {"saved": True, "calibration_covered": len(new["covered"]), "calibration_not_covered": len(new["not_covered"]),
                "gold_questions": len(new["gold"]),
                "next": "The next library update (Manage, Run now) sets the cutoff and measures retrieval accuracy."}

    @staticmethod
    def _keep(path) -> None:
        """Keep the file a save replaces, in history/ beside it."""
        import shutil

        if path.is_file() and path.stat().st_size:
            (path.parent / "history").mkdir(exist_ok=True)
            shutil.copyfile(path, path.parent / "history" / f"{path.stem}-{builder.stamp()}{path.suffix}")

    # ------------------------------------------------------------------------------------------ for the person asked to allow it
    def problem(self, name: str, arguments: dict) -> str:
        """Why a change would be refused as it stands, or "" when it would go through. It runs every check a save
        runs and writes nothing, so that a change that cannot be saved goes back to the agent with the reason
        and is never put to the person."""
        a = dict(arguments or {})
        try:
            if name == "save_scope":
                data, _ = self._scope_change(a.get("topic"), a.get("brief"), a.get("rules"), a.get("queries"), a.get("limits"))
                builder.save_scope(self.wiki, data, check_only=True)
            elif name == "save_questions":
                data, _ = self._questions_change(a.get("questions"), a.get("sets"), a.get("tags"), a.get("cuts"))
                builder.save_facets(self.wiki, data, check_only=True)
            elif name == "save_checks":
                self._checks_change(a.get("covered"), a.get("not_covered"), a.get("gold"), a.get("remove"))
            elif name == "start_summary":
                self._summary(a.get("in_scope"), a.get("out_of_scope"), a.get("examples_in"), a.get("examples_out"), a.get("questions"))
        except builder.BuilderError as exc:
            return str(exc)
        except (TypeError, ValueError, AttributeError) as exc:
            return f"its arguments could not be read ({type(exc).__name__}: {exc})"
        return ""

    def describe(self, name: str, arguments: dict) -> tuple[str, str]:
        """What a change would do, in words, for the person asked to allow it: (title, description)."""
        a = dict(arguments or {})
        try:
            if name == "save_scope":
                _, said = self._scope_change(a.get("topic"), a.get("brief"), a.get("rules"), a.get("queries"), a.get("limits"))
                title = "Change this wiki's scope and searches"
            elif name == "save_questions":
                _, said = self._questions_change(a.get("questions"), a.get("sets"), a.get("tags"), a.get("cuts"))
                title = "Change this wiki's questions and tags"
            elif name == "save_checks":
                _, said = self._checks_change(a.get("covered"), a.get("not_covered"), a.get("gold"), a.get("remove"))
                title = "Change what checks this wiki's search"
            else:
                return "", ""
        except builder.BuilderError as exc:
            return f"A change to this wiki's setup ({name})", f"It would be refused as it stands: {exc}"
        except (TypeError, ValueError, AttributeError) as exc:
            return f"A change to this wiki's setup ({name})", f"Its arguments could not be read ({type(exc).__name__}); it would be refused."
        why = " ".join(str(a.get("note", "")).split())
        body = "\n\n".join(said) if said else "Nothing would change: it matches what is saved."
        return title, body + (f"\n\nWhy: {why}" if why else "")
