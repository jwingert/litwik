# Development

Part of litwik's documentation; the short introduction is the [README](../README.md).

## Tests

`python tests/run_portable.py` runs the 24 test scripts that need no private wiki, each in its own process with an
empty settings folder, a fixture wiki made by `litwik new`, and the model libraries offline; CI runs them on Windows
and Linux with PyTorch for the processor. `--all` tries every script. The other seven (`test_agents`, `test_ahead`,
`test_claims`, `test_documents`, `test_review`, `test_service`, `test_versions`) read the AC wiki's papers or
knowledge base, and some need its GPU models.

On Linux two of the 23 have checks that fail, as the first CI run showed (2026-11-26): `test_topics.py` (one check:
`topics compile` rewrites a page with the system's line endings, so a CRLF page comes out LF) and
`test_removal_tool.py` (15 of 198 checks). The runner's `KNOWN` list names them: they still run on Linux and their
failed checks are printed, but they do not fail the run. An entry goes when its cause is fixed.

`tests/test_versions.py` covers the preprint and version-of-record file rules and the preprint upgrade
(132 checks). It works in a temp folder with a faked network, but its fixtures are real JATS XML files in the AC
wiki's `raw/papers`, so it needs that wiki:

```
litwik's Python, with LITWIK_WIKI=ac:  python tests/test_versions.py
```

`tests/test_service.py` covers the service (85 checks): two wikis in one process, every JSON route, the local-only
rule (with the browser extension's one exception), MCP over HTTP, and a search sent to a freshly started server. It reads the AC wiki's knowledge base without changing it, builds a second small wiki in
a temp folder with pages of its own for the wiki layer of the search (indexed, searched, changed and indexed again), and needs the GPU models. Its last line reports search timings.

`tests/test_retrieval.py` covers the search (107 checks) on small wikis in a temp folder, with stand-ins for both models,
so it reads and writes no real wiki and needs no GPU: the text a passage is matched by, vectors by sign, the build and
what a run that stopped half way leaves, a knowledge base from before brought over, the paper index, filters and
boosts, the search with and without its first stage, what agents and the app are given, the eval and the calibration.

```
litwik's Python:  python tests/test_retrieval.py
```

`tests/test_owntext.py` covers what of a paper's files is its own text (129 checks) in a temp wiki, with no model and no GPU:
review files, replies and forms told from supplements that only mention them, formulas and Word's field codes, review
sections and sub-articles of the XML, back matter by its titles, the numbers that stay, where a legend ends, what the
build says, claims whose words moved to another passage or rest on a letter, marked passages that are read by their IDs
and in no search, the setting that puts them back, marking an index without building it, and a PDF that prints its
reviews, its back matter and a server's stamp.

```
litwik's Python:  python tests/test_owntext.py
```

`tests/test_ahead.py` covers full text ahead of the wiki (58 checks) in a temp wiki, with stand-ins for the downloads
and the embedding model; its fixtures are four real JATS XML files of the AC wiki's `raw/papers`, which are only read,
and PDFs made on the spot (`tests/paperpdf.py`). It covers which PMC record is kept, the reserved names, the index
rows, what agents and the search are told, a build of the wiki leaving these papers alone, the takeover when a paper
is ingested, taking papers out again, and PDFs: which works an open PDF is asked for, which file is kept and why
not, a PDF added from disk, its index rows from the work's record, the kept reading, and dropping it; and an
index run that stops half way, which leaves the papers it had done whole; a site that refuses programs being
left alone; and a PDF the browser extension handed over being taken in by the index step.

`tests/test_key_refused.py` covers a key the decision service refuses (7 checks) with a local stand-in: HTTP 401 and
403 stop at the first request with a message that names where the key is read from (never the key), a 503 is still
retried, and `facets ask` and `dedupe score` stop there instead of after 25 failures.

`tests/test_stop_service.py` covers stopping the service (15 checks) with services in threads of the test: `POST
/api/service/stop` refused without the token, refused (409, naming it) while a chat answers unless `force` is true,
`litwik stop` refusing, stopping, `--force`, and nothing to stop, the first-run service, and the port free after.

`tests/test_release.py` covers published wikis and releases (65 checks) on small wikis in a temp folder, with no model:
a `mode = "published"` wiki opens its database read-only (and a bad mode is refused), `release.strip` copies a
database without the builder's own rows (paid facet answers, spend data) and never writes the source, and
`litwik release` writes a release folder (the stripped database, the pages, only the figures they use, the PDFs),
keeps the previous release current when it fails, is refused while a run is going or in a folder litwik does not
own, holds its lock, and keeps the current, previous and serving releases when it prunes.

`tests/test_published.py` covers the lab server (67 checks) with a published service in a thread of the test and a
stand-in search: member tokens stored only as their sha256, a removed token refused from its next request, requests
from outside the allowed networks, with bad framing or past a member's limit refused by the gate, a broken members
file refusing everyone, read routes only, no paths in `/api/health`, every read tool, bounded tool arguments, and
`litwik serve` refused without `--allow`.

`tests/test_remote.py` covers `litwik connect` and the member's relay (116 checks) with two services in threads of the
test, a published server and the member's own: the token kept in a private file only, reads, ranges, search and MCP
relayed and writes refused, the `.mcp.json` entry that names no token, a member with no local wiki (first-run mode),
a revoked token kept apart from the local one, name collisions, an offline server still listed, `litwik disconnect`,
the mirrored pages a Claude chat runs in, and the read-only chats of every agent kind on a server wiki.

`tests/test_desktop.py` covers the browser's private way in and the desktop launcher (33 checks) with no browser and
no service: the page `litwik open` writes on Linux and macOS (this account only, the token never in what the browser
is given, an address that cannot break out of the page, deleted after its time or swept by the next one), the folder
it goes in (a snap browser's own, `XDG_RUNTIME_DIR`, litwik's), the menu entry `litwik desktop` writes (Exec quoting,
the icon, a file litwik did not write left alone, `--remove`), and `--launch` with a stand-in service (already up,
started and waited for, stopping at its start, a port another program holds).

`tests/test_get_xpdf.py` covers Xpdf 4 (59 checks) with no network, in a temp `LITWIK_HOME`: where `programs.xpdf()`
looks (LITWIK_XPDF, then litwik's own folder, then Git for Windows' and PATH), `litwik get-xpdf` on a stand-in archive
(the pinned hash, a second run that does nothing, `--force`), what is refused and leaves nothing behind (a hash
mismatch, `../`, absolute, drive and link members, a program that is not Xpdf 4.06, no network), mirrors tried in
order, and the download litwik makes by itself when a build needs Xpdf, with `LITWIK_NO_DOWNLOADS` and a person's
`HF_HUB_OFFLINE` turning it off.

`tests/test_pdftext.py` covers reading a paper from its PDF (25 checks), on a three-page paper made on the spot:
what each block is taken for (abstract, paragraphs, headings, legends, references; running heads, page numbers, a
download stamp and print inside a figure left out), a paragraph and a word broken by the page's end, a reference
list with and without its heading, the passage IDs, the kept reading, a PDF that prints its reviews, and files that
cannot be read. It needs Poppler and is skipped without it.

`tests/test_authors.py` covers author lists (17 checks) in a temp wiki with stand-ins for Europe PMC and OpenAlex:
what each source gives, a new record bringing its authors, the fill-in and what it asks of whom, and finding a work by
any author.

`tests/test_documents.py` covers the writer (101 checks): the document format, documents in a temp folder, page
setup, an earlier Markdown draft, citations and figures from the AC corpus, the sentence check, what could be cited
for a claim, edits block by block, versions, header, footer, page numbers and footnotes, and export: the
.docx is read back for its formatting, citations are formatted with the real Pandoc, and the real Word opens the
file, counts its footnotes, reads its header and footer, and makes the PDF. The lookup by DOI is replaced by a
stand-in.

`tests/test_docxread.py` covers the import from Word (22 checks) in a temp folder: a document the writer's own export
wrote comes back the same (blocks, formatting, list, figure, table, footnote, page setup); a file put together from
the XML Word writes for what the writer does not make (tracked changes, fields, style inheritance, theme fonts,
merged cells, text boxes, endnotes, a table of contents); a document made from a file, exported and read again; files
that are refused; and, when Word is installed, a file Word itself saved.

`tests/test_review.py` covers the Word round trip (47 checks without Microsoft Word, whose parts it then skips): the merge into a formatted block, reviewed copies
made by editing the XML as Word records changes and, when Word is installed, by Word itself with change tracking
on, a revision sent as tracked changes through Word's Compare, and the same for footnotes.

`tests/test_review_inline.py` covers the review over the draft (168 checks) in a temp folder, so it needs no wiki and no
Word: a returned copy split into single edits, changes without tracking, repeated endings, where each item is drawn,
and each accept and undo with its refusals.

`tests/test_builder.py` covers the builder (139 checks, the focus and a rule reworded from Build among them) in a temp folder with its own `LITWIK_HOME`, so it needs no
wiki and touches none: settings files edited with their comments kept, wikis made, added and forgotten through
the routes, a wiki with no knowledge base, scope and question saves with their validation and kept versions,
the steps under the five lines of an update (no prefilter and no calibration among them; the billed ones and the
ones that rewrite a lot refused without a yes),
steps run as processes (a report, a practice run of the screening question), the decision seat against an
OpenAI-compatible stand-in on this computer, and the other literature sources and `discover query` against a
stood-in network, a trial search on each source, keys pasted in and checked, and the setup checklist. With Node.js installed it also runs every workflow script with stand-in agents, to check that
each parses and that the screening prompts name the wiki's topic. It makes no request to any outside service.

```
litwik's Python:  python tests/test_builder.py
```

`tests/test_pdfs.py` covers the PDFs a wiki needs, the extension's hand-over and filing (108 checks), in small wikis
in a temp folder, so it reads and writes no real wiki and needs no GPU:
- DOIs read from links and addresses;
- the ranked list and each paper's links;
- which paper a DOI is (a preprint or a correction is not);
- the inbox's refusals, its saves byte for byte, and that it never overwrites;
- DOIs read from generated PDFs with the real Poppler;
- the routes through the real service app;
- the rule that lets only the pinned extension origin through, and only on its two routes;
- supplements: saved as `-supp-<N>`, never twice, matched by title when they print no DOI;
- PDFs dropped in by hand under names of their own: known by their DOI or title, or listed with why;
- filing: a dry run, figure pages found by their legends, images in the format their names ask for, kept images,
  `figures:` raised and never lowered, Windows line endings kept, supplements and preprints under their own names, the
  checklist, the run's JSON report, its `log.md` entry and the command;
- a paper the wiki has not read: its DOI found as a work in scope, its PDF kept for the search and nothing put in
  `raw/inbox`, the refusals (another paper's PDF, a supplement, a conference abstract, a text the search has), a
  preprint kept as the preprint, the take-in into the store, and the service starting the indexing after a quiet
  while.

```
litwik's Python:  python tests/test_pdfs.py
```

`tests/test_updates.py` covers an update, what the pages read of it and the spending limit (88 checks) on two wikis in a temp folder
with its own `LITWIK_HOME`, so it touches no real wiki, no real limit and no ledger, and sends nothing anywhere.
In its first part every step is a stand-in that notes its call: the chain's order, what is skipped and why, the
follow-ups of the next update and an update with nothing to do, a failure named by line and reason and Try again
from that step, a stop, an update that takes the model's word and merges duplicate records unasked and never
rebuilds, the view of what is coming in, the screening against a stand-in for `litwik.screen`, money past the
limit and a decision model with no key as entries that need the person and stop nothing, the held papers and
Take it in, how far an update is (in all, by line, and the step in hand), the cut, each ended update as one line,
and a rebuild: refused without the yes, and with it a stretch of its own in front of the chain.
In its second part the real `litwik facets ask`, `litwik.screen` and `litwik discover report` run against a
decision model on this computer with a price put on it: the estimate, a partial run, the ledger, the limit
holding from the command line and in an update, the model's word taken on what it has answered, the cut counted
and lowered, the optional re-read handed out and taken in until the module says done, a wiki with a focus (the
real `litwik.ties apply`, a stand-in for the reference lists: what is parked and why, nothing looked at again
while nothing changes, a work coming back when a core work arrives or the focus is loosened, everything coming
back when it is taken off; then with the real tag tools: the tag questions asked before the focus is applied, a
new paper kept because its tag says it is core, nothing parked while tag answers are missing, and a work that
comes back not asked again), the model's word taken again after the in-scope question is reworded or the cut
raised (only recorded the first time; asked and judged after a rewording; a work that could not be asked keeping
its verdict; a raised cut taking works out and a lowered one bringing them back), and the chat's metered model
refused at the limit and logged under it.

```
litwik's Python:  python tests/test_updates.py
```

`tests/test_runs.py` covers the weekly run's settings, records and ingest queue (135 checks) on small wikis in a
temp folder, so it touches no real wiki and needs no GPU: the defaults; saves that change one line each and keep
every other byte, Windows line ends included; refused values, which write nothing; values in the file the run
cannot use; the status and history files, read whatever they hold; the next start across a year's clock changes;
when a search for new sources is due; recording a run; the queue (ids and DOIs resolved to the kept record, keys
with a slash, refusals that write nothing, states joined, read the same by the run's own `batch.queue`); the
commands; and the routes through the real service app, a page from another site refused.

```
litwik's Python:  python tests/test_runs.py
```

`tests/test_lookup.py` covers finding a paper by its identifier (44 checks) on a small wiki in a temp folder: what
counts as an identifier and what does not (a year, a number in a sentence), every link form, a PMC id stored with or
without its prefix, a preprint's DOI followed to the record kept for the work, each status, a database only read, and
the route through the real service app, a page from another site refused.

```
litwik's Python:  python tests/test_lookup.py
```

`tests/test_agents.py` covers the chat agents (72 checks) with a fake model endpoint and a stand-in for the Claude
client, so it spends nothing and needs no sign-in. `LITWIK_TEST_CLAUDE=1` adds one real, read-only message through
your signed-in Claude Code.

`tests/test_setup.py` covers starting a wiki (86 checks) in a temp folder with its own `LITWIK_HOME`: a service
started with no wiki, the first wiki made through it and the whole service taking over without a restart,
`litwik new`, the setup tools (status, reading, a trial search against a stood-in source, saves with their
merging, validation and kept versions, the in-scope question following the rules, gold questions checked against
a paper's passages), and both kinds of chat agent: a read-only chat is offered no tool that changes the setup,
one that may make changes asks first, in words, a change that could not be saved is not put to the person, and
Claude Code's questions to the person are shown and their answers handed back. And the draft Build starts: a setup run
that saves the rules, searches and tags and writes the summary without one request to the person, example
titles checked against what the tried searches returned, the numbers and cost the service gives for it, other
answers applied in the same run, the build's beginning (and the app being told that it has started, so that the
Database and Wiki pages appear), and a setup run changing nothing once candidates are in.

```
litwik's Python:  python tests/test_setup.py
```

`tests/test_harness.py` covers the wiki builder (107 checks) on a wiki in a temp folder with its own `LITWIK_HOME`;
nothing is billed and no sign-in is used. A stand-in plays each route: one small server on this computer for the
keyed and the local route, and a stand-in for the Agent SDK's client that puts every tool call to the harness's
guard, as Claude Code does. It covers the limits without any model (paths by `..`, in full, through `kb:` and
through a link; keys, the database, `raw/`, settings and dot folders; a piece's own write areas; the fixed list of
commands and what each takes); the shape check; the seat and its three routes; and, on every route, a piece done,
a write outside the wiki refused, a command that is not litwik's refused, and the result's shape asked for again.
Then the dollars: a keyed route's calls in the ledger and against the month's limit, a local model's tokens as
free, Claude Code's estimate apart from the billed dollars; and the pause at a rate-limit warning.

```
litwik's Python:  python tests/test_harness.py
```

`tests/live_harness.py` is not a suite: it sends one small real piece of work (a made-up paper read, a three-line
page written, lint run) and a check of the limits through one route, on a throwaway wiki, and says what came back.
The routes that use your Claude plan or a key want `--yes`; `--raw` on the Claude route also records what the
Agent SDK's session was given and said (its tools, every rate-limit event, the usage and cost fields).

```
litwik's Python:  python tests/live_harness.py --route local | keyed | claude  [--agent NAME] [--model MODEL] [--yes] [--raw]
```

## What is still specific to the AC wiki

The code was moved here on 2026-11-21 from the `tools/` folder of the AC wiki, where
it served that one wiki. Here the code knows nothing about where a wiki is: each wiki describes itself in a
`wiki.toml`.

The move made paths, files, models, keys and names configurable. Three pieces of topic logic are still in code:

- `facets.py`: the shape of the in-scope rule (`rule_parts`: auditory, other systems, brainwide, method), the
  fallback rule `DEFAULT_RULE`, the theme map `TAG_OF`, and the sensory-system table in the tag report.
- `tag_audit.py`: the failure modes it samples for (`TARGETS`) and the species map (`SPECIES_TAG`).
- `workflows/`: the screening prompts are Claude Code workflow scripts, so only Claude Code can run them.

Also still to do: fixtures of this repo's own for the tests, and embedding models chosen in config without a code
change (`EMBED_MODELS` in `common.py`). Search and the nine lookups take a wiki explicitly, so the service holds
several; the batch tools still read the active wiki once, when they are imported, and so run one wiki per
process.
