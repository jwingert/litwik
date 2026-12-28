"""When litwik itself updates a wiki: the set times of its two schedules, and whether a start is due.

A wiki has two schedules, each set in the [schedule] table of its wiki.toml (runs.py reads, checks and writes it):

  library   look for new papers and take them into the library. Off with `library = false`. Needs a search in the scope
            file and a knowledge base.
  pages     read papers into the wiki's pages. Off while `[runs] paused` is true. Needs a wiki that builds pages.

A slot is a set time: the set day of a week at the set time, local time. <kb dir>/schedule.json holds, for each kind,
the slot that was last dealt with:

    {"library": {"slot": "2027-01-03T07:00:00-08:00", "tries": 1, "at": "2027-01-03T07:00:41-08:00", "run": "...",
                 "why": "", "cut": false}, "pages": {...}}

tries is how many starts were made at that slot (0: none), at when the entry was written, run the id of what was
started, why the reason of a start that failed or was passed over, cut whether the run ended because litwik stopped.

A start is due when the present slot is `weeks` weeks after the entry's, less three days, by date: a start missed while
litwik was not running is owed until it is made, once, and a set day that is moved gives no second start within days.
A kind with no entry yet gets one at the present slot, so a wiki's first start is the next set day; so does a kind
that is off, or that the wiki cannot take, so that switching it on later owes nothing.

Standard library only. Nothing is started from here.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from . import builder, runs
from .config import Wiki

KINDS = ("library", "pages")


# ---------------------------------------------------------------------------------------- set times
def _at(day: dt.date, time: str) -> dt.datetime:
    """`time` on `day` by the local clock. The date and the time are put together first, so 07:00 stays 07:00 when the
    clocks change; a time that day skips is the hour after it, and of a time that comes twice it is the first."""
    return dt.datetime(day.year, day.month, day.day, int(time[:2]), int(time[3:])).astimezone()


def slot(now: dt.datetime, day: str, time: str) -> dt.datetime:
    """The latest set time (`day` as "sunday", `time` as "07:00") at or before `now`, in local time."""
    today = now.astimezone().date()
    on = today - dt.timedelta(days=(today.weekday() - runs.DAYS.index(day)) % 7)
    at = _at(on, time)
    return at if at <= now else _at(on - dt.timedelta(days=7), time)


def _present(settings: dict, kind: str, now: dt.datetime) -> dt.datetime:
    chosen = settings["schedule"]
    return slot(now, chosen[f"{kind}_day"], chosen[f"{kind}_time"])


def _owed(entry: dict, weeks: int, at: dt.datetime) -> bool:
    """Whether the set time `at` is far enough after the entry's. An entry with no try had nothing started at its slot,
    so the next set day is taken whatever the interval."""
    days = (at.date() - runs._when(entry["slot"]).date()).days
    return days >= 7 * (weeks if entry["tries"] else 1) - runs.DUE_SLACK.days


# ---------------------------------------------------------------------------------------- what was started
def _file(wiki: Wiki) -> Path:
    return wiki.kb_dir / "schedule.json"


def _entry(at: dt.datetime, now: dt.datetime, tries: int = 0, run: str = "", why: str = "") -> dict:
    return {"slot": at.isoformat(), "tries": tries, "at": now.isoformat(), "run": run, "why": why, "cut": False}


def _usable(entry) -> bool:
    return (isinstance(entry, dict) and runs._when(entry.get("slot")) is not None
            and isinstance(entry.get("tries"), int) and not isinstance(entry["tries"], bool) and entry["tries"] >= 0)


def _write(wiki: Wiki, held: dict) -> None:
    runs._write_bytes(_file(wiki), (json.dumps(held, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))


def _entries(wiki: Wiki, settings: dict, now: dt.datetime) -> dict:
    path, held = _file(wiki), {}
    with runs._LOCK:
        if path.is_file():
            try:
                held = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(held, dict):
                    raise ValueError("it is not one JSON object")
            except (OSError, ValueError) as exc:
                print(f"{path} cannot be read ({exc}): the schedule starts again from the present week", flush=True)
                held = {}
        fresh = {kind: _entry(_present(settings, kind, now), now) for kind in KINDS}
        new = [kind for kind in KINDS if not _usable(held.get(kind))]
        out = {kind: fresh[kind] if kind in new else fresh[kind] | held[kind] for kind in KINDS}
        if new:
            _write(wiki, out)
        return out


def entries(wiki: Wiki, now: dt.datetime) -> dict:
    """Each kind's entry in schedule.json. A kind that has none it can use gets one at the present slot with no tries,
    and it is written."""
    return _entries(wiki, runs.read(wiki)["settings"], now)


def mark(wiki: Wiki, kind: str, now: dt.datetime, tries: int, run: str = "", why: str = "") -> None:
    """Note what was done at the present slot: the starts made so far, the id of what was started, why none was."""
    with runs._LOCK:
        settings = runs.read(wiki)["settings"]
        held = _entries(wiki, settings, now)
        _write(wiki, held | {kind: _entry(_present(settings, kind, now), now, tries, run, why)})


# ---------------------------------------------------------------------------------------- what is due
def _not_possible(wiki: Wiki, kind: str, settings: dict) -> str:
    """Why this kind is never started now (it is switched off, or the wiki cannot take it), or ""."""
    if kind == "library":
        if not settings["schedule"]["library"]:
            return "switched off"
        if not any(source["queries"] for source in builder.scope(wiki)["sources"]):
            return "no searches in its scope"
        return "" if wiki.db_path.is_file() else "no knowledge base yet"
    if settings["runs"]["paused"]:
        return "paused"
    return "" if wiki.builds_wiki() else "search only: no pages"


def due(wiki: Wiki, kind: str, now: dt.datetime) -> tuple[bool, str]:
    """Whether a start of `kind` is owed at `now`, and when not, why. A kind that is off or not possible has its entry
    moved to the present slot."""
    with runs._LOCK:
        settings = runs.read(wiki)["settings"]
        held, at = _entries(wiki, settings, now), _present(settings, kind, now)
        why = _not_possible(wiki, kind, settings)
        if why:
            if runs._when(held[kind]["slot"]) != at:
                _write(wiki, held | {kind: _entry(at, now, why=why)})
            return False, why
        if _owed(held[kind], settings["schedule"][f"{kind}_weeks"], at):
            return True, ""
        return False, "not due yet"


def next_start(wiki: Wiki, kind: str, now: dt.datetime) -> dt.datetime | None:
    """When `kind` starts next: `now` when it is due, else the first set time at which it will be; None when it is off
    or not possible."""
    settings = runs.read(wiki)["settings"]
    if _not_possible(wiki, kind, settings):
        return None
    entry, weeks, at = _entries(wiki, settings, now)[kind], settings["schedule"][f"{kind}_weeks"], _present(settings, kind, now)
    if _owed(entry, weeks, at):
        return now
    while not _owed(entry, weeks, at):
        at = _at(at.date() + dt.timedelta(days=7), settings["schedule"][f"{kind}_time"])
    return at
