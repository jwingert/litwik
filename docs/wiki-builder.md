# The wiki builder: a model's share of the work

Part of litwik's documentation; the short introduction is the [README](../README.md).

Reading a paper into the wiki is a model's work: writing its claims and its page, reviewing them, repairing what
was flagged. The **wiki builder** is the seat that does it, and `harness.py` is how litwik asks it. This is the
ground for the app running that work itself; today the work is still started by the scheduled run ([Build, Database and Wiki](build.md)), and the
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
  also its search over the papers' own text (`search_papers`, `get_passage`). A piece held to some files
  (`read=("kb:claims/input/<citekey>.txt", ...)`) reads only those; a listing or search of a folder that holds
  them among others answers from them alone and says so, and a folder that holds none of them is refused.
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
