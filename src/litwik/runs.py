"""The wiki's scheduled weekly run: the limits it keeps to, how often it also looks for new sources, and what it did.

The run is a Claude desktop scheduled task, Sundays at 07:00 local time (Claude desktop starts it a few minutes
late on purpose), after the plan's weekly allowance resets. It works through the backlog, ingests the next batch and, every few weeks, searches for new sources. The
app shows it and sets its limits; it never starts it.

The run reads its limits from two tables of the wiki's wiki.toml, which the app's Build > Weekly run tab writes:

    [runs]
    weekly_cap_percent = 50      # share of each week's plan allowance the wiki's runs may use; past it the run stops and asks the user
    total_ceiling_percent = 90   # a run step is not started if it would take the week's total use past this
    weekly_cost_cap_usd = 0      # optional weekly cap in list-price dollars; 0 = none; whichever limit is reached first applies
    paused = false               # true: the scheduled run does nothing

    [discovery]
    every_weeks = 4              # how often the weekly run also searches for new sources (OpenAlex queries, citation snowballing, screening)
    last_run = ""                # written by the run: the day it last searched (YYYY-MM-DD)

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
scheduled task's next start (nextRunAt in Claude desktop's list of scheduled tasks). Every field is optional to the reader, and fields it does not know are kept.

    litwik runs [show] [--json]         the limits as the run applies them, what the wiki's runs have used this
                                        week (since the last scheduled start) and what the caps leave, points and
                                        dollars a paper, whether discovery is due today, the last run and the next
    litwik runs record FILE [--final]   write status.json from FILE (one run's status object; - for standard
                                        input). --final: the run has ended, so it also goes into history.jsonl and,
                                        when discovery_ran, [discovery] last_run becomes the day the run started.

Discovery is due on a run that starts at least `every_weeks` weeks after the last search, less three days, so that
a run that started late does not push the next search back a week.

Standard library only; `routes` imports Starlette for the service. wiki.toml keeps its comments and every line
that is not changed (tomlfile.py).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import threading
import time
import tomllib
from pathlib import Path

from . import config, tomlfile

TABLES = ("runs", "discovery")
SPEC: dict[str, dict[str, dict]] = {
    "runs": {
        "weekly_cap_percent": {"kind": "percent", "default": 50, "min": 0, "max": 100,
                               "about": "share of each week's plan allowance the wiki's runs may use; past it the run stops and asks the user"},
        "total_ceiling_percent": {"kind": "percent", "default": 90, "min": 0, "max": 100,
                                  "about": "a run step is not started if it would take the week's total use past this"},
        "weekly_cost_cap_usd": {"kind": "usd", "default": 0, "min": 0, "max": 100_000,
                                "about": "optional weekly cap in list-price dollars; 0 = none; whichever limit is reached first applies"},
        "paused": {"kind": "bool", "default": False, "about": "true: the scheduled run does nothing"},
    },
    "discovery": {
        "every_weeks": {"kind": "weeks", "default": 4, "min": 1, "max": 52,
                        "about": "how often the weekly run also searches for new sources (OpenAlex queries, citation snowballing, screening)"},
        "last_run": {"kind": "date", "default": "", "set_by": "run", "about": "written by the run: the day it last searched (YYYY-MM-DD)"},
    },
}
HEADS = {"runs": "the scheduled weekly run (a Claude desktop task); the app sets these under Build > Weekly run",
         "discovery": "new sources, searched for by the weekly run"}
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
    what = {"percent": f"a percentage from {spec['min']} to {spec['max']}",
            "usd": f"dollars from {spec['min']} to {spec['max']:,} (0 for no cap)",
            "weeks": f"a whole number of weeks from {spec['min']} to {spec['max']}"}[kind]
    number = _number(value)
    if number is None or not spec["min"] <= number <= spec["max"] or (kind == "weeks" and number != int(number)):
        raise RunsError(f"[{table}] {key}: {what}, not {shown}")
    return int(number) if kind == "weeks" else _plain(number, 2 if kind == "usd" else 1)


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
    """Write changed run settings into wiki.toml. `changes` is {"runs": {...}, "discovery": {...}} holding only the
    keys that change. Every value is checked before anything is written; a table or a key that is not a run
    setting, or one the run writes itself (last_run), is refused. Returns the keys written, as "table.key"."""
    if not isinstance(changes, dict):
        raise RunsError('send the changes as {"runs": {...}, "discovery": {...}}')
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
    return dict(raw) | {
        "state": state,
        "points_used": round(after - before, 2) if before is not None and after is not None and after >= before else None,
        "minutes": round((ended - started).total_seconds() / 60) if started and ended and ended >= started else None,
        "stale": state == "running" and started is not None and now - started > STALE,
    }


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
    usd = total(lambda r: _number(r.get("cost_usd")))
    limits = settings["runs"]
    return {"since": since.isoformat(timespec="minutes"), "runs": len(these), "points_used": points, "cost_usd": usd,
            "papers_ingested": int(total(lambda r: _number(r.get("papers_ingested")))),
            "includes_running": any(r["state"] == "running" for r in these),
            "points_left": round(max(limits["weekly_cap_percent"] - points, 0), 2),
            "usd_left": round(max(limits["weekly_cost_cap_usd"] - usd, 0), 2) if limits["weekly_cost_cap_usd"] else None}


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
    """Everything the app's Weekly run tab shows: the settings and their limits, the estimates behind the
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
    for key, low, high in (("allowance_before", 0, 100), ("allowance_after", 0, 100), ("cost_usd", 0, math.inf), ("papers_ingested", 0, math.inf)):
        if data.get(key) is not None and (_number(data[key]) is None or not low <= data[key] <= high):
            raise RunsError(f"'{key}' is a number from {low}{f' to {high}' if high != math.inf else ' up'}, not {json.dumps(data[key])}")
    if data.get("discovery_ran") is not None and not isinstance(data["discovery_ran"], bool):
        raise RunsError("'discovery_ran' is true or false")
    question = data.get("question")
    if question is not None and not isinstance(question, str) and not (isinstance(question, list) and all(isinstance(q, str) for q in question)):
        raise RunsError("'question' is a text, or a list of texts, for the user")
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


# ---------------------------------------------------------------------------------------- the service's routes
def routes(wikis: dict[str, config.Wiki]) -> list:
    """GET and PUT /api/wikis/{wiki}/runs (everything the tab shows; PUT takes the changed settings and answers
    the same), GET /api/wikis/{wiki}/runs/status (the runs alone). `wikis` is the service's own dict, so wikis it
    adopts later are served too."""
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

    base = "/api/wikis/{wiki}/runs"
    return [Route(base, get_overview), Route(base, put_settings, methods=["PUT"]), Route(f"{base}/status", get_status)]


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik runs", description="The scheduled weekly run: its limits, its discovery schedule and what it did.")
    parser.add_argument("command", nargs="?", default="show", choices=("show", "record"))
    parser.add_argument("file", nargs="?", help="record: a JSON file holding the run's status object, or - for standard input")
    parser.add_argument("--json", action="store_true", help="show: print everything as JSON")
    parser.add_argument("--final", action="store_true", help="record: the run has ended; add it to the history")
    args = parser.parse_args(argv)
    wiki = config.active()
    try:
        if args.command == "show":
            o = overview(wiki)
            print(json.dumps(o, indent=2, ensure_ascii=False) if args.json else describe(o))
            return 0
        if not args.file:
            parser.error("record needs the file holding the run's status (or - for standard input)")
        try:
            text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
            data = json.loads(text)
        except (OSError, ValueError) as exc:
            raise RunsError(f"the status cannot be read ({exc})")
        print(json.dumps(record(wiki, data, args.final), ensure_ascii=False))
        return 0
    except RunsError as exc:
        print(f"litwik runs: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
