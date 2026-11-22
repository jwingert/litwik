# litwik

Tools that build and serve an LLM-maintained literature wiki and the knowledge base under it: fetching and parsing
papers, hybrid search, an MCP server for agents, discovery and screening of candidates, deduplication, and a
structural lint for the wiki pages.

The code was moved here on 2026-11-21 from the `tools/` folder of the AC wiki, where
it served that one wiki. Here the code knows nothing about where a wiki is: each wiki describes itself in a
`wiki.toml`.

## A wiki

A wiki is a folder with `wiki/`, `raw/`, `discovery/` and `index.md`, plus a `wiki.toml` at the top.
[examples/wiki.toml](examples/wiki.toml) lists every setting. In short, a `wiki.toml` says:

- the wiki's name and title;
- where its derived data lives (`[kb]`: the database and model cache, outside any synced folder);
- which embedding and reranking models it uses (`[models]`);
- where its topic content is (`[files]`): scope rules and queries, decision-model questions, the retrieval gold
  set, the duplicate-pair question and the calibration statements;
- which files hold this machine's API keys (`[keys]`). A key never goes in a config.

`~/.litwik/wikis.toml` lists the wikis on this machine by name:

```toml
[wikis]
ac = "G:/My Drive/AC_wiki"
```

## Running the tools

```
litwik [--wiki NAME_OR_PATH] <tool> [arguments]
```

Without `--wiki`, the wiki is the one the current folder is inside. `litwik` alone lists the tools,
`litwik wiki` shows the active wiki's settings, and `litwik <tool> --help` shows a tool's own arguments.
`python -m litwik ...` is the same command, for an environment where the package is on the path but not
installed.

| Old command in the AC wiki | Now |
|---|---|
| `python tools/lint.py` | `litwik lint` |
| `python tools/fetch_paper.py <citekey> --doi <doi>` | `litwik fetch_paper <citekey> --doi <doi>` |
| `python tools/kb/build.py <citekey>` | `litwik build <citekey>` |
| `python tools/kb/dedupe.py apply` | `litwik dedupe apply` |
| MCP server `tools/kb/server.py` | `litwik --wiki ac server` |

Every other tool follows the same pattern: the module's name is the command.

## The local service

```
litwik service [--port 8765] [--only NAME ...] [--open] [--online]
```

One process keeps the embedding and reranking models loaded and serves every wiki registered on this machine,
on this computer only (127.0.0.1):

- `/api/...`: JSON for an app. `/api/wikis` lists the wikis; under `/api/wikis/<wiki>/` are `stats`, `search`,
  `papers`, `papers/<citekey>` (with `/related` and `/passages`), `passage`, `figure`, `figure/image`, `pages`,
  `pages/<slug>`, and the POST routes `citations` and `check-draft`. `search?rerank=0` returns the first-stage
  hits without the reranker.
- `/mcp/<wiki>/`: that wiki's MCP server over HTTP, the same nine tools `litwik server` gives over stdio. An
  agent that connects here shares the loaded models instead of starting its own copy.

- `/`: the app (below), when it has been built.

Beyond the ingested corpus, `/api/wikis/<wiki>/works` serves every work screened into scope from the candidates
table (`works.py`): a filtered or similarity-ranked list, one work in full, `similar`, and `citations`. A paper
also has `similar`, `references` and `pdf` routes.

`/api/agents` and `/api/agent/...` serve the app's chat pane (`agents.py`). Two kinds of agent answer through
one interface:

- **Claude Code**: the `claude` program installed on this machine, driven through the Claude Agent SDK. It runs
  in the wiki's folder with the wiki's CLAUDE.md and this service's knowledge-base tools. It uses its own
  sign-in (`claude auth login`); litwik never handles a login. A chat is read-only unless you choose "may edit",
  and then every edit or command asks first.
- **OpenAI-compatible endpoints**: OpenRouter, Ollama, a llama-server such as the one Unsloth starts, or any
  other. litwik runs the tool loop and offers 16 read-only tools (the knowledge base's lookups, the wiki's
  pages, the works in scope, the documents you are writing). These agents cannot edit files.

Agents are listed in `~/.litwik/agents.toml` on top of the built-in ones (`claude`, `openrouter`, `ollama`,
`llama-server`); see the top of `agents.py`. A key lives in a file under `~/.litwik/keys/` or in an environment
variable, is read when a request is sent, and is never returned by a route. What an agent reads goes to its
provider, and the pane says which.

`/api/wikis/<wiki>/documents` serves the writer (`documents.py`). A document is a folder of plain files under the
wiki's documents folder (`[writer] dir` in wiki.toml; by default `<Documents>/litwik/<wiki>`): `draft.md` in Pandoc
Markdown, `refs.json` (the bibliography in CSL-JSON, each entry looked up by DOI), `figures/`, `context/` and
`exports/`. A citation is `[@citekey]`, or `[@citekey#p12]` to record the passage it rests on; the passage part is
used to check the sentence and to link to the passage, and is removed at export. `check` scores each sentence
against the passage or paper it cites and finds a passage for uncited sentences the corpus covers. `export` writes
a .docx through Pandoc (formatted citations, reference list, embedded figures, any CSL style) and a PDF through
Word. Export needs Pandoc; the PDF needs Microsoft Word.

`/api/wikis/<wiki>/documents/<doc>/reviews` serves the Word round trip (`review.py`, standard library only; a
.docx is a zip of XML defined by a published standard, and it is read directly):

- **Send.** A round writes `reviews/round-N/sent.docx`, in which every heading, paragraph and list item carries a
  hidden bookmark (`_lwb0`, `_lwb1`, ...), and keeps what was sent. With `tracked`, Word's own Compare writes
  `tracked.docx`, which shows what changed since the previous round as tracked changes.
- **Receive.** A copy that comes back is filed under the round it was made from and read into items: an edited
  paragraph (tracked or not), an added paragraph, a removed one, a comment with the text it is on. Table cells,
  code and the reference list have no bookmark and are matched by their text.
- **Decide.** Accepting an edit carries it, word by word, from Word's plain text into the Markdown, leaving
  emphasis, citations (`[@key#p7]`), link addresses, code and maths as they are. A change with no certain place
  (inside a rendered citation, say) is never guessed at: what can be placed is applied and the rest is named for
  you, or the paragraph is left alone. A paragraph you have edited since sending is found by its wording.

The round trip needs Pandoc; tracked revisions need Microsoft Word.

The nine lookups are the methods of `kb.Kb(wiki)`; both the MCP server and the JSON routes call them. Requests
not addressed to a local name, and browser requests from another site, are refused. Batch tools (`build`,
`discover`, `dedupe`, `facets`) stay separate commands.

## The app

`web/` is the app: React, Vite and TypeScript. The service serves the built app at its root address, so
`litwik service --open` starts everything and opens it in the browser.

```
cd web
npm install
npm run build        # type-checks, then writes web/dist
npm test             # unit tests (Vitest)
npm run dev          # development: the app on port 5173, with /api passed to the service on 8765
```

What it has so far:

- **Overview**: what the wiki holds, and its tags.
- **Library**: every work in scope, filtered by tag, year and kind, or ranked by closeness to a description.
- **Search**: verbatim passages and figure legends; first-stage hits show at once and the reranked order follows.
- **Reader**: a paper's parsed text with passage IDs, its figures, its PDF and its wiki page, beside the related
  works: similar by content, cited by, cites, and the reference list.
- **Wiki pages**: the wiki's own pages, with links, callouts and embedded figures.
- **Write**: documents that cite the corpus. A Markdown editor with a live preview, a panel that finds passages
  for a claim and inserts the citation, figures from cited papers or your own files, a sentence-by-sentence check
  against the corpus, and export to Word and PDF. The chat pane can read the draft and its answers can be inserted.
  The Review tab sends a round to co-authors as a Word file, takes in the copies that come back, and shows each
  tracked change and comment to accept, reject or resolve; accepted changes are merged into the draft.
- **Ask**: a chat pane that stays open beside every view. Answers stream in, tool use is shown, and passage IDs
  and page names in an answer are links into the reader and the wiki.

The app only reads the wiki and the knowledge base; it writes your documents, and a Claude Code chat that you set to
"may edit" can change files after asking. Node.js is needed to build it,
not to run it.

## Install

The package needs Python 3.12 or later, and a CUDA build of PyTorch for the embedding and reranking models.

```
pip install -e .
```

## Tests

`tests/test_versions.py` covers the preprint and version-of-record file rules and the preprint upgrade
(132 checks). It works in a temp folder with a faked network, but its fixtures are real JATS XML files in the AC
wiki's `raw/papers`, so it needs that wiki:

```
litwik's Python, with LITWIK_WIKI=ac:  python tests/test_versions.py
```

`tests/test_service.py` covers the service (58 checks): two wikis in one process, every JSON route, the local-only
rule, MCP over HTTP, and a search sent to a freshly started server. It reads the AC wiki's knowledge base without changing it, builds a second small wiki in
a temp folder, and needs the GPU models. Its last line reports search timings.

`tests/test_documents.py` covers the writer (34 checks): documents in a temp folder, citations and figures from the
AC corpus, the sentence check, and export with the real Pandoc and Word. The lookup by DOI is replaced by a
stand-in.

`tests/test_review.py` covers the Word round trip (55 checks): the anchors, the merge into Markdown, reviewed
copies made by editing the XML as Word records changes and, when Word is installed, by Word itself with change
tracking on, and a revision sent as tracked changes through Word's Compare.

`tests/test_agents.py` covers the chat agents (32 checks) with a fake model endpoint and a stand-in for the Claude
client, so it spends nothing and needs no sign-in. `LITWIK_TEST_CLAUDE=1` adds one real, read-only message through
your signed-in Claude Code.

## What is still specific to the AC wiki

The move made paths, files, models, keys and names configurable. Three pieces of topic logic are still in code:

- `facets.py`: the shape of the in-scope rule (`rule_parts`: auditory, other systems, brainwide, method), the
  fallback rule `DEFAULT_RULE`, the theme map `TAG_OF`, and the sensory-system table in the tag report.
- `tag_audit.py`: the failure modes it samples for (`TARGETS`) and the species map (`SPECIES_TAG`).
- `workflows/`: the screening prompts are Claude Code workflow scripts, so only Claude Code can run them.

Also still to do: fixtures of this repo's own for the tests, and embedding models chosen in config without a code
change (`EMBED_MODELS` in `common.py`). Search and the nine lookups take a wiki explicitly, so the service holds
several; the batch tools still read the active wiki once, when they are imported, and so run one wiki per
process.
