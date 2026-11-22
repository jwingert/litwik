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

from . import builder
from .config import Wiki

OPENALEX = "OpenAlex"
EPMC = "Europe PMC"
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
    {"id": "shortlist-preview", "stage": "verdict", "label": "Preview the shortlist", "argv": ["facets", "shortlist"], "calls": [],
     "about": "How many candidates sit at or above the cut, and what the audit sample below it would be. Changes nothing.",
     "options": {"cut": {"kind": "float", "min": 0.01, "max": 0.99, "label": "In-scope probability cut", "flag": "--cut", "default": 0.2},
                 "backend": {"kind": "choice", "choices": ["", "mock"], "label": "Read the made-up answers of a practice run", "flag": "--backend"}}},
    {"id": "shortlist", "stage": "verdict", "label": "Send the shortlist to the check", "argv": ["facets", "shortlist", "--apply"], "calls": [],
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
    {"id": "tags-cost", "stage": "tags", "label": "Estimate the cost", "argv": ["facets", "dry", "--set", "tags", "--sample", "included"], "calls": [],
     "about": "What asking the tag questions of every included work would send and cost. Sends nothing."},
    {"id": "tags-ask", "stage": "tags", "label": "Ask the tag questions", "argv": ["facets", "ask", "--set", "tags", "--sample", "included"],
     "calls": [JEV], "paid": True, "about": "The decision model answers the tag questions for each included work that lacks an answer.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 1000000, "label": "At most this many papers", "flag": "--limit"},
                 "backend": {"kind": "choice", "choices": ["", "mock"], "label": "Practice run with made-up answers (sends nothing)", "flag": "--backend"}}},
    {"id": "tags", "stage": "tags", "label": "Assign the tags", "argv": ["facets", "tags"], "calls": [],
     "about": "Turns the answers into tags (discovery/facet-tags.jsonl). An ingested paper keeps the tags of its source page."},
    {"id": "build", "stage": "ingest", "label": "Rebuild the knowledge base", "argv": ["build"], "calls": [],
     "about": "Parses every ingested paper again and rebuilds the search index. Run it after papers are added or the embedding model changes."},
    {"id": "report", "stage": "checks", "label": "Write the discovery report", "argv": ["discover", "report"], "calls": [],
     "about": "Counts by status and decision, and the audit record discovery/candidates.jsonl."},
    {"id": "lint", "stage": "checks", "label": "Check the wiki's pages", "argv": ["lint"], "calls": [],
     "about": "Broken links, orphans, missing frontmatter, index coverage, uncited markers."},
    {"id": "eval", "stage": "checks", "label": "Measure retrieval accuracy", "argv": ["eval"], "calls": [],
     "about": "Search accuracy on the wiki's gold set."},
]
STAGES = [
    ("find", "Find candidates", "Each source's queries and the citations of what is already included bring in candidate records."),
    ("prefilter", "Prefilter", "A local score against the scope probes parks what is clearly off topic."),
    ("verdict", "Decision-model verdict", "The decision model gives each undecided candidate an in-scope probability; a cut makes the shortlist."),
    ("check", "LLM check", "An agent screens the shortlist against the scope rules, title and abstract; a second pass decides borderline cases."),
    ("tags", "Tags", "The decision model answers the tag questions for included works; the full text corrects them at ingest."),
    ("ingest", "Ingest", "An agent fetches each included paper, reads it, writes its source page and updates the wiki; then the knowledge base is rebuilt."),
    ("checks", "Checks", "Reports and health checks. They change nothing but their own output files."),
]
AGENT_REQUESTS = {
    "check": "Screen this wiki's pending candidates against the scope rules in config/scope.json, following the screening workflow in CLAUDE.md "
             "and the litwik workflows README. Record every decision with a one-line reason, import the decisions, and give me the digest: "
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
            command = [sys.executable, "-m", "litwik", "--wiki", str(wiki.config_path), *argv]
            env = {k: v for k, v in os.environ.items() if k != "LITWIK_WIKI"} | {"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            with log.open("wb") as out:
                out.write(f"$ litwik --wiki {name} {' '.join(argv)}\n".encode())
                out.flush()
                process = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=str(wiki.root), env=env,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self._jobs[job_id] = {"id": job_id, "wiki": name, "step": step_id, "label": step["label"], "command": f"litwik --wiki {name} {' '.join(argv)}",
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


def pipeline(wiki: Wiki, jobs: Jobs, name: str) -> dict:
    """The stages, how far each has come, and what can be started."""
    c = builder.counts(wiki)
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
        "check": [("pending for the check", status.get("pending", 0)), ("included", c.get("included", 0)), ("excluded", decision.get("exclude", 0)),
                  ("borderline", decision.get("borderline", 0))],
        "tags": [("tag questions", len(tag_questions)), ("tags", len(facets["tag_map"])),
                 ("works with every tag answer", min((facets["questions"][q]["answered"] for q in tag_questions), default=0))],
        "ingest": [("included", c.get("included", 0)), ("with a source page", c.get("ingested", 0)), ("in the knowledge base", c.get("papers", 0)),
                   ("passages", c.get("passages", 0))],
        "checks": [],
    }
    return {
        "has_kb": wiki.db_path.is_file(), "counts": c, "by_source": c.get("by_source", {}),
        "decision_seat": seat, "keys": builder.settings(wiki)["keys"],
        "stages": [{"id": sid, "title": title, "about": about, "numbers": [{"label": k, "value": v} for k, v in numbers[sid]],
                    "steps": [{k: v for k, v in s.items() if k != "argv"} | {"command": "litwik " + " ".join(s["argv"]), "paid": bool(s.get("paid"))}
                              for s in STEPS if s["stage"] == sid],
                    "agent_request": AGENT_REQUESTS.get(sid, "")} for sid, title, about in STAGES],
        "running": jobs.running(name), "recent": jobs.listing(name)}
