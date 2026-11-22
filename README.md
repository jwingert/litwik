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

## What is still specific to the AC wiki

The move made paths, files, models, keys and names configurable. Three pieces of topic logic are still in code:

- `facets.py`: the shape of the in-scope rule (`rule_parts`: auditory, other systems, brainwide, method), the
  fallback rule `DEFAULT_RULE`, the theme map `TAG_OF`, and the sensory-system table in the tag report.
- `tag_audit.py`: the failure modes it samples for (`TARGETS`) and the species map (`SPECIES_TAG`).
- `workflows/`: the screening prompts are Claude Code workflow scripts, so only Claude Code can run them.

Also still to do: fixtures of this repo's own for the tests, embedding models chosen in config without a code
change (`EMBED_MODELS` in `common.py`), and one process serving several wikis (modules read the active wiki once,
when they are imported).
