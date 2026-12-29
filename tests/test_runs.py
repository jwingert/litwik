"""Tests for the weekly run's settings and status (runs.py), and for tomlfile keeping every other byte of a file.

Run:  litwik's Python:  python tests/test_runs.py

Everything happens in a temp folder: small wikis with their own wiki.toml and knowledge-base folder, and litwik's
own folder (LITWIK_HOME). No wiki of this machine is read or written. The last part starts the app's service
(service.create_app) on a free port with its start-up work off, so no model is loaded. Exit code 0 when every
check passes.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_runs_test_"))
os.environ.pop("LITWIK_WIKI", None)  # this suite makes its own wikis
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
from litwik import config, runs, tomlfile  # noqa: E402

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


def changed_lines(before: bytes, after: bytes) -> tuple[list[bytes], list[bytes]]:
    """The lines (with their ends) only in `before`, and only in `after`, keeping their order."""
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    return [line for line in old if line not in new], [line for line in new if line not in old]


WIKI_TOML = """# A test wiki's settings. Comments and layout must survive every change.
name = "{name}"
title = "Test wiki {name}"

[kb]                       # derived data
dir = "{kb}"
db = "{name}.sqlite"

[models]
embed = "Qwen/Qwen3-Embedding-0.6B"
rerank = "BAAI/bge-reranker-v2-m3"

[files]                    # topic content, relative to this folder
scope = "config/scope.json"
"""


def make_wiki(name: str, text: str | None = None, newline: str = "\n") -> config.Wiki:
    root = T / "wikis" / name
    root.mkdir(parents=True)
    body = text if text is not None else WIKI_TOML.format(name=name, kb=(T / "kb" / name).as_posix())
    (root / "wiki.toml").write_bytes(body.replace("\n", newline).encode("utf-8"))
    return config.load(root / "wiki.toml")


def local(*args) -> dt.datetime:
    """A local time, as the machine running the test keeps it."""
    return dt.datetime(*args).astimezone()


print("\n== 1. tomlfile changes one line and keeps every other byte")
LF = '# top comment\nname = "x"   # the name\n\n[models]  # models\nembed = "a/b"   # embedding\nrerank = "c/d"\n'
new = tomlfile.set_value(LF, "models", "embed", "e/f")
check(changed_lines(LF.encode(), new.encode()) == ([b'embed = "a/b"   # embedding\n'], [b'embed = "e/f"   # embedding\n']),
      "a changed value keeps its comment, and no other line changes")
CRLF = LF.replace("\n", "\r\n")
new = tomlfile.set_value(CRLF, "models", "embed", "e/f")
check(new == CRLF.replace('"a/b"', '"e/f"') and tomllib.loads(new)["models"]["embed"] == "e/f",
      "a file with Windows line ends keeps them on every line")
new = tomlfile.set_value(CRLF, "models", "device", "cuda")
check(new.count("\r\n") == CRLF.count("\r\n") + 1 and "\n" not in new.replace("\r\n", "") and tomllib.loads(new)["models"]["device"] == "cuda",
      "a line added to such a file ends the same way")
MIXED = 'name = "x"\r\n[models]\nembed = "a/b"\r\nrerank = "c/d"\n'
new = tomlfile.set_value(MIXED, "models", "rerank", "g/h")
check(new == MIXED.replace('"c/d"', '"g/h"'), "in a file whose line ends are mixed, each line keeps its own")
NO_END = 'name = "x"\n[models]\nembed = "a/b"'
new = tomlfile.set_value(NO_END, "", "name", "y")
check(new == 'name = "y"\n[models]\nembed = "a/b"\n', "a last line without a line end gains one, and nothing else changes")
ODD = 'name = "x"  # a comment with a line separator   inside it\n[models]\nembed = "a/b"\n'
try:
    tomllib.loads(ODD)
    new = tomlfile.set_value(ODD, "models", "embed", "e/f")
    check(new == ODD.replace('"a/b"', '"e/f"'), "a comment holding a Unicode line separator is not split in two")
except tomllib.TOMLDecodeError:
    check(True, "(this tomllib refuses a Unicode line separator in a comment; nothing to keep)")
new = tomlfile.set_value(LF, "models", "rerank", None)
check(changed_lines(LF.encode(), new.encode()) == ([b'rerank = "c/d"\n'], []), "removing a key removes its line only")

print("\n== 2. Run settings in wiki.toml: defaults, checks, writing")
w = make_wiki("plain")
original = w.config_path.read_bytes()
got = runs.read(w)
check(got["settings"] == {"runs": {"weekly_cap_percent": 50, "total_ceiling_percent": 90, "weekly_cost_cap_usd": 0, "paused": False,
                                  "queue_requested": 0, "queue_requested_from": ""},
                          "discovery": {"every_weeks": 4, "last_run": ""},
                          "schedule": {"library": True, "library_weeks": 1, "library_day": "sunday", "library_time": "07:00", "pages_weeks": 1,
                                       "pages_day": "sunday", "pages_time": "07:00", "pages_cap_usd": 100}}
      and got["in_file"] == {"runs": [], "discovery": [], "schedule": []} and got["problems"] == [],
      "a wiki.toml without the tables gives the defaults of the contract (50%, 90%, no dollar cap, not paused, every 4 weeks)")
check(runs.save(w, {}) == [] and w.config_path.read_bytes() == original, "saving no change writes nothing")
check(runs.save(w, {"runs": {"weekly_cap_percent": 40}}) == ["runs.weekly_cap_percent"], "a change is saved and named")
after = w.config_path.read_bytes()
text = after.decode("utf-8")
check(after.startswith(original) and "[runs]" in text and "[discovery]" in text and "[schedule]" in text, "the three tables are added at the end; the lines before are byte for byte the same")
check("weekly_cap_percent = 40      # share of each week's plan allowance" in text and 'last_run = ""                # written by the run' in text
      and "# how often the weekly run also searches for new sources" in text, "every key is written with its comment, the changed one with its new value")
check(runs.read(w)["settings"]["runs"]["weekly_cap_percent"] == 40 and runs.read(w)["in_file"]["runs"] == list(runs.SPEC["runs"]),
      "the file reads back with the new value, and every key is now in the file")
loaded = config.load(w.config_path)
check((loaded.name, loaded.title, loaded.embed_model, loaded.kb_dir) == (w.name, w.title, w.embed_model, w.kb_dir), "the wiki's other settings read as before")

before = w.config_path.read_bytes()
runs.save(w, {"runs": {"paused": True, "weekly_cost_cap_usd": 250.5, "total_ceiling_percent": 85.0}, "discovery": {"every_weeks": 2}})
old, added = changed_lines(before, w.config_path.read_bytes())
check(len(old) == 4 and len(added) == 4 and all(b"#" in line for line in added), "four values changed: four lines, each keeping its comment")
check(b"paused = true" in b"".join(added) and b"weekly_cost_cap_usd = 250.5" in b"".join(added)
      and b"total_ceiling_percent = 85 " in b"".join(added) and b"every_weeks = 2 " in b"".join(added),
      "true is written as true, dollars keep their cents, 85.0 is written as 85")
check(all(line.index(b"#") == runs.COMMENT_AT for line in added), "the comments stay in the column the table was written with, whatever the value's length")
new = tomlfile.set_value('a = 1   # note\nb = 2\n', "", "a", 1000, keep_column=True)
check(new == 'a = 1000 # note\nb = 2\n' and tomlfile.set_value('a = 1   # note\n', "", "a", 22) == 'a = 22   # note\n',
      "a value too long for the column gets one space before its comment; without keep_column the gap is kept as it was")
before = w.config_path.read_bytes()
runs.save(w, {"runs": {"paused": True}})
check(w.config_path.read_bytes() == before, "saving a value the file already holds leaves the file as it was")

before = w.config_path.read_bytes()
REFUSED = [
    ("not a dict", lambda: runs.save(w, ["runs"]), "send the changes"),
    ("an unknown table", lambda: runs.save(w, {"kb": {"dir": "/elsewhere"}}), "not a table of run settings"),
    ("an unknown key", lambda: runs.save(w, {"runs": {"weekly_cap": 30}}), "no setting 'weekly_cap'"),
    ("the run's own key", lambda: runs.save(w, {"discovery": {"last_run": "2026-11-29"}}), "written by the run"),
    ("a table given as a value", lambda: runs.save(w, {"runs": 5}), "given as {key: value}"),
    ("a percentage over 100", lambda: runs.save(w, {"runs": {"weekly_cap_percent": 101}}), "a percentage from 0 to 100"),
    ("a negative percentage", lambda: runs.save(w, {"runs": {"total_ceiling_percent": -1}}), "a percentage from 0 to 100"),
    ("a percentage as text", lambda: runs.save(w, {"runs": {"weekly_cap_percent": "50"}}), "not \"50\""),
    ("a percentage as true", lambda: runs.save(w, {"runs": {"weekly_cap_percent": True}}), "a percentage"),
    ("no value", lambda: runs.save(w, {"runs": {"weekly_cap_percent": None}}), "a percentage"),
    ("not a number", lambda: runs.save(w, {"runs": {"weekly_cap_percent": float("nan")}}), "a percentage"),
    ("a negative dollar cap", lambda: runs.save(w, {"runs": {"weekly_cost_cap_usd": -5}}), "dollars from 0"),
    ("an absurd dollar cap", lambda: runs.save(w, {"runs": {"weekly_cost_cap_usd": 100_001}}), "dollars from 0 to 100,000"),
    ("paused as text", lambda: runs.save(w, {"runs": {"paused": "yes"}}), "true or false"),
    ("paused as 1", lambda: runs.save(w, {"runs": {"paused": 1}}), "true or false"),
    ("zero weeks", lambda: runs.save(w, {"discovery": {"every_weeks": 0}}), "a whole number of weeks from 1 to 52"),
    ("part of a week", lambda: runs.save(w, {"discovery": {"every_weeks": 1.5}}), "a whole number of weeks"),
    ("over a year", lambda: runs.save(w, {"discovery": {"every_weeks": 53}}), "from 1 to 52"),
    ("weeks as text", lambda: runs.save(w, {"discovery": {"every_weeks": "4"}}), "a whole number of weeks"),
    ("a good value beside a bad one", lambda: runs.save(w, {"runs": {"weekly_cap_percent": 30, "paused": "no"}}), "true or false"),
]
for what, work, expect in REFUSED:
    message = raises(work)
    check(expect in message and w.config_path.read_bytes() == before, f"refused, nothing written: {what} ({message})")
check(runs.save(w, {"discovery": {"every_weeks": 4.0}}) == ["discovery.every_weeks"] and runs.read(w)["settings"]["discovery"]["every_weeks"] == 4,
      "4.0 weeks is taken as 4")

hand = make_wiki("hand", WIKI_TOML.format(name="hand", kb=(T / "kb" / "hand").as_posix())
                 + '\n[runs]\nweekly_cap_percent = 150   # typed by hand\npaused = "no"\nnotes = "the run may keep its own keys"\n'
                 + '\n[discovery]\nevery_weeks = 0\nlast_run = 2026-11-29\n')
got = runs.read(hand)
check(got["settings"]["runs"]["weekly_cap_percent"] == 50 and got["settings"]["runs"]["paused"] is False and got["settings"]["discovery"]["every_weeks"] == 4
      and len(got["problems"]) == 3 and all("applies until it is fixed" in p for p in got["problems"]),
      "values the run cannot use are reported, and their defaults shown")
check(got["other_keys"] == {"runs": ["notes"], "discovery": [], "schedule": []} and got["settings"]["discovery"]["last_run"] == "2026-11-29",
      "keys the run keeps for itself are listed and left alone; a date written without quotes is read")
before = hand.config_path.read_bytes()
runs.save(hand, {"runs": {"weekly_cap_percent": 45}})
old, added = changed_lines(before, hand.config_path.read_bytes())
check(old == [b"weekly_cap_percent = 150   # typed by hand\n"] and added == [b"weekly_cap_percent = 45    # typed by hand\n", *runs.block("schedule").encode().splitlines(keepends=True)],
      "fixing one of them changes its line only, its comment staying in its column; the others stay as typed, and the table it lacks is added")

crlf = make_wiki("crlf", newline="\r\n")
runs.save(crlf, {"discovery": {"every_weeks": 3}})
data = crlf.config_path.read_bytes()
check(data.count(b"\r\n") == data.count(b"\n") and tomllib.loads(data.decode())["discovery"]["every_weeks"] == 3,
      "a wiki.toml with Windows line ends keeps them, in the tables added too")
noend = make_wiki("noend", WIKI_TOML.format(name="noend", kb=(T / "kb" / "noend").as_posix()).rstrip("\n"))
runs.save(noend, {"runs": {"paused": True}})
check(runs.read(noend)["settings"]["runs"]["paused"] is True and "\n\n[runs]" in noend.config_path.read_text(encoding="utf-8"),
      "a wiki.toml without a last line end gets the tables after a blank line")
broken = make_wiki("broken", WIKI_TOML.format(name="broken", kb=(T / "kb" / "broken").as_posix()))
broken.config_path.write_text(broken.config_path.read_text(encoding="utf-8") + "\n[runs\n", encoding="utf-8")
before = broken.config_path.read_bytes()
check("not valid TOML" in raises(lambda: runs.read(broken)) and "not valid TOML" in raises(lambda: runs.save(broken, {"runs": {"paused": True}}))
      and broken.config_path.read_bytes() == before, "a wiki.toml that does not parse is reported, and not written")
dotted = make_wiki("dotted", WIKI_TOML.format(name="dotted", kb=(T / "kb" / "dotted").as_posix()).replace('title = ', 'runs.paused = true\ntitle = '))
before = dotted.config_path.read_bytes()
check("could not be changed" in raises(lambda: runs.save(dotted, {"runs": {"weekly_cap_percent": 30}})) and dotted.config_path.read_bytes() == before,
      "settings the editor cannot place (a dotted key) are refused, not half-written")

print("\n== 2b. test_queue_requested_setting")
check(runs.check("runs", "queue_requested", 5) == 5, "5 requested papers is a setting the run takes")
check(raises(lambda: runs.check("runs", "queue_requested", 2.5)) == "[runs] queue_requested: a whole number of papers from 0 to 50, not 2.5",
      "part of a paper is refused, with what the setting takes")
check(raises(lambda: runs.check("runs", "queue_requested", 51)) == "[runs] queue_requested: a whole number of papers from 0 to 50, not 51",
      "more than 50 papers is refused")
check(raises(lambda: runs.check("runs", "queue_requested", True)) != "" and runs.check("runs", "queue_requested", 0) == 0
      and runs.check("runs", "queue_requested", 50.0) == 50, "a bool is refused; 0 and 50 are taken (50.0 as 50)")
plain_requested = make_wiki("requested")
check(runs.read(plain_requested)["settings"]["runs"]["queue_requested"] == 0, "a wiki.toml without the key queues no requested papers")

print("\n== 2c. test_queue_requested_from_setting")
check(runs.check("runs", "queue_requested_from", "ac") == "ac" and runs.check("runs", "queue_requested_from", "") == "",
      "a served wiki name, or empty, is a setting the run takes")
check(raises(lambda: runs.check("runs", "queue_requested_from", "a b")).startswith(
          "[runs] queue_requested_from: a served wiki name (letters, digits, . _ -), or empty, not"),
      "a name with a space is refused, with what the setting takes")
check(raises(lambda: runs.check("runs", "queue_requested_from", 5)) != "", "a number is refused")
check(runs.read(plain_requested)["settings"]["runs"]["queue_requested_from"] == "",
      "a wiki.toml without the key queues the requests to every served wiki")

print("\n== 3. The run's status, the history and the estimates")
s = make_wiki("status")
NOW = local(2026, 12, 3, 12, 0)  # a Thursday
empty = runs.status(s, NOW)
check(empty["latest"] is None and empty["history"] == [] and empty["problems"] == [] and empty["files"]["status"].endswith("status.json"),
      "with no run recorded there is no last run, no history and no problem")
folder = runs.folder(s)
folder.mkdir(parents=True)


def run(day: int, papers: int, before: float, after: float, cost: float, **more) -> dict:
    start = local(2026, 11, day, 7, 4)  # the task starts at 07:00 and Claude desktop adds a few minutes
    return {"started": start.isoformat(), "ended": (start + dt.timedelta(hours=3)).isoformat(), "state": "done", "allowance_before": before,
            "allowance_after": after, "cost_usd": cost, "papers_ingested": papers, "discovery_ran": False, "stopped_on": "",
            "digest": f"discovery/digest-2026-11-{day:02d}.md"} | more


first, second = run(15, 60, 1, 22, 300), run(22, 40, 3, 17, 200, stopped_on="weekly cap 50% reached", state="stopped")
(folder / "history.jsonl").write_text("\n".join([json.dumps(first), "{not json", "[1, 2]", json.dumps(second), ""]), encoding="utf-8")
going = {"started": local(2026, 12, 3, 6, 0).isoformat(), "ended": "", "state": "running", "allowance_before": 2, "allowance_after": 9}
(folder / "status.json").write_text(json.dumps(going), encoding="utf-8")
got = runs.status(s, NOW)
check([r["started"] for r in got["history"]] == [going["started"], second["started"], first["started"]], "the runs are listed newest first, the running one included")
check(got["latest"]["state"] == "running" and got["latest"]["stale"] is False and got["latest"]["points_used"] == 7 and got["latest"]["minutes"] is None,
      "the latest run is the one going on; its points so far are worked out")
check(len(got["problems"]) == 2 and "line 2" in got["problems"][0] and "line 3" in got["problems"][1], "lines of the history that cannot be read are left out and reported")
check(got["history"][1]["points_used"] == 14 and got["history"][1]["minutes"] == 180 and got["history"][1]["stopped_on"] == "weekly cap 50% reached",
      "a finished run shows its points, its minutes and what it stopped on, as written")
check(runs.status(s, local(2026, 12, 4, 12, 0))["latest"]["stale"] is True, "a run still marked running after a day is shown as having stopped without a word")
(folder / "status.json").write_text(json.dumps(second), encoding="utf-8")
check(len(runs.status(s, NOW)["history"]) == 2, "the latest run is not listed twice once it is in the history")
(folder / "status.json").unlink()
check(runs.status(s, NOW)["latest"]["started"] == second["started"], "without status.json, the newest run of the history is the latest")
(folder / "status.json").write_text("[]", encoding="utf-8")
check("holds no run's status" in runs.status(s, NOW)["problems"][0], "a status.json that is not one object is reported")
(folder / "status.json").unlink()

(folder / "status.json").write_text(json.dumps(going), encoding="utf-8")
history = runs.status(s, NOW)["history"]
limits = {"runs": {"weekly_cap_percent": 50, "weekly_cost_cap_usd": 0}}
wk = runs.week(history, limits, local(2026, 11, 25, 12, 0))  # the Wednesday after the run of the 22nd
check(wk["since"] == local(2026, 11, 22, 7, 0).isoformat(timespec="minutes") and wk["runs"] == 1 and wk["points_used"] == 14 and wk["cost_usd"] == 200
      and wk["papers_ingested"] == 40 and wk["points_left"] == 36 and wk["usd_left"] is None and not wk["includes_running"],
      "this week holds the run of Sunday the 22nd only: 14 of its 50 points used, 36 left")
wk = runs.week(history, {"runs": {"weekly_cap_percent": 10, "weekly_cost_cap_usd": 500}}, NOW)
check(wk["since"] == local(2026, 11, 29, 7, 0).isoformat(timespec="minutes") and wk["runs"] == 1 and wk["includes_running"] and wk["points_used"] == 7
      and wk["usd_left"] == 500 and wk["points_left"] == 3, "a run still going counts with what it has recorded; the dollar cap's remainder is given when there is one")
check(runs.week(history, limits, local(2026, 11, 22, 6, 59))["runs"] == 1 and runs.week(history, limits, local(2026, 11, 22, 6, 59))["since"].startswith("2026-11-15"),
      "before Sunday's 07:00 start, the week is still the one before")
est = runs.estimates([])
check(est == {"points_per_paper": 0.35, "points_measured": False, "points_basis": "litwik's starting estimate", "usd_per_paper": 5.0,
              "usd_measured": False, "usd_basis": "litwik's starting estimate", "usd_per_point": 14.29, "usd_per_point_measured": False},
      "with no runs, the starting estimates: 0.35 points and $5 a paper")
est = runs.estimates(runs.status(s, NOW)["history"])
check(est["points_per_paper"] == 0.35 and est["points_measured"] and est["usd_per_paper"] == 5.0 and est["usd_per_point"] == round(500 / 35, 2)
      and est["points_basis"] == "measured: the last 2 runs, 100 papers", "two runs measure the rates: 35 points and $500 for 100 papers")
few = [runs._record(run(15, 6, 1, 20, 900), NOW)]
check(runs.estimates(few)["points_measured"] is False, "six papers are too few to measure by")
check(runs._record({"allowance_before": 40, "allowance_after": 3}, NOW)["points_used"] is None, "use that went down (a reset in between) is not counted")

print("\n== 4. The next run, and when discovery is due")
SUN_7 = runs.scheduled_after(local(2026, 11, 28, 12, 0))
check(SUN_7 == local(2026, 11, 29, 7, 0), "on a Saturday, the next run is the Sunday after, at 07:00")
check(runs.scheduled_after(local(2026, 11, 29, 6, 59)) == local(2026, 11, 29, 7, 0), "early on Sunday it is that morning")
check(runs.scheduled_after(local(2026, 11, 29, 7, 0)) == local(2026, 12, 6, 7, 0), "at 07:00 it is the next Sunday")
check(all(runs.scheduled_after(local(2026, 1, 1, 0, 0) + dt.timedelta(days=d)).astimezone().strftime("%a %H:%M") == "Sun 07:00" for d in range(0, 366, 5)),
      "through a whole year, the summer-time changes included, it is Sunday 07:00 local time")
at, upcoming = runs.next_run(NOW, {"next_run": local(2026, 12, 6, 7, 30).isoformat(), "state": "done", "stale": False}, False)
check(at == local(2026, 12, 6, 7, 30) and upcoming["source"] == "run", "a next start the run recorded (from the scheduled task) is used")
at, upcoming = runs.next_run(NOW, {"next_run": local(2026, 11, 29, 6, 0).isoformat(), "state": "done", "stale": False}, True)
check(at == local(2026, 12, 6, 7, 0) and upcoming["source"] == "schedule" and upcoming["paused"] is True, "one in the past is not; the schedule is")

d = make_wiki("disc")
settings = runs.read(d)["settings"]
plan = runs.discovery(settings, local(2026, 11, 29, 6, 0), dt.date(2026, 11, 26))
check(plan["at_next_run"] and plan["due_today"] and plan["next_on"] == "2026-11-29", "with no search recorded, discovery is due at the next run")
settings["discovery"]["last_run"] = "2026-11-29"
plan = runs.discovery(settings, local(2026, 12, 6, 6, 0), dt.date(2026, 12, 3))
check(plan["next_on"] == "2026-12-27" and not plan["at_next_run"] and not plan["due_today"], "every 4 weeks after a search on 29 Nov: the run of 27 Dec")
settings["discovery"]["last_run"] = "2026-11-30"  # that run started late, on the Monday
check(runs.discovery(settings, local(2026, 12, 6, 6, 0), dt.date(2026, 12, 3))["next_on"] == "2026-12-27",
      "a search that ran a day late does not push the next one back a week")
check(runs.discovery_due(settings, dt.date(2026, 12, 25)) and not runs.discovery_due(settings, dt.date(2026, 12, 24)),
      "it is due three days before the four weeks are up (25 Dec), not four (24 Dec)")
settings["discovery"].update(last_run="2026-11-29", every_weeks=1)
check(runs.discovery(settings, local(2026, 12, 6, 6, 0), dt.date(2026, 12, 3))["at_next_run"], "every week: the next run searches too")
o = runs.overview(d, NOW)
check(o["next_run"]["at"] == local(2026, 12, 6, 7, 0).isoformat(timespec="minutes") and o["discovery"]["at_next_run"] and o["latest"] is None
      and o["spec"] == runs.SPEC and o["problems"] == [] and o["estimates"]["points_per_paper"] == 0.35,
      "the tab's overview: next run, discovery, no run yet, the limits of each setting, the estimates")
check(runs.about(50 / 0.35) == 140 and runs.about(30 / 0.35) == 85 and runs.about(14.3) == 14 and runs.about(145) == 150, "counts are said roughly: 140, 85, 14")

print("\n== 5. Recording a run (the run's side)")
r = make_wiki("record")
begun = {"started": local(2026, 11, 29, 6, 0, 41).isoformat(), "ended": "", "state": "running", "allowance_before": 1, "allowance_after": 1}
out = runs.record(r, begun)
check(json.loads((runs.folder(r) / "status.json").read_text(encoding="utf-8")) == begun and not (runs.folder(r) / "history.jsonl").exists()
      and "history" not in out, "a run that starts writes status.json, and nothing goes into the history yet")
toml_before = r.config_path.read_bytes()
ended = begun | {"ended": local(2026, 11, 29, 9, 12).isoformat(), "state": "done", "allowance_after": 47, "cost_usd": 612.4, "papers_ingested": 128,
                 "discovery_ran": True, "stopped_on": "", "digest": "discovery/digest-2026-11-29.md"}
out = runs.record(r, ended, final=True)
history = (runs.folder(r) / "history.jsonl").read_text(encoding="utf-8").splitlines()
check(len(history) == 1 and json.loads(history[0]) == ended and out["last_run"] == "2026-11-29", "when it ends, its status goes into the history")
text = r.config_path.read_text(encoding="utf-8")
check(runs.read(r)["settings"]["discovery"]["last_run"] == "2026-11-29" and 'last_run = "2026-11-29"' in text and r.config_path.read_bytes().startswith(toml_before),
      "a run that searched sets last_run to its day (the tables are added after the lines already there)")
runs.record(r, ended | {"papers_ingested": 129}, final=True)
history = (runs.folder(r) / "history.jsonl").read_text(encoding="utf-8").splitlines()
check(len(history) == 1 and json.loads(history[0])["papers_ingested"] == 129, "recording the same run again replaces its line")
(runs.folder(r) / "history.jsonl").write_text(history[0] + "\n{a line from elsewhere\n", encoding="utf-8")
runs.record(r, ended | {"started": local(2026, 12, 6, 6, 0).isoformat(), "discovery_ran": False, "question": "Split the arousal page?",
                        "papers_excluded": 3, "pages_created": ["sleep-spindles"], "pages_split": ["auditory-cortex-arousal"],
                        "flagged": {"claims": 12, "general_findings": 3}}, final=True)
history = (runs.folder(r) / "history.jsonl").read_text(encoding="utf-8").splitlines()
check(len(history) == 3 and history[1] == "{a line from elsewhere" and runs.read(r)["settings"]["discovery"]["last_run"] == "2026-11-29",
      "a later run is added, an unreadable line is kept, and a run that did not search leaves last_run alone")
for what, data, final, expect in [
    ("not an object", [1], False, "one JSON object"),
    ("no start", {"state": "done"}, False, "needs 'started'"),
    ("a state not known", {"started": begun["started"], "state": "finished"}, False, "'state' is one of"),
    ("a final status still running", begun, True, "how the run ended"),
    ("an end that is not a time", begun | {"ended": "soon"}, False, "'ended' is a time"),
    ("weekly use over 100", begun | {"allowance_after": 150}, False, "'allowance_after' is a number from 0 to 100"),
    ("a negative cost", begun | {"cost_usd": -1}, False, "'cost_usd' is a number from 0 up"),
    ("discovery_ran as text", begun | {"discovery_ran": "yes"}, False, "true or false"),
    ("a question that is not text", begun | {"question": {"split": True}}, False, "a text, or a list of texts"),
    ("a negative count of exclusions", begun | {"papers_excluded": -2}, False, "'papers_excluded' is a number from 0 up"),
    ("pages given as one text", begun | {"pages_created": "sleep-spindles"}, False, "'pages_created' is a list of page names"),
    ("flagged counts that are not numbers", begun | {"flagged": {"claims": "12"}}, False, "'flagged' is a count, or counts by kind"),
]:
    before = (runs.folder(r) / "status.json").read_bytes()
    check(expect in raises(lambda: runs.record(r, data, final)) and (runs.folder(r) / "status.json").read_bytes() == before, f"refused: {what}")

env = os.environ | {"LITWIK_WIKI": str(r.config_path), "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
shown = subprocess.run([sys.executable, "-m", "litwik.runs", "show", "--json"], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
o = json.loads(shown.stdout) if shown.returncode == 0 else {}
check(o.get("settings", {}).get("discovery", {}).get("last_run") == "2026-11-29" and len(o.get("history", [])) == 2,
      f"`litwik runs show --json` gives the settings and the history (exit {shown.returncode}{': ' + shown.stderr[-300:] if shown.returncode else ''})")
shown = subprocess.run([sys.executable, "-m", "litwik.runs"], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
check(shown.returncode == 0 and "weekly cap" in shown.stdout and "about 140 papers" in shown.stdout and "last run" in shown.stdout and "problem" in shown.stdout
      and "it asks: Split the arousal page?" in shown.stdout and "this week" in shown.stdout and "3 excluded at full text" in shown.stdout
      and "new pages: sleep-spindles" in shown.stdout and "split: auditory-cortex-arousal" in shown.stdout and "flagged: 12 claims, 3 general findings" in shown.stdout,
      "`litwik runs` says the same in words: the run's question, exclusions, pages, flagged items, the week's use, the unreadable history line")
status_file = T / "status-in.json"
status_file.write_text(json.dumps(begun | {"started": local(2026, 12, 13, 6, 0).isoformat()}), encoding="utf-8")
done = subprocess.run([sys.executable, "-m", "litwik.runs", "record", str(status_file)], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
check(done.returncode == 0 and json.loads((runs.folder(r) / "status.json").read_text(encoding="utf-8"))["started"] == local(2026, 12, 13, 6, 0).isoformat(),
      "`litwik runs record FILE` writes the status")
status_file.write_text(json.dumps({"state": "done"}), encoding="utf-8")
done = subprocess.run([sys.executable, "-m", "litwik.runs", "record", str(status_file), "--final"], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
check(done.returncode == 1 and "needs 'started'" in done.stderr, "and refuses a status it cannot use, with the reason")

print("\n== 5b. The gate: no batch past the week's cap")
g = make_wiki("gate")
WED = local(2026, 11, 25, 12, 0)  # the Wednesday after the run of Sunday the 22nd
runs.record(g, run(22, 50, 10, 30, 250), final=True)
open_ = runs.gate(g, now=WED)
check(open_["ok"] and open_["points_used"] == 20 and open_["points_left"] == 30 and open_["points_per_paper"] == 0.4 and open_["papers_max"] == 75,
      "with 20 of 50 points used this week, the gate is open for what is left: 30 points, 75 papers at the measured 0.4 a paper")
going = {"started": local(2026, 11, 25, 7, 0).isoformat(), "ended": "", "state": "running", "allowance_before": 30,
         "steps": [{"step": "read-scope", "state": "done", "allowance_after": 45}, {"step": "ingest", "state": "done", "allowance_after": 60}]}
runs.record(g, going)
shut = runs.gate(g, now=WED)
check(not shut["ok"] and shut["points_used"] == 50 and "used 50 points" in shut["why"] and "cap is 50" in shut["why"] and shut["papers_max"] == 0,
      "a run still going counts with what its latest step recorded: 20 + 30 points is the cap, so no more work this week")
now_given = runs.gate(g, allowance_now=55, now=WED)
check(now_given["ok"] and now_given["points_used"] == 45 and now_given["points_left"] == 5 and now_given["papers_max"] == 12,
      "given the week's total use now (55%), the running run counts from its start (30%): 45 points used, 5 left, 12 papers")
check(not runs.gate(g, allowance_now=91, now=WED)["ok"] and "ceiling" in runs.gate(g, allowance_now=91, now=WED)["why"],
      "the week's total use counts against the ceiling (90%): refused at 91%")
check("percent from 0 to 100" in raises(lambda: runs.gate(g, allowance_now=140, now=WED)), "a total use that is not a percent is refused")
runs.record(g, going | {"state": "done", "ended": local(2026, 11, 25, 9, 0).isoformat(), "allowance_after": 31, "papers_ingested": 2}, final=True)
near = runs.gate(g, allowance_now=88, now=WED)
check(near["ok"] and near["points_used"] == 21 and near["points_left"] == 2 and near["papers_max"] == 4,
      "with 21 of 50 points used but the week's total at 88%, only the 2 points below the ceiling are left: 4 papers at the measured 0.4 a paper")
runs.save(g, {"runs": {"weekly_cost_cap_usd": 200}})
check(not runs.gate(g, now=WED)["ok"] and "$250.00" in runs.gate(g, now=WED)["why"] and "$200.00" in runs.gate(g, now=WED)["why"],
      "the weekly dollar cap holds too: $250 of list-price work this week against a cap of $200")
runs.save(g, {"runs": {"weekly_cost_cap_usd": 0, "paused": True}})
check(not runs.gate(g, now=WED, weekly=True)["ok"] and "paused" in runs.gate(g, now=WED, weekly=True)["why"] and runs.gate(g, now=WED)["ok"],
      "a paused schedule takes on no work in the scheduled run, and does not hold back a batch asked for by hand")
runs.save(g, {"runs": {"paused": False, "weekly_cost_cap_usd": 300}})
runs.record(g, {"started": local(2026, 11, 25, 10, 0).isoformat(), "ended": "", "state": "running",
                "steps": [{"step": "read-scope", "state": "done", "cost_usd": 40}, {"step": "ingest", "state": "done", "cost_usd": 20}]})
paid = runs.gate(g, now=WED)
check(not paid["ok"] and "$310.00" in paid["why"] and "$300.00" in paid["why"],
      "a run still going counts what its steps cost against the dollar cap: $250 + $40 + $20 against $300")
runs.save(g, {"runs": {"weekly_cost_cap_usd": 0, "weekly_cap_percent": 21}})
env = os.environ | {"LITWIK_WIKI": str(g.config_path), "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
# The two commands run as of the test's Wednesday, so that the week they count is the test's own: on the real clock
# this check failed from the weekly reset of Sunday 2026-11-29 on, when the made-up runs fell into last week.
PIN = "import datetime as dt, sys; import litwik.runs as r; when = dt.datetime.fromisoformat(sys.argv.pop(1)); r._now = lambda: when; "
def test_gate_while_litwik_reads() -> None:
    r = make_wiki("reads")
    own = {"started": (WED - dt.timedelta(hours=1)).isoformat(), "state": "running", "by": "litwik"}
    before = runs.gate(r, now=WED)
    runs.record(r, own)
    held = runs.gate(r, now=WED, weekly=True)
    check(held["ok"] is False and held["why"] == "litwik is reading papers into this wiki", f"while litwik reads papers the scheduled run is refused ({held['why']})")
    check(runs.gate(r, now=WED) == before and before["ok"], "and work asked for by hand is not")
    check(runs.gate(r, now=WED + dt.timedelta(hours=24), weekly=True)["ok"], "a run still marked running after more than 24 hours holds nothing back")
    runs.record(r, own | {"state": "done", "ended": WED.isoformat()}, final=True)
    check(runs.gate(r, now=WED, weekly=True)["ok"], "nor one that has ended")
    runs.record(r, {"started": WED.isoformat(), "state": "running"})
    check(runs.gate(r, now=WED, weekly=True)["ok"], "nor the scheduled run's own status")


test_gate_while_litwik_reads()
said = subprocess.run([sys.executable, "-c", PIN + "sys.exit(r.main(sys.argv[1:]))", WED.isoformat(), "gate", "--json"],
                      env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
picked = subprocess.run([sys.executable, "-c", PIN + "import litwik.batch as b; sys.exit(b.main())", WED.isoformat(), "select", "99", "--n", "10"],
                        env=env, capture_output=True, text=True, encoding="utf-8", timeout=300)
check(said.returncode == 3 and json.loads(said.stdout)["ok"] is False and picked.returncode == 3 and "No batch:" in picked.stdout
      and not (g.kb_dir / "ingest" / "99").exists(),
      "`litwik runs gate` says no (exit 3) once the cap is used, and `litwik batch select` then hands out no batch")
runs.save(g, {"runs": {"weekly_cap_percent": 50}})
many = T / "lean-args.json"
many.write_text(json.dumps({"papers": [{"citekey": f"p-{i}"} for i in range(99)]}), encoding="utf-8")
asked = {flags: subprocess.run([sys.executable, "-m", "litwik.flows", "run", "lean-ingest", str(many), *flags.split()], env=env, capture_output=True,
                               text=True, encoding="utf-8", timeout=300)
         for flags in ("--weekly", "--weekly --allowance-now 95", "--weekly --allowance-now 140")}  # each refused before any agent
weekly_select = subprocess.run([sys.executable, "-m", "litwik.batch", "select", "99", "--n", "10", "--weekly"], env=env, capture_output=True, text=True,
                               encoding="utf-8", timeout=300)
check(asked["--weekly"].returncode == 2 and "needs --allowance-now" in asked["--weekly"].stderr and weekly_select.returncode == 2
      and "needs --allowance-now" in weekly_select.stdout,
      "a step of the scheduled run gives the week's total use: without it, flows run --weekly and batch select --weekly refuse (exit 2)")
check(asked["--weekly --allowance-now 95"].returncode == 3 and "ceiling" in asked["--weekly --allowance-now 95"].stderr
      and asked["--weekly --allowance-now 140"].returncode == 2 and "Traceback" not in asked["--weekly --allowance-now 140"].stderr,
      "flows run --weekly is refused at the ceiling, and says what is wrong with a number that is not a percent")
runs.save(g, {"runs": {"paused": True}})
held = subprocess.run([sys.executable, "-m", "litwik.runs", "gate", "--weekly"], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
free = subprocess.run([sys.executable, "-m", "litwik.runs", "gate"], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
check(held.returncode == 3 and "paused" in held.stdout and free.returncode == 0,
      "`litwik runs gate --weekly` says no while the scheduled run is paused; without --weekly the pause is not its business")
runs.save(g, {"runs": {"paused": False}})

print("\n== 6. The routes, in the app's own service")
for name in ("LITWIK_WIKI",):
    os.environ.pop(name, None)
served = make_wiki("served")
from litwik import service, servicetoken  # noqa: E402

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    PORT = sock.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"
import uvicorn  # noqa: E402

app = service.create_app({"served": served}, PORT)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning", lifespan="off"))
threading.Thread(target=server.run, daemon=True).start()


def call(path: str, body=None, method: str | None = None, headers: dict | None = None, raw: bytes | None = None):
    data = raw if raw is not None else None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()} | (headers or {}))
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            code, body = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        code, body = exc.code, exc.read()
    try:
        return code, json.loads(body or b"{}")
    except ValueError:
        return code, {"error": body.decode("utf-8", "replace")}


deadline = time.time() + 60
while time.time() < deadline:
    try:
        call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)

code, o = call("/api/wikis/served/runs")
check(code == 200 and o["settings"]["runs"]["weekly_cap_percent"] == 50 and o["spec"]["runs"]["weekly_cap_percent"]["max"] == 100
      and o["next_run"]["schedule"] == runs.SCHEDULE_TEXT and o["latest"] is None and o["config"] == str(served.config_path),
      "GET .../runs gives the settings, their limits, the schedule and the runs")
before = served.config_path.read_bytes()
code, o = call("/api/wikis/served/runs", {"runs": {"weekly_cap_percent": 35, "weekly_cost_cap_usd": 400}, "discovery": {"every_weeks": 2}}, "PUT")
check(code == 200 and o["saved"] == ["runs.weekly_cap_percent", "runs.weekly_cost_cap_usd", "discovery.every_weeks"]
      and o["settings"]["runs"]["weekly_cap_percent"] == 35 and o["settings"]["discovery"]["every_weeks"] == 2
      and served.config_path.read_bytes().startswith(before), "PUT saves the changes into wiki.toml and answers with the new state")
before = served.config_path.read_bytes()
for what, body, raw, expect_code, expect in [
    ("a percentage over 100", {"runs": {"total_ceiling_percent": 120}}, None, 400, "a percentage from 0 to 100"),
    ("a key that is not a setting", {"runs": {"budget": 5}}, None, 400, "no setting 'budget'"),
    ("another table of wiki.toml", {"models": {"embed": "x/y"}}, None, 400, "not a table of run settings"),
    ("the run's own key", {"discovery": {"last_run": ""}}, None, 400, "written by the run"),
    ("a body that is not JSON", None, b"weekly_cap_percent=10", 400, "not JSON"),
    ("a body far too large", None, json.dumps({"runs": {"x" * 20_000: 1}}).encode(), 413, "too large"),
]:
    code, answer = call("/api/wikis/served/runs", body, "PUT", raw=raw)
    check(code == expect_code and expect in answer.get("error", "") and served.config_path.read_bytes() == before, f"PUT refuses {what}, and writes nothing")
check(call("/api/wikis/nowhere/runs", {"runs": {"paused": True}}, "PUT")[0] == 404 and call("/api/wikis/nowhere/runs")[0] == 404, "a wiki not served is not found")
check(call("/api/wikis/served/runs", {"runs": {"paused": True}}, "PUT", headers={"Origin": "https://evil.example"})[0] == 403
      and served.config_path.read_bytes() == before, "a page from another site cannot change the settings")
runs.folder(served).mkdir(parents=True, exist_ok=True)
(runs.folder(served) / "status.json").write_text(json.dumps(ended), encoding="utf-8")
code, st = call("/api/wikis/served/runs/status")
check(code == 200 and st["latest"]["papers_ingested"] == 128 and st["latest"]["points_used"] == 46 and len(st["history"]) == 1 and st["next_run"]["at"],
      "GET .../runs/status gives the last run, the history and the next run")
code, o = call("/api/wikis/served/runs")
check(code == 200 and o["latest"]["digest"] == "discovery/digest-2026-11-29.md" and o["estimates"]["points_measured"] is True, "and the tab's overview shows it too")

print("\n== 7. The ingest queue")
from litwik.common import CANDIDATES_DDL  # noqa: E402  (the service made the served wiki the active one)

check("no knowledge base yet" in raises(lambda: runs.queue_add(make_wiki("nokb"), "W1")), "a wiki with no knowledge base has nothing to queue")
served.db_path.parent.mkdir(parents=True, exist_ok=True)
db = sqlite3.connect(served.db_path)
db.executescript(CANDIDATES_DDL)
db.executemany("INSERT INTO candidates (openalex, doi, pmcid, title, year, first_author, oa_pdf, decision, citekey, duplicate_of) VALUES (?,?,?,?,?,?,?,?,?,?)", [
    ("W1", "10.1/ABC", "PMC111", "Kept paper one", 2020, "Smith", None, "include", None, None),
    ("W2", "10.1/abc-pre", None, "Kept paper one (preprint)", 2019, "Smith", None, "include", None, "W1"),
    ("W3", "10.2/x", None, "Out of scope at screening", 2018, "Jones", "https://example.org/x.pdf", "exclude", None, None),
    ("W4", "10.3/y", None, "Already ingested", 2017, "Lee", None, "include", "lee-2017-thing", None),
    ("W5", None, None, "A paper with no DOI", 2021, "Kim", None, "include", None, None),
    ("DOI:10.1101/2025.09.10.675423", "10.1101/2025.09.10.675423", None, "A preprint keyed by its DOI", 2025, "Park", None, "include", None, None),
])
db.commit()
db.close()
(served.root / "wiki" / "sources").mkdir(parents=True, exist_ok=True)
(served.root / "wiki" / "sources" / "lee-2017-thing.md").write_text("---\ntype: source\n---\n", encoding="utf-8")
check(runs.queue(served)["items"] == [] and runs.queue(served)["problems"] == [], "the queue starts empty")
env_served = os.environ | {"LITWIK_WIKI": str(served.config_path), "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
done = subprocess.run([sys.executable, "-m", "litwik.runs", "queue", "add", "W5", "--note", "cite in the introduction"], env=env_served,
                      capture_output=True, text=True, encoding="utf-8", timeout=120)
check(done.returncode == 0 and "queued W5" in done.stdout, f"`litwik runs queue add W5` queues it ({done.stderr[-200:]})")
code, q = call("/api/wikis/served/runs/queue", {"id": "https://doi.org/10.1/ABC"}, "POST")
check(code == 200 and q["added"]["openalex"] == "W1" and q["added"]["title"] == "Kept paper one", "a DOI is found whatever its case and resolver prefix")
code, q = call("/api/wikis/served/runs/queue", {"id": "W3"}, "POST")
check(code == 200, "a paper screened out of scope can still be queued: the full-text reader decides")
code, q = call("/api/wikis/served/runs/queue", {"id": "W2", "note": "the published version"}, "POST")
check(code == 200 and q["added"]["openalex"] == "W1" and [i["openalex"] for i in q["items"]] == ["W5", "W3", "W1"],
      "queuing another record of a work queues the record kept for it, and moves it to the end")
before_q = runs.queue_file(served).read_bytes()
for what, body, expect_code, expect in [
    ("a paper already in the wiki", {"id": "W4"}, 409, "already in the wiki, as lee-2017-thing"),
    ("a paper discovery has not found", {"id": "W999"}, 404, "not among this wiki's candidates"),
    ("something that is no id", {"id": "banana"}, 400, "neither an OpenAlex id"),
    ("an id that is not text", {"id": 5}, 400, 'send {"id"'),
    ("a note that is too long", {"id": "W5", "note": "x" * 501}, 400, "at most 500 characters"),
]:
    code, answer = call("/api/wikis/served/runs/queue", body, "POST")
    check(code == expect_code and expect in answer.get("error", "") and runs.queue_file(served).read_bytes() == before_q, f"refused, nothing written: {what}")
check(call("/api/wikis/served/runs/queue", {"id": "W5"}, "POST", headers={"Origin": "https://evil.example"})[0] == 403
      and runs.queue_file(served).read_bytes() == before_q, "a page from another site cannot queue anything")
runs.queue_state_file(served).write_text(json.dumps({
    "W3": {"state": "excluded", "batch": "4", "when": "2026-11-29", "why": "full text"},
    "W5": {"state": "no-fulltext", "batch": "4", "when": "2026-11-29", "why": "no PMC full text"}}), encoding="utf-8")
code, q = call("/api/wikis/served/runs/queue")
by = {i["openalex"]: i for i in q.get("items", [])}
check(code == 200 and [(i["position"], i["state"]) for i in q["items"]] == [(1, "no-fulltext"), (2, "excluded"), (3, "queued")]
      and by["W3"]["why"] == "full text" and by["W5"]["note"] == "cite in the introduction" and by["W1"]["note"] == "the published version",
      "the list joins the states the run wrote; a paper with none is queued")
check(by["W1"]["links"] == {"doi": "https://doi.org/10.1/ABC", "pmc": "https://pmc.ncbi.nlm.nih.gov/articles/PMC111/"}
      and by["W3"]["links"]["open_access_pdf"] == "https://example.org/x.pdf" and by["W1"]["year"] == 2020 and by["W1"]["first_author"] == "Smith",
      "each paper comes with its links and what the candidates table knows of it")
from litwik import batch  # noqa: E402  (the ingest session's reader of the same file)

check(batch.queue() == ["W5", "W3", "W1"], "the run's own reader (batch.queue) sees the same queue, in the same order")
code, q = call("/api/wikis/served/runs/queue/W1", method="DELETE")
check(code == 200 and q["removed"]["openalex"] == "W1" and [i["openalex"] for i in q["items"]] == ["W5", "W3"] and batch.queue() == ["W5", "W3"],
      "DELETE .../runs/queue/W1 takes it out")
check(call("/api/wikis/served/runs/queue/W1", method="DELETE")[0] == 404, "taking out a paper that is not queued is refused")
key = "DOI:10.1101/2025.09.10.675423"
code, q = call("/api/wikis/served/runs/queue", {"id": key}, "POST")
check(code == 200 and q["added"]["openalex"] == key, "a candidate keyed by its DOI (most records OpenAlex did not give) is queued under that key")
code, q = call(f"/api/wikis/served/runs/queue/{urllib.parse.quote(key, safe='')}", method="DELETE")
check(code == 200 and q["removed"]["openalex"] == key and [i["openalex"] for i in q["items"]] == ["W5", "W3"], "and taken out again, the slash in its key included")
done = subprocess.run([sys.executable, "-m", "litwik.runs", "queue", "remove", "10.2/X"], env=env_served, capture_output=True, text=True, encoding="utf-8", timeout=120)
check(done.returncode == 0 and "removed W3" in done.stdout, "`litwik runs queue remove` takes a DOI too")
runs.queue_add(served, "W1")
check(runs.queue_remove(served, "W2")["openalex"] == "W1", "and the id of another record of the same work")
lines = runs.queue_file(served).read_text(encoding="utf-8").splitlines()
check(len(lines) == 10 and all({"op", "openalex", "doi", "title", "when", "note"} <= set(json.loads(line)) for line in lines),
      "the file is append-only: one event per line, each with op, openalex, doi, title, when and note")
with runs.queue_file(served).open("ab") as f:
    f.write(b'{"op": "add", "openalex": "W1", "when": ""}')  # a last line left without its line end
runs.queue_add(served, "W3")
check(batch.queue() == ["W5", "W1", "W3"] and runs.queue(served)["problems"] == [], "a last line left without its line end is ended before the next event")
done = subprocess.run([sys.executable, "-m", "litwik.runs", "queue", "list", "--json"], env=env_served, capture_output=True, text=True, encoding="utf-8", timeout=120)
listed = json.loads(done.stdout) if done.returncode == 0 else {}
check([i["openalex"] for i in listed.get("items", [])] == ["W5", "W1", "W3"] and listed["items"][0]["state"] == "no-fulltext",
      "`litwik runs queue list --json` gives the same")
done = subprocess.run([sys.executable, "-m", "litwik.runs", "queue", "list"], env=env_served, capture_output=True, text=True, encoding="utf-8", timeout=120)
check(done.returncode == 0 and "1. W5  no-fulltext (no PMC full text), batch 4" in done.stdout, "and says it in words")
done = subprocess.run([sys.executable, "-m", "litwik", "runs", "queue", "list"], env=env_served, capture_output=True, text=True, encoding="utf-8", timeout=120)
check(done.returncode == 0 and "W5" in done.stdout, "`litwik runs ...` works through litwik's own command")


def test_skip_refused() -> None:
    """POST .../runs/queue/skip: what it refuses writes nothing."""
    path, before = "/api/wikis/served/runs/queue/skip", runs.queue_file(served).read_bytes()
    for what, body, expect_code, expect in [("a paper in the wiki", {"id": "W4"}, 409, "already in the wiki, as lee-2017-thing"),
                                            ("an unknown id", {"id": "W999"}, 404, "not among this wiki's candidates"),
                                            ("no id", {}, 400, "OpenAlex id"), ("an empty id", {"id": " "}, 400, "OpenAlex id"),
                                            ("an id that is not text", {"id": 5}, 400, "OpenAlex id"), ("no object", [], 400, "OpenAlex id")]:
        code, answer = call(path, body, "POST")
        check(code == expect_code and expect in answer.get("error", "") and runs.queue_file(served).read_bytes() == before, f"skip refuses {what} ({code}), and writes nothing")
    check("OpenAlex id" in raises(lambda: runs.queue_skip(served, None)), "so does queue_skip itself")
    code, q = call(path, {"id": "W2"}, "POST")
    check(code == 200 and [i["openalex"] for i in q["items"]] == ["W5", "W3"] and (q["skipped"]["op"], q["skipped"]["openalex"]) == ("skip", "W1"),
          "a skip answers with the queue and the event, by the record kept for the work")
    event = json.loads(runs.queue_file(served).read_text(encoding="utf-8").splitlines()[-1])
    check(event == q["skipped"] and set(event) == {"op", "openalex", "doi", "title", "when", "note"}, "one line in queue.jsonl, with the fields of the others")
    check(batch.queue() == ["W5", "W3"], "and the run's reader has it out of the queue too")
    with runs.queue_file(served).open("ab") as f:  # queued before its record was merged into W1
        f.write(b'{"op": "add", "openalex": "W2", "when": ""}\n')
    check(runs.queue_remove(served, "W1")["openalex"] == "W2" and batch.queue() == ["W5", "W3"], "a paper queued under a record merged since is taken out by the id kept")


test_skip_refused()
server.should_exit = True

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED:", m)
sys.exit(1 if failed else 0)
