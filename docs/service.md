# The local service

Part of litwik's documentation; the short introduction is the [README](../README.md).

```
litwik service [--port 8765] [--only NAME ...] [--open] [--online] [--idle MINUTES] [--no-schedule]
litwik open [--print] [--port 8765]
litwik stop [--force] [--port 8765]

litwik release --to DIR [--no-pdfs]
litwik members add NAME | remove NAME | list
litwik serve --release DIR --allow CIDR [--allow CIDR ...] [--host 0.0.0.0] [--port 8766]
litwik connect URL --as NAME [--wiki W]
litwik disconnect NAME
```

The last five publish a wiki to the lab network and connect to it: see [The lab server](lan-server.md).

One process holds the embedding and reranking models and serves every wiki registered on this machine, on this
computer only (127.0.0.1):

- `/api/...`: JSON for an app. `/api/wikis` lists the wikis; under `/api/wikis/<wiki>/` are `stats`, `search`,
  `papers`, `papers/<citekey>` (with `/related` and `/passages`), `passage`, `figure`, `figure/image`, `pages`,
  `pages/<slug>`, and the POST routes `citations` and `check-draft`. `search?rerank=0` returns the first-stage
  hits without the reranker; `search?layer=wiki` or `layer=both` searches the wiki's own pages too ([Search](search.md));
  `tag=`, `prefer=`, `year_from=` and `year_to=` filter and boost by the papers' tags, which `search/filters` lists.
- `/mcp/<wiki>/`: that wiki's MCP server over HTTP, the same tools `litwik server` gives over stdio: the knowledge
  base's nine (search, passages, papers, figures, citations, draft check) and the Library's five (below). An
  agent that connects here shares the loaded models instead of starting its own copy.

- `/`: the app ([The app](app.md)), when it has been built.

**Keeping the wikis current.** While it runs, the service updates each wiki's library and reads papers into its pages at
the wiki's set times; the rules stand in [Build, Manage and Wiki](build.md), under Schedules. `--no-schedule` starts
nothing by the clock, for a second service on the same wikis.

**Stopping it.** Closing the browser leaves the service running. `litwik stop`, or **Stop litwik** at the foot of the
app's side bar, asks it to exit (`POST /api/service/stop`): open chats end and the inbox watcher closes, as with Ctrl+C.
While a step, an update or a chat answer is running it is not stopped and what is running is listed; `litwik stop
--force` (or confirming a second time in the app) stops it anyway, and that work is stopped.

**Only its owner.** Every account on the computer can reach 127.0.0.1, so every request must show the service's
token: a random secret made at its first start in `~/.litwik/service_token` (`LITWIK_HOME` moves it), readable by
its owner only (0600, in a folder made 0700, on Linux and macOS). Without it, or with a wrong one, the answer is
401 and nothing else; this holds for `/api/`, `/mcp/`, figures, PDFs, documents and the app's own pages.

- The browser: `litwik open` opens `http://127.0.0.1:8765/?token=...`. On Windows it hands that address to the
  browser. On Linux and macOS other accounts can read a browser's command line, so it writes the address into a page
  only your account can read and opens that page instead: the command line shows the page's file name, not the token.
  The page sends the browser on at once and is deleted a minute later. It goes in a folder the default browser can
  read and no other account can write to: a snap browser's own `~/snap/<name>/common` (Ubuntu's Chromium and Firefox
  cannot read hidden folders), else `$XDG_RUNTIME_DIR`, else litwik's own folder; on macOS the account's temp
  folder. When there is none, it prints the address to paste. That one address answers with a cookie
  named after the service's port and a fingerprint of the token (`litwik_8765_1a2b3c4d`; HttpOnly, SameSite=Strict,
  kept 400 days) and sends the browser on to the same address without the token, so it leaves the address bar. Use
  the address with 127.0.0.1 as given: a browser keeps the cookie for that name, not for localhost. `litwik service
  --open` does the same once the service answers, and so does the desktop launcher (`litwik desktop`, under Install). For a browser on another computer, through an SSH tunnel
  (`ssh -L 8766:127.0.0.1:8765 server`), run `litwik open --print` where the service runs, change the port in the
  address to the tunnel's local one, and open it: the browser sends the cookie back on any port, and the service looks
  for the one it gave. The fingerprint keeps that cookie apart from the one of a service on your own computer on the
  same port number.
- Programs send `Authorization: Bearer <token>`: `litwik server` (a session's MCP server) and the app's chat read it
  from the file, so a wiki's `.mcp.json` needs nothing new. `litwik server` and `litwik open` first ask
  `/api/proof?nonce=<random>`, which the service answers without the token with an HMAC of the nonce and its port made
  with the token, and send the token over that same connection only when it is right: another account that took the
  port while the service was down is never given it. A script on your own account may simply send it:
  `curl -H "Authorization: Bearer $(cat ~/.litwik/service_token)" http://127.0.0.1:8765/api/wikis`. The chat's
  Claude Code is given it in a file it reads as it starts (deleted once it has), never on its command line, and
  never sees the token file: its name is one the chat's guard refuses.
- To change the token, delete the file: the service makes a new one at once, and the browser needs `litwik open`
  again. A token file that is a link, another account's, or readable by others is replaced in the same way.

**What it answers.** Only requests addressed to this computer (127.0.0.1, localhost, ::1), with the token. A request that changes
something (POST, PUT, DELETE: the `citations` and `check-draft` routes, `tools/<name>`, the PDF routes) must carry
the header `X-Litwik` with any value, or post JSON (`Content-Type: application/json`), as the app, `litwik server`
and the app's chat do; a script that calls the service does the same (`curl -H "X-Litwik: 1" -H "Authorization: Bearer ..." ...`). A browser page
on another site can send neither without asking the service first, which it never allows, so it cannot make the
service act; the routes under `/api/` and `/mcp/` also refuse what a browser marks as coming from
another site, and files served from them that a browser could run (HTML, SVG, XML, scripts) are sandboxed and
offered as downloads. MCP clients that post JSON to `/mcp/<wiki>/` need no `X-Litwik` header (the token, yes).
Litwik's browser extension hands over PDFs on its two routes without it, by its own origin, and with the browser's
cookie.

**Models are held only while they are used.** A process loads the two models at its first search and lets them go
after three minutes without one: their memory on the graphics card and in the process is given back, and the next
search loads them again, which takes about six seconds. `litwik service` and `litwik serve` download the models at
their start but do not load them, so two of them can share one graphics card (until 2026-12-04 both loaded them at
the start, and `litwik serve` never let them go). `--idle MINUTES` sets the wait for `litwik service` and `litwik
serve`, and `LITWIK_IDLE_MINUTES` for any tool; 0 keeps them loaded. `/api/health` says `loaded`, `idle` or `loading` for each model, and the app shows it in its rail.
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
  limit. Either way it runs in the wiki's folder with this service's knowledge-base tools, under the same limits. It
  loads your own Claude Code settings and those of the wiki folder it started in, shared and local, as Claude Code
  itself does there (skills, commands, hooks, CLAUDE.md; a folder's allow rules only once Claude Code has trusted that
  folder), and names them in its first line; a chat on a lab server wiki loads yours only. Claude Code reads a
  CLAUDE.md and the files it imports itself, outside litwik's key guard, so a wiki's CLAUDE.md should not import a key
  file. Allow rules decide only what litwik's guard leaves to Claude Code. It reads all of Claude Code's folder but
  the keys, and writes none of it. What each message cost goes into the spending ledger (`spend.py`): billed dollars on an
  API key, where a chat is not sent once the month's limit is reached, and an estimate at list prices on your plan,
  which never counts against the limit. An agent other than Claude may change the open
  document and the wiki, and every edit asks first. It runs no commands, starts no agents of its own and schedules
  nothing. It reads only the wiki's folder, the documents folder and the folders linked to a document, never a key
  file or a file on a network share; it changes a document with its document tools, and writes, when allowed and
  asked, only files of the wiki's folder other than its settings, sources, topic files, instruction files and
  dot-files.
  A Claude chat always has Claude Code's full tools, and **Permissions** beside Send says how it uses them: **Auto**
  (the default) or **Manual**. It is always told what you have open. Before 2026-12-04 the pane had three switches
  (changes, full tools, auto mode) and a chat was read-only by default; a choice kept from then becomes Manual if
  full tools were on, else Auto. A request may still send `"mode": "read"` or `"edit"` (below).
  **Manual** is for when you want the chat to work as a
  Claude Code session in the wiki's folder does: it has the program's own tools (commands, code, the web, agents
  of its own) and asks as Claude Code asks. Every change to a file, a read outside the wiki's folders and an agent of
  its own are each put to you first, and so is a command, except the few Claude Code takes for harmless and runs
  unasked in any session (a version check, a listing); reading inside the wiki's folders is not asked about. It still never reads or writes
  a key or sign-in file with its file tools, refuses a command that names one, writes nothing in Claude Code's,
  litwik's or the knowledge base's folder and schedules nothing. It loads your Claude Code settings and the starting
  wiki folder's, shared and local (skills, commands, hooks, CLAUDE.md; a folder's allow rules only once Claude Code has
  trusted it; a CLAUDE.md's imports are read by Claude Code outside the key guard, so they should name no key file), and
  their allow rules decide only what litwik's guard leaves to Claude Code. What a command you allow does is yours to judge: text the chat has read (a paper, a page, a linked file)
  can ask it for a command, and the prompt is where you see it.
  **Auto**, for a model Claude Code offers it to, runs the chat in
  Claude Code's own auto mode: its safety check decides each command, change to a file, read outside the wiki's
  folders and agent of its own, and puts only a few to you. What Manual never allows (keys and sign-in files,
  the folders of Claude Code, litwik and the knowledge base, network shares, scheduling) stays refused. If your
  account or model has no auto mode, Claude Code starts in its default mode, the chat says so, and it asks as in
  Manual. On a model with no auto mode the menu offers Manual only.
  **Model and effort.** The model menu is the list your installed Claude Code offers (its own `/model` list: the
  default, the current models, and older ones under "More models"), read once per installed version and kept in
  `~/.litwik/claude_models.json`. A model that takes an effort level shows an effort menu beside it; the effort can
  change between two messages, and the chat goes on. When the list cannot be read (not signed in, an old program),
  the menu shows Default, opus, sonnet and haiku.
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
  (a library update does it: Manage, Run now); until then the agent lists and reads pages instead.

Either kind can change the documents you write, in a chat you let make changes: `document_outline` gives a draft
block by block with ids, and `edit_document` inserts, rewrites or deletes blocks, adds a citation after given
words, or places a picture with its caption, width and text wrapping. In a turn sent from the tab, every change is
put to you in words first (Allow or Refuse; a turn sent from another device does not ask: **Remote Control**,
below), the draft as it stood is kept in the document's history, and the editor shows the result at once. A
read-only chat is not offered the tool. The switch holds per message, not per chat: a turn's request may carry
`"mode": "read"` or `"edit"`, the conversation goes on, and Claude Code is told once at the head of its next message
that it may now make changes, or no longer may.

<a id="remote-control"></a>
**Remote Control.** A Claude Code chat can be put in the Claude apps (the phone app, claude.ai) with Claude Code's
own Remote Control, so that you can go on with it from another device.
- `POST /api/agent/sessions/<id>/remote` with `{"on": true, "name": "..."}` turns it on and answers
  `{"url": "https://..."}`, the session's link in the Claude apps; `{"on": false}` turns it off (`{"url": ""}`). The
  name is how the chat is listed there, 1 to 120 characters; the tab names it `litwik · <wiki title> · <tab title>`.
  A body that is not a JSON object, or a request the chat cannot take, is a `400` with the reason; an unknown chat
  is a `404`.
- `GET /api/agent/sessions/<id>/events` streams the chat's events outside the tab's own turns, one `data: <json>`
  frame each, for as long as the chat is open: first its state (`busy`, `remote_url`), then each change of the link
  (`{"type": "remote", "url": ...}`, `""` when off) and each turn sent from another device (its `start` carries
  `"remote": true`, then its message, its answer and its `done`); `closed` when the chat ends. A turn's
  events are numbered (`n`); with `?after=<n>` the stream also gives, after the state, the events numbered above `n`,
  which is the last one the tab showed (`0` for none). The app uses it so that a hidden tab, which does not read this
  stream unless Remote is on, shows what was said meanwhile.
- Who can use it: a Claude Code chat on your own Claude sign-in, a chat on a lab server wiki included. A chat on
  an API key (`claude-api`) is refused, so that its spend stays held to the month's limit; so are the other
  agents and a setup run.
- A turn sent from another device runs in the same chat and conversation, with the knowledge choice *Auto*. It
  makes the changes the chat's mode allows without asking, since no one at the tab is there to answer: in a
  read-only chat a change is still refused, and in an editing or full chat it is made. The agent's own questions
  are turned down with a note to ask in its reply. A built-in command typed there runs as Claude Code runs it.
  litwik's key guard holds every turn, from the tab or from another device.
- If turning it on or off fails or gets no answer within 60 seconds, litwik closes Claude Code, so that it is
  never left on where you cannot see it; the request is a `502` with the reason, and the next message starts
  Claude Code again with Remote Control off. Before Claude Code is closed, what it had already written is read to
  the end (up to 30 seconds), so a turn from another device that had finished keeps its answer and its cost.
- When Claude Code starts again for a mode, effort or tools change, or after its output stopped, Remote Control is
  turned on again under the same name and the link may change. If that fails, litwik closes Claude Code in the
  same way: the turn that started it ends with the error and its message is not sent, and the next message starts
  Claude Code with Remote Control off.
- Remote Control ends with the tab (the chat is closed) or with the service. The chat can be reopened then, with
  Remote Control off (**Past chats**, below).

Agents are listed in `~/.litwik/agents.toml` on top of the built-in ones (`claude`, `openrouter`, `ollama`,
`llama-server`); see the top of `agents.py`. A key lives in a file under `~/.litwik/keys/` or in an environment
variable, is read when a request is sent, and is never returned by a route. What an agent reads goes to its
provider, and the pane says which.

**Past chats** (`chatlog.py`). A chat begun in litwik can be reopened after its tab was closed, the page reloaded or
litwik restarted. The list holds the chats begun in litwik on that wiki, a wiki of this computer or a lab server's;
Claude Code sessions of your own in a terminal and the wiki builder's runs are not in it. A Claude chat is read from
Claude Code's own transcript, which litwik never changes; Claude Code deletes its transcripts by its own
`cleanupPeriodDays` setting. A chat with any other agent is saved by litwik after each turn, in a private file in
`~/.litwik/chats`, and deleted 30 days after its last save, when a list is opened. A reopened chat takes the present
permission, not the one it had, and its older copy, when one is still open, is closed. A Claude chat goes on with the
Claude agent and model asked for, any other chat with its own.
- `GET /api/wikis/<wiki>/agent/chats` answers `{"chats": [{"id", "title", "agent", "label", "model", "updated",
  "session"}]}`, newest first: `updated` in milliseconds, `session` the open chat that has it, or `""`.
- `POST /api/wikis/<wiki>/agent/sessions` with `{"agent", "model", "mode", "resume": "<id>"}` reopens one. It answers
  as for a new chat, with what was said so far as `events`; the last one says so when a lab server's pages changed
  since. An id that is not in the wiki's list is a `404`; a chat still answering, or an open copy that cannot be
  saved, is a `409` and stays open; a chat whose agent is now of another kind is a `400`.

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

`/api/wikis/<wiki>/documents` serves the writer (`documents.py`). A document is a folder under litwik's documents
folder (`~/.litwik/settings.toml` `[documents] dir`; by default `<Documents>/litwik`), shared by every wiki: `draft.html`, `document.json` (title,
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
  them; footnotes and endnotes; links; framed text and Word's text boxes, as text boxes with their width, side,
  wrapping and border (a list, table or picture in a box follows it, and a box inside a table becomes its
  paragraphs; the notes say both); Word's equations, as editable equations through Pandoc (one alone on its
  line, with its number, becomes a numbered display equation); and the page: paper, orientation, margins, body font,
  line spacing, a simple header and footer and the page number. A style the writer does not have is read for the formatting it gives,
  through the styles it is based on. The Word file is kept in the document's folder under `imported/`.
  What is not carried over as it was is said once, when the document first opens, and kept beside the file as
  `<name>.notes.txt`: tracked changes are taken as accepted and comments left out; citations a reference manager
  put in (Zotero, Mendeley, EndNote) stay as the text Word showed and are not linked to the wiki's papers; without
  Pandoc, an equation (or one Pandoc cannot convert) becomes its plain text, and the notes count them; a table of contents is left out. An old `.doc` is
  refused with the advice to save it as `.docx`. A reviewed copy of a document you sent out is not imported this
  way: it goes back through **Share & review**, which merges it into the draft.
- **Versions.** A copy of the draft is kept in `history/` every ten minutes while you write, and before an agent,
  an edit tool or a review change alters it; any of them can be brought back.

`/api/wikis/<wiki>/documents/<doc>/reviews` serves the Word round trip (`review.py`, standard library only: it reads
the .docx XML directly):

- **Send.** A round writes `reviews/round-N/sent.docx`, in which every block carries a hidden bookmark
  (`_lw_<block id>`), and keeps what was sent. With `tracked`, Word's own Compare writes `tracked.docx`, which
  shows what changed since the previous round as tracked changes.
- **Receive.** A copy that comes back is filed under the round it was made from and read into items: one for each
  edit in a paragraph, an added paragraph, a removed one, a changed equation, a comment with the text it is on. What
  the reviewer changed without tracking is found by comparing with the text sent, and its item has `untracked`. An
  ending of a paragraph that came back twice is no item: the copy lists it in `repeats`. Table cells and
  list items are blocks of their own; the reference list has no bookmark and is matched by its text. Footnotes are
  read from `word/footnotes.xml` as blocks of their own, each with its bookmark; a footnote whose bookmark Word's
  Compare dropped is matched by its wording. A footnote's number is not a change. A number the reviewer deleted is
  an edit that takes the footnote out when accepted; a footnote the reviewer added is shown and left for you to
  put in.
- **Marks.** `GET .../reviews/<n>/marks?returned=<k>` says where each item of a returned copy is in the draft as it
  stands: `{"stamp", "marks": {item: {"block", "size", "runs", "whole", "after", "why"}}}`. `runs` are places in the
  block's text with the words that go in there, `why` is the reason when an item, or a part of it, has no certain place,
  and `stamp` names the draft the places are for. It changes nothing, and what it gives is what accepting would do.
- **Decide.** Accepting an edit carries it, word by word, from Word's plain text into the block of the draft,
  keeping its formatting and leaving citations as they are. A change with no certain place (inside a formatted
  citation, say) is never guessed at: what can be placed is applied and the rest is named for you, or the block is
  left alone. A block is found by its id, so it does not matter how much you have edited since sending. An item that
  is accepted is not decided again (409).
- **Undo.** `reopen` opens a decided item again. An accepted edit is taken back out of its paragraph and the rest of the
  paragraph kept, and an accepted new paragraph is removed. It is refused (409), and nothing changes, when the
  paragraph has changed so that the edit has no certain place in it, when an edit's paragraph is no longer in the
  draft, when an edit was applied only in part and its paragraph has changed at all since, when a new paragraph's text
  is no longer the reviewer's, and for a removed paragraph or an equation, which come back through Versions. When the
  change is no longer in the draft, after an earlier version was restored, say, the item is opened and the draft left as
  it is; for an edit, only while its paragraph is still in the draft, and for an equation, only when it is again as it
  was sent.

Tracked revisions need Microsoft Word.

The nine lookups are the methods of `kb.Kb(wiki)`; both the MCP server and the JSON routes call them. Requests
not addressed to a local name, and browser requests from another site, are refused. Batch tools (`build`,
`discover`, `dedupe`, `facets`) stay separate commands.
