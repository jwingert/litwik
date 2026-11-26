"""The model services and agents this computer can reach (the app's Agents view).

A connection is something a seat of a wiki can be given to: your own Claude Code, a hosted service (OpenRouter,
TypeSafe), a model server on this computer (Ollama, llama-server), or another OpenAI-compatible endpoint you add.
Connections belong to the computer, not to one wiki: endpoints are kept in ~/.litwik/agents.toml and keys in
files of their own, one key to a file. This module

  lists them           with what state each is in and what to do about it
  changes endpoints    adds one, changes an address or a default model, removes one
  starts a sign-in     opens a terminal in which Claude Code runs its own `auth login`; litwik takes no part in it
  lists models         what a connection offers for a seat, with prices and a rough cost of the work

Nothing here reads a key back out, and nothing here is billed: a list of models is public, or free to ask for.
A wiki goes along with each call only so that a key the wiki keeps for itself is found, and so that an estimate
can use the wiki's own numbers.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import agents, builder, config, spend, tomlfile
from .builder import BuilderError
from .config import Wiki

USES = ("chat", "reading", "decision")
USE_NAMES = {"chat": "Chat", "reading": "Wiki builder", "decision": "Decision model"}  # the seat each use fills, as the app names it
NAME = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
RESERVED = ("claude", "typesafe")  # connections that are not endpoints of agents.toml
LOCAL_SERVERS = ("ollama", "llama-server")
OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models"
CATALOGUE_TTL = 600.0  # seconds a fetched list of models is reused
LISTED = 40            # models shown for a use without a search

# What one unit of work is taken to be for an estimate: tokens in, tokens out, the unit, and the same in words.
ASSUME = {
    "decision": (900, 60, "1,000 candidates", "about 900 tokens in for each candidate (title, abstract and a question)"),
    "reading": (450_000, 50_000, "a paper read in full",
                "about 450,000 tokens in and 50,000 out for a paper (the wiki builder's pieces of work that write, review and repair its "
                "page): a rough figure from this project's own runs"),
    "chat": (30_000, 1_500, "a question with a few searches", "about 30,000 tokens in and 1,500 out for a question the agent searches for"),
}
STEPS = {
    "ollama": ["Install Ollama from ollama.com.",
               "In a terminal, fetch a model with `ollama pull <model>`. For the chat, choose one that supports tool calling.",
               "Ollama then serves it at http://127.0.0.1:11434. Press Check."],
    "llama-server": ["Start llama-server (from llama.cpp, or as Unsloth's instructions do) with a model file, on port 8001: "
                     "`llama-server -m <model.gguf> --port 8001`.",
                     "Press Check."],
}
# TypeSafe's own service: the version the facets tool pins by default, and its price per million input tokens
# (output is free). The same family is on OpenRouter's list, where the prices are read live.
TYPESAFE_MODELS = [("jev-1.14.0", "Jev 1.14.0 (a pinned version, so answers stay comparable across runs)", 0.042)]
FILE_HEAD = ("# Model endpoints this computer can reach, beside the built-in ones. Written by the litwik app (Agents);\n"
             "# it can be edited by hand too. A key is never kept here: it goes in the file `key_file` names.\n")

_CATALOGUE: dict[str, tuple[float, list[dict]]] = {}


def _file() -> Path:
    return config.home() / "agents.toml"


def _is_local(spec: dict) -> bool:
    """Whether a connection's server runs on this computer, its host read as a URL parser reads it (as spending does)."""
    return spend.hostname(str(spec.get("base_url", ""))) in ("localhost", "127.0.0.1", "::1")


def sign_in_command(cli: str | None) -> str:
    """What to type in a terminal to sign Claude Code in (PowerShell needs the call operator before a quoted path)."""
    if not cli:
        return "claude auth login"
    return f'& "{cli}" auth login' if os.name == "nt" else f'"{cli}" auth login'


# ---------------------------------------------------------------------------------------------- the list
def _claude(status: dict, cli: str | None) -> dict:
    if cli is None:
        state, detail, fix = "off", "Claude Code is not installed on this computer.", "Install it from claude.com/claude-code, then sign in here."
    elif status.get("loggedIn") is True:
        state, detail, fix = "ok", f"Signed in ({status.get('authMethod') or 'your own account'}).", ""
    elif status.get("loggedIn") is False:
        state, detail = "missing", "Installed, but not signed in."
        fix = "Sign in with your own Claude account: press Sign in, or run the command below in a terminal. Then press Check again."
    else:
        state, detail, fix = "missing", "Installed. It did not say whether it is signed in.", "Press Check again, or run the command below in a terminal."
    spec = agents.agents().get("claude", {})
    return {"id": "claude", "kind": "claude-code", "group": "claude", "label": spec.get("label", "Claude Code"), "state": state, "detail": detail,
            "fix": fix, "used_for": ["chat", "reading"], "sends_to": "Anthropic, through your Claude Code", "local": False, "base_url": "",
            "model": "", "key": None, "builtin": True, "installed": cli is not None, "can_sign_in": cli is not None and (os.name == "nt" or sys.platform == "darwin" or _linux_terminal() is not None),
            "sign_in_command": sign_in_command(cli)}


def _typesafe(slot: dict | None) -> dict:
    have = bool(slot and (slot["present"] or slot["in_environment"]))
    return {"id": "typesafe", "kind": "decision-service", "group": "hosted", "label": "TypeSafe (Jev), direct", "state": "ok" if have else "off",
            "detail": "A key is on file." if have else "No key yet.",
            "fix": "" if have else "Get a key from TypeSafe (docs.typesafe.ai) and paste it here. The same models can also be reached through OpenRouter.",
            "used_for": ["decision"], "sends_to": "api.typesafe.ai", "local": False, "base_url": "", "model": "", "key": slot, "builtin": True}


def _endpoint(name: str, spec: dict, slot: dict | None, listed: list[str] | None) -> dict:
    local, builtin = _is_local(spec), name in agents.BUILT_IN
    url = str(spec.get("base_url", ""))
    have = bool(slot and (slot["present"] or slot["in_environment"]))
    out = {"id": name, "kind": "openai-compatible", "label": spec.get("label", name), "used_for": list(USES), "local": local,
           "sends_to": "this computer only" if local else spend.hostname(url) or "the endpoint", "base_url": url, "model": str(spec.get("model", "")),
           "key": slot, "builtin": builtin,
           "group": "hosted" if name == "openrouter" else "local" if builtin and name in LOCAL_SERVERS else "custom"}
    if slot is not None and not have:
        where = "Get one at openrouter.ai/keys and paste it here." if name == "openrouter" else "Paste its key here."
        return out | {"state": "off", "detail": "No key yet.", "fix": where}
    if listed is None:  # a keyed service that is not asked until Check is pressed
        return out | {"state": "ok", "detail": "A key is on file.", "fix": ""}
    if listed:
        shown = ", ".join(listed[:4]) + (f" and {len(listed) - 4} more" if len(listed) > 4 else "")
        return out | {"state": "ok", "detail": f"{len(listed)} {'model answers' if len(listed) == 1 else 'models answer'} at {url}: {shown}.", "fix": "",
                      "models_listed": len(listed)}
    return out | {"state": "off", "detail": f"Nothing is answering at {url}.", "models_listed": None, "steps": STEPS.get(name, []),
                  "fix": "Start the model server, then press Check." if local else "Check the address, and that the server is running."}


def listing(wiki: Wiki) -> dict:
    """Every connection with its state. The slow parts run side by side: Claude Code's own answer about its sign-in,
    and a question to each server that needs no key."""
    specs = {name: spec for name, spec in agents.agents().items() if spec.get("kind") != "claude-code"}
    slots = {k["id"]: k for k in builder.key_slots(wiki)}
    cli = agents.claude_cli()
    asked = [name for name, spec in specs.items() if f"agent:{name}" not in slots]  # keyless: local servers, an open endpoint
    with ThreadPoolExecutor(max_workers=8) as pool:
        status = pool.submit(agents.claude_status) if cli else None
        listed = {name: pool.submit(agents.served_models, name, specs[name]) for name in asked}
    order = ["openrouter", *LOCAL_SERVERS]
    names = [n for n in order if n in specs] + sorted(n for n in specs if n not in order)
    rows = [_claude(status.result() if status else {}, cli)]
    for name in names:
        rows.append(_endpoint(name, specs[name], slots.get(f"agent:{name}"), listed[name].result() if name in listed else None))
        if name == "openrouter":
            rows.append(_typesafe(slots.get("typesafe")))
    if "openrouter" not in specs:
        rows.insert(1, _typesafe(slots.get("typesafe")))
    return {"home": str(config.home()), "file": str(_file()), "connections": rows, "use_names": USE_NAMES}


# ---------------------------------------------------------------------------------------------- keys and checks
def _slot_id(conn_id: str) -> str:
    return "typesafe" if conn_id == "typesafe" else f"agent:{conn_id}"


def save_key(wiki: Wiki, conn_id: str, key: str, where: str = "shared") -> dict:
    """Write a pasted key to the connection's key file. The key is never returned, logged or shown again."""
    slot = _slot_id(conn_id)
    if not any(k["id"] == slot for k in builder.key_slots(wiki)):
        raise BuilderError(f"'{conn_id}' takes no key", 404)
    return builder.save_key(wiki, slot, key, where) | {"id": conn_id}


def check(wiki: Wiki, conn_id: str) -> dict:
    """Is the connection usable right now? Asks the service about its key, a keyless server whether it answers, and
    Claude Code whether it is signed in. {"ok": True, False or None (could not tell), "detail"}. Nothing is billed."""
    if conn_id == "claude":
        if agents.claude_cli() is None:
            return {"id": conn_id, "ok": False, "detail": "Claude Code is not installed on this computer."}
        agents._CLAUDE_STATUS[0] = 0.0  # ask it again, not the answer of a minute ago
        status = agents.claude_status()
        if status.get("loggedIn") is True:
            return {"id": conn_id, "ok": True, "detail": f"Claude Code is signed in ({status.get('authMethod') or 'your own account'})."}
        if status.get("loggedIn") is False:
            return {"id": conn_id, "ok": False, "detail": "Claude Code is not signed in yet."}
        return {"id": conn_id, "ok": None, "detail": "Claude Code did not say whether it is signed in."}
    slot = _slot_id(conn_id)
    if any(k["id"] == slot for k in builder.key_slots(wiki)):
        return builder.check_key(wiki, slot) | {"id": conn_id}
    spec = agents.agents().get(conn_id)
    if spec is None or spec.get("kind") == "claude-code":
        raise BuilderError(f"there is no connection '{conn_id}'", 404)
    agents._MODELS.pop(conn_id, None)
    listed = agents.served_models(conn_id, spec)
    if listed:
        return {"id": conn_id, "ok": True, "detail": f"It answers, with {len(listed)} {'model' if len(listed) == 1 else 'models'}: {', '.join(listed[:6])}."}
    return {"id": conn_id, "ok": False, "detail": f"Nothing is answering at {spec.get('base_url')}."}


# ---------------------------------------------------------------------------------------------- Claude Code's sign-in
def _open_terminal(cli: str) -> None:
    """A terminal window of its own in which Claude Code runs its sign-in. The window stays open afterwards."""
    if os.name == "nt":
        subprocess.Popen(["cmd.exe", "/k", cli, "auth", "login"], creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
    elif sys.platform == "darwin":
        script = f'tell application "Terminal" to do script "{cli} auth login"'
        subprocess.Popen(["osascript", "-e", script, "-e", 'tell application "Terminal" to activate'])
    else:
        terminal = _linux_terminal()
        if terminal is None:
            raise OSError("no terminal program found (x-terminal-emulator, gnome-terminal, konsole, xfce4-terminal or xterm), "
                          "or no desktop session")
        subprocess.Popen([*terminal, cli, "auth", "login"], start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# Terminal programs of Linux desktops, each with the flags that make it run a command and stay open afterwards.
LINUX_TERMINALS = (("x-terminal-emulator", ("-e",)), ("gnome-terminal", ("--",)), ("konsole", ("--hold", "-e")),
                   ("xfce4-terminal", ("--hold", "-x")), ("xterm", ("-hold", "-e")))


def _linux_terminal() -> list[str] | None:
    """The first terminal program of this Linux desktop and its flags; None without a desktop session (a server, an
    SSH login), where the app shows the command to type instead."""
    import shutil

    if os.name == "nt" or sys.platform == "darwin" or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    for name, flags in LINUX_TERMINALS:
        found = shutil.which(name)
        if found:
            return [found, *flags]
    return None


TERMINAL = [_open_terminal]  # a list so a test can stand in for it


def sign_in() -> dict:
    """Start Claude Code's own sign-in where the user can see it. litwik does not see the account, a password or a
    token: the program signs itself in, in its own window and the user's browser."""
    cli = agents.claude_cli()
    command = sign_in_command(cli)
    if cli is None:
        raise BuilderError("Claude Code is not installed on this computer, so there is nothing to sign in to.", 409)
    try:
        TERMINAL[0](cli)
    except OSError as exc:
        return {"started": False, "command": command, "note": f"A terminal could not be opened from here ({str(exc)[:120]}). Run the command yourself in a terminal."}
    agents._CLAUDE_STATUS[0] = 0.0
    return {"started": True, "command": command,
            "note": "A terminal window has opened, in which Claude Code asks you to sign in in your browser. When it says you are signed in, "
                    "close that window and press Check again."}


# ---------------------------------------------------------------------------------------------- endpoints
def _url(value: str) -> str:
    url = str(value).strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or any(ch.isspace() for ch in url):
        raise BuilderError("give the endpoint's address in full, such as http://127.0.0.1:8000/v1")
    return url


def save_endpoint(name: str, fields: dict) -> None:
    """Add an OpenAI-compatible endpoint, or change one. A built-in one takes a new address (the two local servers)
    and a default model; one added here takes a label, an address, a default model and whether it needs a key."""
    name = str(name).strip()
    if name in RESERVED or not NAME.match(name):
        raise BuilderError("an endpoint's name is lowercase letters, digits and hyphens, starting with a letter (and not 'claude' or 'typesafe')")
    known = agents.agents()
    builtin = name in agents.BUILT_IN
    allowed = {"model"} | ({"base_url"} if name in LOCAL_SERVERS else set()) if builtin else {"label", "base_url", "model", "needs_key"}
    extra = sorted(set(fields) - allowed)
    if extra:
        raise BuilderError(f"'{name}' cannot be given {', '.join(extra)} here")
    table, edits = f"agents.{name}", []
    if not builtin and name not in known:
        if not fields.get("base_url"):
            raise BuilderError("a new endpoint needs its address")
        edits.append((table, "kind", "openai-compatible"))
    if "label" in fields:
        edits.append((table, "label", str(fields["label"]).strip()[:80] or name))
    elif not builtin and name not in known:
        edits.append((table, "label", name))
    if "base_url" in fields:
        edits.append((table, "base_url", _url(fields["base_url"])))
    if "model" in fields:
        model = str(fields["model"]).strip()
        if len(model) > 200 or any(ch.isspace() for ch in model):
            raise BuilderError("a model's name has no spaces")
        edits.append((table, "model", model or None))
    if "needs_key" in fields:
        needs = bool(fields["needs_key"])
        edits += [(table, "needs_key", True if needs else None), (table, "key_file", f"keys/{name}_key.txt" if needs else None)]
    path = _file()
    text = path.read_text(encoding="utf-8") if path.is_file() else FILE_HEAD
    try:
        new = tomlfile.set_values(text, edits)
    except tomlfile.TomlEditError as exc:
        raise BuilderError(str(exc))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8", newline="\n")
    agents._MODELS.pop(name, None)


def remove_endpoint(name: str) -> None:
    """Take an endpoint added here out of agents.toml; for a built-in one, undo what was changed about it. A key file
    is left where it is."""
    path = _file()
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    span = tomlfile._span(lines, f"agents.{name}")
    if span is None:
        if name in agents.BUILT_IN:
            return
        raise BuilderError(f"there is no endpoint '{name}' to remove", 404)
    start, end = span[0] - 1, span[1]  # the header line too
    while end > start and not lines[end - 1].strip():
        end -= 1
    kept = lines[:start] + lines[end:]
    while len(kept) > 1 and not kept[-1].strip() and not kept[-2].strip():
        kept.pop()
    path.write_text("\n".join(kept).rstrip("\n") + "\n", encoding="utf-8", newline="\n")
    agents._MODELS.pop(name, None)


# ---------------------------------------------------------------------------------------------- models and prices
def _assume(wiki: Wiki, use: str) -> tuple[int, int, str, str]:
    """The tokens one unit of work takes. For the decision model, this wiki's own average when it has asked enough."""
    tokens_in, tokens_out, unit, words = ASSUME[use]
    if use == "decision" and wiki.db_path.is_file():
        try:
            conn = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=5)
            try:
                n, mean = conn.execute("SELECT count(*), avg(input_tokens) FROM facet_requests WHERE input_tokens > 0 AND model != 'mock'").fetchone()
            finally:
                conn.close()
            if n and n >= 50 and mean:
                return int(mean), tokens_out, unit, f"about {int(mean):,} tokens in for each candidate, the average of this wiki's {n:,} requests so far"
        except sqlite3.Error:
            pass
    return tokens_in, tokens_out, unit, words


def _offer(model_id: str, name: str, cost, *, group: str = "", route: str = "", per_m: tuple | None = None, context=None, index=None,
           free: bool = False, price_note: str = "") -> dict:
    pin, pout = per_m if per_m else (None, None)
    return {"id": model_id, "name": name, "group": group, "route": route, "in_per_m": pin, "out_per_m": pout, "context": context, "index": index,
            "estimate_usd": None if pin is None else cost(pin, pout or 0.0), "free": free or (pin == 0 and not pout), "price_note": price_note}


def _per_m(value) -> float | None:
    """A price per token, as OpenRouter gives it (a string), as dollars per million tokens."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return None if price < 0 else round(price * 1e6, 6)


def _openrouter(params: dict) -> list[dict]:
    """One page of OpenRouter's public list of models, kept for ten minutes. No key is sent: the list is public."""
    query = urllib.parse.urlencode(params)
    cached = _CATALOGUE.get(query)
    if cached and time.time() - cached[0] < CATALOGUE_TTL:
        return cached[1]
    status, body = builder.HTTP[0](f"{OPENROUTER_MODELS}?{query}", timeout=20)
    if status != 200:
        raise BuilderError(f"openrouter.ai answered HTTP {status} for its list of models", 502)
    try:
        rows = json.loads(body).get("data", [])
    except ValueError:
        raise BuilderError("openrouter.ai's list of models could not be read", 502) from None
    rows = [r for r in rows if isinstance(r, dict) and r.get("id")]
    _CATALOGUE[query] = (time.time(), rows)
    return rows


def _openrouter_offers(rows: list[dict], cost, group: str, route: str) -> list[dict]:
    out = []
    for r in rows:
        pricing = r.get("pricing") or {}
        pin, pout = _per_m(pricing.get("prompt")), _per_m(pricing.get("completion"))
        bench = ((r.get("benchmarks") or {}).get("artificial_analysis") or {}) if isinstance(r.get("benchmarks"), dict) else {}
        index = bench.get("decision_index") if route == "decisions" else None
        out.append(_offer(r["id"], str(r.get("name") or r["id"]), cost, group=group, route=route, per_m=None if pin is None else (pin, pout or 0.0),
                          context=r.get("context_length"), index=index if isinstance(index, (int, float)) else None,
                          price_note="" if pin is not None else "price not listed"))
    return out


def catalogue(wiki: Wiki, conn_id: str, use: str, search: str = "") -> dict:
    """The models a connection offers for a use, best or most used first, each with its price and what a unit of
    work would cost by the stated assumption."""
    if use not in USES:
        raise BuilderError("use is chat, reading or decision")
    tokens_in, tokens_out, unit, words = _assume(wiki, use)
    times = 1000 if use == "decision" else 1

    def cost(pin: float, pout: float) -> float:
        return round(times * (tokens_in * pin + tokens_out * pout) / 1e6, 4)

    out = {"connection": conn_id, "use": use, "source": "", "unit": unit, "assumes": words, "note": "", "models": []}
    search = str(search).strip()[:80]
    spec = agents.agents().get(conn_id)
    if conn_id == "typesafe":
        if use != "decision":
            return out | {"note": "TypeSafe's models answer questions with probabilities; they do not chat or read papers."}
        return out | {"source": "TypeSafe's price list (docs.typesafe.ai), as read on 2026-11-19",
                      "models": [_offer(m, label, cost, per_m=(price, 0.0)) for m, label, price in TYPESAFE_MODELS if search.lower() in m.lower()]}
    if spec is None:
        raise BuilderError(f"there is no connection '{conn_id}'", 404)
    if spec.get("kind") == "claude-code":
        if use == "decision":
            return out | {"note": "Claude Code is not offered as a decision model: it answers in prose, one paper at a time."}
        names = {"": "Claude Code's default model"}
        plan = "it runs on your Claude plan, so nothing is billed per token"
        if use == "reading":
            plan += "; what the wiki builder's work would have cost at list prices is logged as an estimate, apart from what is billed"
        return out | {"source": "Claude Code", "unit": unit, "assumes": plan,
                      "models": [_offer(m, names.get(m, m), cost, free=True, price_note="your Claude plan") for m in spec.get("models", [""])
                                 if search.lower() in m.lower()]}
    if conn_id == "openrouter" and "openrouter.ai" in str(spec.get("base_url", "")):
        find = {"q": search} if search else {}
        try:
            if use == "decision":
                decide = _openrouter({"output_modalities": "decisions", "sort": "decision-high-to-low", "limit": LISTED} | find)
                talk = _openrouter({"supported_parameters": "response_format", "sort": "top-weekly", "limit": 15} | find)
                models = (_openrouter_offers(decide, cost, "Decision models", "decisions")
                          + _openrouter_offers(talk, cost, "Language models, answering as JSON", "chat"))
                return out | {"models": models, "source": "openrouter.ai: decision models by their Decision Index (Artificial Analysis), then the language "
                                                          "models most used this week",
                              "note": "Decision models are called through OpenRouter's decisions route, which OpenRouter marks as alpha: it may change."}
            rows = _openrouter({"supported_parameters": "tools", "sort": "top-weekly", "limit": LISTED} | find)
            return out | {"models": _openrouter_offers(rows, cost, "", "chat"), "source": "openrouter.ai: models that can use tools, the most used this week first"}
        except BuilderError as exc:
            return out | {"note": f"{exc} The model's name can still be typed in."}
    free = spend.free_host(spec)  # this computer, or the user's own network without a key: as spending counts it
    listed = agents.served_models(conn_id, spec)
    note = "" if listed else f"Nothing is answering at {spec.get('base_url')}, so its models cannot be listed."
    return out | {"source": str(spec.get("base_url", "")), "note": note,
                  "assumes": f"{free}, so nothing is billed" if free else "the endpoint sets its own prices, which it does not list",
                  "models": [_offer(m, m, cost, route="chat", free=bool(free), price_note=free.replace("it ", "", 1) if free else "priced by the endpoint")
                             for m in listed if search.lower() in m.lower()]}
