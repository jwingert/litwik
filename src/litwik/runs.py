"""The wiki's run settings, and the outside run: the limits it keeps to, how often it also looks for new sources, and
what it did.

The outside run is a Claude desktop scheduled task, Sundays at 07:00 local time (Claude desktop starts it a few minutes
late on purpose), after the plan's weekly allowance resets. It works through the backlog, ingests the next batch and,
every few weeks, searches for new sources. The app shows it and sets its limits. "The run" below is this one.

litwik's own schedule is another matter: while `litwik service` runs, litwik itself updates the wiki's library and
reads papers into its pages at the times set in [schedule] (schedule.py). The settings of both are tables of the wiki's
wiki.toml, which the app writes. [runs] and [discovery] are the outside run's:

    [runs]
    weekly_cap_percent = 50      # share of each week's plan allowance the wiki's runs may use; past it the run stops and asks the user
    total_ceiling_percent = 90   # a run step is not started if it would take the week's total use past this
    weekly_cost_cap_usd = 0      # optional weekly cap in list-price dollars; 0 = none; whichever limit is reached first applies
    paused = false               # true: the scheduled run does nothing, and litwik reads no papers into pages
    queue_requested = 0          # the works lab members requested most and the wiki lacks, queued before each batch; 0 = none
    queue_requested_from = ""    # the served wiki whose requests are queued; empty = every served wiki

    [discovery]
    every_weeks = 4              # how often the weekly run also searches for new sources (OpenAlex queries, citation snowballing, screening)
    last_run = ""                # written by the run: the day it last searched (YYYY-MM-DD)

and [schedule] is litwik's own:

    [schedule]
    library = true               # look for new papers and take them into the library; false: only when a person asks
    library_weeks = 1            # how many weeks from one library update to the next
    library_day = "sunday"       # the day it starts, monday to sunday
    library_time = "07:00"       # the time it starts, HH:MM, local time
    pages_weeks = 1              # how many weeks from one reading of papers into the pages to the next
    pages_day = "sunday"         # the day it starts, monday to sunday
    pages_time = "07:00"         # the time it starts, HH:MM, local time
    pages_cap_usd = 100          # the most litwik's page reading may cost a week, in list-price dollars

`paused` stops the outside run and litwik's page reading, never the library update.

A table or key left out takes the value above. The plan's weekly use is visible to Claude sessions and not to the
app, so the run records what it measured in <kb dir>/runs/:

    status.json     the latest run, one JSON object, written when the run starts (state "running") and when it ends
    history.jsonl   one line per run that has ended: the same object

    {"started": "2026-11-29T07:04:41-08:00", "ended": "2026-11-29T10:12:03-08:00", "state": "done",
     "allowance_before": 2, "allowance_after": 47, "cost_usd": 612.4, "papers_ingested": 128, "discovery_ran": true,
     "stopped_on": "", "digest": "discovery/digest-2026-11-29.md", "next_run": "2026-12-06T07:04:20-08:00",
     "steps": [{"step": "ingest", "state": "done", "papers": 128, "cost_usd": 540.1, "allowance_after": 41}]}

state is running, done, stopped (at a limit, or by the user), failed or paused. allowance_before and _after are
the account's weekly use in percent, as Claude's usage meter gives it; cost_usd is at list prices; stopped_on is
empty when the run did what it planned; question, when there is one, is what the run needs the user to decide
(text, or a list of texts); digest is relative to the wiki folder; next_run, when the run knows it, is the
scheduled task's next start (nextRunAt in Claude desktop's list of scheduled tasks). A run may also record
papers_excluded (at full text), pages_created and pages_split (lists of page names) and flagged (counts of flagged
items by kind, e.g. {"claims": 12, "general_findings": 3}). Every field is optional to the reader, and fields it
does not know are kept and shown as they are.

    litwik runs [show] [--json]         the limits as the run applies them, what the wiki's runs have used this
                                        week (since the last scheduled start) and what the caps leave, points and
                                        dollars a paper, whether discovery is due today, the last run and the next
    litwik runs record FILE [--final]   write status.json from FILE (one run's status object; - for standard
                                        input). --final: the run has ended, so it also goes into history.jsonl and,
                                        when discovery_ran, [discovery] last_run becomes the day the run started.
    litwik runs gate [--weekly] [--allowance-now P] [--json]
                                        whether the wiki's runs may take on more work this week, and how many papers
                                        the caps leave (exit 3 when not). `litwik batch select` asks it for every batch,
                                        and `litwik flows run --weekly` before it starts: no batch is handed out past
                                        the caps. `paused` stops only the scheduled run (--weekly), not a batch asked
                                        for by hand; a step of the scheduled run gives --weekly --allowance-now.
                                        --weekly is also refused while litwik's own run reads papers into the wiki
                                        (the latest status, by "litwik", is running): both write the same pages.

The gate holds the caps in code, as far as they are measured: the week's use is what the runs recorded (a run still
going counts with the allowance_after of its latest step, or of the run, and with what its steps cost, so a run
records both after every workflow), and the week's total use now (--allowance-now, the percent get_usage shows),
which also counts against the ceiling, and which the scheduled run must give.

Discovery is due on a run that starts at least `every_weeks` weeks after the last search, less three days, so that
a run that started late does not push the next search back a week.

The ingest queue: papers the user wants ingested first, whatever their priority. The run's batch selection
(`litwik batch select`) takes them first, in queue order.

    <kb dir>/runs/queue.jsonl        append-only, one event per line: {"op": "add" | "remove" | "skip", "openalex":
                                     "W...", "doi": "...", "title": "...", "when": ISO 8601, "note": "..."}. The queue
                                     is the papers added and not removed or skipped since, oldest first; a re-add moves
                                     a paper to the end. A paper whose last event is a skip is not read, though it stays
                                     in scope, until it is added again.
    <kb dir>/runs/queue-state.json   written by the run: {openalex: {"state": "selected" | "ingested" | "excluded" |
                                     "no-fulltext", "batch", "when", "why"}}. A paper with no state is "queued".

    litwik runs queue add <OpenAlex id | DOI> [--note TEXT]   the id is looked up among the wiki's candidates, and
                                                              the record kept for its work is queued
    litwik runs queue remove <OpenAlex id | DOI>
    litwik runs queue list [--json]

Standard library only; `routes` imports Starlette for the service. wiki.toml keeps its comments and every line
that is not changed (tomlfile.py).
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import tomllib
from pathlib import Path

from . import config, tomlfile

TABLES = ("runs", "discovery", "schedule")
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SPEC: dict[str, dict[str, dict]] = {
    "runs": {
        "weekly_cap_percent": {"kind": "percent", "default": 50, "min": 0, "max": 100,
                               "about": "share of each week's plan allowance the wiki's runs may use; past it the run stops and asks the user"},
        "total_ceiling_percent": {"kind": "percent", "default": 90, "min": 0, "max": 100,
                                  "about": "a run step is not started if it would take the week's total use past this"},
        "weekly_cost_cap_usd": {"kind": "usd", "default": 0, "min": 0, "max": 100_000,
                                "about": "optional weekly cap in list-price dollars; 0 = none; whichever limit is reached first applies"},
        "paused": {"kind": "bool", "default": False, "about": "true: the scheduled run does nothing"},
        "queue_requested": {"kind": "papers", "default": 0, "min": 0, "max": 50,
                            "about": "the works lab members requested most and the wiki lacks, queued before each batch; 0 = none"},
        "queue_requested_from": {"kind": "name", "default": "",
                                 "about": "the served wiki whose requests are queued; empty = every served wiki"},
    },
    "discovery": {
        "every_weeks": {"kind": "weeks", "default": 4, "min": 1, "max": 52,
                        "about": "how often the weekly run also searches for new sources (OpenAlex queries, citation snowballing, screening)"},
        "last_run": {"kind": "date", "default": "", "set_by": "run", "about": "written by the run: the day it last searched (YYYY-MM-DD)"},
    },
    "schedule": {
        "library": {"kind": "bool", "default": True, "about": "look for new papers and take them into the library; false: only when a person asks"},
        "library_weeks": {"kind": "weeks", "default": 1, "min": 1, "max": 52, "about": "how many weeks from one library update to the next"},
        "library_day": {"kind": "day", "default": "sunday", "about": "the day it starts, monday to sunday"},
        "library_time": {"kind": "time", "default": "07:00", "about": "the time it starts, HH:MM, local time"},
        "pages_weeks": {"kind": "weeks", "default": 1, "min": 1, "max": 52,
                        "about": "how many weeks from one reading of papers into the pages to the next"},
        "pages_day": {"kind": "day", "default": "sunday", "about": "the day it starts, monday to sunday"},
        "pages_time": {"kind": "time", "default": "07:00", "about": "the time it starts, HH:MM, local time"},
        "pages_cap_usd": {"kind": "usd", "default": 100, "min": 1, "max": 100_000,
                          "about": "the most litwik's page reading may cost a week, in list-price dollars"},
    },
}
HEADS = {"runs": "the scheduled weekly run (a Claude desktop task); the app sets these on Manage",
         "discovery": "new sources, searched for by the weekly run",
         "schedule": "when litwik itself updates this wiki; the app sets these"}
COMMENT_AT = 29  # the column a key's comment starts in, when a table is first written

STATES = ("running", "done", "stopped", "failed", "paused")
# The Claude desktop task's schedule (cron 0 7 * * 0, 2026-11-22), for when no run has recorded its next start yet:
SCHEDULE_DAY, SCHEDULE_TIME = 6, (7, 0)  # Sunday (Monday is 0), 07:00 local time
SCHEDULE_TEXT = "Sundays at 07:00 local time"
DUE_SLACK = dt.timedelta(days=3)
STALE = dt.timedelta(hours=24)  # a run still "running" after this has most likely stopped without recording its end

# What a paper costs until a wiki's own runs have recorded it: ingest with linking and integration, as measured on
# the AC wiki's first two batches (2026-11-22: 0.28 and 0.35 allowance points, $4.70 and $5.50 a paper).
POINTS_PER_PAPER = 0.35
USD_PER_PAPER = 5.0
MEASURE_RUNS, MEASURE_PAPERS = 4, 10  # the recent runs that set the measured rates, and the fewest papers that may
MAX_BODY = 16_384

_LOCK = threading.RLock()  # one change to a wiki's files at a time in this process


class RunsError(ValueError):
    """Something the person can act on: a value out of range, a key that is not a run setting, an unreadable file."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------------------- the settings
def _number(value) -> float | int | None:
    """A number given as one (not a bool, not text, not infinite), or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def _plain(value: float, places: int) -> float | int:
    value = round(float(value), places)
    return int(value) if value == int(value) else value


def check(table: str, key: str, value):
    """`value` as the run reads it (50.0 becomes 50, dollars keep cents), or a RunsError saying what is wrong."""
    spec = SPEC.get(table, {}).get(key)
    if spec is None:
        raise RunsError(f"[{table}] has no setting '{key}'")
    kind, shown = spec["kind"], json.dumps(value, ensure_ascii=False, default=str)
    if kind == "bool":
        if not isinstance(value, bool):
            raise RunsError(f"[{table}] {key}: true or false, not {shown}")
        return value
    if kind == "date":
        if value == "":
            return ""
        if isinstance(value, dt.date) and not isinstance(value, dt.datetime):  # a TOML date written without quotes
            return value.isoformat()
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            try:
                return dt.date.fromisoformat(value).isoformat()
            except ValueError:
                pass
        raise RunsError(f"[{table}] {key}: a day written YYYY-MM-DD, or empty, not {shown}")
    if kind == "name":
        if isinstance(value, str) and (value == "" or re.fullmatch(r"[A-Za-z0-9._-]{1,64}", value)):
            return value
        raise RunsError(f"[{table}] {key}: a served wiki name (letters, digits, . _ -), or empty, not {shown}")
    if kind == "day":
        if isinstance(value, str) and value in DAYS:
            return value
        raise RunsError(f"[{table}] {key}: a day from monday to sunday, in lower case, not {shown}")
    if kind == "time":
        if isinstance(value, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
            return value
        raise RunsError(f"[{table}] {key}: a time from 00:00 to 23:59, written HH:MM, not {shown}")
    what = {"percent": f"a percentage from {spec['min']} to {spec['max']}",
            "usd": f"dollars from {spec['min']} to {spec['max']:,}" + (" (0 for no cap)" if spec["min"] == 0 else ""),
            "weeks": f"a whole number of weeks from {spec['min']} to {spec['max']}",
            "papers": f"a whole number of papers from {spec['min']} to {spec['max']}"}[kind]
    number = _number(value)
    whole = kind in ("weeks", "papers")
    if number is None or not spec["min"] <= number <= spec["max"] or (whole and number != int(number)):
        raise RunsError(f"[{table}] {key}: {what}, not {shown}")
    return int(number) if whole else _plain(number, 2 if kind == "usd" else 1)


def _toml(path: Path) -> tuple[str, dict]:
    """The file's text exactly as it is (its line ends untouched) and what it says."""
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RunsError(f"{path} cannot be read ({exc})", 500)
    try:
        return text, tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise RunsError(f"{path} is not valid TOML ({exc}): fix it in the file", 500)


def read(wiki: config.Wiki) -> dict:
    """The run settings in the wiki's wiki.toml, with the defaults for what it leaves out. A value the run cannot
    use is reported under problems and replaced by its default."""
    _, data = _toml(wiki.config_path)
    settings, in_file, other, problems = {}, {}, {}, []
    for table in TABLES:
        section = data.get(table, {})
        if not isinstance(section, dict):
            problems.append(f"'{table}' in wiki.toml is not a table; the defaults apply")
            section = {}
        settings[table], in_file[table] = {}, []
        for key, spec in SPEC[table].items():
            value = spec["default"]
            if key in section:
                in_file[table].append(key)
                try:
                    value = check(table, key, section[key])
                except RunsError as exc:
                    problems.append(f"{exc}; the default, {tomlfile.fmt(spec['default'])}, applies until it is fixed")
            settings[table][key] = value
        other[table] = sorted(k for k in section if k not in SPEC[table])
    return {"settings": settings, "in_file": in_file, "other_keys": other, "problems": problems}


def block(table: str, newline: str = "\n") -> str:
    """A table as it is first written into wiki.toml: every key at its default, each with its comment."""
    lines = [f"[{table}]".ljust(COMMENT_AT) + f"# {HEADS[table]}"]
    lines += [f"{key} = {tomlfile.fmt(spec['default'])}".ljust(COMMENT_AT) + f"# {spec['about']}" for key, spec in SPEC[table].items()]
    return newline.join(lines) + newline


def _with_tables(text: str, data: dict) -> str:
    """`text` with the run's tables added at its end where it has none, so that wiki.toml explains them."""
    missing = [t for t in TABLES if t not in data]
    if not missing:
        return text
    newline = "\r\n" if text.count("\r\n") * 2 > text.count("\n") else "\n"
    if text and not text.endswith("\n"):
        text += newline
    for table in missing:
        if text.strip() and not text.endswith(newline * 2):
            text += newline
        text += block(table, newline)
    return text


def _write_bytes(path: Path, data: bytes) -> None:
    """Replace a file in one step, so that a reader never sees half of it. Windows refuses the replace while another
    program holds the file for a moment (a sync client, a virus scan), so it is tried a few times."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        for wait in (0.1, 0.3, 0.6, 1.0, 0.0):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if not wait:
                    raise
                time.sleep(wait)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise RunsError(f"{path} could not be written ({exc})", 500)


def _write_edits(wiki: config.Wiki, edits: list[tuple[str, str, object]]) -> None:
    """Apply checked (table, key, value) edits to wiki.toml. Nothing outside the run's tables may change: the text
    is checked before it is written."""
    path = wiki.config_path
    with _LOCK:
        text, before = _toml(path)
        try:
            new = tomlfile.set_values(_with_tables(text, before), edits, keep_column=True)
        except tomlfile.TomlEditError as exc:
            raise RunsError(f"wiki.toml could not be changed: {exc}", 409)
        after = tomllib.loads(new)
        if {k: v for k, v in before.items() if k not in TABLES} != {k: v for k, v in after.items() if k not in TABLES}:
            raise RunsError("the change would have touched other settings in wiki.toml, so nothing was written", 500)
        if new != text:
            _write_bytes(path, new.encode("utf-8"))


def save(wiki: config.Wiki, changes: dict) -> list[str]:
    """Write changed run settings into wiki.toml. `changes` is {"runs": {...}, "discovery": {...}, "schedule": {...}}
    holding only the keys that change. Every value is checked before anything is written; a table or a key that is not a run
    setting, or one the run writes itself (last_run), is refused. Returns the keys written, as "table.key"."""
    if not isinstance(changes, dict):
        raise RunsError('send the changes as {"runs": {...}, "discovery": {...}, "schedule": {...}}')
    edits: list[tuple[str, str, object]] = []
    for table, fields in changes.items():
        if table not in SPEC:
            raise RunsError(f"'{table}' is not a table of run settings ({', '.join(TABLES)})")
        if not isinstance(fields, dict):
            raise RunsError(f"the changes to [{table}] are given as {{key: value}}")
        for key, value in fields.items():
            if key not in SPEC[table]:
                raise RunsError(f"[{table}] has no setting '{key}'")
            if SPEC[table][key].get("set_by") == "run":
                raise RunsError(f"[{table}] {key} is written by the run, not set here")
            edits.append((table, key, check(table, key, value)))
    if edits:
        _write_edits(wiki, edits)
    return [f"{table}.{key}" for table, key, _ in edits]


# ---------------------------------------------------------------------------------------- what the run did
def folder(wiki: config.Wiki) -> Path:
    return wiki.kb_dir / "runs"


def _now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _when(value) -> dt.datetime | None:
    """A time from ISO 8601; one without an offset is taken as local time."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        when = dt.datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return when.astimezone() if when.tzinfo is None else when


def _record(raw: dict, now: dt.datetime) -> dict:
    """One run's status as written, with what the app works out from it: points used, minutes, stale."""
    started, ended = _when(raw.get("started")), _when(raw.get("ended"))
    state = str(raw.get("state") or "").strip().lower() or ("running" if started and not ended else "unknown")
    before, after = _number(raw.get("allowance_before")), _number(raw.get("allowance_after"))
    if after is None and isinstance(raw.get("steps"), list):  # a run still going: what its latest step recorded
        measured = [_number(s.get("allowance_after")) for s in raw["steps"] if isinstance(s, dict)]
        after = next((m for m in reversed(measured) if m is not None), None)
    return dict(raw) | {
        "state": state,
        "points_used": round(after - before, 2) if before is not None and after is not None and after >= before else None,
        "minutes": round((ended - started).total_seconds() / 60) if started and ended and ended >= started else None,
        "stale": state == "running" and started is not None and now - started > STALE,
    }


def _cost(run: dict) -> float | None:
    """A run's list-price dollars: its own cost_usd, or while it has none (a run still going), what its steps cost. A
    step's cost_usd is that step's own amount, unlike allowance_after, which is the meter's reading."""
    own = _number(run.get("cost_usd"))
    if own is not None:
        return own
    steps = [_number(s.get("cost_usd")) for s in run.get("steps") or [] if isinstance(s, dict)]
    steps = [s for s in steps if s is not None]
    return round(sum(steps), 2) if steps else None


def _same_run(a: dict, b: dict) -> bool:
    start = _when(a.get("started"))
    return start is not None and start == _when(b.get("started"))


EARLIEST = dt.datetime.min.replace(tzinfo=dt.timezone.utc)


def status(wiki: config.Wiki, now: dt.datetime | None = None) -> dict:
    """The latest run (status.json) and every run recorded (history.jsonl, with the latest), newest first. Lines
    that cannot be read are left out and reported."""
    now = now or _now()
    where = folder(wiki)
    files = {"status": str(where / "status.json"), "history": str(where / "history.jsonl")}
    problems: list[str] = []
    latest, runs = None, []
    path = where / "status.json"
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"status.json cannot be read ({exc})")
        else:
            if isinstance(raw, dict):
                latest = _record(raw, now)
            else:
                problems.append("status.json holds no run's status (one JSON object)")
    path = where / "history.jsonl"
    if path.is_file():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError) as exc:
            problems.append(f"history.jsonl cannot be read ({exc})")
            lines = []
        for n, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except ValueError:
                problems.append(f"history.jsonl line {n} is not JSON; it is left out")
                continue
            if isinstance(raw, dict):
                runs.append(_record(raw, now))
            else:
                problems.append(f"history.jsonl line {n} is not one run's status; it is left out")
    if latest is not None:
        runs = [r for r in runs if not _same_run(r, latest)] + [latest]
    runs.sort(key=lambda r: _when(r.get("started")) or EARLIEST, reverse=True)
    return {"latest": latest or (runs[0] if runs else None), "history": runs, "problems": problems, "files": files}


def scheduled_after(now: dt.datetime) -> dt.datetime:
    """The scheduled task's first start after `now`: Sunday 07:00, local time."""
    local = now.astimezone()
    day = local.date() + dt.timedelta(days=(SCHEDULE_DAY - local.weekday()) % 7)
    at = dt.datetime(day.year, day.month, day.day, *SCHEDULE_TIME).astimezone()
    if at <= local:
        day += dt.timedelta(days=7)
        at = dt.datetime(day.year, day.month, day.day, *SCHEDULE_TIME).astimezone()
    return at


def week_start(now: dt.datetime) -> dt.datetime:
    """When the current week began, for the wiki's spending: the latest scheduled start at or before `now`."""
    day = scheduled_after(now).date() - dt.timedelta(days=7)
    return dt.datetime(day.year, day.month, day.day, *SCHEDULE_TIME).astimezone()


def week(runs: list[dict], settings: dict, now: dt.datetime) -> dict:
    """What the wiki's runs have used since the week began (a run still going counts with what it has recorded so
    far), and what the weekly cap and the dollar cap leave."""
    since = week_start(now)
    these = [r for r in runs if since <= (_when(r.get("started")) or EARLIEST) <= now]

    def total(get) -> float:
        return round(sum(v for v in map(get, these) if v is not None), 2)

    points = total(lambda r: r["points_used"])
    usd = total(_cost)
    limits = settings["runs"]
    return {"since": since.isoformat(timespec="minutes"), "runs": len(these), "points_used": points, "cost_usd": usd,
            "papers_ingested": int(total(lambda r: _number(r.get("papers_ingested")))),
            "includes_running": any(r["state"] == "running" for r in these),
            "points_left": round(max(limits["weekly_cap_percent"] - points, 0), 2),
            "usd_left": round(max(limits["weekly_cost_cap_usd"] - usd, 0), 2) if limits["weekly_cost_cap_usd"] else None}


def gate(wiki: config.Wiki, allowance_now: float | None = None, now: dt.datetime | None = None, weekly: bool = False) -> dict:
    """Whether the wiki's runs may take on more work this week, as far as it is measured: {"ok", "why", "points_used",
    "points_left", "usd_left", "papers_max", ...}. With `weekly` (the work is the scheduled run's; work asked for by
    hand is not held back by these two) not when the scheduled run is paused, or while litwik itself reads papers into
    the wiki. Else not when the week's runs have used the weekly cap (a run still going counts with what it has recorded,
    and with the use since its start when `allowance_now`, the week's total use in percent now, is given); when the dollar cap is reached; or when the week's total use is at the
    ceiling. papers_max is what the caps leave at the measured points (and dollars) a paper."""
    now = now or _now()
    settings = read(wiki)["settings"]
    limits = settings["runs"]
    done = status(wiki, now)
    wk = week(done["history"], settings, now)
    used = wk["points_used"]
    latest = done["latest"]
    if allowance_now is not None:
        if _number(allowance_now) is None or not 0 <= allowance_now <= 100:
            raise RunsError("the week's total use now is a percent from 0 to 100")
        running = latest if latest and latest["state"] == "running" and not latest["stale"] else None
        before = _number(running.get("allowance_before")) if running else None
        if before is not None and _when(running.get("started")) and _when(running["started"]) >= week_start(now):
            used = round(used - (running["points_used"] or 0) + max(allowance_now - before, 0), 2)
    rates = estimates(done["history"])
    cap, ceiling = limits["weekly_cap_percent"], limits["total_ceiling_percent"]
    left = max(cap - used, 0.0)
    if allowance_now is not None:
        left = min(left, max(ceiling - allowance_now, 0.0))
    def fit(room: float, each: float) -> int:  # whole papers in the room left (0.4 a paper in 30 points is 75, not 74.99)
        return int(math.floor(room / each + 1e-9)) if each > 0 else 0

    papers = fit(left, rates["points_per_paper"])
    usd_left = wk["usd_left"]
    if usd_left is not None:
        papers = min(papers, fit(usd_left, rates["usd_per_paper"]))
    why = ""
    if weekly and latest and latest.get("by") == "litwik" and latest["state"] == "running" and not latest["stale"]:
        why = "litwik is reading papers into this wiki"
    elif weekly and limits["paused"]:
        why = "the scheduled run is paused ([runs] paused in wiki.toml)"
    elif allowance_now is not None and allowance_now >= ceiling:
        why = f"the week's total use is {allowance_now:g}%, at or past the ceiling of {ceiling:g}%"
    elif used >= cap:
        why = f"the wiki's runs have used {used:g} points of the week's allowance, and its cap is {cap:g}"
    elif usd_left is not None and usd_left <= 0:
        why = f"the week's runs have cost ${wk['cost_usd']:,.2f} at list prices, and the cap is ${limits['weekly_cost_cap_usd']:,.2f}"
    elif papers < 1:
        why = f"what the caps leave ({left:g} points) is less than a paper takes ({rates['points_per_paper']:g} points)"
    return {"ok": not why, "why": why, "points_used": used, "points_left": round(left, 2), "usd_left": usd_left, "papers_max": papers,
            "points_per_paper": rates["points_per_paper"], "usd_per_paper": rates["usd_per_paper"], "weekly_cap_percent": cap,
            "total_ceiling_percent": ceiling, "allowance_now": allowance_now, "since": wk["since"]}


def next_run(now: dt.datetime, latest: dict | None, paused: bool) -> tuple[dt.datetime, dict]:
    """When the run starts next: the time the last run recorded (from the scheduled task), else the schedule."""
    recorded = _when(latest.get("next_run")) if latest else None
    at, source = (recorded, "run") if recorded is not None and recorded > now else (scheduled_after(now), "schedule")
    running = bool(latest and latest["state"] == "running" and not latest["stale"])
    return at, {"at": at.isoformat(timespec="minutes"), "source": source, "schedule": SCHEDULE_TEXT, "running": running, "paused": paused}


def discovery_due(settings: dict, on: dt.date) -> bool:
    """Whether a run that starts on `on` also searches for new sources."""
    d = settings["discovery"]
    if not d["last_run"]:
        return True
    return on >= dt.date.fromisoformat(d["last_run"]) + dt.timedelta(weeks=d["every_weeks"]) - DUE_SLACK


def discovery(settings: dict, next_at: dt.datetime, today: dt.date) -> dict:
    """The day of the next run that searches for new sources, counting the weekly runs from the next one."""
    first = run = next_at.astimezone().date()
    for _ in range(60):  # every_weeks is at most 52
        if discovery_due(settings, run):
            break
        run += dt.timedelta(days=7)
    d = settings["discovery"]
    return {"last_run": d["last_run"], "every_weeks": d["every_weeks"], "next_on": run.isoformat(), "at_next_run": run == first,
            "due_today": discovery_due(settings, today), "slack_days": DUE_SLACK.days}


def estimates(runs: list[dict]) -> dict:
    """Allowance points and list-price dollars a paper, measured over the recent runs that ingested papers, or the
    starting estimates where they are too few."""
    ended = [r for r in runs if r["state"] != "running" and (_number(r.get("papers_ingested")) or 0) > 0][:MEASURE_RUNS]

    def measured(amount) -> tuple[float, int, float] | None:
        pairs = [(amount(r), _number(r.get("papers_ingested"))) for r in ended]
        pairs = [(a, p) for a, p in pairs if a is not None and a > 0]
        papers = sum(p for _, p in pairs)
        return (sum(a for a, _ in pairs) / papers, len(pairs), papers) if papers >= MEASURE_PAPERS else None

    def basis(m) -> str:
        return f"measured: the last {m[1]} run{'s' if m[1] != 1 else ''}, {m[2]:,.0f} papers" if m else "litwik's starting estimate"

    points, usd = measured(lambda r: r["points_used"]), measured(lambda r: _number(r.get("cost_usd")))
    both = [(r["points_used"], _number(r.get("cost_usd"))) for r in ended]
    both = [(p, c) for p, c in both if p and c]
    per_point = sum(c for _, c in both) / sum(p for p, _ in both) if points and usd and both else None
    out = {"points_per_paper": round(points[0], 3) if points else POINTS_PER_PAPER, "points_measured": points is not None, "points_basis": basis(points),
           "usd_per_paper": round(usd[0], 2) if usd else USD_PER_PAPER, "usd_measured": usd is not None, "usd_basis": basis(usd)}
    out["usd_per_point"] = round(per_point if per_point else out["usd_per_paper"] / out["points_per_paper"], 2)
    out["usd_per_point_measured"] = per_point is not None
    return out


def overview(wiki: config.Wiki, now: dt.datetime | None = None) -> dict:
    """Everything the app shows of the runs (Manage): the settings and their limits, the estimates behind the
    explanations, the wiki's use this week, the next run, when discovery is next due, the last run and the history."""
    now = now or _now()
    got = read(wiki)
    done = status(wiki, now)
    at, upcoming = next_run(now, done["latest"], got["settings"]["runs"]["paused"])
    return {"wiki": wiki.name, "title": wiki.title, "root": str(wiki.root), "config": str(wiki.config_path), "folder": str(folder(wiki)),
            "settings": got["settings"], "in_file": got["in_file"], "other_keys": got["other_keys"], "spec": SPEC,
            "estimates": estimates(done["history"]), "week": week(done["history"], got["settings"], now), "next_run": upcoming,
            "discovery": discovery(got["settings"], at, now.astimezone().date()),
            "latest": done["latest"], "history": done["history"], "files": done["files"],
            "problems": got["problems"] + done["problems"]}


def record(wiki: config.Wiki, data: dict, final: bool = False) -> dict:
    """Write a run's status (the run's side of the contract). `final`: the run has ended, so the status also goes
    into the history, replacing a line for the same start, and a search for new sources sets last_run."""
    if not isinstance(data, dict):
        raise RunsError("a run's status is one JSON object")
    started = _when(data.get("started"))
    if started is None:
        raise RunsError("the status needs 'started': when the run began, in ISO 8601 (2026-11-29T07:04:41-08:00)")
    if data.get("state") not in STATES:
        raise RunsError(f"'state' is one of {', '.join(STATES)}")
    if final and data["state"] == "running":
        raise RunsError("a final status says how the run ended: done, stopped, failed or paused")
    if data.get("ended") not in (None, "") and _when(data.get("ended")) is None:
        raise RunsError("'ended' is a time in ISO 8601, or empty while the run goes on")
    for key, low, high in (("allowance_before", 0, 100), ("allowance_after", 0, 100), ("cost_usd", 0, math.inf), ("papers_ingested", 0, math.inf),
                           ("papers_excluded", 0, math.inf)):
        if data.get(key) is not None and (_number(data[key]) is None or not low <= data[key] <= high):
            raise RunsError(f"'{key}' is a number from {low}{f' to {high}' if high != math.inf else ' up'}, not {json.dumps(data[key])}")
    if data.get("discovery_ran") is not None and not isinstance(data["discovery_ran"], bool):
        raise RunsError("'discovery_ran' is true or false")
    question = data.get("question")
    if question is not None and not isinstance(question, str) and not (isinstance(question, list) and all(isinstance(q, str) for q in question)):
        raise RunsError("'question' is a text, or a list of texts, for the user")
    for key in ("pages_created", "pages_split"):
        if data.get(key) is not None and not (isinstance(data[key], list) and all(isinstance(p, str) for p in data[key])):
            raise RunsError(f"'{key}' is a list of page names")
    flagged = data.get("flagged")
    if flagged is not None and _number(flagged) is None and not (
            isinstance(flagged, dict) and all(isinstance(k, str) and _number(v) is not None and v >= 0 for k, v in flagged.items())):
        raise RunsError("'flagged' is a count, or counts by kind ({\"claims\": 12, \"general_findings\": 3})")
    where = folder(wiki)
    out = {"status": str(where / "status.json")}
    with _LOCK:
        _write_bytes(where / "status.json", (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        if final:
            path = where / "history.jsonl"

            def other_run(line: str) -> bool:
                try:
                    return not _same_run(json.loads(line), data)
                except (ValueError, AttributeError):
                    return True  # a line that cannot be read is kept as it is

            kept = [line for line in (path.read_text(encoding="utf-8").splitlines() if path.is_file() else []) if line.strip() and other_run(line)]
            _write_bytes(path, ("\n".join([*kept, json.dumps(data, ensure_ascii=False)]) + "\n").encode("utf-8"))
            out["history"] = str(path)
            if data.get("discovery_ran") is True:
                out["last_run"] = started.date().isoformat()
                _write_edits(wiki, [("discovery", "last_run", out["last_run"])])
    return out


def searched(wiki: config.Wiki, day: dt.date) -> None:
    """Note the day new sources were searched for ([discovery] last_run): an update of the app does this when its
    search has run, as a scheduled run does when it ends."""
    _write_edits(wiki, [("discovery", "last_run", day.isoformat())])


# ---------------------------------------------------------------------------------------- the ingest queue
QUEUE_STATES = ("queued", "selected", "ingested", "excluded", "no-fulltext")
OPENALEX_ID = re.compile(r"^(?:https?://(?:www\.)?openalex\.org/)?(W\d+)$", re.IGNORECASE)
NOTE_MAX = 500


def queue_file(wiki: config.Wiki) -> Path:
    return folder(wiki) / "queue.jsonl"


def queue_state_file(wiki: config.Wiki) -> Path:
    return folder(wiki) / "queue-state.json"


def plain_doi(value: str) -> str:
    """A DOI as the candidates table is compared with it: lower case, without a resolver or "doi:" in front."""
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip(), flags=re.IGNORECASE).lower()


@contextlib.contextmanager
def _candidates(wiki: config.Wiki):
    """The wiki's database, read only, with its candidates table."""
    if not wiki.db_path.is_file():
        raise RunsError("this wiki has no knowledge base yet, so no candidates to queue: run discovery first", 409)
    conn = sqlite3.connect(f"{wiki.db_path.as_uri()}?mode=ro", uri=True, timeout=10)
    try:
        conn.row_factory = sqlite3.Row
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'candidates'").fetchone() is None:
            raise RunsError("this wiki has no candidates yet: run discovery first", 409)
        yield conn
    finally:
        conn.close()


def resolve(wiki: config.Wiki, ident: str) -> dict:
    """The candidate an OpenAlex id or a DOI names, followed to the record kept for its work (duplicate_of)."""
    ident = (ident or "").strip()
    if not ident:
        raise RunsError("give an OpenAlex id (W...) or a DOI (10....)")
    with _candidates(wiki) as conn:
        row = conn.execute("SELECT * FROM candidates WHERE openalex = ?", (ident,)).fetchone()
        m = OPENALEX_ID.match(ident)
        if row is None and m:
            row = conn.execute("SELECT * FROM candidates WHERE openalex = ?", (m.group(1).upper(),)).fetchone()
        if row is None and not m:
            doi = plain_doi(ident)
            if not doi.startswith("10."):
                raise RunsError(f"'{ident}' is neither an OpenAlex id (W...) nor a DOI (10....)")
            rows = conn.execute("SELECT * FROM candidates WHERE lower(doi) = ?", (doi,)).fetchall()
            row = next((r for r in rows if not r["duplicate_of"]), rows[0] if rows else None)
        if row is None:
            raise RunsError(f"{ident} is not among this wiki's candidates: discovery has not found it", 404)
        seen = {row["openalex"]}
        while row["duplicate_of"] and row["duplicate_of"] not in seen:
            kept = conn.execute("SELECT * FROM candidates WHERE openalex = ?", (row["duplicate_of"],)).fetchone()
            if kept is None:
                break
            seen.add(kept["openalex"])
            row = kept
        return dict(row)


def _queue_events(wiki: config.Wiki) -> tuple[list[dict], list[str]]:
    path, events, problems = queue_file(wiki), [], []
    if path.is_file():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError) as exc:
            return [], [f"queue.jsonl cannot be read ({exc})"]
        for n, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                problems.append(f"queue.jsonl line {n} is not JSON; it is left out")
                continue
            if isinstance(event, dict):
                events.append(event)
            else:
                problems.append(f"queue.jsonl line {n} is not one event; it is left out")
    return events, problems


def queue(wiki: config.Wiki) -> dict:
    """The queue in order, each paper with the state the run gave it and what the candidates table knows of it.
    Read exactly as the run reads it (batch.queue): every event takes its paper out, and an add puts it at the end."""
    events, problems = _queue_events(wiki)
    order: dict[str, dict] = {}
    for event in events:
        key = event.get("openalex") or ""
        order.pop(key, None)
        if event.get("op") == "add" and key:
            order[key] = event
    states: dict = {}
    path = queue_state_file(wiki)
    if path.is_file():
        try:
            states = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"queue-state.json cannot be read ({exc})")
        if not isinstance(states, dict):
            problems.append("queue-state.json is not one object of states")
            states = {}
    known: dict[str, dict] = {}
    if order:
        with contextlib.suppress(RunsError, sqlite3.Error):
            with _candidates(wiki) as conn:
                marks = ",".join("?" * len(order))
                known = {r["openalex"]: dict(r) for r in conn.execute(f"SELECT * FROM candidates WHERE openalex IN ({marks})", list(order))}
    items = []
    for position, (key, event) in enumerate(order.items(), 1):
        state = states.get(key) if isinstance(states.get(key), dict) else {}
        row = known.get(key, {})
        links = {}
        doi = event.get("doi") or row.get("doi") or ""
        if doi:
            links["doi"] = f"https://doi.org/{doi}"
        if row.get("oa_pdf"):
            links["open_access_pdf"] = row["oa_pdf"]
        if row.get("pmcid"):
            links["pmc"] = f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{str(row['pmcid']).upper().removeprefix('PMC')}/"
        items.append({"position": position, "openalex": key, "doi": doi, "title": event.get("title") or row.get("title") or "",
                      "year": row.get("year"), "first_author": row.get("first_author") or "", "added": event.get("when") or "",
                      "note": event.get("note") or "", "state": state.get("state") or "queued", "batch": state.get("batch") or "",
                      "state_when": state.get("when") or "", "why": state.get("why") or "", "citekey": row.get("citekey") or "",
                      "links": links})
    return {"items": items, "problems": problems, "file": str(queue_file(wiki)), "state_file": str(path)}


def _append(path: Path, record: dict) -> None:
    """One line at the end of an append-only file; a last line left without its line end is ended first."""
    with _LOCK:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab") as f:
                if f.tell():
                    with path.open("rb") as r:
                        r.seek(-1, os.SEEK_END)
                        if r.read(1) != b"\n":
                            f.write(b"\n")
                f.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
        except OSError as exc:
            raise RunsError(f"{path} could not be written ({exc})", 500)


def in_wiki(conn: sqlite3.Connection, sources: Path):
    """A test for a candidate's row: is its paper in the wiki, indexed or with a page in `sources`? A citekey alone
    doesn't count: a paper removed from the wiki keeps its citekey, and is picked again when it is included again
    (2026-11-23). Nor does a paper indexed ahead of the wiki (litwik ahead), which has no source page."""
    done, cols = set(), {r[1] for r in conn.execute("PRAGMA table_info(papers)")}
    if cols:
        ids = ", ".join(c if c in cols else "NULL" for c in ("doi", "pmcid", "openalex"))
        paged = " WHERE coalesce(source_page, '') != ''" if "source_page" in cols else ""
        for doi, pmcid, oa in conn.execute(f"SELECT {ids} FROM papers{paged}"):
            done |= {(doi or "").lower(), (pmcid or "").upper(), (oa or "").upper()} - {""}
    pages = {p.stem for p in sources.glob("*.md")}

    def test(r) -> bool:
        ids = {(r["doi"] or "").lower(), (r["openalex"] or "").upper()}
        if r["pmcid"]:
            ids.add("PMC" + re.sub(r"\D", "", r["pmcid"]))
        return bool(ids & done) or (r["citekey"] or "") in pages
    return test


def _refuse_in_wiki(wiki: config.Wiki, row: dict) -> None:
    with _candidates(wiki) as conn:
        if in_wiki(conn, wiki.root / "wiki" / "sources")(row):
            raise RunsError(f"{row['openalex']} is already in the wiki" + (f", as {row['citekey']}" if row.get("citekey") else ""), 409)


def queue_add(wiki: config.Wiki, ident: str, note: str = "") -> dict:
    """Queue a paper for the next run's batch, by OpenAlex id or DOI. The record kept for its work is queued; a
    paper already in the wiki is refused, and so is one removed from it and not included again; a paper already
    queued moves to the end."""
    if not isinstance(note, str):
        raise RunsError("a note is text")
    note = note.strip()
    if len(note) > NOTE_MAX:
        raise RunsError(f"a note is at most {NOTE_MAX} characters")
    row = resolve(wiki, ident)
    _refuse_in_wiki(wiki, row)
    if row.get("citekey") and row.get("decision") != "include":
        raise RunsError(f"{row['openalex']} was removed from the wiki, as {row['citekey']}, and is not included again", 409)
    event = {"op": "add", "openalex": row["openalex"], "doi": row.get("doi") or "", "title": row.get("title") or "",
             "when": _now().isoformat(timespec="seconds"), "note": note}
    _append(queue_file(wiki), event)
    return event


def _kept(wiki: config.Wiki, key: str) -> str:
    """The id of the record kept now for the work queued as `key`; `key` itself when the candidates do not have it."""
    with contextlib.suppress(RunsError, sqlite3.Error):
        return resolve(wiki, key)["openalex"]
    return key


def skipped(wiki: config.Wiki) -> set[str]:
    """The works a person passed over and nobody has queued since, by the record kept now (as batch.skipped has them)."""
    last = {_kept(wiki, e.get("openalex") or ""): e.get("op") for e in _queue_events(wiki)[0]}
    return {key for key, op in last.items() if op == "skip"}


def queue_remove(wiki: config.Wiki, ident: str) -> dict:
    """Take a paper out of the queue, by the OpenAlex id it was queued under, its DOI, or the id of another record
    of the same work."""
    ident = (ident or "").strip()
    items = queue(wiki)["items"]
    m = OPENALEX_ID.match(ident)
    doi = plain_doi(ident)
    found = next((i for i in items if i["openalex"] == ident or (m and i["openalex"] == m.group(1).upper())
                  or (doi.startswith("10.") and plain_doi(i["doi"]) == doi)), None)
    if found is None and ident:
        with contextlib.suppress(RunsError, sqlite3.Error):
            kept = resolve(wiki, ident)["openalex"]
            found = next((i for i in items if _kept(wiki, i["openalex"]) == kept), None)
    if found is None:
        raise RunsError(f"{ident or 'that paper'} is not in the queue", 404)
    event = {"op": "remove", "openalex": found["openalex"], "doi": found["doi"], "title": found["title"],
             "when": _now().isoformat(timespec="seconds"), "note": ""}
    _append(queue_file(wiki), event)
    return event


def queue_skip(wiki: config.Wiki, ident: str) -> dict:
    """Pass a paper over, by OpenAlex id or DOI: no run reads it until it is queued again (batch.skipped). It stays in
    scope and in the library. A paper already in the wiki is refused."""
    if not isinstance(ident, str):
        raise RunsError("give an OpenAlex id (W...) or a DOI (10....)")
    row = resolve(wiki, ident)
    _refuse_in_wiki(wiki, row)
    event = {"op": "skip", "openalex": row["openalex"], "doi": row.get("doi") or "", "title": row.get("title") or "",
             "when": _now().isoformat(timespec="seconds"), "note": ""}
    _append(queue_file(wiki), event)
    return event


# ---------------------------------------------------------------------------------------- the service's routes
def routes(wikis: dict[str, config.Wiki]) -> list:
    """GET and PUT /api/wikis/{wiki}/runs (everything the tab shows; PUT takes the changed settings and answers
    the same), GET /api/wikis/{wiki}/runs/status (the runs alone), and the ingest queue: GET and POST
    /api/wikis/{wiki}/runs/queue, DELETE /api/wikis/{wiki}/runs/queue/{key} (a candidate's key: an OpenAlex id, or
    DOI:... or PMID:... for records OpenAlex did not give), and POST /api/wikis/{wiki}/runs/queue/skip, which passes a
    paper over. GET /api/wikis/{wiki}/runs/ahead: the papers read next (pages.ahead_now). `wikis` is the service's own dict, so wikis it adopts
    later are served too."""
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    def fail(status_code: int, message: str) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status_code)

    def missing(name: str) -> JSONResponse:
        return fail(404, f"no wiki '{name}' (serving: {', '.join(wikis)})")

    async def get_overview(request):
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return missing(request.path_params["wiki"])
        try:
            return JSONResponse(await run_in_threadpool(overview, wiki))
        except RunsError as exc:
            return fail(exc.status, str(exc))

    async def put_settings(request):
        body = await request.body()
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return missing(request.path_params["wiki"])
        if len(body) > MAX_BODY:
            return fail(413, "the settings sent are too large")
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return fail(400, "the body is not JSON")
        try:
            saved = await run_in_threadpool(save, wiki, data)
            return JSONResponse(await run_in_threadpool(overview, wiki) | {"saved": saved})
        except RunsError as exc:
            return fail(exc.status, str(exc))

    async def get_status(request):
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return missing(request.path_params["wiki"])

        def work() -> dict:
            now = _now()
            done = status(wiki, now)
            return done | {"next_run": next_run(now, done["latest"], read(wiki)["settings"]["runs"]["paused"])[1]}
        try:
            return JSONResponse(await run_in_threadpool(work))
        except RunsError as exc:
            return fail(exc.status, str(exc))

    async def get_queue(request):
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return missing(request.path_params["wiki"])
        try:
            return JSONResponse(await run_in_threadpool(queue, wiki))
        except RunsError as exc:
            return fail(exc.status, str(exc))

    async def post_queue(request):
        """Queue a paper: JSON {"id": OpenAlex id or DOI, "note": optional text}."""
        body = await request.body()
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return missing(request.path_params["wiki"])
        if len(body) > MAX_BODY:
            return fail(413, "the request is too large")
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return fail(400, "the body is not JSON")
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            return fail(400, 'send {"id": an OpenAlex id or a DOI, "note": optional text}')
        try:
            added = await run_in_threadpool(queue_add, wiki, data["id"], data.get("note", ""))
            return JSONResponse(await run_in_threadpool(queue, wiki) | {"added": added})
        except RunsError as exc:
            return fail(exc.status, str(exc))

    async def post_skip(request):
        """Pass a paper over: JSON {"id": OpenAlex id or DOI}."""
        body = await request.body()
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return missing(request.path_params["wiki"])
        if len(body) > MAX_BODY:
            return fail(413, "the request is too large")
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return fail(400, "the body is not JSON")
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            return fail(400, 'send {"id": an OpenAlex id or a DOI}')
        try:
            event = await run_in_threadpool(queue_skip, wiki, data["id"])
            return JSONResponse(await run_in_threadpool(queue, wiki) | {"skipped": event})
        except RunsError as exc:
            return fail(exc.status, str(exc))

    async def get_ahead(request):
        from . import pages  # it imports this module

        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return missing(request.path_params["wiki"])
        return JSONResponse(await run_in_threadpool(pages.ahead_now, wiki))

    async def delete_queued(request):
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return missing(request.path_params["wiki"])
        try:
            removed = await run_in_threadpool(queue_remove, wiki, request.path_params["key"])
            return JSONResponse(await run_in_threadpool(queue, wiki) | {"removed": removed})
        except RunsError as exc:
            return fail(exc.status, str(exc))

    base = "/api/wikis/{wiki}/runs"
    return [Route(base, get_overview), Route(base, put_settings, methods=["PUT"]), Route(f"{base}/status", get_status),
            Route(f"{base}/queue", get_queue), Route(f"{base}/queue", post_queue, methods=["POST"]),
            Route(f"{base}/queue/skip", post_skip, methods=["POST"]), Route(f"{base}/ahead", get_ahead),
            Route(f"{base}/queue/{{key:path}}", delete_queued, methods=["DELETE"])]  # keys such as DOI:10.1101/... hold a slash


# ---------------------------------------------------------------------------------------- the command
def about(n: float) -> int:
    """A count as it is said: exact under 20, to the nearest 5 under 100, to the nearest 10 above."""
    step = 1 if n < 20 else 5 if n < 100 else 10
    return int(math.floor(n / step + 0.5) * step)


def _pct(value) -> str:
    return f"{value:g}%"


def describe(o: dict) -> str:
    """`litwik runs show` as text."""
    runs, disc, est, upcoming = o["settings"]["runs"], o["discovery"], o["estimates"], o["next_run"]
    lines = [f"Weekly run of {o['title']} [{o['wiki']}]: a Claude desktop scheduled task, {upcoming['schedule']}"]

    def row(label: str, text: str) -> None:
        lines.append(f"  {label.ljust(13)} {text}")

    at = _when(upcoming["at"])
    row("next run", f"{at:%a %Y-%m-%d %H:%M}" + (" (from the last run's record)" if upcoming["source"] == "run" else "")
        + ("; a run is going on now" if upcoming["running"] else "") + ("; PAUSED: it will do nothing" if runs["paused"] else ""))
    cap = runs["weekly_cap_percent"]
    row("weekly cap", f"{_pct(cap)} of each week's allowance, about {about(cap / est['points_per_paper'])} papers "
        f"at {est['points_per_paper']:g} points a paper ({est['points_basis']})")
    row("ceiling", f"no step starts that would take the week's total use past {_pct(runs['total_ceiling_percent'])}")
    usd = runs["weekly_cost_cap_usd"]
    row("dollar cap", "none" if not usd else f"${usd:,.2f} a week, about {about(usd / est['usd_per_paper'])} papers at "
        f"${est['usd_per_paper']:,.2f} a paper ({est['usd_basis']})")
    wk = o["week"]
    row("this week", f"since {_when(wk['since']):%a %Y-%m-%d %H:%M}: {wk['runs']} run{'s' if wk['runs'] != 1 else ''}, "
        f"{wk['points_used']:g} points and ${wk['cost_usd']:,.2f} used, {wk['papers_ingested']} papers"
        + ("; one is still going" if wk["includes_running"] else "")
        + f"; {wk['points_left']:g} points left under the cap" + (f", ${wk['usd_left']:,.2f} under the dollar cap" if wk["usd_left"] is not None else ""))
    row("discovery", f"every {disc['every_weeks']} week{'s' if disc['every_weeks'] != 1 else ''}; last searched "
        f"{disc['last_run'] or 'never (none recorded)'}; due on a run today: {'yes' if disc['due_today'] else 'no'}; "
        f"next with the run of {disc['next_on']}")
    last = o["latest"]
    if last:
        started = _when(last.get("started"))
        parts = [f"{started:%a %Y-%m-%d %H:%M}" if started else "(no start time)", last["state"]]
        if last.get("allowance_before") is not None and last.get("allowance_after") is not None:
            parts.append(f"weekly use {_pct(last['allowance_before'])} -> {_pct(last['allowance_after'])}")
        if _number(last.get("cost_usd")) is not None:
            parts.append(f"${last['cost_usd']:,.2f}")
        if _number(last.get("papers_ingested")) is not None:
            parts.append(f"{last['papers_ingested']:g} papers")
        if _number(last.get("papers_excluded")):
            parts.append(f"{last['papers_excluded']:g} excluded at full text")
        for key, said in (("pages_created", "new pages"), ("pages_split", "split")):
            if isinstance(last.get(key), list) and last[key]:
                parts.append(f"{said}: {', '.join(map(str, last[key]))}")
        flagged = last.get("flagged")
        if isinstance(flagged, dict) and any(_number(v) for v in flagged.values()):
            parts.append("flagged: " + ", ".join(f"{v:g} {str(k).replace('_', ' ')}" for k, v in flagged.items() if _number(v)))
        elif _number(flagged):
            parts.append(f"flagged: {flagged:g}")
        if last.get("stopped_on"):
            parts.append(f"stopped on: {last['stopped_on']}")
        if last.get("digest"):
            parts.append(f"digest {last['digest']}")
        if last.get("question"):
            asked = last["question"] if isinstance(last["question"], list) else [last["question"]]
            parts.append("it asks: " + " / ".join(map(str, asked)))
        row("last run", "; ".join(parts) + ("; it has not recorded its end for over a day" if last["stale"] else ""))
    else:
        row("last run", f"none recorded ({o['files']['status']})")
    row("runs on file", str(len(o["history"])))
    for problem in o["problems"]:
        row("problem", problem)
    return "\n".join(lines)


def describe_queue(q: dict) -> str:
    """`litwik runs queue list` as text."""
    if not q["items"]:
        lines = [f"The ingest queue is empty ({q['file']})."]
    else:
        lines = [f"The ingest queue, next first ({len(q['items'])}):"]
        for i in q["items"]:
            said = i["state"] + (f" ({i['why']})" if i["why"] else "") + (f", batch {i['batch']}" if i["batch"] else "")
            lines.append(f"  {i['position']:>3}. {i['openalex']}  {said}  {i['title'][:90]}" + (f"  [{i['note']}]" if i["note"] else ""))
    lines += [f"  problem: {p}" for p in q["problems"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik runs", description="The scheduled weekly run: its limits, its ingest queue and what each run did.")
    sub = parser.add_subparsers(dest="command", metavar="{show,record,gate,queue}")
    show_p = sub.add_parser("show", help="the limits, this week's use, whether discovery is due, the last run and the next (the default)")
    show_p.add_argument("--json", action="store_true", help="print everything as JSON")
    record_p = sub.add_parser("record", help="write a run's status (the run's side)")
    record_p.add_argument("file", help="a JSON file holding the run's status object, or - for standard input")
    record_p.add_argument("--final", action="store_true", help="the run has ended: add it to the history")
    gate_p = sub.add_parser("gate", help="whether the caps leave room for more work this week, and for how many papers (exit 3: no)")
    gate_p.add_argument("--allowance-now", type=float, help="the week's total use in percent now, as get_usage shows it")
    gate_p.add_argument("--weekly", action="store_true", help="for the scheduled run: refused while it is paused, or while litwik reads papers into the wiki")
    gate_p.add_argument("--json", action="store_true", help="print it as JSON")
    queue_p = sub.add_parser("queue", help="papers to ingest first: add, remove, list")
    queue_sub = queue_p.add_subparsers(dest="action", required=True, metavar="{add,remove,list}")
    add_p = queue_sub.add_parser("add", help="queue a paper, by OpenAlex id or DOI")
    add_p.add_argument("id", help="an OpenAlex id (W...) or a DOI")
    add_p.add_argument("--note", default="", help="why it is wanted, for yourself")
    remove_p = queue_sub.add_parser("remove", help="take a paper out of the queue")
    remove_p.add_argument("id", help="its OpenAlex id or DOI")
    list_p = queue_sub.add_parser("list", help="the queue, next first, with what the run did with each paper")
    list_p.add_argument("--json", action="store_true", help="print it as JSON")
    args = parser.parse_args(argv)
    wiki = config.active()
    try:
        if args.command in (None, "show"):
            o = overview(wiki)
            print(json.dumps(o, indent=2, ensure_ascii=False) if getattr(args, "json", False) else describe(o))
            return 0
        if args.command == "gate":
            g = gate(wiki, args.allowance_now, weekly=args.weekly)
            if args.json:
                print(json.dumps(g, indent=2))
            else:
                print(("Room for " + f"{g['papers_max']} papers" if g["ok"] else f"No more work this week: {g['why']}")
                      + f" ({g['points_used']:g} of {g['weekly_cap_percent']:g} points used since {g['since']}; {g['points_left']:g} left)")
            return 0 if g["ok"] else 3
        if args.command == "record":
            try:
                text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
                data = json.loads(text)
            except (OSError, ValueError) as exc:
                raise RunsError(f"the status cannot be read ({exc})")
            print(json.dumps(record(wiki, data, args.final), ensure_ascii=False))
            return 0
        if args.action == "add":
            event = queue_add(wiki, args.id, args.note)
            print(f"queued {event['openalex']}: {event['title'] or event['doi']}")
        elif args.action == "remove":
            event = queue_remove(wiki, args.id)
            print(f"removed {event['openalex']}: {event['title'] or event['doi']}")
        else:
            q = queue(wiki)
            print(json.dumps(q, indent=2, ensure_ascii=False) if args.json else describe_queue(q))
        return 0
    except RunsError as exc:
        print(f"litwik runs: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
