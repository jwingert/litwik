"""What litwik may spend on services billed by use, and what it has spent.

Some of what litwik calls is billed by use: the decision model that answers the screening and tagging questions,
and any model reached with a key (a chat through OpenRouter, say). There is one limit a month for all of it, on this
computer, whichever wiki and whichever program made the call:

    ~/.litwik/spend.toml       monthly_limit_usd = 10     (the app sets it on its Database page; a file without the
                                                           key, or no file, means 10)
    ~/.litwik/spend.sqlite     every billed call: when, for which wiki, by which tool, to which model, its tokens
                               and its price; and, in a table of its own, the work that was not billed (below)

The limit is kept in the tools themselves (`litwik facets ask`, `litwik dedupe score`, the chat's metered models), so
a terminal, the app's update and an agent are all held to it. A tool estimates first, does what the month still has
room for, and says what is left and what that would cost. Nothing is ever sent because of this module.

Work that is not billed is logged too, apart from the billed calls (the table `unbilled`), and never counts against
the limit. Two kinds: an estimate, which is what work done on a plan (Claude Code on your own sign-in) would have
cost at list prices, as the Claude Agent SDK works it out; and free, the tokens of a model that costs nothing (one
on this computer). An estimate is not money spent: it says what the same work would cost if it were billed by use.

What it cannot do. It counts tokens times a list price; it does not see the bill. A model billed by use whose price
it does not know (an endpoint that lists none) could not be held to the limit, so no tool uses it, the chat included,
until its price is set (`unpriced_text` says how). Only a limit at the provider holds for a key that leaks, or for
what another program spends with it: keep one there too.

    python -m litwik.spend [--json]            the limit, this month's spending and what is left
    python -m litwik.spend limit DOLLARS       set the limit

A price: TypeSafe's from its list (read 2026-11-19); OpenRouter's from its public list of models, kept for a day;
`price_in_per_m` and `price_out_per_m` (dollars per million tokens) on an agent in ~/.litwik/agents.toml for any
other endpoint; a model on this computer, or one on the user's own network (`own_network`) that takes no key, is
free (a proxy on this computer to a paid service needs its price set). A response that states its own cost (OpenRouter's does) is
believed over the list price.

Standard library only, and it never imports the wiki-bound tools: it is read by the service too.
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import urllib.parse
import json
import math
import os
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from . import config, tomlfile

DEFAULT_LIMIT = 10.0
MAX_LIMIT = 100_000.0
TYPESAFE_PER_M = 0.042  # dollars per million input tokens; output is free (docs.typesafe.ai/models, 2026-11-19)
PRICE_TTL = 24 * 3600.0  # seconds a looked-up list price is kept
FILE_HEAD = ("# What litwik may spend a month on services billed by use (the decision model, models reached with a key),\n"
             "# for every wiki on this computer. The app sets it on its Database page. litwik counts tokens times a list\n"
             "# price and cannot see the bill: keep a limit at the provider too.\n")
DDL = """
CREATE TABLE IF NOT EXISTS calls (at TEXT NOT NULL, wiki TEXT, tool TEXT, provider TEXT, model TEXT, ref TEXT,
  input_tokens INTEGER, output_tokens INTEGER, usd REAL, priced INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS calls_at ON calls(at);
CREATE TABLE IF NOT EXISTS unbilled (at TEXT NOT NULL, wiki TEXT, tool TEXT, provider TEXT, model TEXT, ref TEXT,
  input_tokens INTEGER, output_tokens INTEGER, usd REAL, basis TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS unbilled_at ON unbilled(at);
"""
UNBILLED = ("estimate", "free")  # what work done on a plan would have cost at list prices; a model that costs nothing
_LOCK = threading.RLock()


class SpendError(ValueError):
    """Something the person can act on: a limit that is not a number of dollars."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------------------------- the limit
def folder() -> Path:
    """Where the limit and the ledger are kept: litwik's own folder, or LITWIK_SPEND_DIR (for tests that run on a
    real wiki's settings and must not write a made-up call into the real ledger)."""
    return Path(os.environ.get("LITWIK_SPEND_DIR") or config.home())


def settings_file() -> Path:
    return folder() / "spend.toml"


def ledger_file() -> Path:
    return folder() / "spend.sqlite"


def limit() -> float:
    """The month's limit in dollars: what spend.toml says, or the default when it says nothing usable."""
    path = settings_file()
    if path.is_file():
        try:
            import tomllib

            value = tomllib.loads(path.read_text(encoding="utf-8")).get("monthly_limit_usd")
        except (OSError, ValueError):
            value = None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= MAX_LIMIT:
            return float(value)
    return DEFAULT_LIMIT


def limit_is_set() -> bool:
    path = settings_file()
    return path.is_file() and "monthly_limit_usd" in path.read_text(encoding="utf-8", errors="replace")


def set_limit(value) -> float:
    """Write the month's limit. 0 means nothing billed is sent at all."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= MAX_LIMIT:
        raise SpendError(f"the monthly limit is a number of dollars from 0 to {MAX_LIMIT:,.0f} (0: nothing billed is sent)")
    value = round(float(value), 2)
    path = settings_file()
    with _LOCK:
        text = path.read_text(encoding="utf-8") if path.is_file() else FILE_HEAD
        try:
            new = tomlfile.set_value(text, "", "monthly_limit_usd", int(value) if value == int(value) else value)
        except tomlfile.TomlEditError as exc:
            raise SpendError(f"{path} could not be changed: {exc}", 409)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(new, encoding="utf-8", newline="\n")
        tmp.replace(path)
    return value


# ---------------------------------------------------------------------------------------------- the ledger
def _connect() -> sqlite3.Connection:
    path = ledger_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.executescript(DDL)
    return conn


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def month_of(when: dt.datetime | None = None) -> str:
    """The month a time falls in, by this computer's clock: 2026-11."""
    return (when or dt.datetime.now()).strftime("%Y-%m")


def record(wiki: str, tool: str, model: str, input_tokens: int, output_tokens: int = 0, usd: float | None = None, *, provider: str = "",
           ref: str = "", at: str = "") -> None:
    """Log one billed call. `usd` None: its price is not known, so it is logged and not counted."""
    with _LOCK:
        conn = _connect()
        try:
            conn.execute("INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (at or now(), wiki, tool, provider, model, ref, int(input_tokens or 0), int(output_tokens or 0),
                          None if usd is None else float(usd), 0 if usd is None else 1))
            conn.commit()
        finally:
            conn.close()


def record_unbilled(wiki: str, tool: str, model: str, input_tokens: int, output_tokens: int = 0, usd: float | None = None, *,
                    basis: str = "estimate", provider: str = "", ref: str = "", at: str = "") -> None:
    """Log work that was not billed: an estimate at list prices of work done on a plan, or the tokens of a model
    that costs nothing. It is kept apart from the billed calls and never counts against the limit."""
    if basis not in UNBILLED:
        raise ValueError(f"unbilled work is one of {', '.join(UNBILLED)}, not {basis!r}")
    with _LOCK:
        conn = _connect()
        try:
            conn.execute("INSERT INTO unbilled VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (at or now(), wiki, tool, provider, model, ref, int(input_tokens or 0), int(output_tokens or 0),
                          None if usd is None else float(usd), basis))
            conn.commit()
        finally:
            conn.close()


def unbilled(month: str = "", wiki: str = "", since: str = "") -> dict:
    """The work that was not billed, in a month (default: this one) or since a time ("2026-11-23 07:00:00"), for
    every wiki or one: the estimate at list prices of work done on a plan, and the tokens that cost nothing."""
    month = month or month_of()
    out = {"month": "" if since else month, "since": since, "estimated_usd": 0.0, "estimated_pieces": 0, "estimated_tokens": 0, "free_pieces": 0,
           "free_tokens": 0, "by_wiki": {}, "by_tool": {}, "last": ""}
    if not ledger_file().is_file():
        return out
    where, args = ("at >= ?", [since]) if since else ("at LIKE ?", [month + "%"])
    if wiki:
        where, args = where + " AND wiki = ?", [*args, wiki]
    conn = _connect()
    try:
        for basis, n, tokens, usd, last in conn.execute(
                f"SELECT basis, count(*), coalesce(sum(input_tokens + output_tokens), 0), coalesce(sum(usd), 0), coalesce(max(at), '') "
                f"FROM unbilled WHERE {where} GROUP BY basis", args):
            if basis == "estimate":
                out |= {"estimated_usd": round(usd, 4), "estimated_pieces": n, "estimated_tokens": tokens}
            else:
                out |= {"free_pieces": n, "free_tokens": tokens}
            out["last"] = max(out["last"], last)
        out["by_wiki"] = {w or "": round(u, 4) for w, u in conn.execute(
            f"SELECT wiki, sum(usd) FROM unbilled WHERE {where} AND basis = 'estimate' GROUP BY wiki ORDER BY 2 DESC", args)}
        out["by_tool"] = {t or "": round(u, 4) for t, u in conn.execute(
            f"SELECT tool, sum(usd) FROM unbilled WHERE {where} AND basis = 'estimate' GROUP BY tool ORDER BY 2 DESC", args)}
    finally:
        conn.close()
    return out


def spent(month: str = "") -> dict:
    """This month's spending: dollars, calls, by wiki and by tool, and the calls that could not be priced."""
    month = month or month_of()
    out = {"month": month, "usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0, "unpriced_calls": 0, "unpriced_tokens": 0,
           "by_wiki": {}, "by_tool": {}, "last": ""}
    if not ledger_file().is_file():
        return out
    conn = _connect()
    try:
        like = (month + "%",)
        n, tin, tout, usd, last = conn.execute(
            "SELECT count(*), coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0), coalesce(sum(usd), 0), coalesce(max(at), '') "
            "FROM calls WHERE at LIKE ? AND priced = 1", like).fetchone()
        un, un_tokens = conn.execute("SELECT count(*), coalesce(sum(input_tokens + output_tokens), 0) FROM calls WHERE at LIKE ? AND priced = 0",
                                     like).fetchone()
        out |= {"usd": round(usd, 4), "calls": n, "input_tokens": tin, "output_tokens": tout, "unpriced_calls": un, "unpriced_tokens": un_tokens,
                "last": last}
        out["by_wiki"] = {w or "": round(u, 4) for w, u in conn.execute(
            "SELECT wiki, sum(usd) FROM calls WHERE at LIKE ? AND priced = 1 GROUP BY wiki ORDER BY 2 DESC", like)}
        out["by_tool"] = {t or "": round(u, 4) for t, u in conn.execute(
            "SELECT tool, sum(usd) FROM calls WHERE at LIKE ? AND priced = 1 GROUP BY tool ORDER BY 2 DESC", like)}
    finally:
        conn.close()
    return out


def recent(n: int = 50, wiki: str = "") -> list[dict]:
    """The latest billed calls, newest first, summed by tool, model and day so that a screening is one line."""
    if not ledger_file().is_file():
        return []
    conn = _connect()
    try:
        where, args = ("WHERE wiki = ?", [wiki]) if wiki else ("", [])
        rows = conn.execute(
            f"SELECT substr(at, 1, 10), wiki, tool, provider, model, count(*), sum(input_tokens), sum(output_tokens), sum(usd), min(priced) "
            f"FROM calls {where} GROUP BY 1, 2, 3, 4, 5 ORDER BY 1 DESC, max(at) DESC LIMIT ?", (*args, n)).fetchall()
    finally:
        conn.close()
    return [{"day": d, "wiki": w, "tool": t, "provider": p, "model": m, "calls": c, "input_tokens": tin, "output_tokens": tout,
             "usd": None if not priced else round(usd or 0.0, 4)} for d, w, t, p, m, c, tin, tout, usd, priced in rows]


def state(wiki: str = "") -> dict:
    """Everything the app shows about the limit: the limit, the month's spending, what is left, this wiki's share."""
    cap, used, apart = limit(), spent(), unbilled()
    return {"estimated_usd": apart["estimated_usd"], "estimated_pieces": apart["estimated_pieces"], "free_pieces": apart["free_pieces"],
            "estimate_note": "An estimate is what work done on your Claude plan would have cost at list prices. It is not money spent and "
                             "does not count against the limit.",
            "monthly_limit_usd": cap, "is_set": limit_is_set(), "default": DEFAULT_LIMIT, "month": used["month"], "spent_usd": used["usd"],
            "left_usd": round(max(cap - used["usd"], 0.0), 4), "reached": used["usd"] >= cap, "calls": used["calls"],
            "this_wiki_usd": used["by_wiki"].get(wiki, 0.0) if wiki else None, "by_wiki": used["by_wiki"], "by_tool": used["by_tool"],
            "unpriced_calls": used["unpriced_calls"], "unpriced_tokens": used["unpriced_tokens"],
            "file": str(settings_file()), "ledger": str(ledger_file()),
            "note": "litwik counts tokens times a list price and cannot see the bill. A limit at the provider is still worth having: "
                    "only that one holds if a key leaks, or for what another program spends with it."}


def left() -> float:
    """Dollars the month still has room for."""
    return max(limit() - spent()["usd"], 0.0)


def unpriced_text(rate: "Rate") -> str:
    """Why a model billed at a price nobody knows is not used, for a tool or the chat to say."""
    return (f"the price of this model is not known ({rate.basis}), so the monthly limit for services billed by use could not "
            f"hold it. Set price_in_per_m and price_out_per_m (dollars per million tokens) for it in "
            f"{config.home() / 'agents.toml'} (0 and 0 for one that costs nothing)")


# The user's own networks: private IPv4 ranges, link-local, the carrier and overlay range (Tailscale gives these out),
# and IPv6 unique-local and link-local. (Python's is_private takes documentation and other reserved ranges too.)
OWN_NETWORKS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                                                       "100.64.0.0/10", "fc00::/7", "fe80::/10"))


def hostname(url: str) -> str:
    """The host of a server's address, as a URL parser reads it (no user, no port; an IPv6 address without brackets)."""
    try:
        return (urllib.parse.urlsplit(url if "://" in url else f"http://{url}").hostname or "").rstrip(".")
    except ValueError:
        return ""


def own_network(host: str) -> bool:
    """Whether a model server's host is on the user's own network: a private, link-local or overlay-network address,
    or a local network's name (one word that is not a number, or ending .local, .lan, .home.arpa, .internal). This
    computer's own names are agents.LOCAL_HOSTS; another loopback address is not taken for it."""
    name = host.strip().strip("[]").lower().rstrip(".")
    if not name or name.isdigit():  # a number alone is an address in another spelling (017, 134744072)
        return False
    try:  # and so is 0x08080808 (8.8.8.8)
        int(name, 0)
        return False
    except ValueError:
        pass
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return "." not in name or name.endswith((".local", ".lan", ".home.arpa", ".internal"))
    if ip.version == 6 and ip.ipv4_mapped:  # ::ffff:a.b.c.d is that IPv4 address
        ip = ip.ipv4_mapped
    return any(ip in net for net in OWN_NETWORKS if net.version == ip.version)


def reached_text() -> str:
    """Why nothing more is sent, for a tool or the chat to say."""
    s = state()
    return (f"the monthly limit for services billed by use (${s['monthly_limit_usd']:,.2f}) is reached: ${s['spent_usd']:,.2f} spent in "
            f"{s['month']}. Raise it in the app (Database) or with `python -m litwik.spend limit DOLLARS`")


# ---------------------------------------------------------------------------------------------- prices
@dataclass(frozen=True)
class Rate:
    """What a model costs: dollars per million tokens in and out. `free`: nothing is billed (a model on this computer,
    a practice run). Neither free nor priced: the price is not known."""
    in_per_m: float | None = None
    out_per_m: float | None = None
    free: bool = False
    basis: str = ""

    @property
    def known(self) -> bool:
        return self.free or self.in_per_m is not None

    def usd(self, input_tokens: float, output_tokens: float = 0) -> float | None:
        if self.free:
            return 0.0
        if self.in_per_m is None:
            return None
        return (input_tokens * self.in_per_m + output_tokens * (self.out_per_m or 0.0)) / 1e6


FREE = Rate(free=True, basis="nothing is billed")


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None


def _price_cache() -> Path:
    return folder() / "spend-prices.json"


def _openrouter_price(model: str, decisions: bool) -> tuple[float, float] | None:
    """OpenRouter's list price of a model, from its public list (no key is sent), kept for a day."""
    key = f"{'decisions' if decisions else 'chat'}:{model}"
    path, kept = _price_cache(), {}
    if path.is_file():
        try:
            kept = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            kept = {}
    hit = kept.get(key) if isinstance(kept, dict) else None
    if isinstance(hit, dict) and time.time() - float(hit.get("at", 0)) < PRICE_TTL and _number(hit.get("in")) is not None:
        return float(hit["in"]), float(hit.get("out") or 0.0)
    from . import builder, connections

    found = None
    for params in ([{"output_modalities": "decisions", "q": model}] if decisions else []) + [{"q": model}]:
        try:
            rows = connections._openrouter(params)
        except builder.BuilderError:
            continue
        row = next((r for r in rows if r.get("id") == model), None)
        pin = connections._per_m((row or {}).get("pricing", {}).get("prompt")) if row else None
        if pin is not None:
            found = (pin, connections._per_m(row["pricing"].get("completion")) or 0.0)
            break
    if found is None:
        return (float(hit["in"]), float(hit.get("out") or 0.0)) if isinstance(hit, dict) and _number(hit.get("in")) is not None else None
    with _LOCK:
        try:
            kept = kept if isinstance(kept, dict) else {}
            kept[key] = {"in": found[0], "out": found[1], "at": time.time()}
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(kept, indent=1), encoding="utf-8")
        except OSError:
            pass
    return found


def free_host(spec: dict) -> str:
    """Why a connection's server bills nothing ('' when it may): it runs on this computer (a local model server, which
    may take a key for access; a proxy on this computer to a paid service needs its price set), or on the user's own
    network and takes no key (one there that asks for a key may be a gateway that bills, so it needs a price). The host
    is read as a URL parser reads it: http://localhost@api.example.com is api.example.com."""
    host = hostname(str(spec.get("base_url", "")))
    if host in ("localhost", "127.0.0.1", "::1"):
        return "it runs on this computer"
    if own_network(host) and not (spec.get("needs_key") or spec.get("key_file") or spec.get("key_env")):
        return "it runs on your own network"
    return ""


def agent_rate(name: str, spec: dict, model: str, decisions: bool = False) -> Rate:
    """What a model reached through one of the agents of agents.toml costs."""
    from . import agents

    pin = _number(spec.get("price_in_per_m"))
    if pin is not None:
        pout = _number(spec.get("price_out_per_m")) or 0.0
        return Rate(pin, pout, pin == 0 and pout == 0, f"the price set for '{name}' in agents.toml")
    url = str(spec.get("base_url", ""))
    if spec.get("kind") == "claude-code":
        if spec.get("auth") == "key":  # billed by use; each piece's cost is logged as the agent program reports it
            return Rate(basis="Anthropic bills it by use at its list prices, which are not read here (a price can be set for it in agents.toml)")
        return Rate(free=True, basis="Claude runs on your Claude plan, not by the token")
    basis = free_host(spec)
    if basis:
        return Rate(free=True, basis=basis)
    if "openrouter.ai" in url and model:
        price = _openrouter_price(model, decisions)
        if price is not None:
            return Rate(price[0], price[1], price == (0.0, 0.0), "openrouter.ai's list price")
        return Rate(basis=f"openrouter.ai lists no price for {model}")
    return Rate(basis=f"'{name}' does not list its prices (set price_in_per_m and price_out_per_m for it in agents.toml)")


def decision_rate(wiki: config.Wiki) -> Rate:
    """What the model in the wiki's decision seat costs."""
    from . import agents

    seat = wiki.seat("decision")
    provider = seat.get("provider") or "typesafe"
    if provider == "typesafe":
        return Rate(TYPESAFE_PER_M, 0.0, False, "TypeSafe's list price")
    name = seat.get("agent") or ""
    spec = agents.agents().get(name)
    if spec is None:
        return Rate(basis=f"the decision seat names no agent of agents.toml ('{name}')")
    return agent_rate(name, spec, seat.get("model") or "", decisions=provider == "decisions")


# ---------------------------------------------------------------------------------------------- one tool's run
class Meter:
    """One run of a tool against the limit: how many calls the month has room for, each call logged as it is made.

        meter = Meter(wiki.name, "facets ask --set screen", model, rate)
        n = meter.fits(estimated input tokens of each call, in the order they would be made)
        ... for each of the first n: meter.add(input_tokens, output_tokens, ref=...) and stop sending when meter.over()
        meter.close()
    """

    def __init__(self, wiki: str, tool: str, model: str, rate: Rate, provider: str = ""):
        self.wiki, self.tool, self.model, self.rate, self.provider = wiki, tool, model, rate, provider
        self.limit = limit()
        self.before = 0.0 if rate.free else spent()["usd"]  # the month's spending when the run began
        # billed at a price nobody knows: the limit could not hold it, so nothing is sent (unpriced_text says why)
        self.unpriced = not rate.free and not rate.known
        self.room = None if rate.free else 0.0 if self.unpriced else max(self.limit - self.before, 0.0)  # None: nothing to hold to
        self.usd, self.calls, self.input_tokens, self.output_tokens = 0.0, 0, 0, 0
        self._rows: list[tuple] = []
        self._written = time.time()

    def fits(self, estimates: Iterable[float]) -> int:
        """How many of these calls, in order, the month still has room for, by their estimated input tokens."""
        estimates = list(estimates)
        if self.room is None:
            return len(estimates)
        if self.unpriced:
            return 0
        total, n = 0.0, 0
        for tokens in estimates:
            total += self.rate.usd(tokens) or 0.0
            if total > self.room + 1e-9:
                break
            n += 1
        return n

    def cost(self, input_tokens: float, output_tokens: float = 0) -> float | None:
        return self.rate.usd(input_tokens, output_tokens)

    def add(self, input_tokens: int, output_tokens: int = 0, ref: str = "", usd: float | None = None) -> None:
        """One call that was made. `usd`: the cost the service itself stated, when it did."""
        if self.rate.free:
            return
        stated = _number(usd)
        price = stated if stated is not None else self.rate.usd(input_tokens, output_tokens)
        self.calls += 1
        self.input_tokens += int(input_tokens or 0)
        self.output_tokens += int(output_tokens or 0)
        self.usd += price or 0.0
        self._rows.append((now(), self.wiki, self.tool, self.provider, self.model, ref, int(input_tokens or 0), int(output_tokens or 0),
                           price, 0 if price is None else 1))
        if len(self._rows) >= 50 or time.time() - self._written > 3:
            self.flush()

    def over(self) -> bool:
        """Whether what this run has spent has used up the room the month had when it began."""
        return self.room is not None and self.usd >= self.room - 1e-9

    def flush(self) -> None:
        if not self._rows:
            return
        with _LOCK:
            conn = _connect()
            try:
                conn.executemany("INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", self._rows)
                conn.commit()
            finally:
                conn.close()
        self._rows, self._written = [], time.time()

    def close(self) -> None:
        self.flush()

    def report(self, done: int, left_calls: int = 0, left_tokens: float = 0, what: str = "calls") -> dict:
        """What the run did and what it left, for the line a tool prints last (`spend: {...}`) and the app reads."""
        left_usd = self.rate.usd(left_tokens) if left_calls else 0.0
        return {"tool": self.tool, "model": self.model, "what": what, "done": done, "left": left_calls,
                "left_usd": None if left_usd is None else round(left_usd, 4), "usd": round(self.usd, 4),
                "limit_usd": self.limit, "month_usd": round(self.before + self.usd, 4), "limit_reached": bool(left_calls) and self.room is not None,
                "free": self.rate.free, "priced": self.rate.known, "basis": self.rate.basis}

    def words(self, report: dict) -> str:
        """The same in a sentence, for a person reading the tool's output."""
        if report["free"]:
            return "nothing was billed"
        said = f"${report['usd']:,.2f} at list prices ({self.rate.basis})" if report["priced"] else f"not priced: {self.rate.basis}"
        if report["left"] and report["limit_reached"]:
            more = f"about ${report['left_usd']:,.2f}" if report["left_usd"] is not None else "an unknown amount"
            said += (f"; {report['left']:,} {report['what']} left unasked, because the month's limit of ${report['limit_usd']:,.2f} is reached "
                     f"(${report['month_usd']:,.2f} spent): they would cost {more}")
        return said


def print_report(meter: Meter, report: dict) -> None:
    """A tool's last two lines: the sentence, and the same as data."""
    print(f"spending: {meter.words(report)}")
    print("spend: " + json.dumps(report), flush=True)


def read_report(log: str) -> dict | None:
    """The `spend: {...}` line of a tool's output, or None."""
    for line in reversed(log.splitlines()):
        if line.startswith("spend: {"):
            try:
                found = json.loads(line[7:])
            except ValueError:
                return None
            return found if isinstance(found, dict) else None
    return None


# ---------------------------------------------------------------------------------------------- the command
def describe(s: dict) -> str:
    lines = [f"Services billed by use, {s['month']}: ${s['spent_usd']:,.2f} of ${s['monthly_limit_usd']:,.2f} spent, ${s['left_usd']:,.2f} left "
             f"({s['calls']:,} calls)" + ("" if s["is_set"] else "; the limit is litwik's default, not yet set")]
    lines += [f"  {wiki or '(no wiki)'}: ${usd:,.2f}" for wiki, usd in s["by_wiki"].items()]
    lines += [f"  by {tool}: ${usd:,.2f}" for tool, usd in s["by_tool"].items()]
    if s["unpriced_calls"]:
        lines.append(f"  {s['unpriced_calls']:,} calls ({s['unpriced_tokens']:,} tokens) to a model with no list price are logged and not counted")
    if s.get("estimated_pieces"):
        lines.append(f"  not billed: {s['estimated_pieces']:,} pieces of work on your Claude plan, about ${s['estimated_usd']:,.2f} at list prices "
                     f"(an estimate, not money spent, and not counted)")
    if s.get("free_pieces"):
        lines.append(f"  not billed: {s['free_pieces']:,} pieces of work by a model that costs nothing")
    lines.append(f"  {s['note']}")
    lines.append(f"  limit: {s['file']}; every call: {s['ledger']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m litwik.spend", description="The monthly limit for services billed by use, and what was spent.")
    parser.add_argument("command", nargs="?", choices=["show", "limit"], default="show")
    parser.add_argument("dollars", nargs="?", type=float, help="limit: the new limit, in dollars a month")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "limit":
            if args.dollars is None:
                raise SpendError("give the limit in dollars: python -m litwik.spend limit 15")
            set_limit(args.dollars)
        s = state()
    except SpendError as exc:
        print(f"litwik spend: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(s | {"recent": recent()}, indent=2) if args.json else describe(s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
