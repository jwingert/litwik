# litwik

litwik builds a searchable library of the research literature on a question you name, on your own computer, and can
write and keep up a wiki from it. You work with it in an app in the browser; agents reach it through an MCP server.

![Half a minute of the app. Tags picked on the Library's map colour their works, and the work under the pointer shows its title. In the writer the side bar is put away, a sentence is typed, a picture's wrapping is changed from its right-click menu, and the flame switches the lights on.](docs/media/teaser.gif)

- **A library from one sentence.** It searches OpenAlex, screens what it finds against scope rules, merges
  duplicates, fetches the full text that is open, and indexes every passage and figure legend.
- **Search that quotes.** Answers are the papers' own passages, each with an ID that leads back to its place.
- **A wiki, if you want one.** An agent reads each paper in full. Its claims are tied to the sentences they rest
  on and checked by a second agent; topic pages are compiled from the findings that pass.
- **An app.** A library with a map of its works, search, a reader, a chat and a writer that cites from the library.
- **Your choice of models.** Claude, a model reached with a key, or a model on your own computer.

**The Library's map**, with one tag picked: the songbird studies stand apart.

![The map of every work in scope, lights out. The songbird studies are picked by tag and stand apart in blue, as one group.](docs/media/map.png)

**The writer**, beside the chat.

![A draft on a page like Word's: a title, a figure with the text wrapped around it, and citations from the wiki. The chat is on the right.](docs/media/write.png)

## How it works

**A search**: two searches, a merge, a second model's ranking, and the passages word for word.

![How a search runs, in seven steps. A question comes in. Word match finds the passages that contain the question's words; one that has them is held up. Meaning similarity: a model turns each text into numbers, an embedding, and similar meanings give similar numbers; a passage with none of the question's words is held up, its numbers close to the question's and an unrelated passage's far from them. The 30 papers that match best are searched again, and more of their passages turn up. The hits merge into 50 candidates, and the wiki's pages, searched the same two ways, add 25. A second model, the reranker, reads the question with each candidate and scores it. The best 8 come back word for word, each labelled by paper and paragraph.](docs/media/pipeline-search.gif)

**From a topic to a wiki**: the library when you press Build, the wiki on a run you schedule.

![How a wiki is built, in two rows. The library: you name a topic and an agent drafts scope rules, searches and tags; six sources are searched; a decision model screens each abstract; open full text is fetched; paragraphs and figure legends are indexed. The wiki: on a scheduled run an agent checks a paper's scope in its full text, a writer states its claims with the sentences they rest on, a blind reviewer and code check them, the paper gets its source page, and verified findings join the topic pages.](docs/media/pipeline-wiki.gif)

## Status

Early. litwik grew out of one wiki, in auditory neuroscience, and some of its topic logic is still specific to
that wiki ([Development](docs/development.md)). It runs on Windows and Linux (x86-64). No release
is published yet, so for now it is installed from a checkout.

## Install

With [uv](https://docs.astral.sh/uv/) and Node.js 20.19 or later (22 or later to run the app's tests, `npm test`):

```
git clone https://github.com/jwingert/litwik.git
cd litwik
uv sync --extra cu128          # an NVIDIA graphics card; --extra cu126 for a GTX 9xx or 10xx; otherwise --extra cpu
cd web && npm ci && npm run build && cd ..
uv run litwik doctor           # says what is there and what is missing
```

The search models (3.4 GB) are downloaded the first time the app starts with a wiki. Poppler, Pandoc and a few
other programs are each needed for one feature only. Xpdf 4, which reads PDF supplements, is fetched by litwik
into its own folder the first time it is needed (`LITWIK_NO_DOWNLOADS=1` turns that off; `litwik get-xpdf` does it by
hand). Not system-wide: it would hide Poppler's programs of the same names. [Install](docs/install.md) has the details, Linux notes and
the one-file download that is planned.

## Start

```
uv run litwik service --open
```

The app opens on a form: a title, what the wiki is about, and **Build**. Or from a terminal:
`litwik new "Sleep and memory" --about "How sleep stages and replay consolidate memories."`

## Models

The search models run on your computer. The chat, the wiki builder and the screening each take a model you choose
under **Agents**:

| Connection | What it needs |
|---|---|
| Claude, on your own sign-in | Claude Code, Anthropic's program, installed and signed in by you. litwik has no sign-in for Claude and never sees one. |
| Claude, with your own API key | A key from the Claude Console; billed by use. |
| OpenRouter or another OpenAI-compatible endpoint | Its key. |
| Ollama or llama-server | The server running on your computer; nothing a model reads leaves it. |
| TypeSafe (Jev) | Its key; a decision model for screening titles and abstracts. |

Papers, the index and your keys stay on your computer. What a model reads is sent only to the service you gave
that seat to; finding and fetching papers asks OpenAlex, PubMed and the publishers' sites.

## Lab server

One computer of the lab serves a read-only copy of a wiki to the lab network; each member connects with a token of
their own. [The lab server](docs/lan-server.md) has every step.

On the server, add a member and give them the token it prints, privately (it is shown once). A running
`litwik serve` reads the members file on each request: no restart.

```
litwik members add <name>      # litwik members list · litwik members remove <name>
```

The member installs litwik, opens **Lab servers** (in the rail of any wiki, or "Connect a lab server wiki" on the
first-run page), and gives the URL (`http://hyena:8766`), a name (`lab-ac`) and the token. Or in a terminal:
`litwik connect http://hyena:8766 --as lab-ac`.

## Documentation

- [Install](docs/install.md): the download, other programs, a checkout, Linux, the weekly run.
- [Wikis and the command line](docs/wikis.md): what a wiki is, starting one, running the tools.
- [Build, Database and Wiki](docs/build.md): making a wiki and keeping it up to date.
- [The app](docs/app.md): Library, Search, Reader, Write, Agents.
- [The local service](docs/service.md): its routes, the chat's limits, the MCP server.
- [The lab server](docs/lan-server.md): serving a wiki to the lab, adding members, connecting.
- [Search](docs/search.md): the two layers, what is searched, search at scale.
- [Layers, and the status of each work](docs/layers.md).
- [The wiki builder](docs/wiki-builder.md): a model's share of the work, and what it may do.
- [PDFs the scripts cannot fetch](docs/pdfs.md): the browser extension.
- [Development](docs/development.md): tests, and what is still specific to the first wiki.
- [Workflows](src/litwik/workflows/README.md): the agents' screening, checking and ingest workflows.

## License

MIT: see [LICENSE](LICENSE). The search models, PyTorch and the other packages litwik installs, and the programs it
calls (Poppler, Xpdf, antiword, Pandoc, Claude Code), keep their own licenses and terms; litwik ships none of them
(litwik downloads Xpdf from xpdfreader.com when it needs it, with its GPL license files).
