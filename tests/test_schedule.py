"""Tests for the wiki's own schedule (schedule.py): its settings, the set times, and when a start is due.

Run:  litwik's Python:  python tests/test_schedule.py

Everything happens in a temp folder: small wikis with their own wiki.toml, scope file and an empty database file, and
litwik's own folder (LITWIK_HOME). No wiki of this machine is read or written, and nothing is started. The time is
always given to the functions, never taken from the clock. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import ctypes
import datetime as dt
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_schedule_test_"))
os.environ.pop("LITWIK_WIKI", None)  # this suite makes its own wikis
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
from litwik import config, runs, schedule  # noqa: E402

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
    w = make_wiki("two")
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


for test in (test_first_start_waits, test_missed_start, test_two_weeks, test_day_changed, test_switched_off_owes_nothing, test_search_only_wiki_pages,
             test_schedule_settings, test_clock_change):
    print(f"\n== {test.__name__}")
    test()

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED:", m)
sys.exit(1 if failed else 0)
