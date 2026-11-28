# Wikis and the command line

Part of litwik's documentation; the short introduction is the [README](../README.md).

## A wiki

A wiki is a folder with `wiki/`, `raw/`, `discovery/` and `index.md`, plus a `wiki.toml` at the top.
[examples/wiki.toml](../examples/wiki.toml) lists every setting. In short, a `wiki.toml` says:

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
- When the draft is ready the wiki's first update begins by itself ([Build, Database and Wiki](build.md)): the searches, the decision model's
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
