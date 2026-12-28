"""When litwik itself updates a wiki: the set times of its two schedules, whether a start is due, and the scheduler
that makes the starts while `litwik service` runs.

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

A start that failed, or that was cut off when litwik stopped, is tried again an hour after it, up to three starts at
one slot. One the person stopped is not. The Scheduler looks every minute and makes at most one start at a time over all
the wikis it serves; the start is noted before it is made, so none is lost or repeated when litwik ends in between.

Standard library only.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from . import builder, runs
from .config import Wiki

if TYPE_CHECKING:  # (updates.py imports this module)
    from .jobs import Jobs
    from .updates import Updates

KINDS = ("library", "pages")
TRIES = 3  # starts at one slot, the first one counted
RETRY_AFTER = dt.timedelta(hours=1)  # from one start to the next try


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


def _put(wiki: Wiki, kind: str, entry: dict, now: dt.datetime) -> None:
    """Write one kind's entry as it is given, and keep the other's."""
    with runs._LOCK:
        _write(wiki, entries(wiki, now) | {kind: entry})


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


def _broke_off(entry: dict, state: dict | None) -> bool:
    """Whether what the entry started did not end by itself or by the person: it failed, it was cut off, or it never got
    as far as a run. `state` is the wiki's latest update (Updates.current)."""
    if not entry["run"]:
        return True
    if not state or state.get("id") != entry["run"]:
        return False
    return state.get("state") in ("failed", "interrupted") or (state.get("state") == "stopped" and entry["cut"] is True)


def second_try(wiki: Wiki, kind: str, now: dt.datetime, state: dict | None) -> dt.datetime | None:
    """When the start made at the present slot is tried again (this can be past), or None when no try is owed."""
    settings = runs.read(wiki)["settings"]
    if _not_possible(wiki, kind, settings):
        return None
    entry = _entries(wiki, settings, now)[kind]
    if runs._when(entry["slot"]) != _present(settings, kind, now) or not 1 <= entry["tries"] < TRIES or not _broke_off(entry, state):
        return None
    return (runs._when(entry["at"]) or runs._when(entry["slot"])) + RETRY_AFTER


def shown(wiki: Wiki, kind: str, now: dt.datetime, state: dict | None) -> dict:
    """What the app shows of one schedule: whether it is on, when it starts next, and why it does not or did not."""
    settings = runs.read(wiki)["settings"]
    on = settings["schedule"]["library"] if kind == "library" else not settings["runs"]["paused"]
    why = _not_possible(wiki, kind, settings)
    at = None if why else (second_try(wiki, kind, now, state) if kind == "library" else None) or next_start(wiki, kind, now)
    return {"on": on, "next": at.isoformat() if at else None, "why": why or entries(wiki, now)[kind]["why"], "outside": ""}


# ---------------------------------------------------------------------------------------- the scheduler
class Scheduler:
    """Starts what is due on the wikis served, on a thread of its own: at most one run at a time over all of them."""

    def __init__(self, wikis: dict[str, Wiki], jobs: Jobs, updates: Updates, tick: float = 60.0,
                 clock: Callable[[], dt.datetime] = runs._now):
        self.wikis, self.jobs, self.updates, self.tick, self.clock = wikis, jobs, updates, tick, clock
        self._ending = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, daemon=True, name="litwik-schedule")
        self._thread.start()

    def _loop(self) -> None:
        while not self._ending.wait(self.tick):
            try:
                self.look()
            except Exception as exc:  # noqa: BLE001 - the next look comes whatever happened in this one
                print(f"schedule: {type(exc).__name__}: {exc}", flush=True)

    def stop(self) -> None:
        """End the thread, then note which scheduled runs are at work: the service is about to end them, and they are
        tried again when it runs next. Called before anything is stopped."""
        self._ending.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        for name, wiki in list(self.wikis.items()):
            try:
                if self.updates.running(name):
                    now = self.clock()
                    entry, state = entries(wiki, now)["library"], self.updates.current(name, wiki)
                    if state and entry["run"] == state["id"]:
                        _put(wiki, "library", entry | {"cut": True}, now)
            except Exception as exc:  # noqa: BLE001 - the service stops all the same
                print(f"schedule: '{name}': {type(exc).__name__}: {exc}", flush=True)

    def look(self) -> list[tuple[str, str]]:
        """Make the first start that is owed, and return it as [(wiki name, kind)]; [] when none is, or while a run or
        a step is at work on any wiki served."""
        served = list(self.wikis.items())  # (wikis are added and forgotten while this runs)
        if any(self.updates.running(name) or self.jobs.running(name) for name, _ in served):
            return []
        for name, wiki in served:
            try:
                if self._library(name, wiki, self.clock()):
                    return [(name, "library")]
            except Exception as exc:  # noqa: BLE001 - the other wikis are still looked at
                print(f"schedule: '{name}': {type(exc).__name__}: {exc}", flush=True)
        return []

    def _library(self, name: str, wiki: Wiki, now: dt.datetime) -> bool:
        """Start the wiki's library update when a first or a further try of it is owed. A further try goes on with the run
        the entry names; without one it starts afresh, since the update on disk may be an older one whose search is done."""
        first = due(wiki, "library", now)[0]
        again = None if first else second_try(wiki, "library", now, self.updates.current(name, wiki))
        if not first and (again is None or now < again):
            return False
        resume = not first and bool(entries(wiki, now)["library"]["run"])
        return self._begin(wiki, "library", now, first, lambda: self.updates.start(name, wiki, resume=resume, search=True)["id"])

    def _begin(self, wiki: Wiki, kind: str, now: dt.datetime, first: bool, start: Callable[[], str]) -> bool:
        """One start, noted before it is made (`start` returns the run's id). Refused because the wiki is busy: the entry
        is put back, and the next look tries again. Any other error is a try used, with the error as its reason."""
        from .updates import UpdateError

        before = entries(wiki, now)[kind]
        tries = 1 if first else before["tries"] + 1
        mark(wiki, kind, now, tries)
        try:
            run = start()
        except Exception as exc:  # noqa: BLE001 - whatever it was, it goes into the wiki's record
            if isinstance(exc, UpdateError) and exc.status == 409:
                _put(wiki, kind, before, now)
            else:
                mark(wiki, kind, now, tries, why=f"{type(exc).__name__}: {exc}")
            return False
        try:
            mark(wiki, kind, now, tries, run)
        except Exception as exc:  # noqa: BLE001 - it has started all the same, so this look must start nothing more
            print(f"schedule: '{wiki.name}': {kind} started as {run}, which could not be noted: {type(exc).__name__}: {exc}", flush=True)
        return True
