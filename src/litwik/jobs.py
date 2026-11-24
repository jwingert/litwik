"""Pipeline steps started from the app.

A step is one litwik tool run as its own process on one wiki, exactly as from a terminal: `litwik --wiki <wiki>
discover query`. The app can only start the steps listed here, with the few options each one declares. A step's
output goes to a log file under <kb dir>/jobs/, which the app shows while it runs. One step runs per wiki at a
time, because they all write the same database.

`pipeline(wiki)` is what the Build screen's Pipeline tab shows: the stages from finding candidates to checks, the
numbers that say how far each has come, the steps that can be started, and, for a stage an agent does (the LLM
check of the shortlist, ingest), the request to put to the chat agent.

Steps marked `paid` send bibliographic data to a service that bills for it. Nothing here starts one on its own.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from . import builder, pdfs
from .config import Wiki

OPENALEX = "OpenAlex"
EPMC = "Europe PMC"
CROSSREF = "Crossref"
JEV = "the decision model's provider"
# id, stage, label, what it does, the tool's arguments, outside services it calls, whether it is billed, its options
STEPS: list[dict] = [
    {"id": "seed", "stage": "find", "label": "Add what the wiki already holds", "argv": ["discover", "seed"], "calls": [OPENALEX],
     "about": "Papers with a source page, and DOIs in the reading queue, become candidates marked as included."},
    {"id": "query", "stage": "find", "label": "Run the sources' queries", "argv": ["discover", "query"], "calls": ["each source with queries", OPENALEX],
     "about": "Every query of every source in the scope file. New records are added; known ones only note where they were found again.",
     "options": {"source": {"kind": "choice", "choices": ["", *builder.SOURCES], "label": "Only this source", "flag": "--source"}}},
    {"id": "links", "stage": "find", "label": "Follow citations of included papers", "argv": ["snowball", "links"], "calls": [EPMC],
     "about": "Reference lists and citing works of included papers not yet expanded, as citation links."},
    {"id": "fetch", "stage": "find", "label": "Fetch the linked works", "argv": ["snowball", "fetch"], "calls": [EPMC, OPENALEX],
     "about": "Records and abstracts for linked works that are not candidates yet."},
    {"id": "abstracts", "stage": "find", "label": "Fill in missing abstracts", "argv": ["discover", "abstracts"], "calls": [EPMC],
     "about": "Abstracts OpenAlex lacks, from Europe PMC."},
    {"id": "authors", "stage": "find", "label": "Fill in missing authors", "argv": ["discover", "authors"], "calls": [EPMC, OPENALEX],
     "about": "Every author of each work in scope, so that the Library and the chat find a work by any of them. New records bring "
              "their authors with them; this fills in the ones found earlier: from the papers read in full, from Europe PMC, and "
              "from OpenAlex for the few left. Names are kept as each source spells them."},
    {"id": "prefilter", "stage": "prefilter", "label": "Score against the scope probes", "argv": ["discover", "prefilter"], "calls": [],
     "about": "The local embedding model scores each new abstract against the probes. Low scorers are parked, apart from a small audit sample."},
    {"id": "screen-cost", "stage": "verdict", "label": "Estimate the cost", "argv": ["facets", "dry", "--set", "screen", "--sample", "pool"], "calls": [],
     "about": "What asking the in-scope question of every undecided candidate would send and cost. Sends nothing."},
    {"id": "screen", "stage": "verdict", "label": "Ask the in-scope question", "argv": ["facets", "ask", "--set", "screen", "--sample", "pool"],
     "calls": [JEV], "paid": True,
     "about": "The decision model answers the in-scope question for each undecided candidate that lacks an answer. Titles, abstracts, journal "
              "names and publication types are sent.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 1000000, "label": "At most this many papers", "flag": "--limit"},
                 "backend": {"kind": "choice", "choices": ["", "mock"], "label": "Practice run with made-up answers (sends nothing)", "flag": "--backend"}}},
    {"id": "rank", "stage": "calibrate", "label": "Rank the undecided candidates", "argv": ["snowball", "rank"], "calls": [],
     "about": "A small classifier, trained on every include and exclude decision so far (abstract embedding plus citation links to included "
              "papers), ranks the undecided candidates. Those above its cut stay pending; the rest are parked, apart from a 2% audit sample. "
              "It needs at least ten papers decided each way.",
     "options": {"recall": {"kind": "float", "min": 0.5, "max": 0.999, "label": "Share of known in-scope papers the cut must keep", "flag": "--recall",
                            "default": 0.95}}},
    {"id": "calib-sample", "stage": "calibrate", "label": "Draw the calibration sample", "argv": ["snowball", "sample"], "calls": [],
     "about": "A random sample of the undecided candidates, drawn within ten rank strata, written as batch files (calib-NNN.jsonl under batches/ in "
              "the knowledge-base folder) for two independent screeners. A stratum smaller than the number asked for is taken whole. Rank first.",
     "options": {"per_stratum": {"kind": "int", "min": 5, "max": 5000, "label": "Candidates per stratum", "flag": "--per-stratum", "default": 100}}},
    {"id": "calib-merge", "stage": "calibrate", "label": "Combine the two screenings", "argv": ["snowball", "merge"], "calls": [],
     "about": "Where the two screeners agree, that is the decision; where they disagree or say borderline, the candidate goes into a batch for "
              "an adjudicator (calibx-NNN.jsonl). Prints how well the screeners agree (kappa)."},
    {"id": "calib-report", "stage": "calibrate", "label": "Estimate what the pool holds", "argv": ["snowball", "calib"], "calls": [],
     "about": "After the decisions are imported: the in-scope rate in each stratum, the estimated number of in-scope papers among the undecided "
              "candidates, and what each screener missed. Writes discovery/calib-report.md."},
    {"id": "screen-labeled", "stage": "calibrate", "label": "Ask the in-scope question of decided papers",
     "argv": ["facets", "ask", "--set", "screen", "--sample", "labeled"], "calls": [JEV], "paid": True,
     "about": "The decision model answers the in-scope question for the papers that already have a decision and lack an answer, so that its "
              "verdicts can be compared with the decisions.",
     "options": {"backend": {"kind": "choice", "choices": ["", "mock"], "label": "Practice run with made-up answers (sends nothing)", "flag": "--backend"}}},
    {"id": "model-test", "stage": "calibrate", "label": "Test the decision model against the decisions", "argv": ["facets", "eval"], "calls": [],
     "about": "How well the verdict ranks in-scope papers above the rest (AUC), and what share of the pool must be screened to keep 90, 95 or "
              "98% of them, estimated on the calibration sample. Writes discovery/facets-eval-<version>.md. It needs 200 decided papers with "
              "answers, 100 of them from the calibration sample."},
    {"id": "shortlist-preview", "stage": "check", "label": "Preview the shortlist", "argv": ["facets", "shortlist"], "calls": [],
     "about": "How many candidates sit at or above the cut, and what the audit sample below it would be. Changes nothing.",
     "options": {"cut": {"kind": "float", "min": 0.01, "max": 0.99, "label": "In-scope probability cut", "flag": "--cut", "default": 0.2},
                 "backend": {"kind": "choice", "choices": ["", "mock"], "label": "Read the made-up answers of a practice run", "flag": "--backend"}}},
    {"id": "shortlist", "stage": "check", "label": "Send the shortlist to the check", "argv": ["facets", "shortlist", "--apply"], "calls": [],
     "about": "Candidates at or above the cut, plus a 2% audit sample below it, become pending for the LLM check; the rest are parked.",
     "options": {"cut": {"kind": "float", "min": 0.01, "max": 0.99, "label": "In-scope probability cut", "flag": "--cut", "default": 0.2}}},
    {"id": "batches", "stage": "check", "label": "Write the screening batches", "argv": ["discover", "batches"], "calls": [],
     "about": "Pending candidates as batch files for the screening agents, in the knowledge-base folder under batches/."},
    {"id": "import", "stage": "check", "label": "Import the screening decisions", "argv": ["discover", "import"], "calls": [],
     "about": "Reads every decisions file the screening agents wrote (the knowledge-base folder, under decisions/) into the candidates table. "
              "Safe to run again."},
    {"id": "embed", "stage": "check", "label": "Make the included works comparable", "argv": ["discover", "embed"], "calls": [],
     "about": "Stores an embedding of title and abstract for each included work that lacks one. The library's similar-works lists and its "
              "ranking by a description read these."},
    {"id": "dedupe-links", "stage": "duplicates", "label": "Look up published versions of preprints", "argv": ["dedupe", "links"],
     "calls": [EPMC, CROSSREF, OPENALEX],
     "about": "For each included preprint, the publishers' own links to its published article, and records OpenAlex has merged."},
    {"id": "dedupe-cost", "stage": "duplicates", "label": "Estimate the cost", "argv": ["dedupe", "score", "--dry-run"], "calls": [],
     "about": "How many pairs of records look like one work (close abstracts, matching titles, linked records) and what asking the decision "
              "model about them would cost. Sends nothing."},
    {"id": "dedupe-score", "stage": "duplicates", "label": "Ask whether each pair is one work", "argv": ["dedupe", "score"], "calls": [JEV], "paid": True,
     "about": "The decision model gives each candidate pair a probability of being one work. Titles, abstracts, first authors, journals, years, "
              "publication types and DOIs of both records are sent. Answers are kept, so a later run asks only new pairs."},
    {"id": "dedupe-plan", "stage": "duplicates", "label": "Group the records", "argv": ["dedupe", "plan"], "calls": [],
     "about": "Certain links (a publisher's link, a shared DOI or PMID) are applied by rule. Uncertain pairs, and works whose records got "
              "different decisions, are written as batches for checkers (under dedupe/ in the knowledge-base folder). Run it again after "
              "the checkers' verdicts arrive."},
    {"id": "dedupe-preview", "stage": "duplicates", "label": "Preview the merge", "argv": ["dedupe", "apply", "--dry-run"], "calls": [OPENALEX],
     "about": "What applying the groups would do: which record each work keeps and which become duplicates of it. Changes nothing."},
    {"id": "dedupe-apply", "stage": "duplicates", "label": "Merge the duplicate records", "argv": ["dedupe", "apply"], "calls": [OPENALEX],
     "about": "Keeps the version of record of each work and marks its other records as duplicates of it (they stay in the table). Adds a "
              "published version that is missing, gives each work one decision, and writes discovery/dedupe-report.md."},
    {"id": "tags-cost", "stage": "tags", "label": "Estimate the cost", "argv": ["facets", "dry", "--set", "tags", "--sample", "included"], "calls": [],
     "about": "What asking the tag questions of every included work would send and cost. Sends nothing."},
    {"id": "tags-ask", "stage": "tags", "label": "Ask the tag questions", "argv": ["facets", "ask", "--set", "tags", "--sample", "included"],
     "calls": [JEV], "paid": True, "about": "The decision model answers the tag questions for each included work that lacks an answer.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 1000000, "label": "At most this many papers", "flag": "--limit"},
                 "backend": {"kind": "choice", "choices": ["", "mock"], "label": "Practice run with made-up answers (sends nothing)", "flag": "--backend"}}},
    {"id": "tags", "stage": "tags", "label": "Assign the tags", "argv": ["facets", "tags"], "calls": [],
     "about": "Turns the answers into tags (discovery/facet-tags.jsonl). An ingested paper keeps the tags of its source page."},
    {"id": "ahead-plan", "stage": "index", "label": "See what could be fetched ahead of the wiki", "argv": ["ahead", "plan"], "calls": [],
     "about": "The works in scope whose full text PMC gives as XML and that have no source page: how many, which come first (the most "
              "cited for their age), and why the others are left. Fetches nothing."},
    {"id": "ahead-fetch", "stage": "index", "label": "Fetch full text ahead of the wiki", "argv": ["ahead", "fetch"], "calls": ["PMC (AWS)"],
     "about": "Each work's JATS XML from PMC's open dataset, into the full-text store beside the database (outside the wiki's folder), "
              "under a citekey reserved for the work. No figure images, no PDFs. A file is kept only when its own XML names this work.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 100000, "label": "At most this many works", "flag": "--limit"}}},
    {"id": "ahead-pdf", "stage": "index", "label": "Fetch open PDFs where there is no XML", "argv": ["ahead", "fetch", "--pdf"],
     "calls": ["the sites that hold the open PDFs"],
     "about": "For the works PMC gives no XML for: the open-access PDF their record names, asked for once. Only a PDF that names the "
              "work's DOI, or shows its title, is kept; a site that answers a program with a web page or a refusal is left alone. A PDF "
              "you downloaded yourself is added with litwik ahead add.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 100000, "label": "At most this many works", "flag": "--limit"}}},
    {"id": "ahead-index", "stage": "index", "label": "Index what was fetched", "argv": ["ahead", "index"], "calls": [],
     "about": "Takes in the PDFs the browser extension handed over, then parses the fetched papers (XML, or a PDF read with Poppler) into "
              "passages and figure legends and puts them in the search, with embeddings: about 100 "
              "passages a paper, on this computer's graphics card. They can then be searched and quoted; the wiki's pages still "
              "cite only papers that have a source page.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 100000, "label": "At most this many papers", "flag": "--limit"}}},
    {"id": "ahead-tidy", "stage": "index", "label": "Take out what no longer belongs", "argv": ["ahead", "tidy"], "calls": [],
     "about": "Drops a paper indexed ahead whose work has left scope, or that the wiki has since read and indexed from its own files."},
    {"id": "build", "stage": "index", "label": "Rebuild the knowledge base", "argv": ["build"], "calls": [],
     "about": "Parses every paper with a source page again and rebuilds the search index: passages, figure legends, embeddings. Run it "
              "after papers are added or the embedding model changes. Papers indexed ahead of the wiki are left as they are."},
    {"id": "cutoff", "stage": "index", "label": "Set the cutoff for \"nothing close in the corpus\"", "argv": ["calibrate"], "calls": [],
     "about": "The writer's Check and the agents' draft check say a sentence is not covered when no passage scores above a cutoff. This "
              "sets it from the wiki's calibration statements (config/calibration.json: statements the corpus covers, and ones from the "
              "same field it does not) and the gold questions. Run it after the corpus has grown: the more papers, the closer the "
              "closest passage to a statement they do not cover. Loads the search models."},
    {"id": "status", "stage": "index", "label": "Write each work's status to the database", "argv": ["status", "sync"], "calls": [],
     "about": "Where every work stands (in scope, full text on disk, searchable, in the wiki), as the table work_status. The app reads "
              "the status live; this is for queries, agents and the other tools."},
    {"id": "wikiindex", "stage": "ingest", "label": "Index the wiki's pages for search", "module": "litwik.wikiindex", "argv": [], "calls": [],
     "about": "Puts every page under wiki/ into the search, section by section, beside the papers' passages. Only pages that changed are "
              "done again. The chat's \"The wiki\" choice and searches of both layers read this.",
     "options": {"embed": {"kind": "choice", "choices": ["", "no"], "label": "Embeddings, or full text only (no model is loaded)", "flag": "--embed"}}},
    {"id": "report", "stage": "checks", "layer": "scope", "label": "Write the discovery report", "argv": ["discover", "report"], "calls": [],
     "about": "Scope: counts by status and decision, and the audit record discovery/candidates.jsonl."},
    {"id": "eval", "stage": "checks", "layer": "search", "label": "Measure retrieval accuracy", "argv": ["eval"], "calls": [],
     "about": "Search: how often the right passage is found for the questions of the wiki's gold set."},
    {"id": "lint", "stage": "checks", "layer": "wiki", "label": "Check the wiki's pages", "argv": ["lint"], "calls": [],
     "about": "Wiki: broken links, orphans, missing frontmatter, index coverage, uncited markers."},
]
# What a wiki's knowledge is built of. Each stage below belongs to one layer; a search-only wiki leaves the wiki layer
# out. (status.py reads where every work stands among them.)
LAYERS = [
    {"id": "scope", "title": "Scope", "shows": "the Library",
     "about": "Which works belong. Candidates are found, screened against the scope rules, freed of duplicates and tagged. Every work "
              "in scope is listed with its title, abstract and tags, read or not.",
     "cost": "Low. Lookups at the literature sources, a decision model reading titles and abstracts, and an agent checking the shortlist."},
    {"id": "search", "title": "Search", "shows": "Search, the reader, the citation tools, the chat's \"The papers\"",
     "about": "The papers' own words. The full text is fetched, split into passages and figure legends, and indexed with embeddings. "
              "A question is answered with the passages found for it, quoted with their IDs.",
     "cost": "No model spend. It uses this computer's graphics card, and disk space for the full text."},
    {"id": "wiki", "title": "Wiki", "shows": "Wiki pages, the chat's \"The wiki\"",
     "about": "Conclusions worked out ahead of time. An agent reads each paper in full once, extracts its findings and checks them against "
              "the text, writes its source page, and builds topic pages that set the papers side by side.",
     "cost": "The highest. An agent reads every paper (a few dollars each on a metered model), and the pages need upkeep as papers are added."},
]
STAGE_LAYER = {"find": "scope", "prefilter": "scope", "verdict": "scope", "calibrate": "scope", "check": "scope", "duplicates": "scope",
               "tags": "scope", "index": "search", "ingest": "wiki", "checks": ""}
STAGES = [
    ("find", "Find candidates", "Each source's queries and the citations of what is already included bring in candidate records."),
    ("prefilter", "Prefilter", "A local score against the scope probes parks what is clearly off topic."),
    ("verdict", "Decision-model verdict", "The decision model gives each undecided candidate an in-scope probability."),
    ("calibrate", "Calibration", "A sample of the undecided candidates, screened twice and independently, says how many in-scope papers the pool "
                                 "holds and how well the decision model finds them. Do it before trusting a cut on the verdict; a small pool can "
                                 "be screened whole this way."),
    ("check", "Shortlist and LLM check", "A cut on the verdict makes the shortlist. An agent screens it against the scope rules, title and "
                                         "abstract; a second pass decides borderline cases."),
    ("duplicates", "Duplicates", "A work can enter as a preprint and as its published article, or be indexed twice. Its records are grouped so "
                                 "that each work is ingested once, from its version of record."),
    ("tags", "Tags", "The decision model answers the tag questions for included works; the full text corrects them at ingest."),
    ("index", "Index", "Full text is parsed into passages and figure legends and indexed for search. A paper of the wiki is indexed from "
                       "its files under raw/ once it has a source page. Any other work in scope can be fetched and indexed ahead of "
                       "the wiki, from PMC's open XML: that is how a search-only wiki is filled."),
    ("ingest", "Ingest", "An agent fetches each included paper, reads it, writes its source page and updates the wiki's topic pages."),
    ("checks", "Checks", "Reports and health checks. They change nothing but their own output files."),
]
AGENT_REQUESTS = {
    "calibrate": "Screen this wiki's calibration batches (calib-NNN.jsonl under batches/ in the knowledge-base folder) twice and independently "
                 "with the dual-screen workflow from the litwik workflows README (give it the scope file's topic as its `topic`). Then run "
                 "`litwik snowball merge`, settle the conflict batches it writes (calibx-NNN.jsonl) with the adjudicate workflow, and run "
                 "`litwik discover import` and `litwik snowball calib`. Tell me how well the two screeners agreed, how many in-scope papers "
                 "the pool is estimated to hold, and which kinds of paper were hard to decide.",
    "duplicates": "Check this wiki's uncertain duplicate pairs (pairs-NNN.jsonl and conflicts-NNN.jsonl under dedupe/ in the knowledge-base "
                  "folder) with the dedupe-verify workflow from the litwik workflows README: two blind checkers per pair, and an adjudicator "
                  "for works whose records got different decisions. Then run `litwik dedupe plan` again and `litwik dedupe apply`, and tell "
                  "me which records were merged and anything left for me to decide.",
    "check": "Screen this wiki's pending candidates against the scope rules in config/scope.json, following the screening workflow in CLAUDE.md "
             "and the litwik workflows README (give the workflow the scope file's topic as its `topic`). Record every decision with a "
             "one-line reason, import the decisions, and give me the digest: "
             "what was included, what was excluded and why, and anything borderline.",
    "ingest": "Ingest the included works that have no source page yet, following the Ingest workflow in CLAUDE.md: fetch the files, read the "
              "full text and figures, check the screening decision and the tags against it, write the source page and integrate it. Start with "
              "five papers and give me the digest before going on.",
}


class JobError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _arguments(step: dict, options: dict) -> list[str]:
    """The step's arguments with the options the caller gave, each checked against what the step declares."""
    argv = list(step["argv"])
    declared = step.get("options", {})
    for name in options:
        if name not in declared:
            raise JobError(f"the step '{step['id']}' has no option '{name}'")
    for name, spec in declared.items():
        value = options.get(name, spec.get("default", ""))
        if value in ("", None):
            continue
        if spec["kind"] == "choice":
            if str(value) not in spec["choices"]:
                raise JobError(f"{spec['label']}: choose one of {', '.join(c for c in spec['choices'] if c)}")
            argv += [spec["flag"], str(value)]
        else:
            try:
                number = int(value) if spec["kind"] == "int" else float(value)
            except (TypeError, ValueError):
                raise JobError(f"{spec['label']}: give a number")
            if not spec["min"] <= number <= spec["max"]:
                raise JobError(f"{spec['label']}: between {spec['min']} and {spec['max']}")
            argv += [spec["flag"], str(number)]
    return argv


def _tail(path: Path, most: int = 16000) -> str:
    """The end of a log, with each line as a terminal would leave it (a progress bar keeps only its last state)."""
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - most))
            raw = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    lines = [line.rsplit("\r", 1)[-1] for line in raw.replace("\r\n", "\n").split("\n")]
    return "\n".join(lines[1:] if size > most else lines).strip()


class Jobs:
    """The steps started in this run of the service: running ones, and the latest finished ones."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}

    def _state(self, job: dict, log: bool = False) -> dict:
        code = job["process"].poll()
        if code is not None and not job.get("ended"):
            job["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
            builder.forget_counts(job["db"])  # the numbers on screen are read again now that the step has written
        out = {k: job[k] for k in ("id", "wiki", "step", "label", "command", "started")} | {
            "ended": job.get("ended", ""), "running": code is None, "ok": code == 0 if code is not None else None, "returncode": code,
            "stopped": job.get("stopped", False)}
        if log:
            out["log"] = _tail(job["log"])
        return out

    def running(self, wiki: str) -> dict | None:
        with self._lock:
            return next((self._state(j) for j in self._jobs.values() if j["wiki"] == wiki and j["process"].poll() is None), None)

    def listing(self, wiki: str) -> list[dict]:
        with self._lock:
            return [self._state(j) for j in sorted(self._jobs.values(), key=lambda j: j["started"], reverse=True) if j["wiki"] == wiki][:20]

    def get(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise JobError("no such job (jobs are forgotten when the service restarts; their logs stay in the kb folder)", 404)
            return self._state(self._jobs[job_id], log=True)

    def start(self, name: str, wiki: Wiki, step_id: str, options: dict | None = None) -> dict:
        step = next((s for s in STEPS if s["id"] == step_id), None)
        if step is None:
            raise JobError(f"there is no step '{step_id}'", 404)
        argv = _arguments(step, options or {})
        with self._lock:
            if any(j["wiki"] == name and j["process"].poll() is None for j in self._jobs.values()):
                raise JobError("a step is already running on this wiki; they write the same database, so one runs at a time", 409)
            job_id = uuid.uuid4().hex[:12]
            folder = wiki.kb_dir / "jobs"
            folder.mkdir(parents=True, exist_ok=True)
            log = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{step_id}-{job_id}.log"
            env = {k: v for k, v in os.environ.items() if k != "LITWIK_WIKI"} | {"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            if step.get("module"):  # a tool run as its own module, on the wiki the environment names
                command, shown = [sys.executable, "-m", step["module"], *argv], f"python -m {step['module']} {' '.join(argv)}".strip()
                env |= {"LITWIK_WIKI": str(wiki.config_path)}
            else:
                command, shown = [sys.executable, "-m", "litwik", "--wiki", str(wiki.config_path), *argv], f"litwik --wiki {name} {' '.join(argv)}"
            with log.open("wb") as out:
                out.write(f"$ {shown}\n".encode())
                out.flush()
                process = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=str(wiki.root), env=env,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self._jobs[job_id] = {"id": job_id, "wiki": name, "step": step_id, "label": step["label"], "command": shown,
                                  "started": time.strftime("%Y-%m-%d %H:%M:%S"), "process": process, "log": log, "db": str(wiki.db_path)}
            for old in sorted(self._jobs.values(), key=lambda j: j["started"])[:-40]:  # keep the last 40
                if old["process"].poll() is not None:
                    self._jobs.pop(old["id"], None)
            return self._state(self._jobs[job_id])

    def stop(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("no such job", 404)
            if job["process"].poll() is None:
                job["stopped"] = True
                job["process"].terminate()
        time.sleep(0.3)
        return self.get(job_id)

    def stop_all(self) -> None:
        with self._lock:
            for job in self._jobs.values():
                if job["process"].poll() is None:
                    job["process"].terminate()


def needed_keys(wiki: Wiki) -> list[dict]:
    """The keys this wiki's pipeline needs: the literature index's, and the one of whatever fills the decision seat (a
    model on this computer needs none)."""
    seat = wiki.seat("decision")
    slots = {k["id"]: k for k in builder.key_slots(wiki)}
    want = ["openalex", "typesafe" if (seat.get("provider") or "typesafe") == "typesafe" else f"agent:{seat.get('agent')}"]
    return [slots[k] for k in want if k in slots]


def pipeline(wiki: Wiki, jobs: Jobs, name: str) -> dict:
    """The stages, how far each has come, and what can be started."""
    c = builder.counts(wiki)
    pages = len(pdfs.papers(wiki))  # the source pages themselves: the candidates table can be behind (status.py)
    ahead = builder.one_count(wiki, "SELECT count(*) FROM papers WHERE coalesce(source_page, '') = ''")  # indexed ahead of the wiki
    status, decision = c.get("by_status", {}), c.get("by_decision", {})
    facets = builder.facets(wiki)
    screen = [q for q in facets["sets"].get("screen", []) if q in facets["questions"]]
    tag_questions = [q for q in facets["sets"].get("tags", []) if q in facets["questions"]]
    seat = wiki.seat("decision")
    numbers = {
        "find": [("candidates", c.get("candidates", 0)), ("without an abstract", c.get("no_abstract", 0)), ("citation links", c.get("citation_edges", 0))],
        "prefilter": [("not scored yet", status.get("harvested", 0)), ("parked", status.get("parked", 0)), ("pending", status.get("pending", 0))],
        "verdict": [("with a verdict", min((facets["questions"][q]["answered"] for q in screen), default=0)),
                    ("undecided", decision.get("undecided", 0))],
        "calibrate": [("in the sample", c.get("calib", 0)), ("screened twice", c.get("calib_twice", 0)), ("of those decided", c.get("calib_decided", 0))],
        "duplicates": [("records merged into another", c.get("duplicates", 0)), ("included works", c.get("included", 0))],
        "check": [("pending for the check", status.get("pending", 0)), ("included", c.get("included", 0)), ("excluded", decision.get("exclude", 0)),
                  ("borderline", decision.get("borderline", 0))],
        "tags": [("tag questions", len(tag_questions)), ("tags", len(facets["tag_map"])),
                 ("works with every tag answer", min((facets["questions"][q]["answered"] for q in tag_questions), default=0))],
        "index": [("included", c.get("included", 0)), ("searchable papers", c.get("papers", 0)), ("of them ahead of the wiki", ahead),
                  ("passages", c.get("passages", 0))],
        "ingest": [("included", c.get("included", 0)), ("with a source page", pages)],
        "checks": [],
    }
    builds_wiki = wiki.builds_wiki()
    covered = {"scope": [("works in scope", c.get("included", 0))],
               "search": [("searchable papers", c.get("papers", 0)), ("passages", c.get("passages", 0))],
               "wiki": [("source pages", pages)]}
    return {
        "has_kb": wiki.db_path.is_file(), "counts": c, "by_source": c.get("by_source", {}),
        "decision_seat": seat, "keys": needed_keys(wiki),
        # the layers this wiki builds; a search-only wiki has the wiki layer off, and its stages and steps are left out
        # (wiki_chosen False: wiki.toml does not say, and it was read from the folder)
        "builds_wiki": builds_wiki, "wiki_chosen": isinstance(wiki.layers.get("wiki"), bool),
        "layers": [layer | {"on": layer["id"] != "wiki" or builds_wiki, "numbers": [{"label": k, "value": v} for k, v in covered[layer["id"]]]}
                   for layer in LAYERS],
        "stages": [{"id": sid, "title": title, "about": about, "layer": STAGE_LAYER[sid], "numbers": [{"label": k, "value": v} for k, v in numbers[sid]],
                    "steps": [{k: v for k, v in s.items() if k not in ("argv", "module")}
                              | {"command": (f"python -m {s['module']} " if s.get("module") else "litwik ") + " ".join(s["argv"]), "paid": bool(s.get("paid"))}
                              for s in STEPS if s["stage"] == sid and (builds_wiki or s.get("layer") != "wiki")],
                    "agent_request": AGENT_REQUESTS.get(sid, "")} for sid, title, about in STAGES
                   if builds_wiki or STAGE_LAYER[sid] != "wiki"],
        "running": jobs.running(name), "recent": jobs.listing(name)}
