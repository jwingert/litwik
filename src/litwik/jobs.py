"""The steps the app can start, one at a time, and how each is run.

A step is one litwik tool run as its own process on one wiki, exactly as from a terminal: `litwik --wiki <wiki>
discover query`. The app can only start the steps listed here, with the few options each one declares. A step's
output goes to a log file under <kb dir>/jobs/, which the app shows while it runs. One step runs per wiki at a
time, because they all write the same database.

The steps belong to the five lines of an update (updates.py): find new papers, screen them, make them searchable,
read them into the wiki, check the result. An update runs the ones that are due, in a fixed order, without asking.
`pipeline(wiki)` lists every step under its line. The app no longer shows that list (its Advanced tab went with the
lean layout, 2026-11-25): a single step is started from a terminal, or through the jobs route.

Two kinds of step are not started on a click alone, from the app or by a program that calls the route:
  paid   it sends bibliographic data to a service that bills for it (and is held to the month's limit, spend.py)
  asks   it rewrites a lot: the step says what, and wants a yes
An update gives that yes itself for the steps of its chain. A full `litwik build` and `litwik snowball rank` are
never part of it.

Not here any more (2026-11-24): the prefilter against scope probes, and the calibration sample. The decision model
is asked about every undecided candidate anyway, and its word settles the screening (`litwik.screen accept`).
Their commands still run from a terminal: `litwik discover prefilter`, `litwik snowball sample | merge | calib`,
`litwik facets eval`.
"""

from __future__ import annotations

import json
import os
import sqlite3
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
PRACTICE = {"kind": "choice", "choices": ["", "mock"], "label": "Practice run with made-up answers (sends nothing)", "flag": "--backend"}
# id, line, group (a sub-heading under the line), label, what it does, the tool's arguments, outside services it calls,
# whether it is billed, what it rewrites when it asks first, its options
STEPS: list[dict] = [
    # ------------------------------------------------------------------------------------------ find new papers
    {"id": "seed", "line": "find", "label": "Add what the wiki already holds", "argv": ["discover", "seed"], "calls": [OPENALEX],
     "about": "Papers with a source page, and DOIs in the reading queue, become candidates marked as included."},
    {"id": "query", "line": "find", "label": "Run the sources' searches", "argv": ["discover", "query"], "calls": ["each source with searches", OPENALEX],
     "about": "Every search of every source in the scope file. New records are added; known ones only note where they were found again.",
     "options": {"source": {"kind": "choice", "choices": ["", *builder.SOURCES], "label": "Only this source", "flag": "--source"}}},
    {"id": "links", "line": "find", "label": "Follow citations of included papers", "argv": ["snowball", "links"], "calls": [EPMC],
     "about": "Reference lists and citing works of included papers not yet expanded, as citation links."},
    {"id": "fetch", "line": "find", "label": "Fetch the linked works", "argv": ["snowball", "fetch"], "calls": [EPMC, OPENALEX],
     "about": "Records and abstracts for linked works that are not candidates yet."},
    {"id": "abstracts", "line": "find", "label": "Fill in missing abstracts", "argv": ["discover", "abstracts"], "calls": [EPMC],
     "about": "Abstracts OpenAlex lacks, from Europe PMC."},
    {"id": "authors", "line": "find", "label": "Fill in missing authors", "argv": ["discover", "authors"], "calls": [EPMC, OPENALEX],
     "about": "Every author of each work in scope, so that the Library and the chat find a work by any of them. New records bring "
              "their authors with them; this fills in the ones found earlier: from the papers read in full, from Europe PMC, and "
              "from OpenAlex for the few left. Names are kept as each source spells them."},
    # ------------------------------------------------------------------------------------------ screen them
    {"id": "screen-cost", "line": "screen", "group": "The decision model's verdict", "label": "Estimate the cost",
     "argv": ["facets", "dry", "--set", "screen", "--sample", "pool"], "calls": [],
     "about": "What asking the in-scope question of every undecided candidate would send and cost, and how much of it the month's limit has "
              "room for. Sends nothing."},
    {"id": "screen", "line": "screen", "group": "The decision model's verdict", "label": "Ask the in-scope question",
     "argv": ["facets", "ask", "--set", "screen", "--sample", "pool"], "calls": [JEV], "paid": True,
     "about": "The decision model gives each undecided candidate that lacks one its probability of being in scope. Titles, abstracts, journal "
              "names and publication types are sent. It asks as many as the month's limit has room for.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 1000000, "label": "At most this many papers", "flag": "--limit"}, "backend": PRACTICE}},
    {"id": "screen-accept", "line": "screen", "group": "The decision model's verdict", "label": "Take the decision model's word",
     "module": "litwik.screen", "argv": ["accept", "--json"], "calls": [], "dry": "dry",
     "asks": "It decides every undecided candidate the decision model has answered: those it gives the cut or more come into scope, "
             "and the rest are parked.",
     "about": "The screening of an update: a candidate the decision model gives the wiki's cut or more (0.5 unless the Scope tab sets "
              "another) is in scope, with the model and its probability as the reason; the rest are parked, undecided, so that a lower "
              "cut or a re-read can still take them. Papers out with agents for a re-read are left to them.",
     "options": {"cut": {"kind": "float", "min": 0.05, "max": 0.95, "label": "Another cut than the wiki's, for this run", "flag": "--cut"},
                 "dry": {"kind": "flag", "label": "Count only: change nothing, and say what other cuts would take in", "flag": "--dry-run"},
                 "model": {"kind": "choice", "choices": ["", "mock"], "label": "Read the made-up answers of a practice run", "flag": "--model"}}},
    {"id": "screen-rejudge-ask", "line": "screen", "group": "The decision model's verdict", "label": "Ask the in-scope question again of what the model took in",
     "argv": ["facets", "ask", "--set", "screen", "--sample", "model"], "calls": [JEV], "paid": True,
     "about": "After the in-scope question was reworded, or the decision model changed: the works in scope that the model took in itself "
              "are asked the question as it is now worded. Titles, abstracts, journal names and publication types are sent. It asks as "
              "many as the month's limit has room for; a work that is not asked yet keeps the verdict it has.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 1000000, "label": "At most this many papers", "flag": "--limit"}, "backend": PRACTICE}},
    {"id": "screen-rejudge", "line": "screen", "group": "The decision model's verdict", "label": "Take the decision model's word again",
     "module": "litwik.screen", "argv": ["rejudge", "--json"], "calls": [], "dry": "dry",
     "asks": "It judges again every work in scope that the decision model took in itself, by its answer to the in-scope question as now "
             "worded: those it now gives less than the cut are parked. (What an agent or a person decided, and the wiki's own papers, "
             "are left alone.)",
     "about": "After the in-scope question was reworded or the cut raised: a work the decision model took in stays when its answer to the "
              "question as now worded is the wiki's cut or more, with that probability as its reason, and is parked again, undecided, "
              "when it is less. A work it has not answered under this wording yet is left as it is.",
     "options": {"cut": {"kind": "float", "min": 0.05, "max": 0.95, "label": "Another cut than the wiki's, for this run", "flag": "--cut"},
                 "dry": {"kind": "flag", "label": "Count only: change nothing", "flag": "--dry-run"},
                 "model": {"kind": "choice", "choices": ["", "mock"], "label": "Read the made-up answers of a practice run", "flag": "--model"}}},
    {"id": "embed", "line": "screen", "group": "The decision model's verdict", "label": "Make the included works comparable",
     "argv": ["discover", "embed"], "calls": [],
     "about": "Stores an embedding of title and abstract for each included work that lacks one. The library's similar-works lists, its "
              "ranking by a description and the search for duplicate records read these."},
    {"id": "ties-collect", "line": "screen", "group": "The wiki's focus", "label": "Read the reference lists of the works in scope",
     "module": "litwik.ties", "argv": ["collect"], "calls": [OPENALEX],
     "about": "For a wiki whose scope names a core topic (\"focus\" in its scope file) and lets other work in only where the core "
              "literature is tied to it: the reference list of every work in scope, from OpenAlex, a hundred works a request. The "
              "citations among the works in scope are kept, in place of what was collected before."},
    {"id": "ties-report", "line": "screen", "group": "The wiki's focus", "label": "Say what the focus keeps",
     "module": "litwik.ties", "argv": ["report"], "calls": [],
     "about": "How many works in scope are on the core topic, and how many works each number of ties to it would keep. Changes nothing."},
    {"id": "ties-apply", "line": "screen", "group": "The wiki's focus", "label": "Park what is out of focus",
     "module": "litwik.ties", "argv": ["apply", "--json"], "calls": [], "dry": "dry",
     "asks": "It parks again every work the decision model took in that is neither on the wiki's core topic nor tied to it by as many "
             "citations as the focus asks for. (Works an agent or a person decided, and the wiki's own papers, are left alone.)",
     "about": "A work the decision model took in stays when it is on the core topic, or when enough core works in scope cite it or are "
              "cited by it; the others are parked, undecided, with their ties as the reason. The next update takes them in again and "
              "looks again, so a work comes back once enough core works are tied to it. Without a focus it does nothing.",
     "options": {"dry": {"kind": "flag", "label": "Count only: change nothing", "flag": "--dry-run"}}},
    {"id": "screen-next", "line": "screen", "group": "An optional re-read by agents, from the likeliest down", "label": "Hand out the next papers to read",
     "module": "litwik.screen", "argv": ["next", "--json"], "calls": [],
     "about": "For a wiki that wants agents to read titles and abstracts as well: their decisions replace the model's. It takes in what "
              "the agents have decided and says the one thing to do now: ask (candidates lack a probability), read (batch files of the "
              "next block, likeliest first), check (a random sample of the rest) or done. Reading stops after two blocks in a row with "
              "under 5% in scope; if the sample then says more than a tenth of the in-scope papers would be missed, it goes on. What it "
              "does not reach keeps the model's decision. An update never starts it.",
     "options": {"go_on": {"kind": "flag", "label": "Leave out candidates that have no probability", "flag": "--go-on"},
                 "model": {"kind": "choice", "choices": ["", "mock"], "label": "Read the made-up answers of a practice run", "flag": "--model"}}},
    {"id": "screen-status", "line": "screen", "group": "An optional re-read by agents, from the likeliest down", "label": "Say how far the re-read has come",
     "module": "litwik.screen", "argv": ["status", "--json"], "calls": [],
     "about": "Each round: the candidates it started with, how many were read and found in scope, where reading stopped, and what the check "
              "of the rest says was missed. Changes nothing.",
     "options": {"model": {"kind": "choice", "choices": ["", "mock"], "label": "Read the made-up answers of a practice run", "flag": "--model"}}},
    {"id": "import", "line": "screen", "group": "An optional re-read by agents, from the likeliest down", "label": "Import the agents' decisions",
     "argv": ["discover", "import"], "calls": [],
     "about": "Reads every decisions file the screening agents wrote (the knowledge-base folder, under decisions/) into the candidates table. "
              "Handing out the next papers does this for the batches that are out; this takes in every file. Safe to run again."},
    {"id": "rank", "line": "screen", "group": "The earlier route: a cut on a score", "label": "Rank the undecided candidates",
     "argv": ["snowball", "rank"], "calls": [],
     "asks": "It gives every undecided candidate a new score and status from a small classifier trained on the decisions so far: "
             "candidates the screening parked may become pending again, and pending ones parked.",
     "about": "A small classifier, trained on every include and exclude decision so far (abstract embedding plus citation links to included "
              "papers), ranks the undecided candidates. Those above its cut stay pending; the rest are parked, apart from a 2% audit sample. "
              "It needs at least ten papers decided each way. Screening from the likeliest down does not use it.",
     "options": {"recall": {"kind": "float", "min": 0.5, "max": 0.999, "label": "Share of known in-scope papers the cut must keep", "flag": "--recall",
                            "default": 0.95}}},
    {"id": "shortlist-preview", "line": "screen", "group": "The earlier route: a cut on a score", "label": "Preview a shortlist",
     "argv": ["facets", "shortlist"], "calls": [],
     "about": "How many candidates sit at or above a cut on the in-scope probability, and what the audit sample below it would be. Changes nothing.",
     "options": {"cut": {"kind": "float", "min": 0.01, "max": 0.99, "label": "In-scope probability cut", "flag": "--cut", "default": 0.2},
                 "backend": {"kind": "choice", "choices": ["", "mock"], "label": "Read the made-up answers of a practice run", "flag": "--backend"}}},
    {"id": "shortlist", "line": "screen", "group": "The earlier route: a cut on a score", "label": "Send a shortlist to be read",
     "argv": ["facets", "shortlist", "--apply"], "calls": [],
     "asks": "It sets the status of every undecided candidate from the cut: those at or above it, and a 2% sample below it, become pending "
             "for reading, and the rest are parked.",
     "about": "Candidates at or above the cut, plus a 2% audit sample below it, become pending; the rest are parked. A wiki screened this "
              "way before goes over to screening from the likeliest down with `python -m litwik.screen adopt`.",
     "options": {"cut": {"kind": "float", "min": 0.01, "max": 0.99, "label": "In-scope probability cut", "flag": "--cut", "default": 0.2}}},
    {"id": "batches", "line": "screen", "group": "The earlier route: a cut on a score", "label": "Write the pending candidates as batches",
     "argv": ["discover", "batches"], "calls": [],
     "about": "Pending candidates as batch files for the screening agents, in the knowledge-base folder under batches/."},
    {"id": "dedupe-links", "line": "screen", "group": "Duplicates", "label": "Look up published versions of preprints", "argv": ["dedupe", "links"],
     "calls": [EPMC, CROSSREF, OPENALEX],
     "about": "For each included preprint, the publishers' own links to its published article, and records OpenAlex has merged."},
    {"id": "dedupe-cost", "line": "screen", "group": "Duplicates", "label": "Estimate the cost", "argv": ["dedupe", "score", "--dry-run"], "calls": [],
     "about": "How many pairs of records look like one work (close abstracts, matching titles, linked records) and what asking the decision "
              "model about them would cost. Sends nothing."},
    {"id": "dedupe-score", "line": "screen", "group": "Duplicates", "label": "Ask whether each pair is one work", "argv": ["dedupe", "score"],
     "calls": [JEV], "paid": True,
     "about": "The decision model gives each candidate pair a probability of being one work. Titles, abstracts, first authors, journals, years, "
              "publication types and DOIs of both records are sent. Answers are kept, so a later run asks only new pairs. It asks as many "
              "as the month's limit has room for."},
    {"id": "dedupe-plan", "line": "screen", "group": "Duplicates", "label": "Group the records", "argv": ["dedupe", "plan"], "calls": [],
     "about": "Certain links (a publisher's link, a shared DOI or PMID, a pair the decision model is sure of) are applied by rule. Uncertain "
              "pairs, and works whose records got different decisions, are written as batches (under dedupe/ in the knowledge-base "
              "folder): they stay apart unless checkers are asked. Run it again after checkers' verdicts arrive."},
    {"id": "dedupe-preview", "line": "screen", "group": "Duplicates", "label": "Preview the merge", "argv": ["dedupe", "apply", "--dry-run"],
     "calls": [OPENALEX],
     "about": "What applying the groups would do: which record each work keeps and which become duplicates of it. Changes nothing."},
    {"id": "dedupe-apply", "line": "screen", "group": "Duplicates", "label": "Merge the duplicate records", "argv": ["dedupe", "apply"], "calls": [OPENALEX],
     "asks": "It marks records as duplicates of the record kept for their work, adds published versions that are missing, and gives each "
             "work one decision. (A record that later leaves its group gets back the decision it had.)",
     "about": "Keeps the version of record of each work and marks its other records as duplicates of it (they stay in the table). Adds a "
              "published version that is missing, gives each work one decision, and writes discovery/dedupe-report.md. Pairs no checker "
              "has judged yet are left unmerged."},
    {"id": "tags-cost", "line": "screen", "group": "Tags", "label": "Estimate the cost", "argv": ["facets", "dry", "--set", "tags", "--sample", "included"],
     "calls": [], "about": "What asking the tag questions of every included work would send and cost. Sends nothing."},
    {"id": "tags-ask", "line": "screen", "group": "Tags", "label": "Ask the tag questions", "argv": ["facets", "ask", "--set", "tags", "--sample", "included"],
     "calls": [JEV], "paid": True, "about": "The decision model answers the tag questions for each included work that lacks an answer. It asks "
                                            "as many as the month's limit has room for.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 1000000, "label": "At most this many papers", "flag": "--limit"}, "backend": PRACTICE}},
    {"id": "tags", "line": "screen", "group": "Tags", "label": "Assign the tags", "argv": ["facets", "tags"], "calls": [],
     "about": "Turns the answers into tags (discovery/facet-tags.jsonl). An ingested paper keeps the tags of its source page."},
    # ------------------------------------------------------------------------------------------ make them searchable
    {"id": "ahead-plan", "line": "search", "label": "See what could be fetched ahead of the wiki", "argv": ["ahead", "plan"], "calls": [],
     "about": "The works in scope whose full text PMC gives as XML and that have no source page: how many, which come first (the most "
              "cited for their age), and why the others are left. Fetches nothing."},
    {"id": "ahead-fetch", "line": "search", "label": "Fetch full text", "argv": ["ahead", "fetch"], "calls": ["PMC (AWS)"],
     "about": "Each work's JATS XML from PMC's open dataset, into the full-text store beside the database (outside the wiki's folder), "
              "under a citekey reserved for the work. No figure images, no PDFs. A file is kept only when its own XML names this work.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 100000, "label": "At most this many works", "flag": "--limit"}}},
    {"id": "ahead-pdf", "line": "search", "label": "Fetch open PDFs where there is no XML", "argv": ["ahead", "fetch", "--pdf"],
     "calls": ["the sites that hold the open PDFs"],
     "about": "For the works PMC gives no XML for: the open-access PDF their record names, asked for once. Only a PDF that names the "
              "work's DOI, or shows its title, is kept; a site that answers a program with a web page or a refusal is left alone. A PDF "
              "you downloaded yourself is added with litwik ahead add.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 100000, "label": "At most this many works", "flag": "--limit"}}},
    {"id": "ahead-index", "line": "search", "label": "Index what was fetched", "argv": ["ahead", "index"], "calls": [],
     "about": "Takes in the PDFs the browser extension handed over, then parses the fetched papers (XML, or a PDF read with Poppler) into "
              "passages and figure legends and puts them in the search, with embeddings: about 100 "
              "passages a paper, on this computer's graphics card. They can then be searched and quoted; the wiki's pages still "
              "cite only papers that have a source page.",
     "options": {"limit": {"kind": "int", "min": 1, "max": 100000, "label": "At most this many papers", "flag": "--limit"}}},
    {"id": "ahead-tidy", "line": "search", "label": "Take out what no longer belongs", "argv": ["ahead", "tidy"], "calls": [],
     "about": "Drops a paper indexed ahead whose work has left scope, or that the wiki has since read and indexed from its own files."},
    {"id": "ahead-reindex", "line": "search", "label": "Index every fetched paper again", "argv": ["ahead", "index", "--all"], "calls": [],
     "asks": "It parses every paper fetched ahead of the wiki again and rebuilds its passages, legends and embeddings. On a large "
             "database that takes a long time.",
     "about": "Every paper of the full-text store is parsed and indexed again, not only the newly fetched. Wanted after the embedding "
              "model changes, or when the index is to be made anew. An update runs it only when a rebuild was asked for (the app's "
              "Database page, Rebuild from scratch)."},
    {"id": "build", "line": "search", "label": "Rebuild the knowledge base", "argv": ["build"], "calls": [],
     "asks": "It parses every paper with a source page again and rebuilds their passages, legends and embeddings. On a large wiki that "
             "takes a long time, and claims whose quoted spans no longer match are flagged.",
     "about": "Parses every paper with a source page again and rebuilds the search index: passages, figure legends, embeddings. Wanted "
              "after the embedding model changes. Papers indexed ahead of the wiki are left as they are. An update runs it only when "
              "a rebuild was asked for (the app's Database page, Rebuild from scratch)."},
    {"id": "cutoff", "line": "search", "label": "Set the cutoff for \"nothing close in the corpus\"", "argv": ["calibrate"], "calls": [],
     "about": "The writer's Check and the agents' draft check say a sentence is not covered when no passage scores above a cutoff. This "
              "sets it from the wiki's calibration statements (config/calibration.json: statements the corpus covers, and ones from the "
              "same field it does not) and the gold questions. It rises as the corpus grows, so it is set again after papers come in. "
              "Loads the search models."},
    {"id": "status", "line": "search", "label": "Write each work's status to the database", "argv": ["status", "sync"], "calls": [],
     "about": "Where every work stands (in scope, full text on disk, searchable, in the wiki), as the table work_status. The app reads "
              "the status live; this is for queries, agents and the other tools."},
    # ------------------------------------------------------------------------------------------ read them into the wiki
    {"id": "pages", "line": "wiki", "layer": "wiki", "label": "Read papers into the wiki", "argv": ["pages", "run"],
     "calls": [OPENALEX, "PubMed", "PMC", "the sites of open PDFs", "the wiki builder's model"],
     "asks": "Agents read papers in full and rewrite topic pages, until the week's cap ([schedule] pages_cap_usd) is reached.",
     "about": "Picks the next papers in scope, as many as the week's cap has room for, reads each in full, writes its source page and "
              "updates the topic pages it bears on. A run that was cut off goes on where it was. The digest is under discovery/."},
    {"id": "wikiindex", "line": "wiki", "label": "Index the wiki's pages for search", "module": "litwik.wikiindex", "argv": [], "calls": [],
     "about": "Puts every page under wiki/ into the search, section by section, beside the papers' passages. Only pages that changed are "
              "done again. The chat's \"The wiki\" choice and searches of both layers read this.",
     "options": {"embed": {"kind": "choice", "choices": ["", "no"], "label": "Embeddings, or full text only (no model is loaded)", "flag": "--embed"}}},
    # ------------------------------------------------------------------------------------------ check the result
    {"id": "report", "line": "check", "layer": "scope", "label": "Write the discovery report", "argv": ["discover", "report"], "calls": [],
     "about": "Scope: counts by status and decision, what the screening's check of the unread papers found, and the audit record "
              "discovery/candidates.jsonl."},
    {"id": "eval", "line": "check", "layer": "search", "label": "Measure retrieval accuracy", "argv": ["eval"], "calls": [],
     "about": "Search: how often the right passage is found for the questions of the wiki's gold set."},
    {"id": "lint", "line": "check", "layer": "wiki", "label": "Check the wiki's pages", "argv": ["lint"], "calls": [],
     "about": "Wiki: broken links, orphans, missing frontmatter, index coverage, uncited markers."},
]
STEP = {s["id"]: s for s in STEPS}
# What a wiki's knowledge is built of. Each line below belongs to one layer; a search-only wiki leaves the wiki layer
# out. (status.py reads where every work stands among them.)
LAYERS = [
    {"id": "scope", "title": "Scope", "shows": "the Library",
     "about": "Which works belong. Candidates are found, screened against the scope rules, freed of duplicates and tagged. Every work "
              "in scope is listed with its title, abstract and tags, read or not.",
     "cost": "Low. Lookups at the literature sources, and a decision model reading titles and abstracts."},
    {"id": "search", "title": "Search", "shows": "Search, the reader, the citation tools, the chat's \"The papers\"",
     "about": "The papers' own words. The full text is fetched, split into passages and figure legends, and indexed with embeddings. "
              "A question is answered with the passages found for it, quoted with their IDs.",
     "cost": "No model spend. It uses this computer's graphics card, and disk space for the full text."},
    {"id": "wiki", "title": "Wiki", "shows": "Wiki pages, the chat's \"The wiki\"",
     "about": "Conclusions worked out ahead of time. An agent reads each paper in full once, extracts its findings and checks them against "
              "the text, writes its source page, and builds topic pages that set the papers side by side.",
     "cost": "The highest. An agent reads every paper (a few dollars each on a metered model), and the pages need upkeep as papers are added."},
]
# The five lines of an update, in order, and the layer each builds ("" for the checks, which concern all of them).
LINES = [
    {"id": "find", "title": "Find new papers", "layer": "scope",
     "about": "Each source's searches and the citations of what is already included bring in candidate records."},
    {"id": "screen", "title": "Screen them", "layer": "scope",
     "about": "The decision model gives each candidate its probability of being in scope, and its word settles it: at the wiki's cut or "
              "more a paper is in. Records of one work are grouped, and the works in scope are tagged."},
    {"id": "search", "title": "Make them searchable", "layer": "search",
     "about": "The full text of the works in scope is fetched, split into passages and figure legends, and indexed."},
    {"id": "wiki", "title": "Read them into the wiki", "layer": "wiki",
     "about": "An agent reads each paper in full, writes its source page and updates the topic pages."},
    {"id": "check", "title": "Check the result", "layer": "",
     "about": "Reports and health checks. They change nothing but their own output files."},
]
LINE_IDS = [line["id"] for line in LINES]
AGENT_REQUESTS = {
    "screen": "Re-read this wiki's candidates from the likeliest down, as \"The optional re-read, from the likeliest down\" in the litwik "
              "workflows README says: run the screen-adjudicate workflow with `loop` (its command is `python -m litwik.screen next --json "
              "--go-on`, run in the wiki's folder; give the workflow the scope file's topic as its `topic`), until it says done. Decide by the "
              "scope rules in config/scope.json and record every decision with a one-line reason; your decisions replace the decision "
              "model's. Then `python -m litwik.screen status`, and give me the digest: what was included, what was left out and why, and "
              "what the check of the unread papers says was missed. Do not ask me questions along the way: a paper that could go either "
              "way is left out and listed.",
    "duplicates": "Check this wiki's uncertain duplicate pairs (pairs-NNN.jsonl and conflicts-NNN.jsonl under dedupe/ in the knowledge-base "
                  "folder) with the dedupe-verify workflow from the litwik workflows README: two blind checkers per pair, and an adjudicator "
                  "for works whose records got different decisions. Then run `litwik dedupe plan` again and `litwik dedupe apply`, and tell "
                  "me which records were merged and anything that could not be settled.",
    "wiki": "Ingest the included works that have no source page yet, following the Ingest workflow in CLAUDE.md: fetch the files, read the "
            "full text and figures, check the screening decision and the tags against it, write the source page and integrate it. Take the "
            "papers in the order `litwik batch select` gives, start with five, and give me the digest.",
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
        if value in ("", None, False):
            continue
        if spec["kind"] == "flag":  # a switch with no value: on when the option is given at all
            argv += [spec["flag"]]
        elif spec["kind"] == "choice":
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
        self.held: dict[str, str] = {}  # wiki -> why nothing else may be started on it (an update is running)

    def _state(self, job: dict, log: bool = False) -> dict:
        code = job["process"].poll()
        if code is not None and not job.get("ended"):
            job["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
            builder.forget_counts(job["db"])  # the numbers on screen are read again now that the step has written
        out = {k: job[k] for k in ("id", "wiki", "step", "label", "command", "started", "by")} | {
            "ended": job.get("ended", ""), "running": code is None, "ok": code == 0 if code is not None else None, "returncode": code,
            "stopped": job.get("stopped", False), "log_file": str(job["log"])}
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

    def start(self, name: str, wiki: Wiki, step_id: str, options: dict | None = None, confirmed: bool = False, by: str = "") -> dict:
        """Start one step. `confirmed`: the yes a billed step, or one that rewrites a lot, wants first. `by`: who starts
        it ("update" for a step of an update's chain, which alone may start one while the update holds the wiki)."""
        step = STEP.get(step_id)
        if step is None:
            raise JobError(f"there is no step '{step_id}'", 404)
        options = options or {}
        argv = _arguments(step, options)
        counts_only = bool(step.get("dry")) and options.get(step["dry"]) not in ("", None, False)  # a run that changes nothing
        if not confirmed and ((step.get("asks") and not counts_only) or (step.get("paid") and options.get("backend") != "mock")):
            raise JobError(f"'{step['label']}' wants a yes first. " + (step.get("asks") or "It sends titles and abstracts to a service that "
                           "bills for them, up to what the month's limit has room for."), 428)
        with self._lock:
            if by != "update" and name in self.held:
                raise JobError(f"{self.held[name]}; stop it first, or wait until it has finished", 409)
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
            self._jobs[job_id] = {"id": job_id, "wiki": name, "step": step_id, "label": step["label"], "command": shown, "by": by,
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


def meta(wiki: Wiki, key: str):
    """One value of the knowledge base's meta table, read as JSON; None when it is not there."""
    if not wiki.db_path.is_file():
        return None
    conn = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None
    finally:
        conn.close()


def shown(step: dict, wiki: Wiki | None = None) -> dict:
    """A step as the app is told of it: without how it is run, with its command in words."""
    out = {k: v for k, v in step.items() if k not in ("argv", "module")} | {
        "command": (f"python -m {step['module']} " if step.get("module") else "litwik ") + " ".join(step["argv"]),
        "paid": bool(step.get("paid")), "asks": step.get("asks", ""), "group": step.get("group", ""), "dry": step.get("dry", "")}
    if wiki is not None and step["id"] in ("shortlist", "shortlist-preview"):
        used = meta(wiki, "jev_shortlist")  # the cut this wiki was last screened with is the one offered, not litwik's
        if isinstance(used, dict) and isinstance(used.get("cut"), (int, float)):
            out["options"] = out["options"] | {"cut": out["options"]["cut"] | {"default": used["cut"]}}
    return out


def numbers(wiki: Wiki) -> dict[str, list[tuple[str, int]]]:
    """For each line, the few numbers that say how far it has come."""
    c = builder.counts(wiki)
    pages = len(pdfs.papers(wiki))  # the source pages themselves: the candidates table can be behind (status.py)
    ahead = builder.one_count(wiki, "SELECT count(*) FROM papers WHERE coalesce(source_page, '') = ''")  # indexed ahead of the wiki
    status, decision = c.get("by_status", {}), c.get("by_decision", {})
    facets = builder.facets(wiki)
    screen = [q for q in facets["sets"].get("screen", []) if q in facets["questions"]]
    unfocused = builder.one_count(wiki, "SELECT count(*) FROM candidates WHERE decision IS NULL AND status = 'parked' AND reason LIKE 'out of focus:%'")
    return {
        "find": [("candidates", c.get("candidates", 0)), ("without an abstract", c.get("no_abstract", 0)), ("citation links", c.get("citation_edges", 0))],
        "screen": [("with a probability", min((facets["questions"][q]["answered"] for q in screen), default=0)),
                   ("in scope", c.get("included", 0)), ("parked", status.get("parked", 0)),
                   *([("of them out of focus", unfocused)] if unfocused else []), ("excluded by a reader", decision.get("exclude", 0)),
                   ("records merged into another", c.get("duplicates", 0)), ("tags", len(facets["tag_map"]))],
        "search": [("in scope", c.get("included", 0)), ("searchable papers", c.get("papers", 0)), ("of them ahead of the wiki", ahead),
                   ("passages", c.get("passages", 0))],
        "wiki": [("in scope", c.get("included", 0)), ("with a source page", pages)],
        "check": [],
    }


def pipeline(wiki: Wiki, jobs: Jobs, name: str) -> dict:
    """Every step under the line it belongs to, with the numbers that say how far each line has come: what Build >
    Advanced showed, and what a program reads to start one step by hand."""
    c = builder.counts(wiki)
    pages = len(pdfs.papers(wiki))
    seat = wiki.seat("decision")
    builds_wiki = wiki.builds_wiki()
    counted = numbers(wiki)
    covered = {"scope": [("works in scope", c.get("included", 0))],
               "search": [("searchable papers", c.get("papers", 0)), ("passages", c.get("passages", 0))],
               "wiki": [("source pages", pages)]}
    lines = []
    for line in LINES:
        if line["id"] == "wiki" and not builds_wiki:
            continue
        steps = [shown(s, wiki) for s in STEPS if s["line"] == line["id"] and (builds_wiki or s.get("layer") != "wiki")]
        groups: list[dict] = []
        for step in steps:
            if not groups or groups[-1]["title"] != step["group"]:
                groups.append({"title": step["group"], "steps": [],
                               "agent_request": AGENT_REQUESTS["duplicates"] if step["group"] == "Duplicates"
                               else AGENT_REQUESTS["screen"] if "re-read" in step["group"] else ""})
            groups[-1]["steps"].append(step)
        lines.append(line | {"numbers": [{"label": k, "value": v} for k, v in counted[line["id"]]], "groups": groups,
                             "agent_request": AGENT_REQUESTS["wiki"] if line["id"] == "wiki" else ""})
    return {
        "has_kb": wiki.db_path.is_file(), "counts": c, "by_source": c.get("by_source", {}),
        "decision_seat": seat, "keys": needed_keys(wiki),
        # the layers this wiki builds; a search-only wiki has the wiki layer off, and its line and steps are left out
        # (wiki_chosen False: wiki.toml does not say, and it was read from the folder)
        "builds_wiki": builds_wiki, "wiki_chosen": isinstance(wiki.layers.get("wiki"), bool),
        "layers": [layer | {"on": layer["id"] != "wiki" or builds_wiki, "numbers": [{"label": k, "value": v} for k, v in covered[layer["id"]]]}
                   for layer in LAYERS],
        "lines": lines, "held": jobs.held.get(name, ""),
        "running": jobs.running(name), "recent": jobs.listing(name)}
