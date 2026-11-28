# litwik

Tools that build and serve an LLM-maintained literature wiki and the knowledge base under it: fetching and parsing
papers, hybrid search, an MCP server for agents, discovery and screening of candidates, deduplication, and a
structural lint for the wiki pages.

The app in the browser (`litwik service --open`): a library with a map of its works, search, a reader, a chat and a
writer.

![Half a minute of the app. Tags picked on the Library's map colour their works, and the work under the pointer shows its title. In the writer the side bar is put away, a sentence is typed, a picture's wrapping is changed from its right-click menu, and the flame switches the lights on.](docs/media/teaser.gif)

**The Library's map**, with one tag picked: the songbird studies stand apart.

![The map of every work in scope, lights out. The songbird studies are picked by tag and stand apart in blue, as one group.](docs/media/map.png)

**The writer**, beside the chat.

![A draft on a page like Word's: a title, a figure with the text wrapped around it, and citations from the wiki. The chat is on the right.](docs/media/write.png)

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
ac = "~/Wikis/ac"
```

## Starting a new wiki

A wiki starts from a title and a sentence on what it is about. Two ways, with the same result:

- **In the app.** `litwik service --open`. On a machine with no wiki yet the service still starts, and the app
  opens on a form: a title, a box for what the wiki is about (what to cover and what to leave out go in the same
  box), Database or Database + wiki, and **Build**. The short name follows the title and the folders have a usual
  place (`Wikis/<name>` in your home folder, the knowledge base under `~/.litwik/kb/`); both can be changed under
  the line that shows them. Build makes the wiki and starts its build; the rest of the service starts around the
  new wiki at once, without a restart. Later wikis are made with the same form: "New wiki…" at the end of the
  list of wikis. A folder that is already a wiki is added from the same page.
- **From a terminal.** `litwik new "Sleep and memory" --about "How sleep stages and replay consolidate memories."`
  with `--coverage`, `--name`, `--folder`, `--kb-dir` and `--search-only` as options; what is left out is asked
  for. Then `litwik service --open`.

A new wiki's setup is a first draft: scope rules made from the sentence, no searches, the one in-scope question,
no tags. Filling it in is the real work of starting a wiki. The app does it in one run and asks nothing on the way.

**Build** (`/<wiki>/build`; a wiki made in the app opens on it, and so does any wiki nothing is built for yet).
The page holds the scope (the box with what the wiki is about, and under it what the draft will fill in: the
rules, the searches, the questions and tags, the filters), Database or Database + wiki, the two models, one button
and a bar. One press of **Build** does the rest:
- The agent chosen on the page (the wiki builder, `[seats.reading]`) drafts the whole setup from the title and
  your words: it writes the scope rules, tries searches against each source and keeps the ones whose first titles
  are on topic, proposes tags with the questions that assign them, and saves each part as it goes. It asks
  nothing: open points are decided by the stated goal. Of what you wrote, the first sentence is the topic (told to
  the screening as "a knowledge base on ...") and the whole text is the brief the draft works from.
- When the draft is ready the wiki's first update begins by itself (below): the searches, the decision model's
  verdict, duplicates, tags, full text and the checks, each step when it is due. The bar's first stretch is the
  draft, the others the lines of the update; the stretch in hand glows while it runs, and the count of searches
  tried moves under it during the draft. Leaving the page does not stop it.
- Nothing is put to you in between. The draft ends with a summary (what is in and out in plain words, example
  titles on each side taken from the tried searches, at most three open choices, each with the option the rules
  already follow as its default); it is kept in `config/start.json` and marks the draft as ready, and the page does
  not show it. The defaults stand. What the draft wrote is on the page, in the parts under the purpose, and can be
  changed there at any time ("Build, Database and Wiki", below) or through the chat, which has the setup as tools.
- The first screening is billed by use when the decision model is. Build does not stop for it: the month's limit
  holds it (Database), and the page shows the month's spending beside the counts once there is any.
- A draft that fails, or a step of the update that fails, is one line under the bar, and the button reads
  **Try again**. Stop ends either.
- The run is a chat mode of its own, `setup` (`agents.py`): only the setup's tools can change anything in it, they
  save without asking while the wiki has no candidates, and Claude Code's own question tool is turned down. Once
  candidates are in, a setup run changes nothing; the scope is then changed on Build by hand, or in the chat.
- Tried on 2026-11-24 with Claude Code (Sonnet) on a new wiki about grid cells: seven minutes, 29 searches tried
  and 18 kept, 8 tags, three open choices, no question and no approval asked; about 0.9M tokens.

**By hand.** Every part of the setup can be written on Build instead of drafted: change the rules, a search or a
question before the first press and Build takes the scope as you wrote it. The setup is also plain files in the
wiki's folder (`config/scope.json`, `config/facets.json`), read by the tools.

**In the chat, for a wiki that is already being built.** The agent has the setup as tools (`buildtools.py`):
- `setup_status`: what the wiki holds and what is still to do, in order, with a line on what a good version of
  each part looks like;
- `read_scope`, `read_questions`: a part in full, each source with its own query syntax;
- `try_search`: what a search finds in its source (the count and the first titles), before it is saved;
- `save_scope`, `save_questions`, `save_checks`: fill a part in. Only a chat with "Let it change ..." switched on
  is offered these, and each call is put to you first, in words: the new rules, the searches and questions added,
  changed or removed, the stored answers a rewording would set aside, and the agent's reason. A save goes through
  the same checks as a save by hand would and keeps the version it replaces;
- `start_summary`: the account of the wiki that a draft ends with.

A read-only chat proposes in its answer and saves nothing: it writes no file of the wiki's or yours (Claude Code
keeps only its own record of the conversation, in its folder). The agent starts no update and no step, and handles no key:
those stay with you. When Claude Code asks you something in a chat, its questions appear as a card: options to
pick, one or several, and a field for your own words; Skip has it ask in its reply instead. A change the checks
would refuse (a badly named option, an unknown source) goes back to the agent with the reason and is not put to
you. Your account of goal and coverage is kept in the scope file (`brief`) and is the purpose shown on Build.

What only you can supply (a key for OpenAlex, a decision model's key) shows as one line on Build and on Database
while it is missing, with the field to paste it into, and never stops the rest.

## Running the tools

```
litwik [--wiki NAME_OR_PATH] <tool> [arguments]
```

Without `--wiki`, the wiki is the one the current folder is inside. `litwik` alone lists the tools,
`litwik new` makes a wiki, `litwik wiki` shows the active wiki's settings, and `litwik <tool> --help` shows a
tool's own arguments.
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
litwik service [--port 8765] [--only NAME ...] [--open] [--online] [--idle MINUTES]
```

One process holds the embedding and reranking models and serves every wiki registered on this machine, on this
computer only (127.0.0.1):

- `/api/...`: JSON for an app. `/api/wikis` lists the wikis; under `/api/wikis/<wiki>/` are `stats`, `search`,
  `papers`, `papers/<citekey>` (with `/related` and `/passages`), `passage`, `figure`, `figure/image`, `pages`,
  `pages/<slug>`, and the POST routes `citations` and `check-draft`. `search?rerank=0` returns the first-stage
  hits without the reranker; `search?layer=wiki` or `layer=both` searches the wiki's own pages too (below);
  `tag=`, `prefer=`, `year_from=` and `year_to=` filter and boost by the papers' tags, which `search/filters` lists.
- `/mcp/<wiki>/`: that wiki's MCP server over HTTP, the same tools `litwik server` gives over stdio: the knowledge
  base's nine (search, passages, papers, figures, citations, draft check) and the Library's five (below). An
  agent that connects here shares the loaded models instead of starting its own copy.

- `/`: the app (below), when it has been built.

**What it answers.** Only requests addressed to this computer (127.0.0.1, localhost, ::1). A request that changes
something (POST, PUT, DELETE: the `citations` and `check-draft` routes, `tools/<name>`, the PDF routes) must carry
the header `X-Litwik` with any value, or post JSON (`Content-Type: application/json`), as the app, `litwik server`
and the app's chat do; a script that calls the service does the same (`curl -H "X-Litwik: 1" ...`). A browser page
on another site can send neither without asking the service first, which it never allows, so it cannot make the
service act; the routes under `/api/` and `/mcp/` also refuse what a browser marks as coming from
another site, and files served from them that a browser could run (HTML, SVG, XML, scripts) are sandboxed and
offered as downloads. MCP clients that post JSON to `/mcp/<wiki>/` need no header. Litwik's browser extension
hands over PDFs on its two routes without it, by its own origin.

**Models are held only while they are used.** A process loads the two models at its first search (the service at
its start, so the app's first search is quick) and lets them go after ten minutes without one: their memory on the
graphics card and in the process is given back, and the next search loads them again, which takes about six
seconds. `--idle MINUTES` sets the wait for the service and `LITWIK_IDLE_MINUTES` for any tool; 0 keeps them
loaded. `/api/health` says `loaded`, `idle` or `loading` for each model, and the app shows it in its rail.
`litwik server`, the MCP server each Claude session starts for a wiki, loads nothing when it starts: most sessions
never search, and five idle servers once held 17.7 GB on a 16 GB machine.

**One process holds the models for every session.** While the service runs, a session's `litwik server` passes the
tools that need the models (`search_literature`, `find_citations`, `check_draft`, `search_works`) to it, over
`POST /api/wikis/<wiki>/tools/<name>`. The service runs the very same method and the answer comes back unchanged,
so an agent sees no difference; everything else (passages, papers, figures, the Library's lists) the session's
server reads from the database itself.

| One session's server (measured 2026-11-23, AC wiki) | Memory committed | In RAM | Graphics card | First search |
|---|---|---|---|---|
| passes its searches to the service | 0.57 GB | 0.09 GB | 0 | 1.4 s |
| searches itself, models loaded | 8.28 GB | 3.78 GB | 2.51 GB | 13.5 s |
| searches itself, models let go after idling | 5.65 GB | 3.42 GB | 0.17 GB | 6.4 s |

- A server finds the service at `LITWIK_SERVICE` (default `http://127.0.0.1:8765`; `off` turns this off) and uses it
  only when its `/api/health` lists this wiki under the same folder and says it takes tool calls. It looks again at
  most every half minute, so a service started or stopped while a session is open is noticed.
- When no service answers, or a call to it fails, the server does the search itself, with models of its own as in
  the table's second row. Nothing is lost but memory.
- Sessions then search with the service's code and models: after an update, restart the service.

Beyond the ingested corpus, `/api/wikis/<wiki>/works` serves every work screened into scope from the candidates
table (`works.py`): a filtered or similarity-ranked list, one work in full, `similar`, and `citations`. A paper
also has `similar`, `references` and `pdf` routes.

**The Library for agents** (`works.LibraryTools`, published by the MCP server and by the app's chat). An agent can
ask what is in scope, not only what has been read:

- `library_overview`: how many works are in scope and how many stand at each stage (in scope only, full text on
  disk, searchable, in the wiki), the tags in use and the years covered;
- `list_works`: the works matching words in the title or journal, the name of any author, tags, years or a stage,
  sorted by citations, year or title, with the number that match;
- `search_works`: works ranked by how close their title and abstract are to a question, which finds work the
  full-text search cannot see yet; it can be kept to a stage, such as the works not read;
- `get_work` (every author, abstract, tags, links, how it was screened) and `similar_works`.

Every row carries the work's stage, and the descriptions say that a work known by title and abstract only can be
named but not quoted.

**Authors.** The candidates table has room for a work's first author. Every author is kept in the table
`work_authors` (one row per record: a JSON list of names in the paper's order, and the source it came from), so a
work is found by any of them: the Library has an Author box, `works?author=` and `list_works(author=...)` take a
name, and a work's row shows the first two authors, the last and how many there are.

- A record brings its authors with it from now on: OpenAlex and Europe PMC both send the whole list with a record,
  and `discover.py` stores it when the record is inserted (or found again without one).
- `litwik discover authors` fills in the lists that are missing, for the works in scope (`--all`: every candidate
  record; `--limit N`; `--retry` asks again about the works no source had a list for). In order: a paper read in
  full has its own list in the index; Europe PMC answers by PubMed id, preprint id and DOI (free, no key); OpenAlex
  is asked for the few left. It is a step of the pipeline's first stage.
- A name is matched by the start of its words, accents aside and in any order: "schneider" or "schneider d" finds
  both "Schneider DM" and "David M. Schneider", which is how the two sources write one person; "li" finds Li and
  Lin and not Oliver.
- Names are text, not people. Nothing merges two spellings of one author or separates two authors who share a
  name, so there are no author pages and no counts per author. OpenAlex gives the first hundred names of a longer
  list. A work whose list has not been filled in is found by its first author only; `library_overview` says for how
  many works every author is recorded.

`/api/agents` and `/api/agent/...` serve the app's chat pane (`agents.py`). Two kinds of agent answer through
one interface:

- **Claude**, in one of two ways, both driven through the Claude Agent SDK. `claude` works through the Claude Code
  you installed and signed in to yourself (`claude auth login`, in a terminal of your own): litwik has no sign-in for
  Claude, starts none and sees none. `claude-api` runs the agent program the SDK brings with it on an Anthropic API
  key of your own (pasted in under Agents, kept in `~/.litwik/keys/anthropic_key.txt`, or `ANTHROPIC_API_KEY`), so
  it needs nothing else installed; it is billed to your Anthropic account by use and counted against the month's
  limit. Either way it runs in the wiki's folder with the wiki's CLAUDE.md and this service's knowledge-base tools,
  under the same limits. A chat is read-only unless you tick "Let it
  change ...", and then every edit asks first. It runs no commands, starts no agents of its own and schedules
  nothing. It reads only the wiki's folder, the documents folder and the folders linked to a document, never a key
  file or a file on a network share; it changes a document with its document tools, and writes, when allowed and
  asked, only files of the wiki's folder other than its settings, sources, topic files, instruction files and
  dot-files.
  **Full tools** is a second switch in the pane, off unless you tick it, for when you want the chat to work as a
  Claude Code session in the wiki's folder does: it then has the program's own tools (commands, code, the web, agents
  of its own) and asks as Claude Code asks. Every change to a file, a read outside the wiki's folders and an agent of
  its own are each put to you first, and so is a command, except the few Claude Code takes for harmless and runs
  unasked in any session (a version check, a listing); reading inside the wiki's folders is not asked about. It still never reads or writes
  a key or sign-in file with its file tools, refuses a command that names one, writes nothing in Claude Code's,
  litwik's or the knowledge base's folder, schedules nothing and loads no Claude Code settings from the wiki's
  folder. What a command you allow does is yours to judge: text the chat has read (a paper, a page, a linked file)
  can ask it for a command, and the prompt is where you see it.
- **OpenAI-compatible endpoints**: OpenRouter, Ollama, a llama-server such as the one Unsloth starts, or any
  other. litwik runs the tool loop and offers 24 read-only tools (the knowledge base's lookups, the wiki's
  pages, the Library, the documents you are writing and the files linked to them). These agents never edit the
  wiki's files.

**Which knowledge a message is put to.** The pane's "Ask" control chooses, for each message: *Auto*, *The wiki* or
*The papers*. The wiki's pages are an agent's synthesis of the papers: best for getting oriented, for what is
already concluded, for recorded contradictions and open questions. The papers' own text (retrieval over the full
text) is best for exact findings, numbers, methods and anything to cite.
- *Auto*: the agent gets both systems' tools. Each tool's description says which system it belongs to and what it
  is best for (`search_wiki` and `search_papers` in place of one search with a `layer` argument), and the agent
  is told to confirm in the papers what it takes from the wiki before citing it.
- *The wiki* or *The papers*: the agent is told so and gets only that system's tools; a tool of the other system
  is refused with the reason. The Library's lists go with the papers; its overview, like the corpus's size, is
  offered either way. For Claude Code, which also has its own file tools, a hook before every tool call
  holds it to the choice: its search is kept to that layer, the other system's tools and files are refused.
  The choice never grants anything the chat's permissions would not.
- The choice can change from one message to the next in the same chat. "The wiki" needs the wiki's pages indexed
  (the Wiki page's Refresh does it); until then the agent lists and reads pages instead.

Either kind can change the documents you write, in a chat you let make changes: `document_outline` gives a draft
block by block with ids, and `edit_document` inserts, rewrites or deletes blocks, adds a citation after given
words, or places a picture with its caption, width and text wrapping. Every change is put to you in words first
(Allow or Refuse), the draft as it stood is kept in the document's history, and the editor shows the result at
once. A read-only chat is not offered the tool. The switch holds per message, not per chat: a turn's request may
carry `"mode": "read"` or `"edit"`, the conversation goes on, and Claude Code is told once at the head of its next
message that it may now make changes, or no longer may.

Agents are listed in `~/.litwik/agents.toml` on top of the built-in ones (`claude`, `openrouter`, `ollama`,
`llama-server`); see the top of `agents.py`. A key lives in a file under `~/.litwik/keys/` or in an environment
variable, is read when a request is sent, and is never returned by a route. What an agent reads goes to its
provider, and the pane says which.

`/api/connections` serves the app's Agents view (`connections.py`): everything a seat can be given to, as one list
for the computer. It says what state each connection is in and what to do about it, takes a pasted key
(`PUT .../<id>/key`) and checks it without billing anything (`POST .../<id>/check`), adds, changes and removes
OpenAI-compatible endpoints in `agents.toml` (`PUT` and `DELETE .../<id>`), and lists the models a connection
offers for a seat with their prices (`GET .../<id>/models?use=chat|reading|decision&q=`). OpenRouter's list is its
public one, asked for without the key and kept for ten minutes: the most used tool-capable models for the chat
and the wiki builder (the `reading` use), and for the decision seat its decision models by their Decision Index, then language
models. Each offer carries a rough cost of one unit of work (1,000 candidates, a paper read in full, a question
with a few searches) under an assumption the answer states. There is no route that signs anyone in: for Claude on
your own sign-in the list carries the command (`claude auth login`) for you to run in a terminal of your own, and
litwik sees no account, password or token. (Until 2026-11-27 a Sign in button opened a terminal for it; Anthropic's
terms let a person sign in to their own unmodified Claude Code, and do not let another product offer that sign-in.)

`/api/wikis/<wiki>/documents` serves the writer (`documents.py`). A document is a folder under the wiki's documents
folder (`[writer] dir` in wiki.toml; by default `<Documents>/litwik/<wiki>`): `draft.html`, `document.json` (title,
citation style, page setup with header, footer and page numbers), `refs.json` (the bibliography in CSL-JSON, each
entry looked up by DOI), `figures/`, `context/`, `exports/` and `reviews/`.

- **The draft is formatted, not marked up.** `draft.html` is what the app's editor writes (`richdoc.py` describes
  it): paragraphs with their alignment, indents, spacing and line height, runs with their font, size and colour,
  lists, tables, figures with captions, page breaks. Every block carries an id that stays with it. A citation is
  an element naming one or more works and, for each, the passage it rests on (`key#p12`); the passage is used to
  check the sentence and to link to it, and never appears in an export. A document made earlier with a Markdown
  `draft.md` is converted the first time it is opened.
- **Footnotes.** A footnote is an element that holds the note's own text (with bold, italic, links and citations),
  kept where its number stands in the text, with an id of its own. Notes are numbered in the order they come.
  A word count is of the text; footnotes are counted apart. To an agent a footnote reads `^[the note's text]` in
  its block and is also listed as a block of its own, so `edit` can add one (`footnote`), rewrite it, cite inside
  it or delete it by its id.
- **Pages.** The editor shows the document as pages of the paper size and margins set for it, each with its
  header, footer and page number. Text goes from one page to the next line by line as you type. The pages follow
  Word's rules, so that they hold what Word's will: line spacing is counted in lines of the font (1.5 lines of
  12-point Times New Roman is 20.7 points, not 18), a paragraph is not divided so as to leave a single line alone
  at the foot or the head of a page, a heading stays with what follows it, a table is divided only between rows,
  a picture is not divided, and a forced page break ends its page. A footnote stands at the foot of the page its
  number is on, under a short rule. A note too long for the room there is divided as Word divides it: at least two
  of its lines stay under its number, the rest stand first among the next page's notes under a rule as wide as the
  text, and at least two lines go over. A line that cannot keep two lines of its note goes to the next page with
  it; the lines Word keeps together (the first two of a paragraph, its last two) are taken as one with all their
  notes. The rules were set against Word's own layout of test documents, line by line, in four fonts and at four
  line spacings, from Word's positions and from the PDFs it saves:
  - lines break at the same words: a space at the end of a line hangs past the margin, letters are not kerned, and
    a note's number never begins a line or parts from the number beside it (every one of 545 lines in three of the
    documents begins with the word Word begins it with, and 70 of 71 long footnotes break where Word breaks them);
  - above a page's footnotes Word keeps one single-spaced line of the body font, for the rule. The page's last
    line stands above it whole, with its line spacing, and a paragraph that ends there keeps the space after it
    too;
  - on a page without footnotes the extra spacing of the last line may hang below the text area;
  - the space around a table cell's text and after a list, a picture's own line, and text that follows a wrapped
    picture to the next page are as Word sets them;
  - sizes are added up as Word adds them. The browser sets each line a 64th of a pixel or so off its nominal
    height, which over a page comes to a third of a point; the editor measures that and counts it out, and
    measures each font's own line height to five decimals.

  All ten test documents now have Word's pages exactly: the same text on every one of 144 pages, every footnote
  on the same page, and every divided note divided at the same line (14 of them). What
  can still differ: a line that fits or fails by a few hundredths of a point can fall the other way (one line of
  one footnote in these documents: a word that fits by 0.06 of a point and that Word takes over), and what
  follows it moves; a note longer than a whole page is not divided a second time; and a note whose number stands in
  a table is kept with its row.
- **Citations as the style sets them.** While you write, each citation reads as the document's citation style
  sets it, "(Schneider et al. 2014)" or a raised number, and the reference list stands after the text, so the
  lines and pages on screen are those of the export. The service formats them with the same call the export uses
  (`POST /api/wikis/{wiki}/documents/{doc}/citations` with the citations as they stand in the editor; Pandoc's
  citation processor, any CSL style) and the editor asks again half a second after a citation, the style or a
  reference entry changes, keeping what it shows until the answer comes. The list is not part of the document: it
  follows the citations, cannot be written in, and is paged with the text. A switch beside the citation style,
  **As in the style**, turns this off: citations then show as short labels and the list is left out, and the pages
  are no longer the export's. Without Pandoc, citations are plain author-year, as in the export, and the switch
  says so. What it took to make the pages agree with Word's, in two test documents of 65 citations each, one
  author-date and one numbered (17 pages, 22 footnotes, every line of both reference lists):
  - raised and lowered text is 65% of the text's size, to the nearest half point (8 points in 12-point text, 6.5
    in 10-point; measured in Word's PDF at thirteen sizes), and does not make its line taller;
  - in a numbered style each entry is its number, a tab, and the entry at the hanging indent. The Word file has
    the same (it had two spaces after the number before);
  - a line may hang below the text area by its own extra spacing only, so the last line of a reference entry, set
    at 1.2 lines in a document at 1.5, goes to the next page sooner than a line of the text would;
  - the first words of a paragraph with a hanging indent are kept together. Alone, a first word narrower than the
    indent found room beside the gap between two pages and stayed behind there.
- **Linked folders.** A document can link folders that lie elsewhere: a manuscript's working figures, the code of
  its analysis, notes (the Files tab beside the page; `folders` in `document.json`; `linked.py`). They are read where
  they are and never written to. The tab lists their files, puts a picture into the draft (a copy goes to the
  document's own `figures/`; a TIFF, a bitmap or the first page of a PDF figure becomes a PNG) and hands a file to
  the chat. The chat's agent has the same reach with four read-only tools, in every chat and with every kind of
  agent: `list_linked_files`, `read_linked_file` (text and code, a notebook's cells with what they printed, a Word
  document's paragraphs, a PDF's text through Poppler), `search_linked_files`, and `view_linked_image`, which shows
  the picture to a model that takes pictures and tells one that does not its size only. `edit_document` inserts a
  linked picture by its name (`"linked": "Figures/fig2.png"`). A file is named `<folder name>/<path inside it>` and
  nothing outside a linked folder can be named. What an agent reads from a linked folder goes to the model that
  runs the chat, as everything it reads does; these are the user's unpublished files, and the agent is told to say
  which file a statement comes from and never to cite them as papers.
- **Header, footer and page numbers** are settings of the document, not text in it: a line at the left, the centre
  and the right of the header and of the footer; the page number in either, as `1`, `Page 1` or `1 of N`, counted
  from a number you choose; and a first page that carries none of them.
- **Export is litwik's own.** `docxwrite.py` writes the .docx directly (a .docx is a zip of XML defined by a
  published standard): direct formatting, the named styles (Title, Subtitle, Heading 1-3, Caption), lists, tables,
  embedded pictures, paper size and margins, footnotes (`word/footnotes.xml`), and a header and footer whose page
  numbers are fields Word fills in. What the editor shows is what Word shows; the page a line or a footnote falls on
  is in the end Word's to say (see Pages). Table rows are marked not to divide across pages, as on screen. Citations and the reference list are formatted by
  Pandoc's citation processor in any CSL style (without Pandoc they are plain author-year), and the editor shows
  them the same way while you write (see Citations as the style sets them). The PDF is the one Word makes from
  that file.
- **Check** scores each sentence against the passage or paper it cites and finds a passage for uncited sentences
  the corpus covers. **Support** does the same for one claim: the passages that could be cited for it, best first,
  each with the reranker's relevance and whether that is a strong, plausible or weak fit against the calibrated
  cutoff, and works in scope that are close by abstract. The score is `search.coverage`: the sentence against the
  passage's own text, a long passage read in pieces, without the paper's line the search ranks with. With that line
  a passage of any paper on the topic looks close, which is wrong for asking whether the corpus covers a sentence.
  `litwik calibrate` sets the cutoff on the same score.
- **Import from Word.** "Import from Word" on the Write page makes a new document from a .docx (`docxread.py`, the
  reverse of the export, reading the file's XML directly). It carries over what the writer has a place for:
  paragraphs with their alignment, indents and spacing; Title, Subtitle, Heading 1 to 3, Caption and Quote; bold,
  italic, underline, strike-through, superscript, subscript, font, size, colour and highlight; bulleted and numbered
  lists, nested; tables with merged cells and column widths; pictures, as figures with the caption that follows
  them; footnotes and endnotes; links; and the page: paper, orientation, margins, body font, line spacing, a simple
  header and footer and the page number. A style the writer does not have is read for the formatting it gives,
  through the styles it is based on. The Word file is kept in the document's folder under `imported/`.
  What is not carried over as it was is said once, when the document first opens, and kept beside the file as
  `<name>.notes.txt`: tracked changes are taken as accepted and comments left out; citations a reference manager
  put in (Zotero, Mendeley, EndNote) stay as the text Word showed and are not linked to the wiki's papers; equations
  become plain text; text boxes become ordinary paragraphs; a table of contents is left out. An old `.doc` is
  refused with the advice to save it as `.docx`. A reviewed copy of a document you sent out is not imported this
  way: it goes back through the Review panel, which merges it into the draft.
- **Versions.** A copy of the draft is kept in `history/` every ten minutes while you write, and before an agent,
  an edit tool or a review change alters it; any of them can be brought back.

`/api/wikis/<wiki>/documents/<doc>/reviews` serves the Word round trip (`review.py`, standard library only: it reads
the .docx XML directly):

- **Send.** A round writes `reviews/round-N/sent.docx`, in which every block carries a hidden bookmark
  (`_lw_<block id>`), and keeps what was sent. With `tracked`, Word's own Compare writes `tracked.docx`, which
  shows what changed since the previous round as tracked changes.
- **Receive.** A copy that comes back is filed under the round it was made from and read into items: an edited
  paragraph (tracked or not), an added paragraph, a removed one, a comment with the text it is on. Table cells and
  list items are blocks of their own; the reference list has no bookmark and is matched by its text. Footnotes are
  read from `word/footnotes.xml` as blocks of their own, each with its bookmark; a footnote whose bookmark Word's
  Compare dropped is matched by its wording. A footnote's number is not a change. A number the reviewer deleted is
  an edit that takes the footnote out when accepted; a footnote the reviewer added is shown and left for you to
  put in.
- **Decide.** Accepting an edit carries it, word by word, from Word's plain text into the block of the draft,
  keeping its formatting and leaving citations as they are. A change with no certain place (inside a formatted
  citation, say) is never guessed at: what can be placed is applied and the rest is named for you, or the block is
  left alone. A block is found by its id, so it does not matter how much you have edited since sending.

Tracked revisions need Microsoft Word.

The nine lookups are the methods of `kb.Kb(wiki)`; both the MCP server and the JSON routes call them. Requests
not addressed to a local name, and browser requests from another site, are refused. Batch tools (`build`,
`discover`, `dedupe`, `facets`) stay separate commands.

### Two layers in the search: papers and the wiki's own pages

A wiki outgrows its index: at a few thousand papers no agent can read `index.md` to find the page on a topic.
So the wiki's pages are searchable too, in a layer of their own beside the papers' passages.

```
litwik wikiindex [PAGE ...] [--all] [--no-embed]      (python -m litwik.wikiindex where it is not registered)
```

- Every page under `wiki/` is split at its headings; each section is one entry, long ones cut into pieces of a
  passage's size. IDs are `wiki:<page>#<section-slug>` (`#top` for the text before the first sub-heading,
  `#<slug>.2` for a later piece). Each entry carries the page's frontmatter `type` and `title` and its heading
  path. Text between `<!-- litwik:generated start -->` (which may name its block, as in
  `<!-- litwik:generated start: findings -->`) and `<!-- litwik:generated end -->` is left out, so a table a tool
  compiles does not drown the prose. `index.md` is not indexed.
- Only pages that changed are indexed again (a hash of the page without its generated blocks), and pages that
  are gone leave the search. `wikiindex.index(pages=None, force=False)` does the same from code.
- The entries live in tables of their own (`wiki_pages`, `wiki_sections`, `wiki_fts`, `wiki_vec`): rebuilding
  papers never touches them, and `list_papers`, `get_paper`, `related_papers` never see them. `corpus_stats`
  counts them apart (`wiki_pages`, `wiki_sections`).
- `search_literature` takes `layer`: "both" (its default), "paper" or "wiki", and `page_types` to ask for some
  kinds of page. Each layer is retrieved on its own (full text and embeddings), and the candidates are reranked
  together. Every hit says its `layer`; a wiki hit gives its page, type, title and section. `get_passage` takes
  a wiki ID and returns the section with its neighbours on the page.
- The paper layer is ground truth and the only layer anything is cited from: `find_citations`, `check_draft`,
  the writer's citation finder and the retrieval score on the gold set search papers only. A wiki hit is the
  wiki's synthesis: the way to the page, whose own citations are what to follow.
- A knowledge base with no wiki pages indexed answers exactly as before.

### What is searched: a paper's own text, about its work

A search returns passages as the paper's own words, and claims rest on them. A paper's files hold other text too, and text
about the paper rather than its work. The parser marks both by their kind (`owntext.py`, `parse.py`, `pdftext.py`), and the
search leaves them out:

| kind | what it is |
|---|---|
| `review` | peer-review files, replies to the reviewers, reporting forms; the review sections of an article's XML, and the figures and tables of its sub-articles; what a journal prints of the review with a PDF |
| `back` | back matter: acknowledgements, funding, contributions, competing interests, where the data and code are, whom to ask for materials, publishers' notes, statements on AI; and the stamp a preprint server prints on every page |

A marked passage keeps its row, its ID, its text and its place in the document. It is read by its ID (`get_passage`,
`get_figure`, the app's reader), and its kind says what it is. It has no full-text entry and no vector, so no search, citation
suggestion or check of a draft can return it, and claim extraction is not given it. A claim that rests on one keeps its passage.

- **Undo.** `[search] leave_out` in `wiki.toml` names the kinds (both, when it says nothing). `[]` searches everything, `["review"]`
  puts back matter back; `litwik build --index-only` then makes the entries and vectors that are missing, and no others.
- **An index made before this** (2026-11-24): `litwik build --mark [KEY ...]` gives the passages there are their kinds. It builds
  and embeds nothing and touches no claim; a passage that the parser would read otherwise now keeps its text and is named.
  2,975 papers take 2.6 minutes.
- **What is marked is said.** `litwik build`, `litwik build --mark` and `litwik ahead index` name the files and sections they took
  for reviews, replies or forms, paper by paper (back matter is only counted); `litwik parse <citekey>` says it without indexing:

  ```
    zhang-2019-...: not searched, not the paper's own text: zhang-2019-...-supp-2.pdf (peer review, 207 passages)
    lai-2021-...: not searched, ...: section 'Synthesis' (review, 33 passages); section 'Author Response' (reply to the reviewers, 368 passages)
  ```

How it is known, by what a file or a section says and never by a file's name, since publishers number supplements as they like:

- **Supplements.** A peer-review file or a reply to the reviewers opens as one ("Peer Review File", "Reviewer #1
  (Remarks to the Author)", "Dear Dr. Smith, dear reviewers") and speaks of reviewers at least once in a thousand words;
  without such an opening it takes four in a thousand. A reporting form (Nature's reporting summary, eLife's form, MDAR
  and ARRIVE checklists, and the page a viewer shows for a form it cannot open) is known by a form's own sentences near
  its top. A supplement that repeats the abstract is a copy of the article, and has no passages.
- **XML.** Sub-articles (decision letters, reviews, replies) were never read; their figures and tables are marked ("Author
  response table 1" stood in the index as the paper's Table 1), and their references are not the paper's. Sections of the back
  matter that hold reviews or the reply to them (eNeuro's "Synthesis" and "Author Response") are marked when their title and
  their text both say so; a paper's own section called "Synthesis" stays.
- **PDFs.** What a journal prints of the review with the paper (eLife's reviewed preprints: the assessment, the public
  reviews, the reply) is known by its headings.
- **Back matter** goes by a section's whole title ("Data availability", "Funding and competing interests"; not "Data availability
  and quality"), and by its own title, not that of the section around it. "Additional information" and "Notes" go by their
  text. Significance statements, highlights, ethics statements and supplementary information are the paper's own. In a PDF,
  where a reference list or a legend may follow such a heading without one of its own, each paragraph has to read like it.
- **Markup** is taken out of the text. A formula is read once: its LaTeX source goes where MathML says the same, and is read
  as characters where it stands alone. The instructions of Word's fields go; a reference manager's data holds other papers'
  abstracts, word for word. Letters and numbers stay as they are.
- **A supplement's legend ends** at the next figure's label, the label of a table or a note, or a heading, and at the latest
  after 6,000 characters (what is embedded of a passage). What follows is text, and a label opens the next legend. A
  figure labelled more than once (a contents list, a page's foot) has the legend with the most running text.
- **Numbers stay.** Claims and documents cite `#p12` and `#s7`, so nothing is renumbered: a file that turns out to be the paper's
  own only changes its kind. Text that stood in another passage is numbered after everything else, and its row says where it
  stood (`passages.was`). The span check looks there too, and the claim is given the passage its words are in now. A paragraph
  with fewer words has fewer windows (`#p12.3` may be gone; `#p12` is what is cited).

Measured 2026-11-24 on the AC wiki. All 288 supplement files of its papers were read and labelled by hand: 44 are reviews or
replies, 45 are forms, and the recogniser takes exactly those; it takes none of the 2,899 articles' own texts for one. The
rule for back matter was put to all 75,623 sections of the XML files; every title it takes, and every title of an article's back
part that it leaves, was read. On the index of that day (2,975 papers):

| | before | after |
|---|---|---|
| passages that are searched | 192,333 | 176,383 |
| marked `review` / `back` | | 10,067 / 5,885 (1,882 of them stamps) |
| passages with LaTeX sources of formulas | 1,668 | 1 |
| longest legend of a supplement | 139,305 characters | 5,900 |
| gold questions, all papers: hit@1 / hit@5 / hit@10 / paper@10 | 0.584 / 0.837 / 0.886 / 0.964 | 0.590 / 0.837 / 0.886 / 0.964 |
| gold questions, the wiki's papers only: the same | 0.584 / 0.898 / 0.934 / 0.976 | 0.596 / 0.898 / 0.940 / 0.982 |
| passages of supplements among the first ten hits of the 166 questions | 71 | 38 |

No claim's verdict changed; 22 claims were given the passage their words are in now, and the eight that rest on a review, a reply
or a form keep theirs. Seventeen of 166 questions changed rank, eight up and nine down: one came into the first ten (99 to 7) and
one left it (10 to 11).

### Search at scale

A wiki's corpus grows from a few hundred papers to a few thousand. A search that only compares a question with every
passage then loses the right passage among ever more that look like it. The paper layer is searched like this:

- **A passage carries its paper** (`passagetext.py`). Each passage is embedded, matched by words and reranked with a
  line in front: the paper's title, short citation, species and areas. A paragraph rarely repeats what its paper is
  about; with the line, a question that says which study it means finds that study, and inside it the paragraphs
  compete on the detail asked for. What is stored and returned is the passage alone, verbatim.
- **Two stages**. The whole corpus is searched by words and by meaning; the first 300 passages of each list say which
  papers the question is about (each paper by its best passage), and the search is made again within the first 30 of
  them. Every paper counts alike, whether the wiki has read it or it was indexed ahead.
- **Candidates.** Four lists of 50 (words and meaning, over the whole corpus and within those papers) are fused by
  reciprocal rank, and the first 50 are reranked. The reranker's place counts four times the first stage's. Each
  further passage of one paper counts a little less (`REPEAT`), so that a broad question draws on many papers.
- **Vectors** (`vectors.py`). A vector is kept as its signs (128 bytes) and in half precision (2 KB). The signs are
  compared in memory and the nearest 2,000 scored exactly from disk: about 40 ms at 400,000 passages, where
  sqlite-vec's scan takes 1.1 s. There is no approximate index to build or keep in step.
- **Long passages and questions.** The reranker reads a passage longer than 2,200 characters in up to four pieces and
  takes the best. Nothing longer than 6,000 characters is embedded. (A 139,000-character legend once filled the
  graphics card, and left its paper without vectors.) A question of more than 16 words is matched by its 16 rarest.

**Filters and boosts** go by the tags of the papers' source pages (`species`, `area`, `state`, `cell`, `mod`,
`method`, or whatever prefixes a wiki uses) and by year. Nothing is filtered unless it is asked for.

```
litwik search "tone responses during running" --prefer area/a1                   puts such papers a little forward
litwik search "tone responses during running" --tag species/mouse --from 2015    leaves every other paper out
```

`search_literature` takes `boost` and `filters` (`{"species": ["mouse"], "area": ["a1"], "year_from": 2015}`: any value
in a field, every field). `/api/wikis/<wiki>/search` takes `prefer=`, `tag=`, `year_from=` and `year_to=`, and
`/search/filters` lists what there is. The app's search page has them under **Filters**. An unknown tag is an error
that lists the tags, never an empty answer. Papers' tags can be incomplete, so a boost is the safe choice: it leaves
nothing out. On the synthetic corpus below (hit@10): 0.910 without, 0.922 with a boost for the paper's species and area,
0.910 with one for another species and area (hit@1 0.578 and 0.560), 0.940 with a filter on its species and area.

**Keeping it up to date.** `litwik build` makes what a paper needs, finishes vectors that an earlier run left out, and
updates the paper index; `litwik claims publish` adds the new findings and tags to it; `litwik paperindex` does it by
hand. A knowledge base made before 2026-11-23 is brought over by `litwik build --index-only`, which parses nothing (12
minutes for 28,000 passages). Until then it is searched with its old vectors. The old vector table (`passages_vec`) is
left in place for processes started before the change; once none is running it can be dropped. `corpus_stats` counts
passages without a vector. A run with `--no-embed` makes no vectors and leaves those there are in use; the next run with
embeddings makes what is missing.

**Measuring it.** `litwik eval` asks the gold questions (`config/gold.jsonl`) and reports, for all of them and for each
set and kind: the answering passage among the first 1, 5 and 10 (`hit@k`), it or a passage beside it among the first 10
(`near@10`), the right paper among the first 1, 5 and 10 (`paper@k`), and how long a query takes. `--md` prints a table
for a digest with the change since the run before, `--misses` the questions that fail. The scores of every run are kept
in `<kb dir>/eval-history.jsonl`. A gold question is self-contained (it says which study it means), and its answer is
in the body or a legend, never in the abstract. Questions on a paper that has left the wiki are left out, with a note.
One passage is known to answer each question, so the scores are hit rates: how many of the other results would also
help, precision, is not measured.

**Whether the corpus covers a statement** is another question than which passage comes first. `check_draft`, and the
cutoff it reads its scores against (`litwik calibrate`), score a statement against a passage's own text
(`search.coverage`). The paper's line is left out of that: it makes any passage of a paper on the topic look close. The
cutoff has to follow the corpus, because the closest passage to a statement the corpus does not cover gets closer as it
grows: on the AC wiki's statements their 90th percentile was 0.07 at 11 papers and 0.62 at 281, and the first cutoff,
0.475, would have let three of the twelve pass. At 281 papers it is 0.729: none of them passes, and 7 of 176 covered
statements and questions fall below it.

Measured 2026-11-23 on the AC wiki's 166 questions. The synthetic corpus has 3,846 papers: the 281, and for each other
work in scope with a PMC record its real title and abstract, with passages made by interleaving the sentences of
related papers' passages (none from a paper a question is about, numbers changed). The model made the vectors of 43% of
these passages (27% for the search before); the others are predicted from the passages they were made of, and adjusted
to be found as often as the real ones.

| search | corpus | hit@1 | hit@5 | hit@10 | paper@5 | paper@10 | median | 95% |
|---|---|---|---|---|---|---|---|---|
| before | 281 papers, 28,319 passages | 0.428 | 0.783 | 0.880 | 0.970 | 0.976 | 763 ms | 987 ms |
| now | 281 papers, 28,319 passages | 0.596 | 0.898 | 0.934 | 0.970 | 0.976 | 692 ms | 872 ms |
| before | 3,846 papers, 400,674 passages | 0.392 | 0.675 | 0.747 | 0.892 | 0.928 | 2,758 ms | 4,883 ms |
| now | 3,846 papers, 400,674 passages | 0.578 | 0.867 | 0.910 | 0.952 | 0.970 | 1,093 ms | 1,333 ms |

"Before" is the code of the day before with the reranker's input cut at 1,024 tokens; uncut, it did not get through the
questions. The settings were chosen on the same questions. Of them, 50 are older (set v1) and several do not say which
study they mean: theirs fall as the corpus grows whatever the search does (hit@10 0.82 to 0.74, before 0.82 to 0.64),
and fewer of them are found in first place than before (0.30 against 0.40 at 281 papers). The 116 of set v2 stay (hit@10
0.983 at both sizes; before 0.905 and 0.793). Set v1 has 50 questions on 11 papers, and ten of its answer strings have at
most eight characters; v2 has one question on each of 116 papers, and no answer string shorter than nine.

What each part does (hit@10; the halves at 400,674 passages with the reranker's place counting three times):

| | before | neither | two stages | paper's line | both |
|---|---|---|---|---|---|
| 281 papers | 0.880 | 0.904 | 0.916 | 0.934 | 0.934 |
| 400,674 passages | 0.747 | | 0.880 | 0.861 | 0.910 |

"Neither" is the new order alone: the reranker's greater weight, and long passages in pieces. At 281 papers the first stage
adds nothing to the paper's line. The right paper is among the first ten for 98% of the questions in any case (paper@10
0.976 before and now, 0.988 without the line), and what used to be lost is the place of the passage inside it. The first
stage earns its keep on the larger corpus. Of the 16 questions still missed among the first five at 281 papers, four lack
the paper, six have a passage next to the answer, three have the right paper further off, and three are answered in a legend
or a supplement; the passages beside a hit bring two more answers within the first ten (`near@10` 0.946).

The first stage in these numbers ranked papers by their abstract and verified findings. Since the evening of 2026-11-23 it
ranks them by their best passages, because only papers the wiki has read have findings, and the search should not care
which those are. Among the 281 papers and the abstracts of 3,686 works in scope, the right paper was among the first 30 for
98.8% of the questions with its findings and for 76% without them (82% when no paper had any). By its best passage it is for
99.4% (3,659 abstracts as rivals), and that is the same for every paper. On the live index the scores stayed as they were
(hit@5 0.904, hit@10 0.934, paper@10 0.976, 669 ms).

**On real papers** (2026-11-24, 2,612 papers indexed ahead beside the wiki's 281: 180,757 passages; 166 gold questions, all on
papers of the wiki, and 423 pairs from sentences that cite a paper of the corpus, the names taken out):

| first stage | hit@5 | hit@10 | paper@10 | cited paper in the first 10: of the wiki (88) / ahead (335) | median |
|---|---|---|---|---|---|
| best passages (as it is) | 0.831 | 0.898 | 0.964 | 0.534 / 0.570 | 669 ms |
| abstract and findings | 0.861 | 0.904 | 0.970 | 0.568 / 0.546 | 655 ms |
| abstracts alone | 0.843 | 0.898 | 0.970 | | 850 ms |
| none | 0.831 | 0.892 | 0.964 | 0.545 / 0.564 | 586 ms |

No first stage is better than another beyond chance here; the one that ranks papers by findings favours the wiki's, as it did
before, and the one in use does not. Against 281 papers the growth costs hit@10 0.934 to 0.898: set v2 0.983 to 0.966 (its
papers are all found, paper@10 1.000), set v1 0.82 to 0.74. Eleven questions dropped out of the first five, mostly behind
passages of other papers that answer them too. A larger pool adds nothing (100 candidates: hit@10 0.904 at 992 ms); for set v2
the answer is among the 50 candidates every time. The scripts are in `<kb dir>/archive/retrieval-scale-2026-11-23`.

## The app

`web/` is the app: React, Vite and TypeScript. The service serves the built app at its root address, so
`litwik service --open` starts everything and opens it in the browser.

```
cd web
npm ci
npm run build        # type-checks, then writes the app into the package: src/litwik/web (git leaves it out)
npm test             # unit tests (Vitest)
npm run dev          # development: the app on port 5173, with /api passed to the service on 8765
```

What it has so far:

- A wiki's own address opens its **Library**, or **Build** while nothing is built yet. The navigation shows
  **Database** once a build has started, and **Wiki** too for a wiki that builds pages.
- **Library**: every work in scope, filtered by tag, year and kind, or ranked by closeness to a description. A work
  not read in full yet has **Ingest first**, here, in Search's closest works and on its own page: it goes into the
  scheduled run's ingest queue (the Wiki page lists it). Each work shows how far it has come, and the status filter keeps
  one stage: in the wiki, searchable but not in the wiki, full text on disk, or known by its abstract only (next
  section). **Missing PDFs** keeps the papers read in full text whose PDF the wiki does not have
  yet, the ones the topic pages cite most first, each with links to its publisher's page (Open source, through
  doi.org), an open-access copy and PMC. A PDF that arrives is filed by the service, and its paper leaves the list;
  a line under the filters says what was filed lately and what lies in `raw/inbox/` that could not be. **Extension**
  there leads to the browser extension's own page, <https://github.com/jwingert/litwik-extension>, where getting and
  installing it is described.
- **Search** (the bar at the top; it has no item of its own in the navigation): verbatim passages and figure legends; first-stage hits show at once and the reranked order follows.
  **Filters** limits the search to papers with some tags or years, or (Prefer) puts them a little forward. They
  are kept in the address, and a new question typed into the search bar on that page keeps them.
  A paper you already know is found by its identifier, typed or pasted into the search bar or the Library's box: a
  PMID ("36967108", "PMID 36967108", "PubMed 36967108"), a DOI, a PMC id, an OpenAlex id, or a link to PubMed,
  PubMed Central, Europe PMC, doi.org or OpenAlex (`lookup.py`). It shows first, with where it stands: in the wiki,
  in scope but not read yet (with Ingest first), screened out and why, not screened, or not among the candidates. A
  number counts as a PMID only when it is the whole query and longer than a year.
- **Reader**: a paper's parsed text with passage IDs, its figures, its PDF and its wiki page, beside the related
  works: similar by content, cited by, cites, and the reference list.
  What the search leaves out of a paper's file (its peer-review file and the replies, its back matter) is shown
  after the paper's own text, under headings that are closed and say it is not searched; a link by passage ID
  that leads into one opens it.
- **Database**: what was built, as numbers; Refresh; the month's spending limit and how sure the screening must
  be; each update as one line that opens; Rebuild from scratch (section "Build, Database and Wiki").
- **Wiki**: the wiki's own pages, with links, callouts and embedded figures, under a strip that shows and steers
  the wiki's update: how many papers are read, when the next update is, Pause, Refresh, and its two settings.
- **Write**: documents that cite the corpus, written on a page as in Word. A toolbar sets paragraph styles, fonts,
  sizes, colours, alignment, indents, spacing and lists; dialogs set a paragraph's indents and spacing and the
  page's paper, margins, body text, header, footer and page numbers; there is no markup to type. The sheet shows
  the header at its top and the footer at its foot, and in the margin at each page end the footer of the page that
  ends and the header of the next; pages end where litwik estimates, so a number on screen can be one off, and
  Word counts them in the export. A footnote (toolbar, or Ctrl+Alt+F) puts its number at the cursor and its text
  in a row at the foot of the sheet, written in place; a click on a number goes to its note, a click on the note's
  number goes back, and Enter leaves the note. A panel finds passages for a claim and puts the
  citation in, a check scores each sentence against the corpus, and the document exports to Word and PDF as it
  looks. Citations and the reference list show as the citation style chosen in the document's header sets them
  (the switch beside it, As in the style, shows short labels instead). Selected text gets a small bubble beside it with four actions, each also on a key held with Alt:
  **Find citations** (Alt+C) shows what could be cited for that claim and how well each passage fits, and a pick
  goes in at the end of the claim; **Verify** (Alt+V) scores the selected sentences against what they cite and
  finds a passage for one that cites nothing (with nothing selected, the paragraph the cursor is in), and can
  hand the same sentences to the agent for a reasoned answer; **Reword** (Alt+R) sends the selection to the chat
  agent, whose answer takes its place with a click or Alt+Enter; **Ask** (Alt+A) moves to the chat. The first two
  need no agent: they are retrieval and scoring by the search models. Pictures come from cited
  papers, from a file, or pasted or dropped in; a picture is resized by its corner, moved by dragging, placed left,
  centre or right, and text can wrap around it, with the same result in Word. Tables are inserted by size, their
  columns dragged to width, their cells merged. The draft saves itself a second after you stop typing, and earlier
  versions are kept. The **Chat** tab of the side panel is the app's chat, in the writer: the agent is told
  which document is open, what you have selected and in which blocks (the ids its outline of the document gives),
  and the selection stays marked on the page while you type to it. It offers the usual requests (improve,
  shorten, expand or check the selection; continue, review or outline the document), an answer goes into the page
  at the cursor or in place of the selection with one click, and with "Let it change ..." ticked the agent makes
  the change itself, each one put to you in words first. In a narrow window the side panel slides over the page
  from the Chat button. The Review tab sends a round to co-authors as a Word file, takes in the copies that come back, and
  shows each tracked change and comment to accept, reject or resolve; accepted changes are merged into the draft.
  The editor is built on Tiptap and ProseMirror (MIT); the document format and the Word reading and writing are
  litwik's own.
- A paper's reader shows where to get its PDF when it has none (next section).
- **Chat**: a chat pane beside every view, opened with the Chat button; while a document is open it is a tab of
  the writer's side panel instead. It is one conversation: it goes on as you move between views, and closing the
  pane keeps it. Answers stream in, tool use is shown, and passage IDs and page names in an answer are links into
  the reader and the wiki.
- **The frame**: the top bar holds, at its left, the switch that puts the rail (the logo, the wiki and the
  navigation) away and brings it back, so a page can have the whole width; and at its right the lamp, the logo's
  flame. Lit, the app is on its light ground; a click puts the flame out and the lights with it (the dark ground).
  Until the lamp is clicked the app follows the system's setting. The line between two panes can be dragged: the
  chat beside a page, the writer's side panel, the reader's, and the list of wiki pages. A pane grows only as far
  as the one beside it keeps a width that can be read; the arrow keys move a line that has the focus, and a double
  click gives the pane its own width back. The rail's state, the lamp and each width are kept in the browser. The
  same flame burns at the head of a running progress bar and wherever the app waits. With the lights out the
  writer's page is dark too: its colours are turned over and their hue kept (a red word stays red), a highlight
  stays bright, and pictures keep their colours exactly. This is on screen only: the saved document, its exports
  and a page printed from the browser are as on white paper.
- **Following**: in the writer a plain click puts the cursor, as in Word. With Ctrl held (the command key on a
  Mac) a click on a link opens its address in a new tab, and a click on a citation opens the cited paper in the
  reader, at the cited passage; in a citation of several works, the one the click fell on. A link shows where it
  leads while the pointer is on it. Followed are web and mail addresses, pages of the app, and "#name" places in the
  document; a file on the computer and a script are not.
- **Pictures in the writer**: while a picture is dragged, a line across the text shows the exact break it will be
  put at, and the drop lands there; a picture file dropped in from outside goes to that break too. A right click on a
  picture opens its own menu: how the text wraps (top and bottom, or square with the picture on the left or on the
  right), Crop, moving it up or down, deleting it. Crop shows the whole picture with a frame to drag; what is kept
  stays the size it was on the page. The file is never cut: the document keeps the crop (`data-crop`), the Word
  export writes it as Word's own crop, and a Word file's crop is read back, so it can be changed or taken back in
  either. One wrapping is Word's alone: "Square: text on both sides (in Word only)". A browser cannot flow text on
  both sides of a picture, so on the page such a picture stands in the middle with text above and below; the Word
  file frames it in the middle, and Word carries each line on beyond the picture (seen in Word's own PDF at 30, 50
  and 70 percent of the text width). With this wrapping the page's lines and page ends are not Word's.
  A picture kept on another site is not the document's: the Word file would leave it out, and the app loads no
  pictures from other sites. Pasted in with text, it becomes a note where it stood ("[picture on example.org not
  brought in]"); one already in a draft is drawn as a box that names the site. To have it, save the picture and drop
  the file on the page.
- **Agents**: the models and agents this computer can reach, connected once for every wiki. Claude in its two
  ways: on your own sign-in (how the Claude Code on this computer stands, and the command that signs it in, to run
  yourself), and with an API key (a field to paste the key into and a Check); OpenRouter and TypeSafe with a field to paste a key
  into and a Check; Ollama and llama-server with whether they answer, how to start them, and their address; and
  any other OpenAI-compatible endpoint, added, changed and removed here. Each connection shows which seats it can
  fill, where what a model reads is sent, and its models with prices.
- **Build**: what the wiki is about, Database or Database + wiki, the two models, one button, and the build's
  progress as a bar (section "Build, Database and Wiki").

The app reads the wiki's pages and the knowledge base. It writes your documents and, from Build, Database and Wiki, a
few of the wiki's settings; a Claude Code chat that you let make changes can change files after asking.
Node.js is needed to build it, not to run it.

## Layers, and the status of each work

A wiki's knowledge is built in layers. A work can be in some and not in others, and each layer has its own cost:

| Layer | What it holds | Where it lives | What shows it |
|---|---|---|---|
| Scope | every work screened in, by title, abstract and tags | the `candidates` table | the Library |
| Full text | the paper's text and figures | `raw/papers/`, `raw/assets/`; fetched ahead of the wiki: `<kb dir>/fulltext/` | the reader |
| Search | passages and figure legends, with embeddings | the `papers` and `passages` tables | Search, the citation tools, the chat's "The papers" |
| Wiki | a source page per paper, and the topic pages built on them | `wiki/` | Wiki pages, the chat's "The wiki" |

`status.py` says where every work in scope stands: its **stage** is the furthest of these it has reached (`scope`,
`fulltext`, `search`, `wiki`), and beside it how many passages are indexed, how many verified findings and claims
were extracted, and whether its PDF is filed, waiting or missing.

- `litwik status` prints the count of works at each stage, and what is out of step (a page of a work that is not
  kept, a citekey on another record than the one its page names, an index entry of no kept work), each with the
  tool that settles it.
- The status is always read from where each layer lives, so the app is right without anything being run.
- `litwik status sync` writes it down in the database, as the table `work_status` with one row per work, so that a
  query, an agent or another tool can use it. It replaces the whole table each time and can be run as often as
  wanted. `--dry-run` says what it would write. `litwik build` ends by writing the table too when it has parsed
  papers (not with `--index-only`), so the table follows the index; it records no citekey (next point).
- `sync` also records on its `candidates` row the citekey of each work that has a source page and none in the table.
  Several tools read that column, and `discover seed` alone used to fill it. It only fills what is missing: it never
  moves or clears a citekey. What it recorded is listed in `<kb dir>/status/sync-<time>.json`.

**Which tool works on which layer.** Each tool builds, checks or serves one layer; a few span them.

| Layer | Builds it | Checks it |
|---|---|---|
| Scope | `discover` (find, prefilter, import decisions), `snowball` (citations), `facets` (verdict and tags), `dedupe` (one record per work) | `tag_audit`, `discover report` |
| Full text | `fetch_paper`, `pdfs` (the PDFs still to get, and filing the ones that arrive), `figures`; `ahead fetch` (ahead of the wiki) | `jats_text` and `parse` show what was read |
| Search | `build` (passages, legends, embeddings), `ahead index` (ahead of the wiki), `calibrate` (the cutoff for "nothing close in the corpus") | `eval` (the gold set), `search` |
| Wiki | `batch`, `claims`, `findings`, `topics` (source pages, findings, topic pages, hubs), `wikiindex` (the pages in the search), `removal` | `lint` |
| All of them | `status` (where each work stands), `runs` (the weekly run), `service` and `server` (the app and agents) | |

Build shows the same split: the five lines of an update each build one layer (finding and screening the scope, making
searchable the search, reading the wiki).

**Taking a paper out again.** A second reader can exclude, on its full text, a paper that is already in the wiki.
The paper leaves the wiki first, and its record is excluded last, so that a run which stops half way leaves a paper
that is still included and visibly incomplete, never an excluded one whose claims are still in the tables:

1. `litwik removal` (`plan`, `check`, `apply`, `undo`, `status`) replaces the topic pages that cite it with edited
   ones, drops its topic memberships and finding links and recompiles, drops its claims, findings and index rows,
   and archives its source page. It is run on the human's word; the weekly run only plans a removal and lists it;
2. `litwik discover import` then records the exclusion. For a work that carries a citekey it applies only a decision
   made on the full text (`screened_by: fulltext`), and an exclusion only once `wiki/sources/<citekey>.md` is gone.
   Until then it names the paper as still in the wiki and changes nothing. A decision from title and abstract, and a
   "borderline", never change a work of the corpus. What was held back or skipped is counted and named apart, not as
   imported; a field a decision leaves out (themes, species, areas, paper_kind) keeps the value it had;
3. the record keeps its citekey, because the files under `raw/` keep their names. `litwik status` lists the paper as
   **removed** (a `work_status` row with the stage `removed`): no longer a work in scope, but known, with its files.
   While anything of it is left (its page, its index entry, claims, findings, links, memberships) it is out of step
   instead, with what is left;
4. `discover seed` reads the source pages that exist, so it leaves a removed paper alone.

A removed paper comes back by an inclusion decided on its full text: the record is included again under the same
citekey, with its full text on disk, and `litwik batch select` and `batch keys` take it up under its own name.

**What a wiki builds.** Every wiki has the scope and the search. The wiki layer on top is a choice, made when the
wiki is created or later on Build ("Database" or "Database + wiki"), and kept in
`wiki.toml`:

```toml
[layers]
wiki = true    # false: search only. Papers are found, screened and indexed; no pages are written about them
```

- A `wiki.toml` that does not say is read from the folder: a wiki that has pages builds them, one without is search
  only.
- For a search-only wiki the app leaves out what belongs to the wiki layer: Wiki in the navigation, the count of
  pages on Build, the "in the wiki" status in the Library, the chat's choice between the wiki and the papers,
  and in an update the pages' stretch of the bar and the check of the pages. `/api/wikis` says so as `has_wiki`.
- Turning the layer off deletes nothing. Pages already written stay in `wiki/` and come back when it is turned on.

**Full text ahead of the wiki** (`litwik ahead`, `ahead.py`). The search layer does not wait for the wiki layer. For
every work in scope that has a PMC id and no source page, `litwik ahead` fetches the article's JATS XML from PMC's
open dataset and indexes it. A search-only wiki is filled this way; a wiki that builds pages has the rest of its
literature searchable long before an agent reads it.

```
litwik ahead                    what could be fetched, is fetched, is indexed
litwik ahead plan               the works a fetch would take next (the most cited for their age first); fetches nothing
litwik ahead fetch --limit 300  the XML of each, into the full-text store, under a citekey reserved for the work
litwik ahead fetch --pdf        for the works PMC gives no XML for: the open PDF their record names
litwik ahead add FILE.pdf ...   a PDF you have, for the work in scope whose DOI it names (--work ID when it names none)
litwik ahead index              parse and index what was fetched (about 100 passages a paper, on the graphics card)
litwik ahead index KEY ...      these papers again, after a change to the parser
litwik ahead tidy               drop what no longer belongs: a work that left scope, a paper the wiki has since read
litwik ahead drop KEY ... | --all
```

- **Where the text goes.** `<kb dir>/fulltext/<citekey>.xml`, beside the database and outside the wiki's folder: it is
  the publisher's XML, which can be fetched again, and thousands of files of it do not belong in a synced folder. No
  figure images are fetched, and a PDF only where there is no XML (below). `raw/` stays what it was: the files of the
  papers the wiki has read.
- **Which record a file is.** A PMC record is the article its own XML names. The file is kept only when the XML names
  a DOI of the work (the kept record's, or one of the records dedupe grouped under it) or, with no DOI to compare,
  when the titles agree; else the work is marked `mismatch` and nothing is kept. The XML's own word decides whether
  it is a preprint.
- **What marks such a paper.** Its row in `papers` has an empty `source_page`. It has passages and vectors like any
  paper, and no claims, no findings and no place in the wiki's pages. Its title, authors, year and journal are the
  XML's own; its species, areas and tags are the work's provisional tags from screening, which a source page
  replaces when one is written.
- **The name.** A citekey is reserved for the work in the table `ahead`, made as `litwik batch keys` makes them
  (first author, year, two title words). `candidates.citekey` is not written: several tools read a citekey there as
  "ingested". `batch keys` gives the work its reserved name when it is ingested, so its passage IDs, and what a
  document cites, stay the same.
- **When the paper is ingested**, nothing here has to run first: `fetch_paper` files the full set under `raw/`, the
  page is written, and `litwik build <citekey>` replaces the paper's rows from `raw/`. `ahead tidy` then drops the
  store's copy. A full `litwik build` neither rebuilds nor removes the papers indexed ahead.
- **What agents and the app are told.** A search hit from such a paper carries `"in_wiki": false`, and the app shows
  "not in the wiki yet". `filters={"in_wiki": true}` (the app: "Only papers in the wiki") keeps a search to the papers
  that have a source page, which is what an agent writing a wiki page wants, since a page may cite only those; the
  wiki's own pages stay in such a search. `corpus_stats` counts `papers` (of the wiki) and `papers_ahead` apart,
  `list_papers` lists the wiki's papers unless asked for the others, `find_citations` takes `in_wiki=true`, and
  `get_paper` says `in_wiki`. The status and the Library show these works as searchable, not in the wiki. A
  search-only wiki has no such split, since none of its papers has a page: every indexed paper is listed and
  counted, and hits carry no `in_wiki`.
- **Running it on a large corpus.** Fetch and index in steps (a few hundred, a thousand, the rest), and after each
  run `litwik calibrate` and `litwik eval`: more papers bring the closest wrong passage nearer, so the cutoff and
  the accuracy move. One job on the graphics card at a time. PMC's open dataset holds the open-access subset only; a
  work it does not have is marked `no-xml` and stays known by title and abstract.
- **PDFs, where there is no XML.** PMC's open dataset holds the open-access subset only. On the AC wiki about a
  quarter of the works with a PMC id are not in it, most of them J Neurosci and PNAS articles, whose publishers do
  not allow the XML to be downloaded; and half of the works in scope have no PMC copy at all. For those the full
  text is a PDF, and it reaches the store in three ways:
  - `litwik ahead fetch --pdf` asks the open-access address the work's record names, once, for the works whose XML
    was tried and not had, or that have no PMC id. What comes back is kept only if it is a PDF: a site that answers
    a program with a web page or a refusal is left alone, and the work is marked `no-pdf` with the site's name.
    After three refusals in a row the rest of that site's addresses are not asked in that run. On the AC wiki most
    publishers' sites, and PMC's own pages, refuse a program; bioRxiv does not.
  - `litwik ahead add FILE.pdf` takes a PDF you downloaded yourself, for the work in scope whose DOI it names. The
    file is copied; a PDF of a paper that is already in the wiki is sent to `raw/inbox` instead.
  - The browser extension, with one click on the paper's page: for the works a program cannot fetch, which is most
    of them. Its button sends the PDF, fetched with your own browser session, to the running service. When the page's
    DOI is no source page's but is a work in scope, the service keeps the PDF in `<kb dir>/fulltext/inbox/` (never in
    `raw/`), and some minutes after the last one arrived it starts `litwik ahead index`, which takes the waiting PDFs
    into the store and indexes them. `LITWIK_AHEAD_QUIET` gives the minutes (3); 0 leaves the indexing to the Build
    page and the weekly run. A preprint's page is taken too, as the work's preprint, and the answer says where the
    published paper is; a conference abstract's or a correction's page is not the work's text and is refused. So is a
    supplement, and a paper whose text the search already has.

  Either way the file is kept only when it names a DOI of the work as its own or, naming none, shows the work's
  title on its first page. A PDF states nothing of itself the way XML does, so the paper's title, authors and year
  are its record's, and its version is the kept record's (`<citekey>-preprint.pdf` for a preprint).
- **Reading a PDF** (`pdftext.py`). XML says what a paragraph, a legend and a reference are; a PDF only places words
  on pages. Poppler gives the words in blocks with their positions, and the reader decides what each block is:
  running heads, page numbers and download stamps go (short blocks that recur from page to page); so does print
  inside figures; a block that opens with "Figure 2." is that legend; the reference list is found by its heading, by
  a run of numbered entries, or by its density of authors' names, and kept as references; a short line before a
  paragraph is a heading; a paragraph broken by a column or a page is put together again, and a word broken by a
  hyphen is joined the way the paper writes it elsewhere. Only Poppler's `pdftotext` is used: Git for Windows
  brings Xpdf's program of the same name, which lays text out differently.
  - Measured on 168 papers of the AC wiki that have both a PDF and XML (2026-11-24): 93% of the XML's paragraphs are
    found in a passage read from the PDF, 90% of its figure legends are found as legends, 0.1% of its references
    turn up among the passages, and 105 of the 116 gold-set answers on those papers lie inside one passage (10 of
    the other 11 are not in the PDF at all: supplements and other versions).
  - The reading is kept beside the PDF as `<file>.json`, and `ahead index` uses it while it is there. Passage
    numbers depend on the file, on Poppler's version and on the reader's rules, so a paper's passage IDs stay what
    they were until its reading is deleted on purpose.
  - Its limits: nothing is known of bold or italic, so a heading set in the paragraph's own line is missed;
    equations and tables come through as fragments; a scanned PDF has no text and is refused (`no-text`).
- **Reviews in the file.** Some publishers put the peer-review file in the article's XML (a `sub-article`, or sections
  named "Synthesis" and "Author Response"), or print it with the PDF. It is not searched, and the run says so (above, "What
  is searched").

## PDFs the scripts cannot fetch

Many publishers refuse scripts. A paper from one of them is ingested from its PMC text, with figure legends but no
figure images (`figures: none`). `pdfs.py` lists the papers whose source page has no `raw/papers/<citekey>.pdf`, ranked
by how often the topic pages cite them outside their generated regions. You see the list with `litwik pdfs`, or in the
app's Library with **Missing PDFs** on.

The PDF itself comes through your own browser, one paper at a time, when you click:

- The litwik browser extension is a Chrome extension (Manifest V3, loaded unpacked) in a repository of its own,
  <https://github.com/jwingert/litwik-extension>; its README says how to install it, and litwik carries no copy of it.
  On a paper's page it reads the DOI and PDF link the page declares, fetches the PDF with your session, and posts it to the service.
- `POST /api/pdfs/inbox` checks the file:
  - it must be a whole PDF that Poppler opens;
  - its DOI must match a source page's `doi`;
  - when no DOI comes with the file, the DOI the PDF gives as its own is used.

  It then saves the PDF as `raw/inbox/<citekey>.pdf` in each wiki that needs it, and never overwrites a file. The
  citekey always comes from the match, never from the request. A preprint of a paper whose published version the wiki
  wants is refused, with the DOI it does want. So is a file that gives another of the wiki's papers as its own.
- `GET /api/pdfs/match?doi=` tells the extension which paper a page is, and whether the wiki still needs it. A DOI
  that is no page's but is a work in scope that the wiki has not read comes back under `scope`, with whether its PDF
  is wanted for the search (above, "PDFs, where there is no XML"); `POST /api/pdfs/inbox` then answers with kind
  `ahead`.
- The service lets the extension's exact origin (`chrome-extension://njhaofimhealchhomadlbilkmijmgcfg`, fixed by the
  `key` in its manifest) through on those two routes only. Every other route still refuses any origin that is not
  local.
- Saves are logged in `<kb dir>/pdf-inbox.jsonl`, with the host the PDF came from (never its full address).

A PDF dropped in `raw/inbox/` by hand, under any name (a browser's download), counts too. The DOI it gives as its own
says which paper it is, or, when it gives none, a paper's title on its first page. One that is for no paper of the wiki
stays in the inbox, and the Library says why.

**Filing happens by itself.** Whoever puts a PDF in `raw/inbox/` means it for the wiki, so nobody has to ask:

- `litwik service` looks at each served wiki's inbox every ten seconds (`pdfs.Watcher`), and at once when the
  extension has just saved a file. `litwik service --no-filing` leaves the inbox alone.
- A PDF is filed once two looks in a row find the inbox unchanged, so a file still being copied in is not touched.
- A PDF the wiki cannot place stays where it is and is tried again only when the inbox changes.
- Only one process files a wiki's inbox: a second service on the same wiki stands by (`<kb dir>/pdfs/watch.lock`).
- The PDFs filed this way on one day share one `ingest` entry in the wiki's `log.md`, a line each with its report;
  once anything else has been logged, the next filing starts a new entry.
- An app made by a test or by another program (`service.create_app`) files nothing unless it asks to.

Filing is the mechanical half of the wiki's "process inbox" step, and `litwik pdfs file` does the same on demand:

- it checks each PDF again and moves it to `raw/papers/`, never over a file;
- it makes an image for each figure the paper's XML labels whose legend it finds in the PDF's text, under the name the
  parser looks for: the PDF page that holds the legend, or the image-only page after a text-only legend, rendered at
  150 dpi. An image already there is kept;
- it raises the page's `figures:` to `images` when every main figure has one, else to `pdf-only`, and changes nothing else
  on the page;
- it moves the paper on `wiki/pdf-checklist.md` from the needed rows to "Filed from the inbox";
- it files a supplement as `<citekey>-supp-<N>.pdf` and changes nothing else. The extension's saves get that name too,
  and a supplement is never filed under the paper's own name: its first words ("Supplementary Materials for", "Supplemental
  Information") say what it is, and a supplement that prints no DOI is matched by the paper's title;
- a preprint of the work beside a page read from the published version becomes `<citekey>-preprint.pdf`, with
  `-preprint` images, and leaves the page and the checklist alone. The service refuses preprints from the extension; this
  covers one dropped in by hand;
- each run writes one JSON report to `<kb dir>/pdfs/file-<time>.json` and appends one `ingest` entry to the wiki's
  `log.md`, for the agent that re-reads each paper against its figures.

`--dry-run` says what it would do. Re-reading the PDF, correcting the page, `raw:` and the rebuild stay with that agent.
On the AC wiki's 95 filed PDFs, the legend search placed 574 of 581 main figures, every one in 94 papers.

## Build, Database and Wiki: making a wiki and keeping it up to date

Three pages (since 2026-11-25; before that Build had tabs: Updates, Scope and sources, Wikis, Setup, Advanced).
The app shows state and leaves the explaining out: numbers, a bar, and words only for what needs you right then
(a missing key, a limit reached, a failure with Try again). What stays hidden is the pipeline, not the scope:
what goes into the wiki is all on Build, where it can be read and changed (since 2026-11-25, after the first
three pages proved too lean there). What is yours to decide:

| What | Where |
|---|---|
| the scope: the purpose, what is in and out, the searches of each source, the questions and the tags their answers assign, how sure the screening must be and, on a wiki that has one, the citation filter | Build |
| Database, or Database + wiki | Build |
| which model screens and tags, and which agent (the wiki builder) drafts and reads | Build |
| what may be spent a month on services billed by use | Database |
| how often new papers are looked for, and the wiki's share of the plan | Wiki |

Two actions: **Refresh** (Database and Wiki) and **Rebuild from scratch** (Database; it asks first). Everything
else runs by itself in the chain's fixed order. Behind the pages are `builder.py`, `tomlfile.py`, `jobs.py`,
`updates.py`, `spend.py`, `runs.py` and `sources.py`, served under `/api/builder/...`,
`/api/wikis/<wiki>/builder`, `/updates`, `/runs`, `/pipeline`, `/jobs` and `/api/spend`.

- **Build.** The scope, then Database or Database + wiki, the decision model ("Screens and tags") and the wiki
  builder (for a database only it drafts the setup and is shown, as "Drafts the setup", until the build begins),
  a line for each thing that is missing, **Build**, and the bar. A change of the choice or of a model is saved as
  it is made. ("Starting a new wiki", above, says what the first press does.)
  - *The scope* (`ScopeEditor.tsx`, `lib/scope.ts`). Two things are always in view: the **purpose**, in one box
    (its first sentence is the topic, the whole of it the brief the agents read), and the **tags** the wiki will
    put on its papers, drawn as the Library draws its filters, a row for each group. Under them four parts that
    open, each closed to a few words that say what it holds:
    - **In and out**: the rules the screening applies, as text.
    - **Sources**: each source with its searches, one a row. **Try** runs a search and says how many records it
      finds; a row can be removed and one added, for any source of the wiki.
    - **Tags and questions**: the questions the decision model answers for each abstract, "In scope?" first. A
      question opens to its name, its wording, what counts as yes and as no (or its options) and the tags an
      answer assigns; "+ Yes or no" and "+ Choice" add one. A question that papers have answers to says how many
      it would ask again once its wording has changed.
    - **Filters**: *Screening*, the probability at which the decision model's word takes a paper in (0.1 to 0.9,
      0.5 to start with; moved down, it says how many of the parked papers the new number would take in, counted
      by `litwik.screen accept --dry-run`; moved up, how many of the works the model took in itself it would park
      again, once `GET /updates/cut` gives that count for each cut as `taken_in.at`; it says nothing while the
      service does not). Only on a wiki whose scope file holds one (`focus`, on or turned off), also the
      *Citation filter* ("A wiki with a focus", below): the number of
      core works any other work must be tied to by citation, 0 for off, the tags that make a work core, chosen
      from the wiki's own, and how many works in scope the number keeps (`python -m litwik.ties report --json`,
      for the saved core). No new wiki is given one, and the app has no way to add one: a wiki is narrowed by
      what its scope says, which the decision model can judge from a title and an abstract. The citation filter
      serves a scope that takes in work around a main topic "where that topic's literature builds on it", which
      an abstract does not say (the user, 2026-11-26: "drop it for future builds and just use a better focus").
      A sign beside a name says on hover what the thing is.
  - *Changing it.* Nothing is saved as it is typed: **Save** and **Undo** appear once something differs, and
    **Build** saves first. The questions are saved as a new version (`PUT /builder/facets`), the citation filter
    under `focus` in the scope file (`PUT /builder/focus`, which leaves the questions and the title pattern that
    also make a work core, and the papers kept by hand, as they are), the rest with `PUT /builder/scope`
    (`reword: true`, so that the in-scope question the rules are made into is worded again from the changed
    rules, also when papers have answers to it; a question someone worded themselves is never reworded).
  - *Rebuilding from the current version.* On a wiki that is built, Build starts an update, and the update starts
    where the change is. The searches run again when a search or the purpose changed, and when nothing was
    edited (Build then brings the wiki up to date, as Refresh does). A changed rule, question, tag, cut or
    citation filter does not search again: the chain's own checks (`due`) find what the change made due, the
    papers a reworded question must be asked again, the tags, the cut, the ties. Papers the decision model has
    already taken in are judged again too, after a rule or the question is reworded and after the cut is raised:
    they are asked under the new wording and stay or are parked by the answer, and one that is not asked yet
    keeps its verdict ("The model's word follows the scope as it is now", below). The undecided candidates are
    asked under a new wording as well, which on a large pool is the larger bill; the month's limit is what
    holds it.
  - Before the build has begun, a scope someone wrote by hand (rules, a search or a question changed) is built
    as it is; a changed purpose alone goes to the wiki builder to draft the rest from.
- **Database** (once a build has started). Four numbers, in the order a paper passes them, each with a few
  words on what it counts: **Found** (records the searches returned), **In scope** (kept by the screening),
  **Searchable** (full text indexed; the one drawn in the accent colour, because it is what a question is
  answered from) and **Passages** (paragraphs and legends, embedded). **Refresh** looks for new papers now,
  screens them and indexes them: an update (below) with its search forced; while it runs the page shows the bar,
  with Stop, and after a failure the reason and Try again.
  - *Monthly limit*: dollars a month for everything billed by use on this computer (the spending limit, below),
    with what is spent of it.
  - *The record*: each update that has ended is one line (its day, and what it moved: "+26 in scope · +17
    searchable"), marked when it failed or was stopped; opened, it says what each line of the update did.
  - **Rebuild from scratch** asks, then starts an update that first parses and indexes every paper again
    (`litwik build` for the papers with a source page, `litwik ahead index --all` for the ones fetched ahead of
    the wiki) and goes on with the chain. It deletes no candidate and no decision. The route refuses it without
    the yes (`POST /updates {"rebuild": true, "confirmed": true}`).
- **Wiki** (for a wiki that builds pages, once a build has started). Above the pages, one strip: papers read of
  those in scope, the next scheduled update, **Pause**, **Refresh**, and a button that opens the settings and the
  record.
  - *Settings*: how often new papers are looked for (`[discovery] every_weeks`) and the share of each week's plan
    allowance the wiki's runs may use (`[runs] weekly_cap_percent`). The scheduled run's other limits stay in
    `wiki.toml`.
  - *The record*: the papers queued to be read first, the papers the full-text readers could not place (each
    with **Take it in**), and each scheduled run as one line (its day and the papers it read) that opens to what
    it made, what it stopped on, its cost and its digest.
  - **Refresh** indexes and checks the pages (an update), and, when works in scope have no page yet, puts the
    reading into the chat as one request, to be changed or sent from there: reading papers is an agent's work,
    which the app does not start by itself yet.
- **What needs you** is a line on the page it concerns, there only while it applies: a key (pasted in on the
  line), a sign-in (a link to Agents), a piece missing on this computer (the line opens to what to do), the
  month's limit reached (one click raises it), PDFs only you can get (a link to the Library).
- **What left the app** (2026-11-25), and where it is now:
  - *The list of wikis.* `~/.litwik/wikis.toml`. A new wiki is made on its own page ("New wiki…"), where a
    folder that is already a wiki is added too; to forget one, take its line out of that file (its folder and
    its knowledge base are not touched). A new wiki's folder gets its operating manual (CLAUDE.md, written for
    its topic), empty pages, `raw/`, and a starting `config/` whose scope rules and first screening question are
    worded from the topic. A wiki made or added while the service runs is served at once; agents get its
    knowledge-base tools (MCP) after a restart (the first wiki of a machine has them from the start, because the
    service is built around it when it is made). A wiki with no knowledge base yet answers empty, not with an
    error.
  - *Keys.* A key goes from its field to its file on this computer (the shared
    `~/.litwik/keys/<service>_key.txt`, or the wiki's own file) and is never sent back, shown or logged. Keys and
    sign-ins for models and agents are also under Agents, with a Check that bills nothing. Only OpenAlex and the
    decision model need a key for an update; the other literature sources need none. A search model that is not in
    the cache is downloaded when the service starts, with its progress at the foot of the app's rail.
  - *Scope rules and searches* (their own tab left; they are parts of the scope on Build). `config/scope.json`,
    changed on Build, through the chat (`save_scope`, which shows the change first) or in the file. The sources: OpenAlex, PubMed, Europe PMC, Crossref, arXiv, and bioRxiv and medRxiv
    (searched through Europe PMC's preprint index, because bioRxiv's own API has no keyword search). A source
    other than OpenAlex only says which works match (DOIs and PMIDs); `litwik discover query [--source NAME]`
    then asks OpenAlex for each record, so a candidate looks the same whatever found it and is found once.
    Requests to the sources name the tool and carry no key and no contact details. A save keeps the file it
    replaces in `config/history/`. The in-scope question a new wiki starts with is worded from its topic and
    rules: while nobody has reworded it and no paper has an answer to it, a change of topic or rules words it
    again. Build's save words it again also when papers have answers to it (`reword`), because there the change
    is the person's own and the page has said how many papers it asks again. OpenAlex gives a search's first page only (up to 200 records, most relevant first) to a request
    without a key; the step then says how many records it left behind. With a key, a search is read in full.
  - *Tags and questions.* `config/facets.json`: the questions a decision model answers about each candidate
    (yes/no with a probability, or one of several named options), the sets a run asks, and the tags the answers
    assign; changed on Build (the part "Tags and questions"), through the chat (`save_questions`) or in the
    file. Answers are stored per name and wording, so a
    reworded question is asked again. A save keeps the earlier version beside the file, as
    `facets-<version>.json`.
  - *Seats.* A seat is a job a model does for the wiki, set in `wiki.toml` (`[models]` and `[seats.*]`):
    embeddings, reranker, the decision model, the wiki builder (`[seats.reading]`: the model that drafts the
    setup, reads papers in full and writes the wiki's pages; see "The wiki builder", below), the chat agent.
    Build has the pickers for the decision model and the wiki builder (a connection from the Agents view, then
    one of its models, listed with its price); the chat's is chosen in the chat pane; the two search models are
    named in `wiki.toml`. The wiki builder and the chat take any connection: Claude Code, a keyed endpoint, a
    model on this computer. The
    decision seat can be reached three ways (`provider`): TypeSafe's own service (`typesafe`, the default); a
    decision model through an agent's decisions route (`decisions`: OpenRouter lists Jev and other makers'
    decision models and takes the same typed questions; OpenRouter marks that route as alpha); or any language
    model behind an OpenAI-compatible endpoint (`openai-compatible`), which is asked for a JSON object of
    probabilities that `litwik facets` checks. Answers are stored under the model's name, so answers from another
    model are never mixed in. A wiki with no key file of its own uses the shared one. A new wiki points at a
    model cache already on the machine, so the embedding and reranking models are not downloaded again.
  - *Single steps.* Every step of `jobs.py` is one litwik tool, run from a terminal as its command says
    (`GET /pipeline` lists them; `POST /jobs` starts one, with its output kept under `<kb dir>/jobs/`). Two kinds
    want a yes first from any program that calls the route: a step that is billed, and a step that rewrites a
    lot, which says what it would rewrite: `litwik build`, `litwik ahead index --all`, `litwik snowball rank`,
    `litwik facets shortlist --apply`, `litwik dedupe apply`, `python -m litwik.screen accept` and `rejudge`,
    and `python -m litwik.ties apply` (not when they only count, with `--dry-run`). An update gives that yes
    itself for the four that are part of its chain (the model's word, the first time and again; parking what is
    out of focus; and the merge of duplicate records). The optional extras are started the same way: a re-read
    of titles and abstracts by agents, from the likeliest down, whose decisions replace the model's
    (`python -m litwik.screen next`), and sending unsure duplicate pairs to checkers.
- **An update.** What Build (after the draft) and Refresh run (2026-11-24: "the person using it doesn't have to
  spend time deliberating between options we already found were nice").
  - It is one chain on the wiki, in a fixed order (`updates.py`). Before each step it asks, from
    what the knowledge base holds, whether the step has anything to do; one that has not is skipped, and the
    record says why. The chain:
    1. *Find new papers*: `discover seed`; `discover query` when a search is due (every `[discovery]
       every_weeks`, counted from `last_run`, which an update writes like a scheduled run does) or asked for
       (Build, and Database's Refresh); `snowball links` and `fetch` for included papers whose citations were not followed;
       `discover abstracts`, `discover authors`.
    2. *Screen them*: `facets ask --set screen --sample pool` for every undecided candidate without a
       probability; `python -m litwik.screen accept --json`, which takes the decision model's word: a paper
       it gives the wiki's cut or more is in scope, the rest are parked (workflows README, "Screening"). No
       agent reads titles and abstracts. For a wiki with a focus (below): `python -m litwik.ties collect`,
       the tag questions and the tags (the two steps named at the end of this line, run here first), then
       `python -m litwik.ties apply --json`. Then `discover embed`; duplicates (`dedupe links`, `score`,
       `plan`, `apply`) when the works in scope have changed, merging what the rules and the model are sure of
       and leaving the unsure pairs apart; tags (`facets ask --set tags --sample included`, `facets tags`).
    3. *Make them searchable*: `ahead fetch`, `ahead fetch --pdf`, `ahead index`, `ahead tidy`; `calibrate`
       (the search's cutoff) when the wiki has calibration statements and papers have come in; `status sync`.
    4. *Read them into the wiki* (a wiki that builds pages): `python -m litwik.wikiindex`.
    5. *Check the result*: `discover report`; `eval` when there is a gold set; `lint` when the wiki has pages.
  - Previews and estimates are not steps: a billed tool estimates for itself. `litwik snowball rank` is never
    part of an update, and a full `litwik build` only in a rebuild that was asked for.
  - **A wiki with a focus.** A wiki's scope file can name a core topic and let other work in only where the
    core literature is tied to it (`focus`, `ties.py`: a work is core by its tags, its answers or its title,
    and any other work needs so many core works in scope that cite it or are cited by it). Its update applies
    that after the model's word, in this order:
    - `ties collect` reads the reference lists of the works in scope from OpenAlex, a hundred works a
      request, when the works in scope have changed since it last did.
    - The tag questions are asked of the works in scope that lack an answer, and the tags are assigned
      (`facets ask --set tags --sample included`, `facets tags`), before anything is parked: a work's tags say
      whether it is core, a new paper has none until it is asked, and the words of a title are too thin to
      park a paper on. Works that are then parked have been asked too, at the decision model's price and
      within the month's limit (`litwik facets dry --set tags --sample included` estimates it); the answers
      are kept, so a work that comes back is not asked again.
    - `ties apply` parks again what the decision model took in that is out of focus, with its ties as the
      reason ("out of focus: 1 ties to the auditory system, of 8"). Works an agent or a person decided, and
      the wiki's own papers, are left alone. Only what is left is compared, freed of duplicates and fetched.
      The two tag steps come round once more after the duplicates, for what those changed, and write the
      tags again without the parked works.
    - While a work the model took in still lacks its tag answers (the decision model has no key, or the
      month's limit is reached), nothing is parked: the step is skipped and says how many works wait. The
      works stay in scope until the answers are there.
    - The parked works are looked at again, never dropped: the model's word takes them in whenever it runs,
      and it runs for them alone when the focus has been changed or the works in scope have changed. So a work
      comes back once enough core works are tied to it, and all of them come back at the next update when the
      focus is taken off.
    - The line says how many were left out as out of focus, and its record lists them apart from the papers
      the model itself parked. A wiki without a focus skips these steps and tags its works once, after the
      duplicates.
  - **The model's word follows the scope as it is now.** `accept` judges only the undecided, so a change of the
    scope would leave what the model already took in as it was. An update therefore judges those works once
    more (`python -m litwik.screen rejudge`) in two cases:
    - *The in-scope question was reworded* (a changed rule, a changed wording, another decision model). The
      works in scope that the model took in itself are asked the question as now worded (`facets ask --set
      screen --sample model`), as many as the month's limit has room for, and each one that has its new answer
      stays, with the new probability as its reason, or is parked again. A work that is not asked yet keeps
      its verdict, so nothing leaves scope, or the search, for want of an answer; the next update goes on.
      The undecided candidates, the parked ones among them, are asked under the new wording as well, as they
      always were: on a large pool that is the larger bill, and `litwik facets dry --set screen --sample pool`
      estimates it.
    - *The cut was raised.* What the model took in below the new cut is parked; nothing is asked. A lower cut
      brings such works back, as it takes in any parked work at or above it.
    - What agents or a person decided, and the wiki's own papers, are left alone. The update compares the
      question (its name, the hash of its wording, the model) and the cut with what it last recorded
      (`accept_under` and `rejudge_cut` in `<kb dir>/updates/marks.json`); the first update that knows of this
      only records them, so a wiki screened earlier is not asked again by surprise.
  - **It does not ask.** Every judgement is made by rule and recorded with its reason. What only you can supply
    (a missing key or sign-in, a piece missing on this computer, PDFs only you can get, money past the limit)
    never stops an update: the steps that need it are skipped or do part, and the rest goes on. Papers the
    full-text readers could not place (`<kb dir>/ingest/held.jsonl`) are left out and listed on the Wiki page,
    each with **Take it in**, which queues the paper for the next run as your own choice.
  - **A failure** stops the update. The page names the stretch and the reason in words ("the knowledge
    base was busy: another program was writing to it"), and **Try again** goes on from that step; what was done
    before it is not done again. An update cut off by a restart of the service is picked up the same way.
  - **The record.** Each ended update is one line on Database. The detail stays on file and behind the route
    (`GET /updates/record/<line>`): what came in and from where; what the model took in and what it parked,
    each with its probability; the papers a reader left out, with the reason; the record pairs left apart; the
    works with no full text and what was tried; each step with its output. It is kept in `<kb dir>/updates/` (`state.json`, `history.jsonl`, `lines.json`,
    `marks.json`); the steps' output stays in `<kb dir>/jobs/`.
  - **For an agent.** A search-only wiki's update needs no agent at all. Reading papers into the wiki is an
    agent's work, and so is a re-read of titles and abstracts where someone began one. The app
    does not start agent runs: the work waits for the wiki's scheduled run, or goes into the chat as one
    combined request (the Wiki page's Refresh), to be changed or sent as it is. A wiki whose runs have recorded
    nothing has no scheduled run, and its Wiki page shows no next date.
  - While an update runs, nothing else can be started on that wiki.
- **The spending limit** (`spend.py`). One limit a month for everything billed by use on this computer: the
  decision model, and any model reached with a key (the chat's metered models). Default $10; the Database page
  shows it with the month's running total and changes it; `python -m litwik.spend [--json]` shows it and
  `python -m litwik.spend limit DOLLARS` sets it. It is kept in `~/.litwik/spend.toml`, and every billed call is
  logged in `~/.litwik/spend.sqlite` with its wiki, tool, model, tokens and price.
  - It is enforced in the tools themselves (`litwik facets ask`, `litwik dedupe score`, the chat), so a terminal,
    an update and an agent are all held to it. A tool estimates first, does what the month has room for, and says
    what is left and what it would cost; its last line (`spend: {...}`) says the same as data. At the limit the
    free parts of an update go on, the page says what the rest would cost, and one click raises the limit.
  - Prices: TypeSafe's from its list; OpenRouter's from its public list of models (kept for a day), or the cost
    its response states; `price_in_per_m` and `price_out_per_m` on an agent in `~/.litwik/agents.toml` for any
    other endpoint; a model on this computer, or one on your own network (a private address, or a local name)
    that takes no key, is free (a proxy on this computer to a paid service needs its price set). A model billed by use whose price is not known could not be held to the limit, so neither the decision
    tools nor the chat use it until its price is set in `~/.litwik/agents.toml` (0 and 0 for one that costs
    nothing).
  - litwik counts tokens times a list price and cannot see the bill. Keep a limit at the provider too: only
    that one holds if a key leaks, or for what another program spends with it.
  - Work that is not billed is logged apart, in a table of its own, and never counts against the limit: the
    estimate at list prices of what the wiki builder did on your Claude plan, and the tokens of a model on this
    computer ("The wiki builder", below). `python -m litwik.spend` shows it on lines that start "not billed".
- **What became of the prefilter and the calibration** (2026-11-24). Both left the app and the chain.
  - *Prefilter.* The decision model is asked about every undecided candidate, the parked ones included, so a
    local score against scope probes changed nothing once a decision model was there. Probes are no longer part
    of the scope the app edits, of the setup the chat reads and fills in, or of a new wiki's scope file; a scope
    file that has them keeps them. `litwik discover prefilter` still runs from a terminal (with no probes it
    scores against the topic sentence).
  - *Calibration.* A sample screened twice to choose a cut on the probability is gone: the decision model's
    word settles the screening at one number, 0.5 unless the wiki sets its own (`litwik.screen accept`), and a
    wiki's papers are judged again on the full text when they are read. `litwik snowball sample | merge | calib` and `litwik facets eval` still run from a
    terminal, to measure a screening. `litwik calibrate` is another thing (the search's cutoff for "nothing
    close in the corpus") and stays in the chain.
  - A wiki screened with a cut before goes over with `python -m litwik.screen adopt`.

  The screening workflows (`src/litwik/workflows/`) take the wiki's topic as `args.topic`; without it their
  prompts are the AC wiki's, for which they were first written.
- **The scheduled run.** A wiki can also be kept up to date by a scheduled run: a Claude desktop scheduled task
  (on Linux, or without Claude desktop: a systemd timer or a cron line, under Install), Sundays at 07:00 local time (Claude desktop starts it a few minutes late on purpose), after the plan's weekly
  allowance resets. It works through the backlog, ingests the next
  batch and, every few weeks, searches for new sources. The app never starts it; the Wiki page shows its next
  start, pauses it, sets two of the limits it keeps to and shows what it did (`runs.py`).
  - The limits live in `wiki.toml`. The page writes `weekly_cap_percent`, `paused` and `every_weeks`, every other
    line of the file keeping its bytes; the other keys are set in the file:
    ```
    [runs]
    weekly_cap_percent = 50      # share of each week's plan allowance the wiki's runs may use; past it the run stops and asks the user
    total_ceiling_percent = 90   # a run step is not started if it would take the week's total use past this
    weekly_cost_cap_usd = 0      # optional weekly cap in list-price dollars; 0 = none; whichever limit is reached first applies
    paused = false               # true: the scheduled run does nothing
    [discovery]
    every_weeks = 4              # how often the weekly run also searches for new sources
    last_run = ""                # written by the run: the day it last searched (YYYY-MM-DD)
    ```
    A wiki.toml without the tables runs on these defaults; the first save writes both, a comment on each key.
  - What a share of the plan comes to in papers is worked out from what recent runs recorded, or from a starting
    estimate (0.35% of the allowance and $5 a paper, with linking and integration) until there are any
    (`litwik runs show`). The values are checked by the service.
  - Claude sessions can read the plan's usage and the app cannot, so the run records what it measured in
    `<kb dir>/runs/`: `status.json` for the latest run (written when it starts and when it ends) and
    `history.jsonl`, one line per finished run, with the weekly use before and after, the list-price cost, the
    papers ingested and excluded, the pages made and split, the items flagged, whether it searched, what it
    stopped on, its digest, and any question it has for you. The Wiki page shows the next start, a question
    the last run has for you, and each run as one line.
  - The run's side: `litwik runs show --json` gives the limits as the run applies them, what the wiki's runs have
    used this week (since the last scheduled start) and what the caps leave, the points and dollars a paper,
    whether a search for new sources is due today (three days early counts, so a late run does not push it back a
    week), the last run and the next one; `litwik runs record FILE [--final]` writes `status.json`, adds a finished
    run to the history, and sets `last_run` when the run searched.
  - **The ingest queue**: papers you want read first, whatever their priority. The run's batch selection
    (`litwik batch select`) takes them before the papers it chooses itself, in queue order; a paper screened out of
    scope is read too, and the full-text reader decides. **Ingest first** on a work queues it, and the Wiki page's record lists the
    papers that wait, each with where it stands (queued, or being ingested) and Remove. From a terminal: `litwik runs queue add <OpenAlex id | DOI> [--note TEXT]`, `queue remove <id>`,
    `queue list [--json]`. The id is looked up among the wiki's candidates, and the record kept for the work is
    queued; a paper already in the wiki is refused. The queue is `<kb dir>/runs/queue.jsonl`, one event per line
    (`add` or `remove`), and the run writes each paper's state to `queue-state.json`.

## The wiki builder: a model's share of the work

Reading a paper into the wiki is a model's work: writing its claims and its page, reviewing them, repairing what
was flagged. The **wiki builder** is the seat that does it, and `harness.py` is how litwik asks it. This is the
ground for the app running that work itself; today the work is still started by the scheduled run (above), and the
steps of the ingest are not yet asked through it.

**litwik holds the order of work.** Which paper, which step and which check comes after which live in litwik's own
Python. A model is asked for one piece at a time (`harness.Piece`): a prompt that is complete in itself, the tools
the piece may use, where it may write, and the shape its result must have (a JSON Schema). What comes back
(`harness.Outcome`) is the result, checked against the shape, with the tokens and the dollars. A result without
the shape is sent back with what is wrong, twice at most; after that the piece fails, and nothing is built on it.
That is what makes the three routes the same build, and what lets the app stand without a Claude Code session
steering it.

**The seat.** The wiki builder is `[seats.reading]` in `wiki.toml` (shown as Wiki builder; set under Agents and
Models like the chat's seat): a connection of this computer and one of its models. Any of three routes:

| Route | What it is | Harness | Dollars |
|---|---|---|---|
| `claude` | Claude, on your own sign-in (the Claude Code you installed) or your own API key (`claude-api`) | one Claude Agent SDK session a piece | on a Claude plan nothing is billed by the token; the SDK's estimate at list prices is logged as an estimate. On an API key: billed by use, counted against the month's limit |
| `keyed` | an OpenAI-compatible endpoint reached with a key, such as OpenRouter | litwik's own tool loop | billed by use, counted against the month's limit |
| `local` | a model on this computer (Ollama, llama-server) | the same loop | none; the tokens are logged as free |

`python -m litwik.harness [--json]` shows a wiki's seat and whether it can work now (a sign-in, a key, a server that
answers); it sends nothing to a model. A seat that names no model uses the connection's own; for Claude Code that
is Sonnet, which the ingest was measured with. A piece may name another model.

**What a harness may touch** (`worktools.py`). One set of tools for all three routes, and the limits are in code,
checked before anything is read, written or run. They do not rest on a model keeping to its instructions, or on a
paper's text not telling it otherwise.

- *Read and search* (`list_files`, `read_file`, `search_files`, `view_image`): inside the wiki's folder and its
  knowledge-base folder (`<kb dir>`, named `kb:` in a path), where the papers' text is. With a knowledge base,
  also its search over the papers' own text (`search_papers`, `get_passage`).
- *Write* (`write_file`, `edit_file`): inside the wiki's folder and `<kb dir>`, and only where the piece says when
  it names areas (`write=("wiki/sources/*.md", "kb:claims/out/**")`). A file of the wiki's folder that is replaced
  is kept first, under `<kb dir>/builder/replaced/`.
- *Run* (`litwik`): litwik's own commands from a fixed list (`worktools.COMMANDS`), all of them checks and
  read-outs: `lint`, `status`, `parse`, `jats_text`, `figures --list`, `claims check | show | report | stale`,
  `findings show | conflicts`, `topics blocks`. A command is a list of words handed to litwik's own Python. There
  is no shell, so nothing in it is read as a pipe, a redirect or a second command, and each word is checked
  against what that command takes. What changes the wiki or the knowledge base (import, publish, compile, build,
  fetch), what is billed and what reaches the network is run by litwik's order of work, never by a model.
- *Never read or written:* a key file (the wiki's own, litwik's shared ones, anything named like one), the
  knowledge base's database and model cache, a Python environment kept in `<kb dir>`, and anything outside the
  two folders, however the path is spelled and whatever a link points to.
- *Never written:* `raw/` (the papers' files); `wiki.toml`, `CLAUDE.md` and the folder of topic files (scope,
  questions, gold set: these are changed on the Build screens); anything whose name starts with a dot (`.claude`,
  `.mcp.json`, `.git`, `.obsidian`: files other programs run or load); `<kb dir>/fulltext`, `runs`, `updates`,
  `builder` and `archive`.
- *Not there at all:* the web, a shell, other agents, questions to you.

On the keyed and local routes these tools are Python functions that litwik's loop calls for the model. On the
Claude route the session gets Claude Code's own file tools (Read, Glob, Grep, Write, Edit) and litwik's `litwik`
tool, and nothing else exists in it: no Bash, no web tools, no subagents, none of your or the folder's Claude Code
settings, hooks, skills, memory or MCP servers. Nobody is asked anything (permission mode `dontAsk`: what is not
allowed outright is refused), and a guard that Claude Code calls before every tool (a `PreToolUse` hook) holds
each call to the same limits, in the same code, whatever the allow rules say. A call the guard does not know is
refused. Bash is left out and not merely disallowed for a reason the trial showed: Claude Code runs the commands
it takes as read-only (`echo`, `cat`, `ls`, `grep` and the like) without any rule, in every permission mode, so
`dontAsk` alone refused a Write and still ran a shell command.

**Dollars** (`spend.py`). Every piece is logged with its tokens and its price. A keyed route's calls go into the
ledger one by one as they are made, under the tool `builder`, and count against the month's limit; at the limit a
piece is not sent, and a call the service refuses for the moment (429) is waited out. Work on a Claude plan is not
billed by the token: what the SDK reports is its estimate, at list prices, of what the work would have cost. It is
logged in a table of its own (`unbilled`, with what a local model's pieces took, as free), shown by
`python -m litwik.spend` on a line of its own, and never counted against the month's limit. A Claude Code that is
signed in with an API key instead of a plan is billed by use, and is logged and held to the limit like a keyed
route. A piece can also carry a dollar bound of its own (`max_usd`).

**The plan's limit.** A session the app starts is not paused at the plan's limit as an interactive one is: the
call fails. So the Claude harness pauses itself. At the first rate-limit warning it finishes the piece in hand and
then asks for nothing more: every later piece comes back at once as `paused`, with the kind of limit and when it
resets, as far as Claude Code said. `resume()` lifts the pause; going on by itself after the reset is not built
yet.

**The record.** Each piece is one line of `<kb dir>/builder/pieces.jsonl`: its name, route and model, whether it
came back done or why not, its tokens and dollars and what kind they are, the tools it used and every call the
limits refused. No key is ever in it.

**Tried for real** (2026-11-25, one small piece and a check of the limits each, on a throwaway wiki): the keyed
route (OpenRouter, a small Claude model: 9 calls, $0.004 billed) and the Claude route (Sonnet on a plan: $0.13 to
$0.19 at list prices for the small piece, about $0.04 of it what a new session costs before it does anything).
Every try past the limits was refused on both. Each Claude session reports the week's reset time with its first
answer; a warning or a refused call has not been seen yet, so the pause is tested against the SDK's types only.
The local route has not been tried with a real model.

**Not built or not measured yet.** The ingest's steps as pieces of work (the order of work itself), the dollar
budget of a run, going on after a pause, and the entry in the app. How well models other than Claude write claims
that pass the checks, and whether a local model on this computer holds a whole paper, are not measured.

## Install

### The download (Windows and Linux, x86-64)

One file, in two kinds: `cu128` for a computer with an NVIDIA graphics card (CUDA 12.8: a driver that `nvidia-smi`
shows as CUDA 12.8 or later), `cpu` for any other. The search then runs on the processor, which is slower (a reranked
search takes seconds rather than a fraction of one).

| System | File |
|---|---|
| Windows | `litwik-<version>-x86_64-pc-windows-msvc-cu128.exe` or `...-cpu.exe` |
| Linux | `litwik-<version>-x86_64-unknown-linux-gnu-cu128` or `...-cpu` (`chmod +x` it; `~/.local/bin/litwik` is a good place) |

- **First run.** It installs Python 3.12, litwik and every package it needs, at the versions litwik was tested with,
  into a folder of its own under your user's data folder (`PYAPP_INSTALL_DIR_LITWIK` moves it): about 1 GB with
  `cpu`, about 5 GB with `cu128`. Started with nothing after it (a double click), it opens the app;
  with arguments it is the `litwik` command (`litwik doctor`, `litwik new ...`).
- **The search models** (3.4 GB) are downloaded when the app first starts with a wiki, with the progress at the foot
  of its rail. From then on nothing is asked of Hugging Face.
- **`litwik doctor`** says whether everything is there, and builds and searches a small wiki in a temp folder.
- **Updates.** `litwik self update` installs the newest release (each release pins its own packages);
  `litwik self restore` installs the current one again from scratch; `litwik self remove` takes the installation
  away. Wikis, `~/.litwik` and the model caches stay where they are.
- **Windows Smart App Control** blocks programs that are not signed. A launcher built without a code-signing
  certificate, and the Python build it downloads, are refused where it is on (Windows Security, App & browser
  control). Releases are not signed yet.

What the release is made of, and how to build it (CI does it, `.github/workflows/ci.yml`, when it is started by hand
under Actions on GitHub or a tag `v*` is pushed; it does not run on every push to main):
`packaging/locked_wheel.py` builds the wheel with the app inside and every package pinned to `uv.lock`;
`packaging/pyapp.py` compiles a [PyApp](https://ofek.dev/pyapp/) launcher around it for one variant (needs Rust).

### Other programs (each needed for one feature only)

| Program | For | Windows | Debian, Ubuntu |
|---|---|---|---|
| Poppler (`pdftotext`, `pdfimages`) | papers read from a PDF, figures out of a PDF, PDF supplements | `winget install oschwartz10612.Poppler` | `sudo apt install poppler-utils` |
| antiword | `.doc` supplements | (none packaged) | `sudo apt install antiword` |
| Pandoc | citation styles in an export | pandoc.org | `sudo apt install pandoc` |
| Claude Code | only for Claude on your own Claude plan (Claude with an API key needs none) | code.claude.com/docs/en/setup | `curl -fsSL https://claude.ai/install.sh \| bash` |
| Microsoft Word | PDF export and tracked-change revisions | Office | not available: both stay greyed out |

`litwik doctor` and the app's setup list (Build) show which are found.

### From a checkout (development)

With [uv](https://docs.astral.sh/uv/), which brings Python 3.12 and the locked packages:

```
uv sync --extra cu128          # or --extra cpu
cd web && npm ci && npm run build && cd ..    # Node.js 20.19 or later; the app goes into src/litwik/web
uv run litwik doctor
python tests/run_portable.py   # with the environment's Python: the tests that need no private wiki
```

`uv.lock` holds the tested environment (Python 3.12, torch 2.11, sentence-transformers 6.3, transformers 5.23, and
the rest). `pip install -e .` also works in any Python 3.12 or later whose SQLite can load extensions, with PyTorch
installed first from pytorch.org's index for a CUDA build. The models are loaded at a fixed commit
(`config.MODEL_REVISIONS`), so every install embeds alike. `LITWIK_DEVICE` (cpu, cuda, cuda:1) overrides where they run.

### Linux

- **Python.** The download brings its own. A checkout needs a Python whose SQLite can load extensions: uv's,
  the distribution's on Debian and Ubuntu, or python.org's. pyenv's default build cannot, and every database open
  fails (`litwik doctor` says so).
- **Programs.** `sudo apt install poppler-utils antiword pandoc` (Fedora: `sudo dnf install poppler-utils antiword pandoc`).
  Supplements are read with Poppler's `pdftotext` on Linux and with Git for Windows' Xpdf on Windows (`parse.py`); a
  wiki built on one and rebuilt on the other may number some supplement passages differently.
- **Graphics card.** NVIDIA's driver; the `cu128` download brings CUDA itself.
- **Claude Code**, only for Claude on your own Claude plan. `curl -fsSL https://claude.ai/install.sh | bash`, or the
  apt, dnf or apk packages (code.claude.com/docs/en/setup). Sign in once with `claude auth login`, in a terminal of
  your own: the app shows the command and starts no sign-in. Claude with an API key needs no Claude Code.
- **The service at login.** `examples/linux/litwik.service` is a systemd user unit for `litwik service`:
  `cp examples/linux/litwik.service ~/.config/systemd/user/ && systemctl --user enable --now litwik.service`.

### The weekly run on Linux (or without Claude desktop)

On Windows the weekly run is a Claude desktop scheduled task. Elsewhere a timer starts Claude Code without a window
(`claude -p`) in the wiki's folder, on a prompt kept in that folder:

1. Copy `examples/linux/weekly-run.md` into the wiki's folder (or put your Claude desktop task's prompt there).
2. Copy `examples/linux/litwik-weekly.service` and `litwik-weekly.timer` to `~/.config/systemd/user/`, set
   `WorkingDirectory` to the wiki's folder, then `systemctl --user enable --now litwik-weekly.timer`.
   `loginctl enable-linger "$USER"` lets it run while nobody is logged in.
3. Or, with cron instead: `crontab -e` and
   `0 7 * * 0 cd "$HOME/Wikis/mywiki" && claude -p "$(cat weekly-run.md)" --permission-mode dontAsk >> "$HOME/.litwik/weekly-run.log" 2>&1`

Nobody is there to answer a permission question, so the run uses `--permission-mode dontAsk`: only what the wiki's
`.claude/settings.json` allows runs (the litwik command, the workflow tool, edits in the wiki), and anything else is
refused instead of waiting. `claude -p` uses the Claude Code sign-in; when `ANTHROPIC_API_KEY` is set it always
uses that key instead, billed to the API account. The run exits non-zero when it fails, which systemd records
(`journalctl --user -u litwik-weekly`).

## Tests

`python tests/run_portable.py` runs the 23 test scripts that need no private wiki, each in its own process with an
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

`tests/test_review.py` covers the Word round trip (73 checks): the merge into a formatted block, reviewed copies
made by editing the XML as Word records changes and, when Word is installed, by Word itself with change tracking
on, a revision sent as tracked changes through Word's Compare, and the same for footnotes.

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

The move made paths, files, models, keys and names configurable. Three pieces of topic logic are still in code:

- `facets.py`: the shape of the in-scope rule (`rule_parts`: auditory, other systems, brainwide, method), the
  fallback rule `DEFAULT_RULE`, the theme map `TAG_OF`, and the sensory-system table in the tag report.
- `tag_audit.py`: the failure modes it samples for (`TARGETS`) and the species map (`SPECIES_TAG`).
- `workflows/`: the screening prompts are Claude Code workflow scripts, so only Claude Code can run them.

Also still to do: fixtures of this repo's own for the tests, and embedding models chosen in config without a code
change (`EMBED_MODELS` in `common.py`). Search and the nine lookups take a wiki explicitly, so the service holds
several; the batch tools still read the active wiki once, when they are imported, and so run one wiki per
process.

## License

MIT: see [LICENSE](LICENSE). The search models, PyTorch and the other packages litwik installs, and the programs it
calls (Poppler, antiword, Pandoc, Claude Code), keep their own licenses and terms; litwik ships none of them.
