"""Tests for writerkb: the scoring a writer's claim check and support panel use, shared by Documents and the writer
tools a published service runs for members (score_cited, flags_for, suggest, WriterTools.writer_check).

Run:  litwik's Python:  python tests/test_writerkb.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME) and one small wiki whose
knowledge base holds smith-2020 with passages smith-2020#p1 and smith-2020#p2. No model is loaded: writerkb.coverage is
a stand-in that scores by passage text, and Kb.search a stand-in returning the passage rows. Exit code 0 when every
check passes.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_writerkb_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)

ROOT = T / "wikis" / "w"
ROOT.mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "w"\ntitle = "Wiki w"\n\n[kb]\ndir = "{(T / "kb" / "w").as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(ROOT / "wiki.toml")  # common.py reads the active wiki when it is imported

from litwik import build, common, config, writerkb  # noqa: E402
from litwik.kb import Kb  # noqa: E402

WIKI = config.load(ROOT / "wiki.toml")
WIKI.kb_dir.mkdir(parents=True, exist_ok=True)
_conn = common.connect(WIKI.db_path)
_conn.executescript(build.SCHEMA)
_conn.execute("INSERT INTO papers (citekey, title, cite) VALUES ('smith-2020', 'A paper', 'Smith 2020')")
_conn.execute("INSERT INTO passages (pid, citekey, kind, section, text) VALUES ('smith-2020#p1', 'smith-2020', 'body', 'Results', 'a passage')")
_conn.execute("INSERT INTO passages (pid, citekey, kind, section, text) VALUES ('smith-2020#p2', 'smith-2020', 'body', 'Results', 'another passage')")
_conn.commit()
_conn.close()

SCORES = {"a passage": 0.9, "another passage": 0.3}  # the stand-in's score of each passage, by its text
writerkb.coverage = lambda statement, passages, *a, **k: [SCORES.get(p["text"], 0.0) for p in passages]


def rows(self, query: str, **options) -> list[dict]:
    """Kb.search's stand-in: the passage rows (of `paper` when given), as a search hit."""
    conn = options.get("conn") or self.conn()
    found = [dict(r) | {"layer": "paper", "cite": "Smith 2020", "journal": "", "doi": "", "score": 0.0}
             for r in conn.execute("SELECT pid, citekey, kind, section, text FROM passages ORDER BY pid")]
    paper = options.get("paper")
    return [h for h in found if not paper or h["citekey"] in paper][:options.get("k", 8)]


Kb.search = rows
KB = Kb(WIKI)

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def scored(citekey: str, pid: str, sentence: str = "Bats attend to echoes in the dark.") -> dict:
    conn = KB.conn()
    try:
        return writerkb.score_cited(WIKI, KB, conn, citekey, pid, sentence, "")
    finally:
        conn.close()


def test_score_named_passage() -> None:
    print("test_score_named_passage")
    got = scored("smith-2020", "p1")
    check(got == {"in_corpus": True, "pid": "smith-2020#p1", "relevance": 0.9}, f"a named passage is scored ({got})")


def test_missing_pid_flag() -> None:
    print("test_missing_pid_flag")
    got = scored("smith-2020", "p99")
    check(got.get("missing_pid") == "smith-2020#p99", f"a passage the paper does not have is named ({got})")
    flags = writerkb.flags_for("smith-2020", got, 0.5)
    check(flags[:1] == ["smith-2020#p99: no such passage"], f"its first flag says so ({flags})")
    check(got.get("suggested") is True and got.get("pid") == "smith-2020#p1",
          f"the paper's best passage is suggested in its place ({got})")


def test_low_relevance_flag() -> None:
    print("test_low_relevance_flag")
    real = writerkb.coverage
    writerkb.coverage = lambda statement, passages, *a, **k: [0.2 for _ in passages]
    try:
        entry = scored("smith-2020", "p1")
    finally:
        writerkb.coverage = real
    flags = writerkb.flags_for("k", entry, 0.5)
    check(flags == ["k: this sentence does not clearly match the cited passage (relevance 0.20 < 0.50)"], f"a low relevance is flagged ({flags})")


def test_not_in_corpus() -> None:
    print("test_not_in_corpus")
    got = scored("nobody-1999", "")
    check(got == {"in_corpus": False, "note": "not read in full text, so it cannot be checked here"}, f"a paper not in the corpus is said so ({got})")


def test_writer_check_shapes() -> None:
    print("test_writer_check_shapes")
    one, two = "CITED-SENTENCE bats attend to echoes here.", "UNCITED-SENTENCE bats hunt moths at night."
    tools = writerkb.WriterTools(KB, None)
    got = tools.writer_check([
        {"sentence": one, "previous": "", "cited": [{"citekey": "smith-2020", "pid": "p1"}], "suggest": False},
        {"sentence": two, "previous": one, "cited": [], "suggest": True},
    ])
    results = got.get("results", [])
    check(len(results) == 2, f"two results, in order ({len(results)})")
    check(results[0]["citations"] == [{"citekey": "smith-2020", "in_corpus": True, "pid": "smith-2020#p1", "relevance": 0.9}]
          and results[0]["suggestion"] is None, f"the first is its citation scored ({results[:1]})")
    check(results[1]["citations"] == [] and (results[1]["suggestion"] or {}).get("relevance") == 0.9,
          f"the second gets a suggestion at 0.9 ({results[1:]})")
    check(got.get("cutoff") == 0.5, f"the cutoff is the default 0.5 ({got.get('cutoff')})")
    text = json.dumps(got)
    check("CITED-SENTENCE" not in text and "UNCITED-SENTENCE" not in text, "no result echoes a sentence")


def test_writer_check_refuses_51() -> None:
    print("test_writer_check_refuses_51")
    tools = writerkb.WriterTools(KB, None)
    item = {"sentence": "Bats attend to echoes in the dark.", "previous": "", "cited": [], "suggest": False}
    try:
        tools.writer_check([dict(item) for _ in range(51)])
        message = None
    except ValueError as exc:
        message = str(exc)
    check(message == "at most 50 sentences per call", f"51 sentences are refused ({message})")
    for bad, why in (([item | {"cited": [{"citekey": "smith-2020", "pid": None}]}], "a null pid"),
                     ([item, "text"], "an item that is not a dict"),
                     ("not a list", "sentences that are not a list")):
        try:
            tools.writer_check(bad)
            message = None
        except ValueError as exc:
            message = str(exc)
        check(message is not None, f"{why} is refused ({message})")


if __name__ == "__main__":
    test_score_named_passage()
    test_missing_pid_flag()
    test_low_relevance_flag()
    test_not_in_corpus()
    test_writer_check_shapes()
    test_writer_check_refuses_51()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
