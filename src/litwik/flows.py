"""Workflow scripts run by litwik: every agent a piece of work of the wiki builder (harness.py).

The workflow scripts (workflows/*.js) hold the prompts and the order of a step of the wiki's work: read a paper and
write its claims, review them, repair them, link findings, rewrite a topic page. They were written for the Workflow
tool of Claude Code, whose agents hold Bash and every other tool while they read a paper's text. Here the same
script runs under Node (workflows/host.mjs) with the same API, and each agent() it asks for becomes one piece of
work of the wiki builder: a model with no shell and no web, that reads and writes only what the call names, runs
only the litwik commands it names, and stops after a number of turns. The limits are held in code (worktools.py),
whatever a paper's text tells the model.

    litwik flows run <workflow> <args.json> [--parallel N] [--out FILE] [--weekly --allowance-now P] [--warn-at P]
                     [--max-usd USD] [--dry-run]
    litwik flows list
    litwik flows check [<workflow> ...]

<workflow> is a script's name in the workflows folder (lean-ingest) or a path to one. The model is the wiki
builder's seat ([seats.reading] of wiki.toml: Claude Code on your own sign-in, a keyed model or a local one); a
script's `model: 'sonnet'` and `effort` hold on Claude Code and are left to the seat elsewhere.

What an agent() call may say, besides the Workflow tool's label, phase, schema, model and effort:

    tools      what it is offered: 'read', 'write', 'run' (the litwik tool), 'kb' (the knowledge base's search), or
               single tool names (worktools.ALL). Default: read.
    read       the files and folders it may read, besides those it may write (a folder covers what is under it; '*'
               in the last part of a path). Default: anywhere in the wiki's folder and its knowledge-base folder.
    write      the files it may write; a call offered 'write' names them.
    commands   the litwik commands it may run with the litwik tool (worktools.COMMANDS), such as 'claims check'.
    names      the names (citekeys, pages) those commands may be given.
    maxTurns   turns of tool use before it is given up (default DEFAULT_TURNS, at most MAX_TURNS).
    maxUsd     stop it when its dollars (billed, or the estimate on a plan) pass this.
    copyFirst  [[from, to], ...]: copied by litwik before the agent starts, when `to` is not there yet: a page that
               the agent then edits without retyping it. `from` must be one it may read and `to` one it may write.
    contract   false: leave the wiki's CLAUDE.md out of its instructions (it is there by default, as the Workflow
               tool gave it).

Paths are given in full, as the Python step that wrote the args gives them, or from the wiki's folder, or as
kb:... A path outside the wiki's folder and its knowledge-base folder is refused, and so is a call that names
something its limits never allow: agent() then throws in the script, as for a schema the Workflow tool refuses.

A script also gets `wiki` ({name, root, kb}: the wiki's folders, as this computer names them), `host`
({name: 'litwik'}: a converted script refuses to run anywhere else) and `litwik(words)`, which runs one of
SCRIPT_COMMANDS for the script itself (never for an agent) and returns {exit_code, output}.

What a run leaves: <kb dir>/flows/<stamp>-<workflow>/ with log.txt, pieces.jsonl (every agent's outcome: tokens,
dollars, refusals, why it stopped) and result.json (what the script returned; also at --out). Each piece is also in
<kb dir>/builder/pieces.jsonl and the ledger (spend.py), as the harness logs it.

Spending. Every agent has a turn cap. The harness pauses at a rate-limit warning about a window used at --warn-at
or more (default: the wiki's total_ceiling_percent, [runs] of wiki.toml), and at any refusal: what is still to do
comes back as null, and the run says so (exit 4). --weekly: the run is part of the scheduled weekly run, which gives
the week's total use now (--allowance-now; exit 2 without it). It is refused (exit 3) while the scheduled run is
paused, and when `runs.gate` says the caps or the ceiling leave no room. (The batch's size is set by `batch select`,
which counts a whole run's points a paper.) --max-usd: once the run's agents have cost this many dollars (billed, or the
estimate on a plan), no further agent is started: those at work finish, the rest come back as null (exit 6). Exit 5: no
agent finished.

Node.js 20 or later runs the scripts: the first `node` on PATH (never the current folder's), the usual install
folders, or LITWIK_NODE. It is run from an empty folder, with only the host, the script and the run's context
readable to it where Node's permission model allows (Node 20 and later).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config, harness, runs, worktools
from .config import Wiki
from .worktools import KB, NAME, NUMBER, READ, RUN, WRITE, Refused

FOLDER = Path(__file__).resolve().parent / "workflows"
HOST = FOLDER / "host.mjs"
DEFAULT_TURNS = 60
MAX_TURNS = 400
PARALLEL = min(16, max(2, (os.cpu_count() or 4) - 2))  # agents at work at once: the Workflow tool's own cap
PIECE_TIMEOUT_S = 3600.0
LINE_LIMIT = 256 * 1024 * 1024        # one message between litwik and the host: an agent's prompt, a script's result
TOOL_GROUPS = {"read": READ, "write": WRITE, "run": RUN, "kb": KB}
CLAUDE_MODELS = re.compile(r"^(sonnet|opus|haiku|fable)(\[1m\])?$|^claude-", re.I)
EFFORTS = ("low", "medium", "high", "xhigh", "max")
NODE_MAJOR = 20
# litwik commands a script itself may run (never an agent): (module, switches it may add)
SCRIPT_COMMANDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "screen next": ("litwik.screen", ("--json", "--go-on")),
}
CONTRACT = ("The wiki's contract, its CLAUDE.md, follows for reference, as the people and the sessions that keep the wiki read it. "
            "Where it names tools, commands or steps this piece of work is not given, they are not part of this piece: the task above "
            "says what to do.\n\n")
CHECK_WORDS = {  # what a converted script may not say: its agents have none of it
    "Bash": re.compile(r"\bBash\b"), "PowerShell": re.compile(r"\bPowerShell\b"), "helper scripts": re.compile(r"helper script", re.I),
    "a backslash join": re.compile(r"\$\{[^}]+\}\\\\"), "a path of this computer": re.compile(r"[A-Za-z]:\\\\Users|[A-Za-z]:/Users|\.ac_kb"),
    "a Python executable": re.compile(r"python\.exe", re.I),
}


class FlowError(RuntimeError):
    """A workflow cannot run as asked. The text says why, and what to do."""


# ---------------------------------------------------------------------------------------------- Node
def _version(node: str) -> tuple[int, int]:
    done = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    found = re.match(r"v(\d+)\.(\d+)", (done.stdout or "").strip())
    return (int(found.group(1)), int(found.group(2))) if found else (0, 0)


def _candidates() -> list[Path]:
    exe = "node.exe" if os.name == "nt" else "node"
    out = [Path(folder) / exe for folder in os.environ.get("PATH", "").split(os.pathsep) if folder and os.path.isabs(folder)]
    home = Path.home()
    if os.name == "nt":
        for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                out += [Path(base) / "Programs" / "nodejs" / exe, Path(base) / "nodejs" / exe]
        if os.environ.get("NVM_SYMLINK"):
            out.append(Path(os.environ["NVM_SYMLINK"]) / exe)
    else:
        out += [Path("/usr/local/bin/node"), Path("/usr/bin/node"), Path("/opt/homebrew/bin/node"), home / ".volta" / "bin" / "node"]
        out += sorted((home / ".nvm" / "versions" / "node").glob("v*/bin/node"), reverse=True)
    return out


def node() -> tuple[str, tuple[int, int]]:
    """Node.js to run the scripts with, and its version. Raises FlowError when there is none new enough."""
    given = os.environ.get("LITWIK_NODE", "").strip()
    tried: list[str] = []
    for candidate in ([Path(given)] if given else _candidates()):
        if not candidate.is_file():
            continue
        try:
            version = _version(str(candidate))
        except (OSError, subprocess.SubprocessError):
            continue
        if version[0] >= NODE_MAJOR:
            return str(candidate), version
        tried.append(f"{candidate} (v{version[0]}.{version[1]})")
    raise FlowError(f"Node.js {NODE_MAJOR} or later runs the workflow scripts, and none was found"
                    + (f" (only {', '.join(tried)})" if tried else "") + ". Install it from nodejs.org, or name it in LITWIK_NODE.")


_REPEATED: dict[str, bool] = {}


def _repeats_allow_flag(node: str) -> bool:
    """Whether this Node takes one --allow-fs-read per path. Node 22 and later releases of Node 20 (20.20 does) do,
    and refuse a comma-separated list with a warning, then deny every read; earlier Node 20 releases take only the
    list. Node is asked once: given a list, a Node of the new kind says that lists are "no longer valid"."""
    if node not in _REPEATED:
        try:
            done = subprocess.run([node, "--experimental-permission", "--allow-fs-read=/a,/b", "-e", ""], capture_output=True,
                                  text=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _REPEATED[node] = "comma-separated list" in (done.stderr or "")
        except (OSError, subprocess.SubprocessError):
            _REPEATED[node] = False
    return _REPEATED[node]


def node_flags(version: tuple[int, int], readable: list[Path], node: str | None = None) -> list[str]:
    """Node's permission model, so that the host reads only the files it is given and starts nothing. From 22.13 the
    model is --permission; before, --experimental-permission, with the paths as one list or one flag each, as that
    Node takes them (`node`, the program, is asked; without it, the list)."""
    major, minor = version
    if major > 22 or (major == 22 and minor >= 13):
        return ["--permission", *(f"--allow-fs-read={path}" for path in readable)]
    if node and _repeats_allow_flag(node):
        return ["--experimental-permission", *(f"--allow-fs-read={path}" for path in readable)]
    return ["--experimental-permission", "--allow-fs-read=" + ",".join(str(path) for path in readable)]


def script_path(name: str) -> Path:
    """A workflow by its name in the workflows folder, or a path to one."""
    given = Path(name)
    if given.suffix == ".js" and given.is_file():
        return given.resolve()
    path = FOLDER / f"{name}.js"
    if not re.match(r"^[a-z0-9][a-z0-9-]*$", name) or not path.is_file():
        known = ", ".join(sorted(p.stem for p in FOLDER.glob("*.js")))
        raise FlowError(f"no workflow '{name}': the workflows are {known}")
    return path


def meta_of(path: Path) -> dict:
    """The script's name and description, read from its meta (a plain literal)."""
    text = path.read_text(encoding="utf-8")
    head = text[:text.find("}\n") + 1] if "}\n" in text else text[:2000]
    out = {}
    for key in ("name", "description", "whenToUse"):
        found = re.search(rf"\b{key}:\s*'((?:[^'\\]|\\.)*)'", head)
        if found:
            out[key] = found.group(1)
    return out


# ---------------------------------------------------------------------------------------------- one run
def dummy(schema: Any) -> Any:
    """A value of the shape a JSON Schema asks for: the first of its values, 1 for a number, true, "" or [] (a dry run)."""
    if not isinstance(schema, dict):
        return None
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    kind = kind[0] if isinstance(kind, list) and kind else kind
    if kind == "object":
        return {key: dummy(sub) for key, sub in (schema.get("properties") or {}).items()}
    return {"array": [], "integer": 1, "number": 1, "boolean": True, "string": ""}.get(kind)


class DryHarness:
    """A harness that asks no model: every piece of work is answered at once with a result of the shape asked for
    (`flows run --dry-run`). It shows what a workflow would ask, of which seat, with which limits, before anything is
    spent; and a call whose limits litwik refuses is refused as in a real run."""
    route = "dry"

    def __init__(self, route: str = "claude"):
        self.route = route
        self.pieces: list[harness.Piece] = []
        self.paused, self.warn_at = None, None

    async def run(self, piece: harness.Piece) -> harness.Outcome:
        self.pieces.append(piece)
        return harness.Outcome(piece=piece.name, route="dry", ok=True, result=dummy(piece.shape) if piece.shape else "(a dry run: no model was asked)",
                               dollars="free")

    def stop(self) -> None:
        pass

    async def close(self) -> None:
        pass


@dataclass
class Record:
    """One agent of a run, as the run keeps it."""
    label: str
    phase: str
    outcome: dict = field(default_factory=dict)


class Run:
    """One workflow script, run once. `harness` is the wiki builder's harness (a test hands in a stand-in)."""

    def __init__(self, wiki: Wiki, script: Path, args: Any, parallel: int = PARALLEL, harness_: Any = None, warn_at: float | None = None,
                 piece_timeout: float = PIECE_TIMEOUT_S, echo: bool = True, max_usd: float | None = None):
        self.wiki, self.script, self.args = wiki, script, args
        self.harness = harness_ if harness_ is not None else harness.harness_for(wiki)
        if warn_at is not None:
            self.harness.warn_at = warn_at
        self.route = getattr(self.harness, "route", "")
        self.parallel = max(1, int(parallel))
        self.slots = asyncio.Semaphore(self.parallel)
        self.limits = worktools.Limits(wiki)
        self.piece_timeout, self.echo, self.max_usd = piece_timeout, echo, max_usd
        contract = wiki.root / "CLAUDE.md"
        self.contract = contract.read_text(encoding="utf-8-sig") if contract.is_file() else ""
        self.records: list[Record] = []
        self.counted = 0
        self.notes: list[str] = []
        self.default_turns: list[str] = []  # agents whose call named no maxTurns
        self.refused_agents: list[str] = []  # agent() calls whose limits litwik refused
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.folder = wiki.kb_dir / "flows" / f"{stamp}-{script.stem}"
        self.folder.mkdir(parents=True, exist_ok=True)
        self._log = (self.folder / "log.txt").open("a", encoding="utf-8")
        self._write = asyncio.Lock()
        self._stopping = False

    # -- what the run says
    def say(self, text: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {text}"
        self._log.write(line + "\n")
        self._log.flush()
        if self.echo:
            print(line, flush=True)

    # -- an agent's limits
    def area(self, given: Any, kind: str) -> str:
        """A path an agent() call names, as a pattern of worktools' (wiki/sources/x.md, kb:claims/out/x.*)."""
        text = str(given or "").strip()
        if not text or "\x00" in text:
            raise FlowError(f"{kind}: an empty path")
        head, slash, tail = text.replace("\\", "/").rpartition("/")
        if any(c in head for c in "*?"):
            raise FlowError(f"{text}: '*' and '?' may stand only in the last part of a path")
        wild = any(c in tail for c in "*?")
        if wild and (".." in tail or not slash):
            raise FlowError(f"{text}: a pattern names files of one folder, such as <folder>/<citekey>.*")
        real = self.limits.place(head if wild else text)
        if not self.limits.area(real):
            raise FlowError(f"{text}: outside the wiki's folder and its knowledge-base folder")
        shown = self.limits.shown(real)
        if shown in ("", "kb:") and not wild:
            raise FlowError(f"{text}: a whole folder of the wiki; name the files or a folder inside it")
        pattern = (shown + ("" if shown.endswith((":", "/")) or not shown else "/") + tail) if wild else shown
        if kind == "write" and not wild:
            why = self.limits.write(real)
            if why:
                raise FlowError(f"{text}: {why}")
        elif kind == "read" and not wild:
            why = self.limits.read(real)
            if why:
                raise FlowError(f"{text}: {why}")
        return pattern

    def piece_of(self, prompt: str, opts: dict) -> tuple[harness.Piece, list[tuple[Path, Path]]]:
        """The piece of work an agent() call asks for, and the copies to make before it starts. Raises FlowError."""
        if not isinstance(opts, dict):
            raise FlowError("agent(prompt, opts): opts is an object")
        self.counted += 1
        label = re.sub(r"\s+", " ", str(opts.get("label") or f"agent-{self.counted}"))[:160]
        tools: list[str] = []
        for t in (opts.get("tools") if opts.get("tools") is not None else ["read"]):
            group = TOOL_GROUPS.get(str(t))
            if group is None and str(t) not in worktools.ALL:
                raise FlowError(f"{label}: no tool '{t}' (read, write, run, kb, or one of {', '.join(worktools.ALL)})")
            tools += list(group or (str(t),))
        read = [self.area(p, "read") for p in opts.get("read") or []]
        write = [self.area(p, "write") for p in opts.get("write") or []]
        commands = [str(c) for c in opts.get("commands") or []]
        unknown = [c for c in commands if c not in worktools.COMMANDS]
        if unknown:
            raise FlowError(f"{label}: not a command a piece of work may run: {', '.join(unknown)}")
        if commands and "litwik" not in tools:
            raise FlowError(f"{label}: commands are run with the litwik tool: add 'run' to its tools")
        names = [str(n) for n in opts.get("names") or []]
        if any(not NAME.match(n) for n in names):
            raise FlowError(f"{label}: names are citekeys or page names")
        if any(t in WRITE for t in tools) and not write:
            raise FlowError(f"{label}: an agent that writes names the files it writes (write)")
        if "maxTurns" not in opts:
            self.default_turns.append(label)
        turns = opts.get("maxTurns", DEFAULT_TURNS)
        if isinstance(turns, bool) or not isinstance(turns, (int, float)) or not 1 <= turns <= MAX_TURNS:
            raise FlowError(f"{label}: maxTurns is a number from 1 to {MAX_TURNS}")
        usd = opts.get("maxUsd")
        if usd is not None and (isinstance(usd, bool) or not isinstance(usd, (int, float)) or usd <= 0):
            raise FlowError(f"{label}: maxUsd is a number of dollars above 0")
        schema = opts.get("schema")
        if schema is not None and not (isinstance(schema, dict) and schema.get("type") == "object"):
            raise FlowError(f"{label}: a schema is a JSON Schema of an object")
        model = str(opts.get("model") or "")
        if model and self.route != "claude" and CLAUDE_MODELS.match(model):
            model = ""  # Claude Code's names mean nothing to another route: the seat's model does the work
        effort = str(opts.get("effort") or "")
        system = CONTRACT + self.contract if self.contract and opts.get("contract") is not False else ""
        piece = harness.Piece(name=label, prompt=prompt, tools=tuple(dict.fromkeys(tools)), shape=schema, system=system, write=tuple(write),
                              read=tuple(read), commands=tuple(commands), names=tuple(names), model=model,
                              effort=effort if effort in EFFORTS else "", max_rounds=int(turns), max_usd=float(usd) if usd is not None else None)
        try:
            tools_here = worktools.WorkTools(self.wiki, piece.tools, piece.write, piece.commands, read=piece.read, names=piece.names)
            copies = []
            for pair in opts.get("copyFirst") or []:
                if not (isinstance(pair, (list, tuple)) and len(pair) == 2):
                    raise FlowError(f"{label}: copyFirst holds [from, to] pairs")
                copies.append((tools_here.readable(pair[0]), tools_here.writable(pair[1])))
        except (Refused, ValueError) as exc:
            raise FlowError(f"{label}: {exc}") from None
        return piece, copies

    # -- an agent, run
    async def agent(self, prompt: str, opts: dict) -> dict:
        """One agent() call: {"result": ...} (None when it did not finish) or {"refused": why}."""
        try:
            piece, copies = self.piece_of(prompt, opts)
        except FlowError as exc:
            self.say(f"refused: {exc}")
            self.refused_agents.append(str(exc))
            return {"refused": str(exc)}
        record = Record(piece.name, str(opts.get("phase") or ""))
        self.records.append(record)
        async with self.slots:
            if self._stopping:
                record.outcome = {"piece": piece.name, "ok": False, "stopped": "stopped", "error": "the run was stopped"}
                return {"result": None}
            if self.max_usd is not None and self.usd() >= self.max_usd:
                record.outcome = {"piece": piece.name, "ok": False, "stopped": "cap", "error": "the run's dollar cap is reached"}
                outcome = None
            else:
                for source, dest in copies:
                    if not dest.exists() and not isinstance(self.harness, DryHarness):
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(source, dest)
                self.say(f"start {piece.name}" + (f" ({record.phase})" if record.phase else ""))
                try:
                    outcome = await asyncio.wait_for(self.harness.run(piece), timeout=self.piece_timeout)
                    record.outcome = outcome.record()
                except asyncio.TimeoutError:
                    record.outcome = {"piece": piece.name, "ok": False, "stopped": "failed", "error": f"stopped after {self.piece_timeout:.0f} seconds"}
                    outcome = None
        o = record.outcome
        cost = f", ${o['usd']:.2f}" + (" estimated" if o.get("estimate") else "") if isinstance(o.get("usd"), (int, float)) else ""
        refusals = f", {len(o.get('refused') or [])} refused" if o.get("refused") else ""
        self.say(f"{'done' if o.get('ok') else 'NOT DONE'} {piece.name}: {o.get('rounds', 0)} turns, {o.get('input_tokens', 0):,} in / "
                 f"{o.get('output_tokens', 0):,} out{cost}{refusals}" + ("" if o.get("ok") else f"; {o.get('stopped')}: {str(o.get('error'))[:300]}"))
        async with self._write:
            with (self.folder / "pieces.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "phase": record.phase, **o},
                                   ensure_ascii=False, default=str) + "\n")
        return {"result": outcome.result if outcome is not None and outcome.ok else None}

    def script_command(self, words: Any) -> dict:
        """litwik(words) from the script itself: one of SCRIPT_COMMANDS."""
        if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words) or len(words) < 2:
            return {"refused": "litwik(words): a list of words, such as ['screen', 'next', '--json']"}
        name = f"{words[0]} {words[1]}"
        if name not in SCRIPT_COMMANDS:
            return {"refused": f"a script may run only: {', '.join(SCRIPT_COMMANDS)}"}
        module, flags = SCRIPT_COMMANDS[name]
        rest = words[2:]
        if any(w not in flags for w in rest):
            return {"refused": f"'{name}' takes only {', '.join(flags)} here"}
        env = {k: v for k, v in os.environ.items()} | {"LITWIK_WIKI": str(self.wiki.config_path), "PYTHONIOENCODING": "utf-8",
                                                     "NoDefaultCurrentDirectoryInExePath": "1"}
        try:
            with tempfile.TemporaryDirectory(prefix="litwik-run-") as empty:
                done = subprocess.run([sys.executable, "-P", "-X", "utf8", "-m", module, words[1], *rest], cwd=empty, env=env, capture_output=True,
                                      text=True, encoding="utf-8", errors="replace", timeout=3600, stdin=subprocess.DEVNULL,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            self.say(f"litwik {' '.join(words)}: stopped after an hour")
            return {"result": {"exit_code": 124, "output": "stopped after an hour"}}
        self.say(f"litwik {' '.join(words)}: exit {done.returncode}")
        return {"result": {"exit_code": done.returncode, "output": (done.stdout or "") + (done.stderr or "")}}

    # -- the script
    async def go(self) -> Any:
        """Run the script to its end. Returns what it returned. Raises FlowError when it failed."""
        path, version = node()
        with tempfile.TemporaryDirectory(prefix="litwik-flow-") as empty:
            context = Path(empty) / "context.json"
            context.write_text(json.dumps({"args": self.args, "wiki": {"name": self.wiki.name, "root": str(self.wiki.root),
                                                                        "kb": str(self.wiki.kb_dir)}}, ensure_ascii=False), encoding="utf-8")
            command = [path, *node_flags(version, [HOST, self.script, context], path), str(HOST), str(self.script), str(context)]
            env = {k: v for k, v in os.environ.items() if not k.startswith("NODE_")} | {"NoDefaultCurrentDirectoryInExePath": "1"}
            proc = await asyncio.create_subprocess_exec(*command, cwd=empty, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.PIPE, limit=LINE_LIMIT,
                                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.say(f"{self.script.stem}: started on {self.wiki.title} [{self.wiki.name}], {self.route} route, at most "
                     f"{self.parallel} agents at once; record in {self.folder}")
            tasks: set[asyncio.Task] = set()
            errors: list[str] = []

            async def answer(message_id: int, body: dict) -> None:
                async with self._write:
                    if proc.stdin is None or proc.stdin.is_closing():
                        return
                    proc.stdin.write((json.dumps({"id": message_id, **body}, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
                    with contextlib.suppress(ConnectionError):
                        await proc.stdin.drain()

            async def handle(message: dict) -> None:
                try:
                    if message.get("type") == "agent":
                        body = await self.agent(str(message.get("prompt") or ""), message.get("opts") or {})
                    else:
                        body = await asyncio.to_thread(self.script_command, message.get("words"))
                except Exception as exc:  # noqa: BLE001 - the script gets null and goes on; the log says why
                    self.say(f"litwik failed on a request of the script: {type(exc).__name__}: {str(exc)[:300]}")
                    body = {"result": None}
                await answer(message["id"], body)

            async def read_errors() -> None:
                assert proc.stderr is not None
                async for line in proc.stderr:
                    text = line.decode("utf-8", "replace").rstrip()
                    if text:
                        errors.append(text)
                        self.say(f"node: {text[:500]}")

            err_task = asyncio.create_task(read_errors())
            outcome: dict | None = None
            try:
                assert proc.stdout is not None
                async for raw in proc.stdout:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        message = json.loads(line)
                    except ValueError:
                        self.say(f"node said something that is not the protocol: {line[:300]}")
                        continue
                    kind = message.get("type")
                    if kind == "log":
                        self.say(str(message.get("text", "")))
                    elif kind == "phase":
                        self.say(f"== {message.get('title', '')}")
                    elif kind in ("agent", "litwik") and isinstance(message.get("id"), int):
                        task = asyncio.create_task(handle(message))
                        tasks.add(task)
                        task.add_done_callback(tasks.discard)
                    elif kind in ("done", "error"):
                        outcome = message
                        break
            except (asyncio.CancelledError, KeyboardInterrupt):
                self._stopping = True
                with contextlib.suppress(Exception):
                    self.harness.stop()
                raise
            finally:
                for task in list(tasks):
                    task.cancel()
                with contextlib.suppress(Exception):
                    if proc.stdin is not None:
                        proc.stdin.close()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), timeout=20)
                if proc.returncode is None:
                    with contextlib.suppress(Exception):
                        proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(err_task, timeout=5)
            if outcome is None:
                raise FlowError("the workflow ended without a result" + (f": {errors[-1]}" if errors else ""))
            if outcome.get("type") == "error":
                raise FlowError(f"the workflow failed: {outcome.get('message')}\n{outcome.get('stack', '')}".strip())
            return outcome.get("result")

    def usd(self) -> float:
        """What the run's agents have cost so far, in dollars (billed, or the estimate on a plan)."""
        return round(sum(r.outcome["usd"] for r in self.records if isinstance(r.outcome.get("usd"), (int, float))), 6)

    def summary(self) -> dict:
        outcomes = [r.outcome for r in self.records]
        stopped: dict[str, int] = {}
        for o in outcomes:
            if not o.get("ok"):
                stopped[str(o.get("stopped") or "failed")] = stopped.get(str(o.get("stopped") or "failed"), 0) + 1
        return {"agents": len(outcomes), "done": sum(1 for o in outcomes if o.get("ok")), "not_done": stopped,
                "input_tokens": sum(int(o.get("input_tokens") or 0) for o in outcomes),
                "output_tokens": sum(int(o.get("output_tokens") or 0) for o in outcomes),
                "usd": round(self.usd(), 4), "usd_is": "estimate" if any(o.get("estimate") for o in outcomes) else "billed or free",
                "refused_calls": sum(len(o.get("refused") or []) for o in outcomes),
                "agents_refused": list(self.refused_agents), "default_turns": list(self.default_turns),
                "capped": any(o.get("stopped") == "cap" for o in outcomes), "paused": getattr(self.harness, "paused", None)}

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._log.close()


async def run_flow(wiki: Wiki, name: str, args: Any, parallel: int = PARALLEL, warn_at: float | None = None, harness_: Any = None,
                   out: Path | None = None, echo: bool = True, max_usd: float | None = None) -> tuple[Any, dict, Path]:
    """Run a workflow on a wiki. Returns (what the script returned, the run's summary, the run's folder). Once its
    agents have cost `max_usd` dollars, no further one is started."""
    flow = Run(wiki, script_path(name), args, parallel=parallel, harness_=harness_, warn_at=warn_at, echo=echo, max_usd=max_usd)
    try:
        try:
            result = await flow.go()
        finally:
            with contextlib.suppress(Exception):
                await flow.harness.close()
        summary = flow.summary()
        text = json.dumps(result, indent=1, ensure_ascii=False, default=str)
        (flow.folder / "result.json").write_text(text + "\n", encoding="utf-8")
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text + "\n", encoding="utf-8")
        (flow.folder / "summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n", encoding="utf-8")
        flow.say(f"{flow.script.stem}: {summary['done']} of {summary['agents']} agents done; {summary['input_tokens']:,} tokens in, "
                 f"{summary['output_tokens']:,} out; ${summary['usd']:.2f} ({summary['usd_is']}); {summary['refused_calls']} tool calls refused"
                 + (f"; not done: {summary['not_done']}" if summary["not_done"] else "")
                 + (f"; CAPPED at ${max_usd:.2f}" if summary["capped"] else "")
                 + (f"; PAUSED at a rate-limit warning: {summary['paused']}" if summary["paused"] else ""))
        return result, summary, flow.folder
    finally:
        flow.close()


def spent(wiki: Wiki, since: dt.datetime) -> float:
    """What the wiki's agents have cost since a time (local, without a zone), in dollars, by the record the harness
    keeps of every agent when it ends (<kb dir>/builder/pieces.jsonl): a workflow's and the wiki builder's, each once,
    and those of a run that was cut off. A line that is broken or gives no usable time or dollars counts 0. Raises
    OSError when the record is there and cannot be read."""
    total = 0.0
    try:
        with (wiki.kb_dir / "builder" / "pieces.jsonl").open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    piece = json.loads(line)
                    usd, at = piece["usd"], dt.datetime.fromisoformat(piece["at"])
                    if not isinstance(usd, bool) and math.isfinite(usd) and usd >= 0 and at >= since:
                        total += usd
                except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
                    continue
    except FileNotFoundError:
        return 0.0
    return round(total, 6)


# ---------------------------------------------------------------------------------------------- the static check
def check_script(path: Path) -> list[str]:
    """What is wrong with a converted script: words its agents cannot follow, machine paths, no turn cap, no guard
    against the Workflow tool, or a script that does not compile under the host. [] when it passes."""
    text = path.read_text(encoding="utf-8")
    problems = [f"says {what}" for what, rx in CHECK_WORDS.items() if rx.search(text)]
    if "maxTurns" not in text:
        problems.append("gives its agents no maxTurns")
    if "host.name !== 'litwik'" not in text:
        problems.append("does not refuse to run outside litwik (the guard line on `host`)")
    try:
        path_, version = node()
    except FlowError as exc:
        return problems + [str(exc)]
    with tempfile.TemporaryDirectory(prefix="litwik-flow-") as empty:
        probe = Path(empty) / "probe.mjs"
        source = text.replace("export const meta =", "const meta =", 1)
        probe.write_text("const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor\n"
                         f"new AsyncFunction('args', 'agent', 'parallel', 'pipeline', 'log', 'phase', 'budget', 'workflow', 'litwik', 'wiki', 'host', "
                         f"{json.dumps(source)})\n", encoding="utf-8")
        done = subprocess.run([path_, str(probe)], cwd=empty, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode:
            problems.append("does not compile: " + ((done.stderr or "").strip().splitlines() or ["?"])[-1][:300])
    return problems


# ---------------------------------------------------------------------------------------------- the command
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik flows", description="Workflow scripts run by litwik: every agent a piece of work of the wiki "
                                     "builder, with no shell and no web, reading and writing only what it is given.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="run a workflow script with its args")
    p.add_argument("workflow", help="its name in the workflows folder (lean-ingest), or a path to a .js file")
    p.add_argument("args", help="a JSON file with the script's args (- for standard input)")
    p.add_argument("--parallel", type=int, default=PARALLEL, help=f"agents at work at once (default {PARALLEL})")
    p.add_argument("--out", type=Path, help="also write what the script returns here")
    p.add_argument("--weekly", action="store_true", help="part of the scheduled weekly run: refused when the week's cap is used up")
    p.add_argument("--allowance-now", type=float, help="with --weekly: the week's total use in percent now, as get_usage gives it")
    p.add_argument("--dry-run", action="store_true", help="ask no model: answer every agent with a result of its shape, and list what each "
                                                       "would be given (its tools, what it may read and write, its commands and turns)")
    p.add_argument("--warn-at", type=float, help="pause at a rate-limit warning about a window used this many percent or more "
                                                 "(default: the wiki's total_ceiling_percent)")
    p.add_argument("--max-usd", type=float, metavar="USD", help="start no further agent once the run's agents have cost this many dollars; "
                                                 "those at work finish (exit 6)")
    sub.add_parser("list", help="the workflows and what each is for")
    p = sub.add_parser("check", help="check that the scripts are fit to run here: no shell wording, no machine paths, a turn cap, compiled")
    p.add_argument("workflows", nargs="*")
    args = parser.parse_args(argv)

    if args.cmd == "list":
        for path in sorted(FOLDER.glob("*.js")):
            meta = meta_of(path)
            print(f"{path.stem:28s} {meta.get('description', '')}")
        return 0
    if args.cmd == "check":
        names = args.workflows or sorted(p.stem for p in FOLDER.glob("*.js"))
        bad = 0
        for name in names:
            try:
                problems = check_script(script_path(name))
            except FlowError as exc:
                problems = [str(exc)]
            bad += bool(problems)
            print(f"{name}: " + ("passes" if not problems else "; ".join(problems)))
        return 1 if bad else 0

    if args.max_usd is not None and not (math.isfinite(args.max_usd) and args.max_usd > 0):
        print("--max-usd is a number of dollars above 0", file=sys.stderr)
        return 2
    wiki = config.active()
    try:
        given = json.load(sys.stdin) if args.args == "-" else json.loads(Path(args.args).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"the args cannot be read: {exc}", file=sys.stderr)
        return 2
    settings = runs.read(wiki)["settings"]["runs"]
    if args.weekly:
        if args.allowance_now is None:
            print("--weekly needs --allowance-now <the week's total use in percent, from get_usage>", file=sys.stderr)
            return 2
        try:
            gate = runs.gate(wiki, allowance_now=args.allowance_now, weekly=True)
        except runs.RunsError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if not gate["ok"]:
            print(f"Not run: {gate['why']}", file=sys.stderr)
            return 3
    warn_at = (args.warn_at if args.warn_at is not None else settings["total_ceiling_percent"]) / 100
    try:
        dry = DryHarness(harness.seat_of(wiki, check=False).route) if args.dry_run else None
        result, summary, folder = asyncio.run(run_flow(wiki, args.workflow, given, parallel=args.parallel, warn_at=warn_at, out=args.out, harness_=dry,
                                                       max_usd=args.max_usd))
        if dry is not None:
            for piece in dry.pieces:
                print(f"{piece.name}: tools {', '.join(piece.tools) or 'none'}; turns {piece.max_rounds}"
                      + (f"; reads {', '.join(piece.read)}" if piece.read else "; reads anywhere in the wiki")
                      + (f"; writes {', '.join(piece.write)}" if piece.write else "")
                      + (f"; runs {', '.join(piece.commands)} on {', '.join(piece.names) or 'any name'}" if piece.commands else ""))
    except (FlowError, harness.NotReady) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return 130
    print(f"result: {args.out or folder / 'result.json'}")
    if summary["paused"]:
        return 4
    if summary["capped"]:
        return 6
    return 5 if summary["agents"] and not summary["done"] else 0


if __name__ == "__main__":
    sys.exit(main())
