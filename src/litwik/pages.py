"""Read a batch of papers into the wiki's pages, from picking them to the digest, under the week's dollar cap.

  litwik pages run              pick a batch, read it, write its source pages, update the topic pages
  litwik pages status [--json]  the latest run
  litwik pages ahead [--json] [--n 8]   the papers read next, and the topic pages worth starting. It writes nothing and asks
                                nobody: a run may pass some over (NCBI has no text for them) or put works lab members
                                asked for (queue_requested) before them

litwik does here by itself what the README of the workflows describes for an outside session. Each step is one of
litwik's own tools (`batch`, `claims`, `findings`, `topics`), run as its own process, or a workflow of agents
(flows.py). The money is `[schedule] pages_cap_usd` a week, counted from the week's set time (schedule.slot) by what the
wiki's agents have cost since (flows.spent). Agents at work when the cap is reached finish. Papers and topic pages go to
their agents in groups of up to GROUP, each started only while the room left holds it, so that the cap leaves at most one
group unfinished.

The run goes through STAGES in order and writes <kb dir>/pages/state.json before and after each. A run that was cut off,
stopped or failed is gone on with by the next one, from its first stage that is not done. What a batch did not finish is
kept for the next: papers in `waiting`, topic pages in `left_pages`, each given up after TRIES tries. A batch is not
paid for twice: `read` holds the papers its agents were given (true: published) and `pages` the topic pages. A topic page is
replaced only when its review left no problem and `litwik topics check` finds nothing lost; `topics publish` archives the
page before. The end of every run is recorded with `runs.record`, and a finished batch has its digest under discovery/.

Exit codes of `run`: 0 done or stopped, 1 failed or refused.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime as dt
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config, flows, harness, runs, schedule
from .config import Wiki

STAGE_NAMES = {"select": "Choosing papers", "fetch": "Choosing papers", "scope": "Choosing papers", "index": "Choosing papers", "ingest": "Reading",
               "repair": "Writing pages", "link": "Writing pages", "topics": "Writing pages", "wrap": "Checking"}  # as people see them
STAGES = tuple(STAGE_NAMES)
PAPER_USD = PAGE_USD = 4.0  # what a paper and a topic page cost on the AC wiki: about $3.78 and $4
PAGES_A_PAPER = 7  # topic pages one paper is routed to, at most, for the estimate
MOST_PAPERS = 25
PARALLEL = 4
GROUP = 4  # papers, or topic pages, sent to a workflow at a time
TRIES = 2
LINT_LINES = 5  # of lint's problems, in the notes
NO_ROOM = "waits for room under the cap"
MODEL = "claude-sonnet-5-5"  # the workflows' writers and reviewers, recorded with each claim
ROUND = "r2"

Tool = Callable[[list[str]], tuple[int, str]]
Flow = Callable[[str, dict, float], tuple[Any, dict]]


class PagesError(RuntimeError):
    """A run that cannot start or go on. The text says why."""


class Ended(Exception):
    """The run ends here, in a state other than failed."""

    def __init__(self, state: str, why: str):
        super().__init__(why)
        self.state, self.why = state, why


# ------------------------------------------------------------------------------------------------------------ money
def estimate(papers: int, topic_pages: int) -> float:
    """What reading so many papers costs, in dollars, in a wiki with so many topic pages."""
    return PAPER_USD * papers + PAGE_USD * min(topic_pages, PAGES_A_PAPER * papers)


def fit(room: float, topic_pages: int) -> int:
    """How many papers the room, in dollars, is enough for."""
    return max(n for n in range(MOST_PAPERS + 1) if n == 0 or estimate(n, topic_pages) <= room)


def _local(when: dt.datetime) -> dt.datetime:
    """The time as flows.spent takes it: local, without a zone, in whole seconds."""
    return when.astimezone().replace(tzinfo=None, microsecond=0)


def _dollars(usd: float) -> str:
    text = f"{max(usd, 0.0):.2f}"
    return "$" + text.removesuffix(".00")


# ------------------------------------------------------------------------------------------------- the run's own files
def _state_file(wiki: Wiki) -> Path:
    return wiki.kb_dir / "pages" / "state.json"


def _before(wiki: Wiki) -> dict | None:
    """The latest run as its state file has it; None without one. Raises PagesError when the file is there and cannot be
    read: what waits is known only there."""
    path = _state_file(wiki)
    try:
        found = _load(path)
        if not isinstance(found, dict):
            raise ValueError("not one JSON object")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise PagesError(f"{path} cannot be read ({exc}); mend it, or move it away to begin anew") from None
    return found


def state(wiki: Wiki) -> dict | None:
    """The latest run as its state file has it; None when there is none that can be read."""
    try:
        return _before(wiki)
    except PagesError:
        return None


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data: Any) -> None:
    runs._write_bytes(path, (json.dumps(data, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))


@contextlib.contextmanager
def _lock(wiki: Wiki):
    """Held for the whole run; it ends with the process, however that ends."""
    path = wiki.kb_dir / "pages" / "lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise PagesError("already reading papers") from None
        yield


# -------------------------------------------------------------------------------------------- signals, tools and flows
class _Signals:
    """SIGTERM and Ctrl-C, once `main` has taken them: KeyboardInterrupt in the main thread. While a flow is at work its
    task is cancelled instead (an exception raised inside the event loop could end one agent's task only)."""

    def __init__(self):
        self.cancel: Callable[[], Any] | None = None
        self.asked = False
        self.over = False  # the end is being recorded: nothing may break that off

    def take(self) -> None:
        for name in ("SIGTERM", "SIGINT"):
            signal.signal(getattr(signal, name), self._on)

    def _on(self, signum: int, frame: Any) -> None:
        if self.over:
            return
        self.asked = True
        if self.cancel:
            self.cancel()
        else:
            raise KeyboardInterrupt


SIGNALS = _Signals()


def _command(wiki: Wiki, argv: list[str]) -> list[str]:
    return [sys.executable, "-m", "litwik", "--wiki", str(wiki.config_path), *argv]


def _end(process: subprocess.Popen) -> None:
    """End a tool. On POSIX also what it has started itself: the tool leads a process group, and this returns when nobody
    is left in it."""
    if os.name == "nt":
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()
        return
    gone, until = False, time.monotonic() + 10
    try:
        os.killpg(process.pid, signal.SIGTERM)
        while time.monotonic() < until:
            process.poll()  # an ended leader counts as there until it is waited for
            os.killpg(process.pid, 0)
            time.sleep(0.05)
    except ProcessLookupError:
        gone = True
    finally:  # also when a second Stop comes meanwhile
        if not gone:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)


def _tool(wiki: Wiki) -> Tool:
    def tool(argv: list[str]) -> tuple[int, str]:
        print(f"$ litwik {' '.join(argv)}", flush=True)
        process = subprocess.Popen(_command(wiki, argv), cwd=str(wiki.root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, env=os.environ | {"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                   process_group=None if os.name == "nt" else 0)
        said = []
        try:
            for line in io.TextIOWrapper(process.stdout, encoding="utf-8", errors="replace", newline=""):
                said.append(line)
                print(line, end="", flush=True)
            return process.wait(), "".join(said)
        except BaseException:
            _end(process)
            raise
    return tool


def _flow(wiki: Wiki) -> Flow:
    def flow(name: str, args: dict, max_usd: float) -> tuple[Any, dict]:
        warn_at = runs.read(wiki)["settings"]["runs"]["total_ceiling_percent"] / 100

        async def go() -> tuple[Any, dict, Path]:
            task, loop = asyncio.current_task(), asyncio.get_running_loop()
            SIGNALS.cancel = lambda: loop.call_soon_threadsafe(task.cancel)
            try:
                return await flows.run_flow(wiki, name, args, parallel=PARALLEL, warn_at=warn_at, max_usd=max_usd)
            finally:
                SIGNALS.cancel = None

        try:
            result, summary, _ = asyncio.run(go())
        except asyncio.CancelledError:
            raise KeyboardInterrupt from None
        if SIGNALS.asked:  # asked just as the flow ended
            raise KeyboardInterrupt
        return result, summary
    return flow


def _topics(wiki: Wiki):
    """topics.py, which works on the active wiki of this process."""
    from . import topics

    if topics.WIKI.root != wiki.root:
        raise PagesError(f"this process works on {topics.WIKI.root}, not on {wiki.root}")
    return topics


def _last(output: str) -> str:
    return next((line.strip()[:300] for line in reversed(output.splitlines()) if line.strip()), "no output")


def _finished(result: Any, key: str) -> dict[str, dict]:
    """A workflow's results by paper or page, without those it calls incomplete."""
    result = result if isinstance(result, dict) else {}
    left = set(result.get("incomplete") or [])
    return {r[key]: r for r in result.get("results") or [] if isinstance(r, dict) and r.get(key) and r[key] not in left}


# ------------------------------------------------------------------------------------------------------------ the run
class Run:
    def __init__(self, wiki: Wiki, tool: Tool | None, flow: Flow | None):
        self.wiki, self.kb = wiki, wiki.kb_dir
        self.tool, self.flow = tool or _tool(wiki), flow or _flow(wiki)
        self.asks_harness = flow is None
        self.began = runs._now()  # to the microsecond: the history tells runs apart by their start
        self.stage = ""
        self.digest = ""
        self.capped = False  # the latest workflow was held back by the week's cap
        self.started = False  # the latest workflow was started: there was room for it
        before = _before(wiki) or {}
        goes_on = bool(before.get("batch")) and before.get("state") != "done"
        fresh = {"done": [], "keys": [], "notes": [], "read": {}, "pages": {}, "fetch_tries": 0, "first_read": False}
        self.state = {"id": uuid.uuid4().hex[:12], "batch": before["batch"] if goes_on else self._next_batch(),
                      "started": self.began.isoformat(), "ended": "", "state": "running", "stage": "", "why": "",
                      **{k: before.get(k, v) if goes_on else v for k, v in fresh.items()},
                      "waiting": before.get("waiting") or {}, "left_pages": before.get("left_pages") or {},
                      "to_publish": before.get("to_publish") or [], "usd": 0.0}
        self.batch = str(self.state["batch"])
        self.folder = self.kb / "ingest" / self.batch
        self.had = len(self.ingested()), len(self.excluded())  # by earlier runs of this batch: the history adds up all runs

    def _next_batch(self) -> int:
        folder = self.kb / "ingest"
        taken = [int(p.name) for p in folder.iterdir() if p.is_dir() and p.name.isdecimal()] if folder.is_dir() else []
        return max(taken, default=0) + 1

    # -- small things
    def save(self) -> None:
        with contextlib.suppress(OSError):  # only shown here; before anything is spent, `room` asks again and does not pass it over
            self.state["usd"] = flows.spent(self.wiki, _local(self.began))
        _save(_state_file(self.wiki), self.state)

    def note(self, text: str) -> None:
        self.state["notes"].append(text)
        print(f"note: {text}", flush=True)

    def room(self) -> float:
        settings = runs.read(self.wiki)["settings"]["schedule"]
        since = schedule.slot(runs._now(), settings["pages_day"], settings["pages_time"])
        return settings["pages_cap_usd"] - flows.spent(self.wiki, _local(since))

    def call(self, *argv: str, noted: bool = False) -> bool:
        """Run a tool. One that fails ends the run, or is noted."""
        code, out = self.tool(list(argv))
        if code and not noted:
            raise PagesError(_last(out))
        if code:
            self.note(f"{' '.join(argv[:2])}: {_last(out)}")
        return not code

    def agents(self, name: str, args: dict) -> Any:
        """A workflow's result; None when no money was left to start it."""
        room = self.room()
        self.started, self.capped = room > 0, room <= 0
        if not self.started:
            print(f"{name}: not started, the week's cap is reached", flush=True)
            return None
        result, summary = self.flow(name, args, room)
        self.capped = bool(summary.get("capped"))
        if summary.get("paused"):
            raise Ended("stopped", "the plan's limit")
        return result

    def group(self, waiting: list[str], each: float) -> list[str]:
        """The first of what waits that the room left holds, at so many dollars each."""
        return waiting[:min(GROUP, max(int(self.room() // each), 0))]

    def skip_to(self, stage: str) -> None:
        between = STAGES[STAGES.index(self.stage) + 1:STAGES.index(stage)]
        self.state["done"] += [s for s in between if s not in self.state["done"]]

    def ingested(self) -> list[str]:
        """The papers published in this batch, also by a run that was cut off."""
        return [key for key, published in self.state["read"].items() if published]

    def excluded(self) -> list[tuple[str, str]]:
        """The batch's papers that the full text put out of scope, with the reason."""
        if "scope" not in self.state["done"]:
            return []
        return [(key, r.get("reason", "")) for key, r in self.decisions().items() if r["decision"] == "exclude" and key not in self.state["keys"]]

    def decisions(self) -> dict[str, dict]:
        """What the full text decided on the batch's papers, by citekey: those out of scope, and the reviews."""
        path = self.kb / "decisions" / f"fulltext-{self.batch}.jsonl"
        if not path.is_file():
            return {}
        keys = {work: key for key, (work, _) in self.papers().items()}
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return {keys.get(r["openalex"], r["openalex"]): r for r in rows}

    def papers(self) -> dict[str, tuple[str, str]]:
        """The batch's papers: citekey -> (the candidate's OpenAlex id, title)."""
        keys, meta = self.folder / "keys.tsv", self.folder / "meta.json"
        if not keys.is_file() or not meta.is_file():
            return {}
        names = [line.split("\t")[0] for line in keys.read_text(encoding="utf-8").splitlines() if line.strip()]
        return {key: (m.get("openalex_candidate") or "", m.get("title") or "") for key, m in zip(names, _load(meta))}

    # -- the run
    def record(self, final: bool = False) -> None:
        s = self.state
        read, out = (max(len(now) - had, 0) for now, had in zip((self.ingested(), self.excluded()), self.had))
        runs.record(self.wiki, {"started": s["started"], "ended": s["ended"], "state": s["state"], "by": "litwik",
                                "papers_ingested": read, "papers_excluded": out, "cost_usd": s["usd"],
                                "stopped_on": s["why"], "digest": self.digest}, final=final)

    def go(self) -> dict:
        ended, why = "done", ""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)  # the batch's number is taken, however the run ends
            self.save()
            self.record()
            if self.asks_harness:
                harness.harness_for(self.wiki)
            for stage in STAGES:
                if stage in self.state["done"]:
                    continue
                self.stage, self.state["stage"] = stage, STAGE_NAMES[stage]
                print(f"== batch {self.batch}: {stage}", flush=True)
                self.save()
                getattr(self, stage)()
                self.state["done"].append(stage)
                self.save()
        except Ended as exc:
            ended, why = exc.state, exc.why
        except KeyboardInterrupt:
            ended, why = "stopped", "stopped"
        except harness.NotReady as exc:
            ended, why = "failed", str(exc)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - whatever broke, the run's end is recorded with it
            text = str(exc) if isinstance(exc, PagesError) else f"{type(exc).__name__}: {exc}"
            ended, why = "failed", f"{self.stage}: {text}" if self.stage else text
        SIGNALS.over = True
        self.state |= {"state": ended, "why": why, "ended": runs._now().isoformat(timespec="seconds")}
        self.save()
        self.record(final=True)
        return self.state

    # -- the stages
    def select(self) -> None:
        s = self.state
        topics = _topics(self.wiki)
        count = sum(p["type"] in topics.TOPIC_TYPES and bool(p["topic_tags"]) for p in topics.pages().values())
        room = self.room()
        n = fit(room, count)
        if not n:
            raise Ended("stopped", f"{_dollars(room)} left this week")
        picked = []
        if (n := n - len(s["waiting"])) > 0:
            code, out = self.tool(["batch", "select", self.batch, "--n", str(n)])
            if code == 3:
                raise Ended("stopped", _last(out))
            if code:
                raise PagesError(_last(out))
            picked = _load(self.folder / "selected.json")
        if not picked:
            self.without_papers()

    def without_papers(self) -> None:
        """On to what waits from earlier batches, when this one has no paper of its own."""
        if self.state["waiting"]:
            self.skip_to("ingest")
        elif self.state["left_pages"]:
            self.skip_to("topics")
        else:
            raise Ended("done", "nothing to read")

    def fetch(self) -> None:
        if not (self.folder / "keys.tsv").is_file():  # named once: a second `keys` renames the papers already filed in raw/
            self.call("batch", "meta", self.batch)
            self.call("batch", "keys", self.batch)
        code, out = self.tool(["batch", "fetch", self.batch])
        if code == 2:
            raise Ended("stopped", "no room on the drive")
        if code == 1:  # no paper has text
            self.state["fetch_tries"] += 1
            if self.state["fetch_tries"] >= TRIES:
                self.note_unread(set(), False)
                self.without_papers()
                return
        if code:
            raise PagesError(_last(out))

    def scope(self) -> None:
        s = self.state
        again, second, read = (self.folder / f"{name}.json" for name in ("rejudge-args", "rejudge-results", "read-results"))
        again.unlink(missing_ok=True)  # of a run that was cut off here: `drafts` lists the papers still without a verdict
        if not s["first_read"]:  # else a run that was cut off here has it: `drafts` may have written pages from it
            second.unlink(missing_ok=True)  # it belongs to a reading that was not kept
            self.call("batch", "read-args", self.batch)
            _save(read, self.agents("read-scope", _load(self.folder / "read-args.json")) or {"results": []})
            s["first_read"] = True
            self.save()
        asked = _load(self.folder / "read-args.json")
        reading_capped = self.capped
        self.call("batch", "drafts", self.batch, str(read))
        args = _load(again) if again.is_file() else {}
        if args.get("papers"):
            kept = _load(second)["results"] if second.is_file() else []  # what a run that was cut off here was told already
            told = (self.agents("rejudge-scope", args) or {"results": []})["results"]
            _save(second, {"results": list({r["citekey"]: r for r in kept + told}.values())})
            self.call("batch", "drafts", self.batch, str(read))
        s["keys"] = (self.folder / "keys-in.txt").read_text(encoding="utf-8").split()
        self.note_unread({p["citekey"] for p in asked["papers"]}, reading_capped)
        if not (s["keys"] or s["waiting"] or s["left_pages"]):
            self.skip_to("wrap")

    def note_unread(self, asked: set[str], reading_capped: bool) -> None:
        """A note for every paper of the batch that is neither read further nor excluded, with the reason."""
        fetched = self.folder / "fetch.json"
        texts = _load(fetched) if fetched.is_file() else {}
        answered = {r["citekey"] for r in _load(self.folder / "read-results.json")["results"]} if asked else set()
        decided = self.decisions()
        for key in self.papers():
            row = decided.get(key, {})
            if key in self.state["keys"] or row.get("decision") == "exclude":
                continue
            cap = ""
            if key not in asked:
                why = " ".join(texts.get(key, {}).get("note") or [])
                reason = "no text" + (f" ({why})" if why else "")
            elif key not in answered:
                reason, cap = "no reader answered", reading_capped
            elif row:
                reason = row.get("reason", "")
            else:
                reason, cap = "its second reading is open", self.capped
            self.note(f"{key}: not read: {reason}" + (" (the week's cap was reached)" if cap else ""))

    def index(self) -> None:
        self.call("batch", "build", self.batch)
        self.call("calibrate", noted=True)
        code, out = self.tool(["eval", "--md"])
        if code:
            self.note(f"eval --md: {_last(out)}")
        else:
            (self.folder / "eval.md").write_text(out, encoding="utf-8")

    def publish_paper(self, key: str) -> bool:
        """Import and publish one paper. A refusal is noted, and holds back no other paper. A page that `claims publish`
        would refuse is refused before the import, which would leave claims without their page."""
        from . import claims

        if why := claims.page_problems(key, self.kb / "claims" / "out"):
            self.note(f"{key}: NOT published: {'; '.join(why)}")
            return False
        for argv in (["claims", "import", key, "--model", MODEL, "--verifier", MODEL], ["claims", "publish", key]):
            code, out = self.tool(argv)
            if code:
                said = _last(out)
                self.note(said if said.startswith(key) else f"{key}: {' '.join(argv[:2])}: {said}")
                return False
        return True

    def known(self) -> set[str]:
        """The papers of the knowledge base, as `claims prepare` knows them."""
        with contextlib.closing(_topics(self.wiki).connect()) as conn:
            return {row[0] for row in conn.execute("SELECT citekey FROM papers")}

    def drop_gone(self) -> None:
        """Drop the papers and pages that the wiki no longer has: a tool given one of them would refuse them all."""
        s, left = self.state, self.state["left_pages"]
        lost = {}
        if papers := dict.fromkeys([*s["waiting"], *s["keys"], *(k for page in left.values() for k in page["keys"])]):
            known = self.known()
            lost |= {k: "is no paper of the knowledge base any more" for k in papers if k not in known}
            s["waiting"] = {k: n for k, n in s["waiting"].items() if k in known}
            s["keys"] = [k for k in s["keys"] if k in known]
            for page in left.values():
                page["keys"] = [k for k in page["keys"] if k in known]
        if pages := dict.fromkeys([*left, *s["to_publish"]]):
            topics = _topics(self.wiki)
            there = {name for name, p in topics.pages().items() if p["type"] in topics.TOPIC_TYPES}
            lost |= {p: "is no topic page any more" for p in pages if p not in there}
            s["to_publish"] = [p for p in s["to_publish"] if p in there]
            lost |= {p: "nothing waits for it any more" for p in left if p in there and not left[p]["keys"] and p not in s["to_publish"]}
            s["left_pages"] = {p: x for p, x in left.items() if p not in lost}
        for name, why in lost.items():
            if (text := f"{name}: {why}") not in s["notes"]:
                self.note(text)
        self.save()

    def ingest(self) -> None:
        s = self.state
        self.drop_gone()
        todo = [k for k in dict.fromkeys([*s["waiting"], *s["keys"]]) if k not in s["read"]]
        while group := self.group(todo, PAPER_USD):
            self.call("claims", "prepare", *group)
            done = _finished(self.agents("lean-ingest", _load(self.kb / "claims" / "args.json")), "citekey")
            if not self.started:  # the room went since the group was chosen: no try is used
                break
            todo = todo[len(group):]
            for key in group:
                published = key in done and self.publish_paper(key)
                s["read"][key] = published
                tries = s["waiting"].pop(key, 0) + 1
                if published:
                    continue
                if tries < TRIES:
                    s["waiting"][key] = tries
                else:
                    self.note(f"{key}: not read to the end in {tries} tries, given up")
            self.call("status", "sync")
            self.save()
        for key in todo:
            s["waiting"].setdefault(key, 0)
        s["keys"] = self.ingested()
        self.drop_gone()  # one that an earlier run of this batch published may be gone since
        if s["keys"]:
            self.call("ahead", "tidy", noted=True)
        else:
            self.skip_to("topics")

    def repair(self) -> None:
        self.drop_gone()
        if not self.state["keys"]:
            return
        self.call("batch", "repair", self.batch, "--round", ROUND, "--keys", *self.state["keys"])
        args = _load(self.folder / f"repair-{ROUND}-args.json")
        if not args.get("papers"):
            return
        done = _finished(self.agents("lean-ingest", args), "citekey")
        listed = self.folder / f"repair-{ROUND}.json"
        papers = [p for p in _load(listed) if p["citekey"] in done]
        _save(listed, papers)
        if papers:
            self.call("batch", "merge", self.batch, "--round", ROUND)
            for p in papers:
                self.publish_paper(p["citekey"])  # one that is refused keeps what `ingest` published
            self.call("status", "sync")

    def link(self) -> None:
        self.drop_gone()
        if not self.state["keys"]:
            return
        keys, path = self.state["keys"], self.kb / "findings" / "args.json"
        path.unlink(missing_ok=True)  # an earlier batch's: `candidates` writes it, also when it exits 1
        self.call("findings", "candidates", *keys, noted=True)
        args = _load(path) if path.is_file() else {}
        if paired := [p["citekey"] for p in args.get("papers") or [] if p.get("pairs")]:
            try:
                self.agents("link-findings", args)
            except Ended:
                raise
            except Exception as exc:  # noqa: BLE001 - the pages can do without the links
                self.note(f"link-findings: {exc}")
            self.call("findings", "import", *paired, noted=True)

    def publish_pages(self) -> None:
        s = self.state
        for page in list(s["to_publish"]):
            for step in ("publish", "import", "compile"):
                self.call("topics", step, page)
            s["to_publish"].remove(page)
            s["left_pages"].pop(page, None)
            s["pages"][page] = ""
            self.save()

    def route(self) -> tuple[dict, dict[str, dict], dict[str, list[str]]]:
        """The integrate-topics args, and the affected pages by name: those of the batch's papers, and the ones left
        before, with what waits for them; and the papers of each page's candidates."""
        s, path = self.state, self.kb / "topics" / "args.json"
        args, pages = {}, {}

        def routed(*argv: str) -> dict[str, dict]:
            self.call("topics", "route", *argv)
            args.update(_load(path))
            return {p["page"]: p for p in args["pages"]}

        if s["keys"]:
            pages = routed(*s["keys"])
        if s["left_pages"]:
            keys = dict.fromkeys([*s["keys"], *(k for left in s["left_pages"].values() for k in left["keys"])])
            again = routed(*keys, "--pages", *s["left_pages"])
            for page in [p for p in s["left_pages"] if p not in again]:
                s["left_pages"].pop(page)
                self.note(f"{page}: nothing waits for it any more")
            pages |= again
        waits = {}
        for name, page in pages.items():
            try:
                waits[name] = list(dict.fromkeys(c["citekey"] for c in _load(Path(page["input"]))["candidates"]))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise PagesError(f"{name}: its input file cannot be read ({type(exc).__name__}: {exc})") from None
        return args, pages, waits

    def verdict(self, page: str, result: dict | None) -> str:
        """Why a rewritten page may not take the place of the wiki's; "" when it may."""
        review, fixed = (result or {}).get("reviewed"), (result or {}).get("fixed")
        if not result or not review:
            return "not finished"
        if review.get("problems") and (not fixed or fixed.get("not_fixed") != 0):
            return f"{(fixed or {}).get('not_fixed') or review['problems']} review problems left"
        code, out = self.tool(["topics", "check", page])
        return _last(out).removeprefix(f"{page}: ") if code else ""

    def topics(self) -> None:
        s = self.state
        self.drop_gone()
        self.publish_pages()  # those a run that was cut off here had found good
        args, pages, waits = self.route()

        # not those this batch has sent already, in a run that was cut off here
        todo = [p for p in pages if s["pages"].get(p, NO_ROOM) == NO_ROOM]
        todo.sort(key=lambda p: (p not in s["left_pages"], -pages[p].get("candidates", 0), p))
        while group := self.group(todo, PAGE_USD):
            result = self.agents("integrate-topics", args | {"pages": [pages[p] for p in group]})
            if not self.started:
                break
            todo = todo[len(group):]
            proposals = result.get("proposals") or [] if isinstance(result, dict) else []
            if proposals:
                with (self.kb / "topics" / "proposals.jsonl").open("a", encoding="utf-8", newline="\n") as f:
                    f.writelines(json.dumps(p, ensure_ascii=False) + "\n" for p in proposals)
            done = _finished(result, "page")
            why = {page: self.verdict(page, done.get(page)) for page in group}
            for page, reason in why.items():
                if not reason:
                    s["to_publish"].append(page)
                    continue
                tries = s["left_pages"].get(page, {}).get("tries", 0) + 1
                if tries < TRIES:
                    s["left_pages"][page] = {"tries": tries, "keys": waits[page]}
                else:
                    s["left_pages"].pop(page, None)
                s["pages"][page] = reason
                self.note(f"{page}: not updated: {reason}" + (f"; given up after {tries} tries" if tries >= TRIES else ""))
            self.save()
            self.publish_pages()
            self.save()
        for page in todo:
            s["left_pages"][page] = {"tries": s["left_pages"].get(page, {}).get("tries", 0), "keys": waits[page]}
            s["pages"][page] = NO_ROOM
        self.save()
        self.call("topics", "index")

    def wrap(self) -> None:
        code, out = self.tool(["lint"])
        if code:
            found = [line.strip() for line in out.splitlines() if line.startswith("PROBLEM")] or [_last(out)]
            self.note(f"lint: {'; '.join(found[:LINT_LINES])}" + (f"; {len(found) - LINT_LINES} more" if len(found) > LINT_LINES else ""))
        if (self.folder / "keys-in.txt").is_file():
            self.call("batch", "checklist", self.batch, noted=True)
        today = dt.date.today().isoformat()
        self.digest = f"discovery/digest-{today}-batch{self.batch}.md"
        text = self._digest(today)
        runs._write_bytes(self.wiki.root / self.digest, text.encode("utf-8"))
        self._log(today)

    # -- the digest and the log
    def suggested(self) -> list[dict]:
        try:
            from . import claims, findings

            topics = _topics(self.wiki)
            with contextlib.closing(topics.connect()) as conn:
                for module in (claims, findings, topics):
                    module.migrate(conn)
                return topics.suggestions(conn)
        except Exception as exc:  # noqa: BLE001 - a digest without suggestions is still a digest
            self.note(f"topics suggest: {exc}")
            return []

    def _digest(self, today: str) -> str:
        s, known = self.state, self.papers()
        suggested = self.suggested()
        path = self.folder / "eval.md"
        scores = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        table = next((i for i, line in enumerate(scores) if line.startswith("|")), len(scores))

        def title(key: str) -> str:
            return f": {known[key][1]}" if known.get(key, ("", ""))[1] else ""

        parts = {
            "Papers read": [f"[[{k}]]{title(k)}" for k in self.ingested()],
            "Papers excluded": [f"{k}: {why}" for k, why in self.excluded()],
            "Papers incomplete": [f"[[{k}]]{title(k)} (tries: {n}; its page has only the header)" for k, n in s["waiting"].items()],
            "Topic pages updated": [f"[[{p}]]" for p, why in s["pages"].items() if not why],
            "Topic pages left as they were": [f"[[{p}]]: {why}" for p, why in s["pages"].items() if why],
            "Suggested topic pages": [f"{x['tag']} ({x['findings']} findings, {x['papers']} papers)" for x in suggested],
        }
        out = [f"# Digest {today}, batch {self.batch}", ""]
        for head, lines in parts.items():
            out += [f"## {head}: {len(lines)}", "", *(f"- {line}" for line in lines), *([""] if lines else [])]
        out += ["## Search scores", "", *(scores[table:] or ["Not measured."]), ""]
        out += ["## Notes", "", *([f"- {n}" for n in s["notes"]] or ["None."]), ""]
        out += ["## Cost", "", self._cost(), ""]
        return "\n".join(out)

    def _cost(self) -> str:
        return f"${flows.spent(self.wiki, _local(self.began)):.2f} (this run's agents)"

    def _log(self, today: str) -> None:
        """One entry at the end of the wiki's log.md. None without a log.md, or when it names this digest already."""
        path = self.wiki.root / "log.md"
        if not path.is_file():
            return
        with path.open(encoding="utf-8", newline="") as f:
            text = f.read()
        if self.digest in text:
            return
        read, out = self.ingested(), self.excluded()
        updated = [p for p, why in self.state["pages"].items() if not why]
        lines = [f"## [{today}] ingest | {len(read)} papers read by litwik's schedule"]
        lines += [f"- Read: {', '.join(f'[[{k}]]' for k in read)}."] if read else []
        lines += [f"- Out of scope: {', '.join(k for k, _ in out)}."] if out else []
        lines += [f"- Topic pages updated: {', '.join(f'[[{p}]]' for p in updated)}."] if updated else []
        lines.append(f"- Cost: {self._cost()}.")
        lines.append(f"- Digest: `{self.digest}`.")
        nl = "\r\n" if "\r\n" in text else "\n"
        lead = "" if not text else nl if text.endswith(nl) else nl * 2
        with path.open("a", encoding="utf-8", newline="") as f:  # appended, as the log is: other sessions write to it too
            f.write(lead + nl + nl.join(lines) + nl)


def run(wiki: Wiki, tool: Tool | None = None, flow: Flow | None = None) -> dict:
    """Read a batch, or go on with the one that was not finished. Returns the run's state. Raises PagesError, with
    nothing done, when another run is at work on the wiki, or when the state file cannot be read (this is recorded)."""
    with _lock(wiki):
        try:
            this = Run(wiki, tool, flow)
        except PagesError as exc:
            now = runs._now().isoformat()
            runs.record(wiki, {"started": now, "ended": now, "state": "failed", "by": "litwik", "papers_ingested": 0, "papers_excluded": 0,
                               "cost_usd": 0.0, "stopped_on": str(exc), "digest": ""}, final=True)
            raise
        return this.go()


# --------------------------------------------------------------------------------------------------- what is read next
AHEAD = 8  # papers shown
AHEAD_MOST = 50
AHEAD_SECONDS = 60
_AHEAD: dict[str, tuple[tuple, dict]] = {}  # wiki.toml -> (what the answer was read from, the answer)
_AHEAD_LOCKS: dict[str, threading.Lock] = {}


def _nothing() -> dict:
    return {"papers": [], "total": 0, "suggested": []}


def _look_ahead(wiki: Wiki, n: int) -> dict:
    """The first papers of the order a batch is picked in, on the active wiki of this process."""
    from . import batch

    topics = _topics(wiki)
    with batch.read_only() as conn:
        order = batch.reading_order(["primary"], conn)
        return {"papers": [{"openalex": r["openalex"], "title": r["title"] or "", "year": r["year"], "source": order.why[r["openalex"]][0]}
                           for r in order.papers[:n]],
                "total": len(order.papers), "suggested": topics.suggestions(conn)}


def ahead(wiki: Wiki, n: int = AHEAD) -> dict:
    """What `litwik pages ahead --json` says of the wiki, asked of a process of its own; with `problem`, when it fails."""
    if not wiki.builds_wiki():
        return _nothing()
    env = {k: v for k, v in os.environ.items() if k != "LITWIK_WIKI"} | {"LITWIK_WIKI": str(wiki.config_path), "PYTHONIOENCODING": "utf-8"}
    try:
        done = subprocess.run([sys.executable, "-m", "litwik.pages", "ahead", "--json", "--n", str(n)], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, cwd=str(wiki.root), timeout=AHEAD_SECONDS, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return _nothing() | {"problem": _last(f"{type(exc).__name__}: {exc}")}
    with contextlib.suppress(ValueError):
        found = json.loads(done.stdout) if done.returncode == 0 else None
        if (isinstance(found, dict) and isinstance(found.get("papers"), list) and isinstance(found.get("total"), int)
                and isinstance(found.get("suggested"), list)):
            return found
    return _nothing() | {"problem": _last(done.stdout + done.stderr)}


def _read_from(wiki: Wiki) -> tuple:
    """The state of everything the order is read from: the files, and the day (what counts as a new paper)."""
    def at(path: Path) -> tuple[int, int] | None:
        try:
            st = path.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size
    wal = at(wiki.db_path.with_name(wiki.db_path.name + "-wal"))
    files = (wiki.db_path, runs.queue_file(wiki), runs.queue_state_file(wiki), wiki.file("scope"),
             wiki.root / "discovery" / "facet-tags.jsonl", wiki.kb_dir / "ingest" / "held.jsonl")
    return (runs._now().date(), wal if wal and wal[1] else None, *(at(p) for p in files),
            *((str(p), at(p)) for p in sorted((wiki.root / "wiki").rglob("*.md"))))


def ahead_now(wiki: Wiki) -> dict:
    """`ahead`, kept until something it was read from changes. One caller at a time works it out for a wiki, and the
    others wait for the answer. A failure is not kept."""
    if not wiki.builds_wiki():
        return _nothing()
    key = str(wiki.config_path)
    with _AHEAD_LOCKS.setdefault(key, threading.Lock()):
        now = _read_from(wiki)  # before the process reads: a change meanwhile asks again
        kept = _AHEAD.get(key)
        if kept and kept[0] == now:
            return kept[1]
        found = ahead(wiki)
        if "problem" not in found:
            _AHEAD[key] = now, found
        return found


# ---------------------------------------------------------------------------------------------------- the command line
def _count(text: str) -> int:
    if not text.isdecimal() or not 1 <= int(text) <= AHEAD_MOST:
        raise argparse.ArgumentTypeError(f"a number from 1 to {AHEAD_MOST}")
    return int(text)


def describe_ahead(found: dict) -> str:
    lines = [f"{found['total']} papers to read" + (", next first:" if found["papers"] else "")]
    lines += [f"  {p['source']:<8} {p['openalex']}  {p['year'] or '-'}  {p['title'][:90]}" for p in found["papers"]]
    return "\n".join(lines + [f"  topic    {s['tag']}: {s['findings']} findings, {s['papers']} papers" for s in found["suggested"]])


def describe(found: dict | None) -> str:
    if not found:
        return "no run yet"
    lines = [f"batch {found.get('batch')}: {found.get('state')}" + (f" ({found['why']})" if found.get("why") else ""),
             f"  started  {found.get('started')}", f"  ended    {found.get('ended') or '-'}",
             f"  stages   {', '.join(found.get('done') or []) or 'none'}", f"  cost     ${found.get('usd') or 0:.2f}"]
    lines += [f"  waiting  {', '.join(found['waiting'])}"] if found.get("waiting") else []
    lines += [f"  left     {', '.join(found['left_pages'])}"] if found.get("left_pages") else []
    return "\n".join(lines + [f"  note     {n}" for n in found.get("notes") or []])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik pages", description="Read papers into the wiki's pages, under the weekly cap "
                                     "([schedule] pages_cap_usd in wiki.toml).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="read a batch of papers, or go on with the one that was not finished")
    sub.add_parser("status", help="the latest run").add_argument("--json", action="store_true")
    ahead_p = sub.add_parser("ahead", help="the papers read next, and the topic pages worth starting")
    ahead_p.add_argument("--json", action="store_true")
    ahead_p.add_argument("--n", type=_count, default=AHEAD, help=f"how many papers, 1 to {AHEAD_MOST}")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    wiki = config.active()
    if args.cmd == "status":
        found = state(wiki)
        print(json.dumps(found, indent=1, ensure_ascii=False) if args.json else describe(found))
        return 0
    if args.cmd == "ahead":
        coming = _look_ahead(wiki, args.n) if wiki.builds_wiki() else _nothing()
        print(json.dumps(coming, ensure_ascii=False) if args.json else describe_ahead(coming))
        return 0
    if threading.current_thread() is threading.main_thread():
        SIGNALS.take()
    try:
        found = run(wiki)
    except KeyboardInterrupt:  # before the run had begun
        return 0
    except (PagesError, runs.RunsError) as exc:
        print(exc)
        return 1
    print(describe(found))
    return 1 if found["state"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
