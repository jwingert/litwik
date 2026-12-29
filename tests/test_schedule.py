"""Tests for the wiki's own schedule (schedule.py): its settings, the set times, when a start is due, and the scheduler
that `litwik service` runs.

Run:  litwik's Python:  python tests/test_schedule.py

Everything happens in a temp folder: small wikis with their own wiki.toml, scope file and an empty database file, and
litwik's own folder (LITWIK_HOME). No wiki of this machine is read or written. The updates the scheduler starts are real
ones (updates.py) over stand-in steps: a step notes that it was called and ends as the test says, and no process is
started. The time is given to the functions and to the scheduler, never taken from the clock. Exit code 0 when every
check passes.
"""
from __future__ import annotations

import asyncio
import contextlib
import ctypes
import datetime as dt
import io
import itertools
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_schedule_test_"))
os.environ.pop("LITWIK_WIKI", None)  # this suite makes its own wikis
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
from litwik import config, jobs as jobs_mod, pages, runs, schedule, service, servicetoken, updates  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def raises(work) -> str:
    """The message of the RunsError `work` raises, or "" when it raises none."""
    try:
        work()
    except runs.RunsError as exc:
        return str(exc)
    return ""


def local(*args) -> dt.datetime:
    """A local time, as the machine running the test keeps it."""
    return dt.datetime(*args).astimezone()


def make_wiki(name: str, *, searches: bool = True, database: bool = True, pages: bool = True) -> config.Wiki:
    root, kb = T / "wikis" / name, T / "kb" / name
    (root / "config").mkdir(parents=True)
    kb.mkdir(parents=True)
    (root / "wiki.toml").write_text(f"""# A test wiki's settings
name = "{name}"
title = "Test wiki {name}"

[kb]                       # derived data
dir = "{kb.as_posix()}"
db = "{name}.sqlite"

[layers]
wiki = {"true" if pages else "false"}

[files]
scope = "config/scope.json"
""", encoding="utf-8")
    scope = {"topic": "a test", "queries": {"all": "mice AND hearing"} if searches else {}}
    (root / "config" / "scope.json").write_text(json.dumps(scope), encoding="utf-8")
    if database:
        (kb / f"{name}.sqlite").touch()
    return config.load(root / "wiki.toml")


def file_of(wiki: config.Wiki) -> Path:
    return wiki.kb_dir / "schedule.json"


def on_file(wiki: config.Wiki) -> dict:
    return json.loads(file_of(wiki).read_text(encoding="utf-8"))


def write_entry(wiki: config.Wiki, kind: str, slot: dt.datetime, tries: int = 1) -> None:
    held = on_file(wiki) if file_of(wiki).is_file() else {}
    held[kind] = {"slot": slot.isoformat(), "tries": tries, "at": slot.isoformat(), "run": "earlier", "why": "", "cut": False}
    file_of(wiki).write_text(json.dumps(held), encoding="utf-8")


WEDNESDAY = local(2027, 1, 6, 10, 0)


def test_first_start_waits() -> None:
    w = make_wiki("first")
    check(schedule.due(w, "library", WEDNESDAY)[0] is False, "a wiki with no schedule.json owes no start on a Wednesday")
    check(schedule.next_start(w, "library", WEDNESDAY) == local(2027, 1, 10, 7, 0), "its first start is the next Sunday, 07:00")
    held = on_file(w)
    check(set(held) == set(schedule.KINDS) and all(e["slot"] == local(2027, 1, 3, 7, 0).isoformat() and e["tries"] == 0 for e in held.values()),
          "an entry for each kind is written, at the present slot with no tries")
    check(all(set(e) == {"slot", "tries", "at", "run", "why", "cut"} for e in held.values()), "each entry has its six fields")
    check(schedule.due(w, "library", local(2027, 1, 10, 6, 59))[0] is False and schedule.due(w, "library", local(2027, 1, 10, 7, 0))[0] is True,
          "it is due from 07:00 that Sunday, not a minute before")
    write_entry(w, "pages", local(2026, 12, 27, 7, 0))
    data = on_file(w)
    data["library"] = {"slot": "some day", "tries": 1}
    file_of(w).write_text(json.dumps(data), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        got = schedule.entries(w, WEDNESDAY)
    check(got["library"]["slot"] == local(2027, 1, 3, 7, 0).isoformat() and got["library"]["tries"] == 0 and got["pages"] == data["pages"],
          "an entry that cannot be used is made anew, and the other kind's is kept")
    file_of(w).write_text("{half", encoding="utf-8")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        got = schedule.entries(w, WEDNESDAY)
    check(str(file_of(w)) in out.getvalue() and on_file(w) == got and got["pages"]["tries"] == 0, "a file that cannot be read is named in the output and made anew")


def test_missed_start() -> None:
    w = make_wiki("missed")
    write_entry(w, "library", local(2026, 12, 27, 7, 0))
    write_entry(w, "pages", local(2026, 12, 27, 7, 0))
    check(schedule.due(w, "library", WEDNESDAY)[0] is True, "a start missed on Sunday is due on the Wednesday after")
    check(schedule.next_start(w, "library", WEDNESDAY) == WEDNESDAY, "and its next start is now")
    pages = on_file(w)["pages"]
    schedule.mark(w, "library", WEDNESDAY, 1, "run-1", "a reason")
    check(on_file(w) == {"library": {"slot": local(2027, 1, 3, 7, 0).isoformat(), "tries": 1, "at": WEDNESDAY.isoformat(), "run": "run-1",
                                     "why": "a reason", "cut": False}, "pages": pages}, "mark writes the present slot, and keeps the other kind's entry")
    check(schedule.due(w, "library", WEDNESDAY)[0] is False, "once marked it is not due again")
    check(schedule.due(w, "library", local(2027, 1, 10, 7, 0))[0] is True, "the start of the Sunday after comes at its own time")


def test_two_weeks() -> None:
    w = make_wiki("twoweeks")
    runs.save(w, {"schedule": {"library_weeks": 2}})
    check(schedule.next_start(w, "library", WEDNESDAY) == local(2027, 1, 10, 7, 0), "the first start is the next set day, whatever the interval")
    write_entry(w, "library", local(2026, 12, 27, 7, 0), tries=1)
    check(schedule.due(w, "library", local(2027, 1, 3, 8, 0))[0] is False, "every 2 weeks: not due one week after a start")
    check(schedule.next_start(w, "library", local(2027, 1, 3, 8, 0)) == local(2027, 1, 10, 7, 0), "its next start is a week on")
    check(schedule.due(w, "library", local(2027, 1, 10, 8, 0))[0] is True, "and due two weeks after")


def test_day_changed() -> None:
    w = make_wiki("day")
    write_entry(w, "library", local(2026, 12, 27, 7, 0))
    runs.save(w, {"schedule": {"library_day": "monday"}})
    check(schedule.due(w, "library", local(2026, 12, 28, 8, 0))[0] is False, "a day moved from Sunday to Monday gives no second start the day after")
    check(schedule.due(w, "library", local(2027, 1, 4, 8, 0))[0] is True, "the Monday after it is due")


def test_switched_off_owes_nothing() -> None:
    w = make_wiki("off")
    write_entry(w, "library", local(2026, 12, 13, 7, 0))
    write_entry(w, "pages", local(2026, 12, 13, 7, 0))
    runs.save(w, {"schedule": {"library": False}, "runs": {"paused": True}})
    for sunday in (local(2026, 12, 20, 8, 0), local(2026, 12, 27, 8, 0), local(2027, 1, 3, 8, 0)):
        for kind in schedule.KINDS:
            ok, why = schedule.due(w, kind, sunday)
            check(ok is False and why, f"{kind} switched off is not due on {sunday:%d %b}, with a reason ({why})")
    check(schedule.next_start(w, "library", WEDNESDAY) is None and schedule.next_start(w, "pages", WEDNESDAY) is None, "switched off, there is no next start")
    runs.save(w, {"schedule": {"library": True}, "runs": {"paused": False}})
    for kind in schedule.KINDS:
        check(schedule.due(w, kind, WEDNESDAY)[0] is False and schedule.next_start(w, kind, WEDNESDAY) == local(2027, 1, 10, 7, 0),
              f"{kind} switched on again on a Wednesday owes nothing: the next Sunday")


def test_search_only_wiki_pages() -> None:
    w = make_wiki("searchonly", pages=False)
    write_entry(w, "pages", local(2026, 12, 27, 7, 0))
    ok, why = schedule.due(w, "pages", WEDNESDAY)
    check(ok is False and why and schedule.next_start(w, "pages", WEDNESDAY) is None, f"a search-only wiki reads no papers into pages ({why})")
    for name, given in (("nosearches", {"searches": False}), ("nodatabase", {"database": False})):
        w = make_wiki(name, **given)
        write_entry(w, "library", local(2026, 12, 27, 7, 0))
        ok, why = schedule.due(w, "library", WEDNESDAY)
        check(ok is False and why and schedule.next_start(w, "library", WEDNESDAY) is None, f"a library that cannot be updated is not due ({why})")


def test_schedule_settings() -> None:
    w = make_wiki("settings")
    original = w.config_path.read_bytes()
    check(runs.read(w)["settings"]["schedule"] == {"library": True, "library_weeks": 1, "library_day": "sunday", "library_time": "07:00", "pages_weeks": 1,
                                                   "pages_day": "sunday", "pages_time": "07:00", "pages_cap_usd": 100}, "the defaults: both on, Sundays at 07:00, $100")
    for key, value, expect in (("library_day", "Sunday", "monday to sunday"), ("library_day", 6, "monday to sunday"), ("library_time", "7:00", "00:00 to 23:59"),
                               ("library_time", "24:00", "00:00 to 23:59"), ("pages_time", "07:00\n", "00:00 to 23:59"), ("pages_time", 7, "00:00 to 23:59"),
                               ("pages_cap_usd", 0, "dollars from 1 to 100,000")):
        message = raises(lambda: runs.save(w, {"schedule": {key: value}}))
        check(message.startswith(f"[schedule] {key}: ") and expect in message and "for no cap" not in message and w.config_path.read_bytes() == original,
              f"refused, nothing written: {message}")
    check("(0 for no cap)" in raises(lambda: runs.check("runs", "weekly_cost_cap_usd", -1)), "the outside run's dollar cap still says that 0 is no cap")
    runs.save(w, {"schedule": {"library_day": "friday", "pages_time": "23:59", "pages_cap_usd": 250.5}})
    got = runs.read(w)["settings"]["schedule"]
    check((got["library_day"], got["pages_time"], got["pages_cap_usd"]) == ("friday", "23:59", 250.5), "a day, a time and a cap are saved")
    check(w.config_path.read_bytes().startswith(original), "every earlier byte of wiki.toml is unchanged")


def read_zone() -> None:
    """Have this process take its local time from TZ as it is now. Windows has no time.tzset: there Python's local time
    is the C runtime's, whose own _tzset does it. Where neither is there this raises, and the suite fails."""
    if hasattr(time, "tzset"):
        time.tzset()
    else:
        ctypes.CDLL("ucrtbase")._tzset()


def test_clock_change() -> None:
    before = os.environ.get("TZ")
    # The C runtime of Windows knows no zone names. This is Los Angeles in its form: it changes the clocks by the US rules.
    os.environ["TZ"] = "America/Los_Angeles" if hasattr(time, "tzset") else "PST8PDT"
    read_zone()
    try:
        noon = dt.datetime.fromisoformat("2027-03-14T12:00:00-07:00")
        check(schedule.slot(noon, "sunday", "07:00").isoformat() == "2027-03-14T07:00:00-07:00", "on the day the clocks go forward it is 07:00 by the clock")
        check(schedule.slot(noon, "sunday", "02:30").isoformat() == "2027-03-14T03:30:00-07:00", "a time that day skips becomes the hour after it")
        autumn = dt.datetime.fromisoformat("2027-11-07T12:00:00-08:00")
        check(schedule.slot(autumn, "sunday", "01:30").isoformat() == "2027-11-07T01:30:00-07:00", "of a time that comes twice the first counts")
        check(schedule.slot(noon - dt.timedelta(days=1), "sunday", "07:00").isoformat() == "2027-03-07T07:00:00-08:00", "the slot before the change keeps 07:00 too")
    finally:
        os.environ.pop("TZ")
        if before is not None:
            os.environ["TZ"] = before
        read_zone()


# ---------------------------------------------------------------- the scheduler, over stand-in steps
class StandInJobs:
    """What an update asks of jobs.Jobs, with no process: a step ends at once with the exit code in `codes` (0 when it
    has none there), or, when it is in `waits`, once it is let go or stopped."""
    ids = itertools.count(1)

    def __init__(self):
        self.held, self.jobs, self.called = {}, {}, []
        self.ids = StandInJobs.ids  # (a job's id is never used again, as with jobs.Jobs)
        self.codes: dict[str, int] = {}
        self.waits: dict[str, threading.Event] = {}

    def running(self, name: str):
        return next((j for j in self.jobs.values() if j["wiki"] == name and self.get(j["id"])["running"]), None)

    def start(self, name, wiki, step, options=None, confirmed=False, by=""):
        self.called.append((name, step))
        log = wiki.kb_dir / f"{len(self.jobs)}.log"
        log.write_text(f"$ {step}\n{step}: done\n", encoding="utf-8")
        job = {"id": f"{next(self.ids)}", "wiki": name, "step": step, "log_file": str(log), "stopped": False, "by": by, "confirmed": confirmed,
               "ended": None}
        self.jobs[job["id"]] = job
        return self.get(job["id"])

    def get(self, job_id: str) -> dict:
        if job_id not in self.jobs:
            raise jobs_mod.JobError("no such job", 404)
        job = self.jobs[job_id]
        wait = self.waits.get(job["step"])
        if job["ended"] is None and (wait is None or wait.is_set() or job["stopped"]):
            job["ended"] = -15 if job["stopped"] else self.codes.get(job["step"], 0)  # how it ended stays, whatever `codes` says later
        code, running = job["ended"], job["ended"] is None
        return job | {"running": running, "ok": None if running else code == 0, "returncode": code, "log": Path(job["log_file"]).read_text(encoding="utf-8")}

    def stop(self, job_id: str) -> dict:
        self.jobs[job_id]["stopped"] = True
        return self.get(job_id)


class Service:
    """The scheduler, the updates and the steps of one run of the service, with a clock the test sets."""

    def __init__(self, now: dt.datetime, *served: config.Wiki):
        self.now, self.wikis, self.jobs = now, {w.name: w for w in served}, StandInJobs()
        self.updates, self.starts = updates.Updates(self.jobs, poll=0.01), []
        real = self.updates.start

        def start(name, wiki, **options):
            self.starts.append(options)
            return real(name, wiki, **options)

        self.updates.start = start
        self.scheduler = schedule.Scheduler(self.wikis, self.jobs, self.updates, clock=lambda: self.now)

    def look(self, now: dt.datetime | None = None) -> list:
        self.now = now or self.now
        return self.scheduler.look()

    def ended(self) -> None:
        until = time.time() + 30
        while any(self.updates.running(name) for name in self.wikis) and time.time() < until:
            time.sleep(0.01)


SUNDAY = local(2027, 1, 10, 7, 0)


def after(minutes: float) -> dt.datetime:
    return SUNDAY + dt.timedelta(minutes=minutes)


def due_wiki(name: str) -> config.Wiki:
    w = make_wiki(name, pages=False)
    write_entry(w, "library", local(2027, 1, 3, 7, 0))
    return w


def test_starts_due_library() -> None:
    one, two = due_wiki("one"), due_wiki("two")
    s = Service(SUNDAY, one, two)
    hold = s.jobs.waits["query"] = threading.Event()
    check(s.look() == [("one", "library")], "of two wikis that are due the first is started, and only it")
    state = s.updates.state(one)
    check(state["search"] is True and s.starts == [{"resume": False, "search": True}], "its update looks for new papers")
    entry = on_file(one)["library"]
    check((entry["slot"], entry["tries"], entry["run"], entry["why"], entry["cut"]) == (SUNDAY.isoformat(), 1, state["id"], "", False),
          "the entry holds the slot, the first try and the update's id")
    check(s.look() == [] and len(s.starts) == 1, "while it runs nothing else is started")
    hold.set()
    s.ended()
    check(s.look() == [("two", "library")], "when it has ended the second wiki is started")
    s.ended()
    check(s.look() == [] and s.look(after(61)) == [], "both ended well: nothing more is started")
    del s.jobs.waits["query"]
    step = s.jobs.waits["report"] = threading.Event()
    s.jobs.start("two", two, "report")
    check(s.look(after(7 * 24 * 60)) == [], "a step started by hand on one wiki holds back the others too")
    step.set()
    check(s.look() == [("one", "library")], "and once it has ended the start is made")
    s.ended()

    broken, fine = due_wiki("broken"), due_wiki("fine")
    s = Service(SUNDAY, broken, fine)
    broken.config_path.write_text("[half", encoding="utf-8")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        got = s.look()
    check(got == [("fine", "library")] and "broken" in out.getvalue(), "a wiki that cannot be looked at is named in the output, and the next one is started")
    s.ended()

    busy = due_wiki("busy")
    s = Service(SUNDAY, busy)
    before, real = on_file(busy)["library"], s.updates.start

    def refuse(*args, **options):
        raise updates.UpdateError("an update is already running on this wiki", 409)

    s.updates.start = refuse
    check(s.look() == [] and on_file(busy)["library"] == before, "a start refused because the wiki is busy puts the entry back as it was")
    s.updates.start = real
    check(s.look(after(1)) == [("busy", "library")] and on_file(busy)["library"]["tries"] == 1, "and the next look starts it, as the first try")
    s.ended()

    unnoted, other = due_wiki("unnoted"), due_wiki("other")
    s = Service(SUNDAY, unnoted, other)
    hold = s.jobs.waits["query"] = threading.Event()
    real_mark, out = schedule.mark, io.StringIO()

    def no_id(wiki, kind, now, tries, run="", why=""):
        if run:
            raise OSError("the disk is full")
        real_mark(wiki, kind, now, tries, run, why)

    schedule.mark = no_id
    try:
        with contextlib.redirect_stdout(out):
            got = s.look()
    finally:
        schedule.mark = real_mark
    check(got == [("unnoted", "library")] and len(s.starts) == 1, f"a start whose id cannot be noted is still the one start of that look ({got})")
    check("unnoted" in out.getvalue() and "the disk is full" in out.getvalue(), "and the output says that it was not noted")
    hold.set()
    s.ended()


def test_search_despite_every_weeks() -> None:
    w = due_wiki("weeks")
    runs.save(w, {"discovery": {"every_weeks": 4}})
    runs.searched(w, dt.date.today() - dt.timedelta(days=7))
    s = Service(SUNDAY, w)
    check(s.look() == [("weeks", "library")], "a library that is due is started")
    s.ended()
    check(("weeks", "query") in s.jobs.called, "and it searches, though the last search was 7 days ago and [discovery] says every 4 weeks")


def test_retry_rules() -> None:
    w = due_wiki("retry")
    s = Service(SUNDAY, w)
    s.jobs.codes["query"] = 1
    check(s.look() == [("retry", "library")], "the first start")
    s.ended()
    check(s.updates.state(w)["state"] == "failed" and s.look(after(59)) == [], "a failed update is not started again after 59 minutes")
    check(s.look(after(61)) == [("retry", "library")] and s.starts[-1] == {"resume": True, "search": True}, "but after 61, from where it failed")
    s.ended()
    check(s.look(after(61 + 59)) == [] and s.look(after(61 + 60)) == [("retry", "library")], "the third start is an hour after the second")
    s.ended()
    check(on_file(w)["library"]["tries"] == 3 and all(s.look(after(60 * h)) == [] for h in (4, 24, 6 * 24, 7 * 24 - 1)), "after the third there is none in that week")
    check(s.look(after(7 * 24 * 60)) == [("retry", "library")] and on_file(w)["library"]["tries"] == 1 and s.starts[-1]["resume"] is False,
          "the next slot begins again with a first try")
    s.ended()
    runs.save(w, {"schedule": {"library": False}})
    check(s.look(after(7 * 24 * 60 + 61)) == [], "switched off, a failed update is not tried again")

    w = due_wiki("byhand")
    s = Service(SUNDAY, w)
    s.jobs.waits["query"] = threading.Event()
    s.look()
    s.updates.stop("byhand", w)
    check(s.updates.state(w)["state"] == "stopped" and [s.look(after(m)) for m in (61, 122, 24 * 60)] == [[], [], []],
          "an update the person stopped is not started again")


def test_service_stopped() -> None:
    w = due_wiki("shutdown")
    s = Service(SUNDAY, w)
    s.jobs.waits["query"] = threading.Event()
    s.look()
    s.scheduler.stop()
    s.updates.stop_all()
    s.ended()
    entry = on_file(w)["library"]
    check(entry["cut"] is True and entry["tries"] == 1 and s.updates.state(w)["state"] == "stopped", "an update at work when the service stops is marked as cut off")
    again = Service(after(59), w)
    check(again.look() == [], "the service started again leaves it for an hour")
    check(again.look(after(60)) == [("shutdown", "library")] and again.starts == [{"resume": True, "search": True}], "and then goes on with it")
    again.ended()
    check(on_file(w)["library"]["cut"] is False and on_file(w)["library"]["tries"] == 2, "the new start is not cut off")
    again.scheduler.stop()
    check(on_file(w)["library"]["cut"] is False, "an update that has ended is not marked when the service stops")


def test_start_error() -> None:
    w = due_wiki("error")
    s = Service(SUNDAY, w)
    tried = []

    def start(*args, **options):
        tried.append(options)
        raise OSError("the disk is full")

    s.updates.start = start
    check(s.look() == [], "a start that raises starts nothing")
    entry = on_file(w)["library"]
    check(entry["tries"] == 1 and entry["run"] == "" and "the disk is full" in entry["why"], f"it used one try, and the entry says why ({entry['why']})")
    real = runs._now
    runs._now = lambda: after(5)
    try:
        shown = updates.schedule(w)["library"]
    finally:
        runs._now = real
    check(shown == {"on": True, "next": after(60).isoformat(), "why": entry["why"], "outside": ""}, "the page is told the reason, and the next try: an hour after the first")
    check(s.look(after(59)) == [] and len(tried) == 1, "it is not tried again before an hour")
    for minutes in range(60, 7 * 24 * 60, 60):
        s.look(after(minutes))
    check(len(tried) == 3 and on_file(w)["library"]["tries"] == 3, f"at most 3 tries in the week ({len(tried)})")

    w = due_wiki("older")
    s = Service(SUNDAY, w)
    s.updates.start("older", w, search=True)
    s.ended()
    old = s.updates.state(w)
    kept = [x for x in old["steps"] if x["entry"] in ("seed", "query")]
    (updates.folder(w) / "state.json").write_text(json.dumps(old | {"id": "20270105-120000", "state": "failed", "steps": kept, "done": ["seed", "query"]}), encoding="utf-8")
    s.jobs.called.clear()
    s.starts.clear()
    real = s.updates.start
    s.updates.start = start
    s.look()
    s.updates.start = real
    check(s.look(after(60)) == [("older", "library")] and s.starts == [{"resume": False, "search": True}], "after a start error the second try does not go on with that older update")
    s.ended()
    check(("older", "query") in s.jobs.called and s.updates.state(w)["resumed"] == "", "so it searches")


def test_interrupted_goes_on() -> None:
    w = due_wiki("cutoff")
    s = Service(SUNDAY, w)
    s.look()
    s.ended()
    state = s.updates.state(w)
    kept = [x for x in state["steps"] if x["entry"] in ("seed", "query")]
    (updates.folder(w) / "state.json").write_text(json.dumps(state | {"id": "20270110-070000", "state": "running", "steps": kept, "done": ["seed", "query"]}), encoding="utf-8")
    schedule.mark(w, "library", SUNDAY, 1, "20270110-070000")
    again = Service(after(120), w)
    check(again.look() == [("cutoff", "library")] and again.starts == [{"resume": True, "search": True}], "an update cut off with the service goes on")
    again.ended()
    got = again.updates.state(w)
    check(got["state"] == "done" and got["resumed"] == "20270110-070000" and ("cutoff", "query") not in again.jobs.called and ("cutoff", "query") in s.jobs.called,
          "and the steps it had finished are not run again")
    w = due_wiki("crashed")
    schedule.mark(w, "library", SUNDAY, 1)
    s = Service(after(59), w)
    check(s.look() == [] and s.look(after(60)) == [("crashed", "library")], "a service that ended while it was starting one tries again after an hour")
    s.ended()


# ---------------------------------------------------------------- papers into the pages
def pages_wiki(name: str, library: bool = False) -> config.Wiki:
    """A wiki whose pages are due on SUNDAY, and its library too when asked (else it was dealt with at that slot)."""
    w = make_wiki(name)
    write_entry(w, "library", local(2027, 1, 3, 7, 0) if library else SUNDAY)
    write_entry(w, "pages", local(2027, 1, 3, 7, 0))
    return w


def pages_starts(s: Service) -> int:
    return sum(step == "pages" for _, step in s.jobs.called)


def ran(w: config.Wiki, state: str, started: dt.datetime, why: str = "") -> None:
    """The state file `litwik pages run` leaves."""
    path = w.kb_dir / "pages" / "state.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"id": "x", "batch": 1, "state": state, "started": started.isoformat(), "why": why}), encoding="utf-8")


def recorded(w: config.Wiki, started: dt.datetime, **more) -> None:
    path = w.kb_dir / "runs" / "history.jsonl"
    path.parent.mkdir(exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"started": started.isoformat(), "ended": started.isoformat(), "state": "done"} | more) + "\n")


def shown_at(now: dt.datetime, w: config.Wiki, jobs=None) -> dict:
    real = runs._now
    runs._now = lambda: now
    try:
        return updates.schedule(w, jobs=jobs)["pages"]
    finally:
        runs._now = real


def test_library_then_pages() -> None:
    w = pages_wiki("both", library=True)
    s = Service(SUNDAY, w)
    hold, reading = threading.Event(), threading.Event()
    s.jobs.waits |= {"query": hold, "pages": reading}
    check(s.look() == [("both", "library")] and s.look() == [] and pages_starts(s) == 0, "both due: the library is started, and the pages wait while it runs")
    hold.set()
    s.ended()
    check(s.look() == [("both", "pages")], "when it has ended the pages are started")
    job, entry = s.jobs.running("both"), on_file(w)["pages"]
    check(job["step"] == "pages" and job["by"] == "schedule" and job["confirmed"] is True, "as the step of litwik's pages run, by the schedule")
    check((entry["slot"], entry["tries"], entry["run"], entry["why"]) == (SUNDAY.isoformat(), 1, job["id"], ""), "the entry holds the first try and the job's id")
    check(s.look(after(120)) == [] and pages_starts(s) == 1, "while it is at work nothing is started")
    check(shown_at(after(120), w, s.jobs)["next"] == local(2027, 1, 17, 7, 0).isoformat(), "and the page is told the next set day, not a second try")
    reading.set()
    check([s.look(after(m)) for m in (180, 240)] == [[], []], "it ended well: nothing more that week")

    w = pages_wiki("libbusy", library=True)
    s = Service(SUNDAY, w)

    def refuse(*args, **options):
        raise updates.UpdateError("busy", 409)

    s.updates.start = refuse
    check(s.look() == [] and pages_starts(s) == 0, "while the library is due and cannot start, the pages are not started")

    w = pages_wiki("pagesbusy")
    s = Service(SUNDAY, w)
    before, real = on_file(w)["pages"], s.jobs.start

    def busy(*args, **options):
        raise jobs_mod.JobError("a step is already running on this wiki", 409)

    s.jobs.start = busy
    check(s.look() == [] and on_file(w)["pages"] == before, "pages refused because the wiki is busy: the entry is put back")
    s.jobs.start = real
    check(s.look(after(1)) == [("pagesbusy", "pages")] and on_file(w)["pages"]["tries"] == 1, "and the next look starts them, as the first try")


def test_outside_run_first() -> None:
    w = pages_wiki("outside13")
    recorded(w, SUNDAY - dt.timedelta(days=30))
    recorded(w, SUNDAY - dt.timedelta(days=13))
    recorded(w, SUNDAY - dt.timedelta(days=2), by="litwik")
    s = Service(SUNDAY, w)
    entry_day = f"{(SUNDAY - dt.timedelta(days=13)).date()}"
    check(s.look() == [] and pages_starts(s) == 0, "an outside run 13 days ago: no pages are started")
    entry = on_file(w)["pages"]
    check(entry["why"] == f"outside run on {entry_day}" and entry["tries"] == 0 and entry["slot"] == SUNDAY.isoformat(), f"the slot is passed over with its reason ({entry['why']})")
    shown = shown_at(after(1), w)
    check(shown["outside"] == entry_day and shown["why"] == entry["why"], "the page is told the day of the outside run")
    write_entry(w, "library", local(2027, 1, 17, 7, 0))  # its library is dealt with that week
    check(s.look(after(7 * 24 * 60)) == [("outside13", "pages")], "a week later, 20 days after it, they are started")

    w = pages_wiki("outside14")
    recorded(w, SUNDAY - dt.timedelta(days=14))
    check(schedule.outside_run(w, SUNDAY) == "" and Service(SUNDAY, w).look() == [("outside14", "pages")], "an outside run 14 days ago holds nothing back")
    w = pages_wiki("ownrun")
    recorded(w, SUNDAY - dt.timedelta(days=2), by="litwik")
    check(shown_at(SUNDAY, w)["outside"] == "" and Service(SUNDAY, w).look() == [("ownrun", "pages")], "nor does litwik's own run 2 days ago")

    w = pages_wiki("outsidelater")
    s = Service(SUNDAY, w)
    s.jobs.codes["pages"] = 1
    s.look()
    runs.record(w, {"started": after(30).isoformat(), "state": "running"})
    check(s.look(after(61)) == [] and pages_starts(s) == 1 and on_file(w)["pages"]["why"].startswith("outside run on"),
          "an outside run begun after a failed start holds back the second try too")


def test_paused_pages() -> None:
    w, other = pages_wiki("paused", library=True), pages_wiki("paused2", library=True)
    for x in (w, other):
        runs.save(x, {"runs": {"paused": True}})
    s = Service(SUNDAY, w, other)
    hold = s.jobs.waits["query"] = threading.Event()
    check(s.look() == [("paused", "library")], "paused: the library is started")
    for x in (w, other):  # Resume, while the first library update is still at work
        runs.save(x, {"runs": {"paused": False}})
    hold.set()
    s.ended()
    check(s.look(after(3 * 24 * 60)) == [("paused2", "library")], "then the other wiki's library")
    s.ended()
    days = [s.look(after(m)) for m in range(3 * 24 * 60, 7 * 24 * 60, 6 * 60)]
    check(not any(days) and pages_starts(s) == 0, "after Resume on a Wednesday no pages are started before the next Sunday")
    s.jobs.waits["pages"] = threading.Event()
    got = [s.look(after(7 * 24 * 60)), s.ended(), s.look()]
    check(got == [[("paused", "library")], None, [("paused", "pages")]], "that Sunday they are, after the library")


def test_library_switched_on_during_a_run() -> None:
    w, off = due_wiki("working"), due_wiki("offwiki")
    runs.save(off, {"schedule": {"library": False}})
    s = Service(SUNDAY, w, off)
    hold = s.jobs.waits["query"] = threading.Event()
    check(s.look() == [("working", "library")] and s.look(after(60)) == [], "one wiki's update is at work over the set time of a library that is off")
    runs.save(off, {"schedule": {"library": True}})
    hold.set()
    s.ended()
    check(s.look(after(121)) == [] and s.look(after(7 * 24 * 60 - 1)) == [], "switched on before that update ends, the library owes nothing")


def test_pages_retry() -> None:
    w = pages_wiki("pfail")
    s = Service(SUNDAY, w)
    s.jobs.codes["pages"] = 1
    s.look()
    ran(w, "failed", after(0.1))
    check(shown_at(after(30), w, s.jobs)["next"] == after(60).isoformat(), "the page is told of the second try")
    check(s.look(after(59)) == [] and s.look(after(61)) == [("pfail", "pages")] and on_file(w)["pages"]["tries"] == 2, "a failed run is started again after 61 minutes")
    check(s.look(after(121)) == [("pfail", "pages")] and [s.look(after(60 * h)) for h in (4, 24, 100)] == [[], [], []], "up to three starts in the week")

    w = pages_wiki("pnever")
    s = Service(SUNDAY, w)
    s.jobs.codes["pages"] = 1
    s.look()
    check(not (w.kb_dir / "pages" / "state.json").exists() and s.look(after(61)) == [("pnever", "pages")], "a job that failed at once, with no state file, is started again")

    w = pages_wiki("pstop")
    s = Service(SUNDAY, w)
    s.jobs.waits["pages"] = threading.Event()
    s.look()
    s.jobs.stop(on_file(w)["pages"]["run"])
    ran(w, "stopped", after(0.1))
    s.scheduler.stop()
    check([s.look(after(m)) for m in (61, 24 * 60)] == [[], []] and on_file(w)["pages"]["cut"] is False, "one the person stopped is not started again")
    check(Service(after(61), w).look() == [], "nor by the service started again")

    w = pages_wiki("pkilled")  # on Windows Stop ends the run at once: its state file stays `running`
    s = Service(SUNDAY, w)
    s.jobs.waits["pages"] = threading.Event()
    s.look()
    ran(w, "running", after(0.1))
    s.jobs.stop(on_file(w)["pages"]["run"])
    s.look(after(1))
    check(on_file(w)["pages"]["why"] == "stopped" and Service(after(61), w).look() == [], "a stopped run whose state file still says running is not started again after a restart, a crash of the service included")

    w = pages_wiki("pcut")
    s = Service(SUNDAY, w)
    s.jobs.waits["pages"] = threading.Event()
    s.look()
    s.scheduler.stop()
    ran(w, "stopped", after(0.1))
    check(on_file(w)["pages"]["cut"] is True, "a run at work when the service stops is marked as cut off")
    again = Service(after(59), w)
    check(again.look() == [] and again.look(after(61)) == [("pcut", "pages")] and on_file(w)["pages"]["cut"] is False, "the service started again goes on with it, an hour after its start")

    # Ctrl-C in the terminal, or systemd, reaches the run too: it can have recorded its end before the scheduler is stopped
    for name, by_person, why, own, expect in (("psignal", False, "stopped", True, True), ("pperson", True, "stopped", True, False),
                                              ("pcap", False, "$0.10 left this week", True, False), ("plater", False, "stopped", False, False)):
        w = pages_wiki(name)
        s = Service(SUNDAY, w)
        s.look()
        job = s.jobs.jobs[on_file(w)["pages"]["run"]]
        job["stopped"] = by_person
        ran(w, "stopped", after(0.1), why)
        with open(job["log_file"], "a", encoding="utf-8") as f:  # what `litwik pages run` prints at its end
            f.write(pages.describe(pages.state(w) if own else {"state": "done", "started": after(0.1).isoformat()}))
        if not own:  # a later run, by hand, that the person stopped
            ran(w, "stopped", after(30), why)
        s.scheduler.stop()
        said = {"psignal": "ended by the signal that stops the service", "pperson": "stopped by the person", "pcap": "ended at the week's cap",
                "plater": "done, and a later run stopped by the person"}[name]
        check(on_file(w)["pages"]["cut"] is expect and Service(after(61), w).look() == ([(name, "pages")] if expect else []),
              f"a run {said} just before the service stops: {'started again' if expect else 'not started again'}")

    for name, state, began, expect in (("gonerun", "running", 0.1, True), ("gonefail", "failed", 0.1, True), ("gonedone", "done", 0.1, False),
                                       ("goneold", "done", -7 * 24 * 60, True), ("gonestop", "stopped", 0.1, False), ("gonenone", "", 0, True)):
        w = pages_wiki(name)
        Service(SUNDAY, w).look()
        if state:
            ran(w, state, after(began))
        got = Service(after(61), w).look()
        check(got == ([(name, "pages")] if expect else []), f"the service restarted, state file {state or 'missing'}{' of an earlier run' if began < 0 else ''}: "
              f"{'started again' if expect else 'not started again'}")


def test_stop_names_it() -> None:
    from starlette.testclient import TestClient

    servicetoken.ensure()
    w = make_wiki("atwork")
    tools = T / "tools"  # on PYTHONPATH: litwik's tools import nothing from the folder they run in
    tools.mkdir()
    (tools / "waits.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    path, real = os.environ.get("PYTHONPATH"), jobs_mod.STEP["pages"]
    os.environ["PYTHONPATH"] = os.pathsep.join([str(tools), *([path] if path else [])])
    jobs_mod.STEP["pages"] = real | {"module": "waits", "argv": []}
    try:
        with TestClient(service.create_app({"atwork": w}), base_url="http://127.0.0.1:8765", headers={"X-Litwik": "1", **servicetoken.header()}) as client:
            started = client.post("/api/wikis/atwork/jobs", json={"step": "pages", "confirmed": True})
            time.sleep(1)  # a job that could not begin has ended by now
            got = client.post("/api/service/stop", json={})
            job = client.get("/api/wikis/atwork/pipeline").json()["running"]
    finally:
        jobs_mod.STEP["pages"] = real
        os.environ.pop("PYTHONPATH")
        if path is not None:
            os.environ["PYTHONPATH"] = path
    check(started.status_code == 200 and job and job["step"] == "pages", f"a pages job is at work ({started.status_code})")
    check(got.status_code == 409 and any("Read papers into the wiki" in b for b in got.json()["busy"]), f"stopping the service without force is refused and names it ({got.text})")


def scheduler_threads() -> int:
    return sum(t.name == "litwik-schedule" for t in threading.enumerate())


def test_only_the_real_service() -> None:
    from starlette.testclient import TestClient

    w = make_wiki("served")
    with TestClient(service.create_app({"served": w})):
        check(scheduler_threads() == 0, "an app made without asking for it runs no scheduler")
    members = T / "members.toml"
    members.write_text("", encoding="utf-8")
    with TestClient(service.create_app({"served": w}, published="r1", networks=["127.0.0.0/8"], members_file=members, usage_file=T / "usage.sqlite", scheduler=True)):
        check(scheduler_threads() == 0, "nor does a published service")
    with TestClient(service.create_app({"served": w}, scheduler=True)):
        check(scheduler_threads() == 1, "with scheduler=True there is one")
    check(scheduler_threads() == 0, "and it is gone after shutdown")

    async def first_wiki(wanted: bool) -> int:
        first = service.FirstRun(0, scheduler=wanted)
        await first.take_over("served", w)
        n = scheduler_threads()
        await first.close()
        return n

    check([asyncio.run(first_wiki(wanted)) for wanted in (True, False)] == [1, 0] and scheduler_threads() == 0,
          "a first wiki made while the service runs is scheduled too, unless the service was started without")


def test_scheduler_thread() -> None:
    w = due_wiki("ticks")
    s = Service(SUNDAY, w)
    s.scheduler.tick = 0.01
    s.scheduler.start()
    until = time.time() + 30
    while not s.starts and time.time() < until:
        time.sleep(0.01)
    s.ended()
    s.scheduler.stop()
    check(len(s.starts) == 1 and scheduler_threads() == 0, "the thread looks by itself, starts what is due once, and ends when stopped")


for test in (test_first_start_waits, test_missed_start, test_two_weeks, test_day_changed, test_switched_off_owes_nothing, test_search_only_wiki_pages,
             test_schedule_settings, test_clock_change, test_starts_due_library, test_search_despite_every_weeks, test_retry_rules, test_service_stopped,
             test_start_error, test_interrupted_goes_on, test_library_then_pages, test_outside_run_first, test_paused_pages,
             test_library_switched_on_during_a_run, test_pages_retry,
             test_stop_names_it, test_scheduler_thread, test_only_the_real_service):
    print(f"\n== {test.__name__}")
    test()

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED:", m)
sys.exit(1 if failed else 0)
