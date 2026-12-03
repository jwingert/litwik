"""Tests for published wikis: a wiki.toml with `mode = "published"` opens its database read-only, and
release.strip copies a database without the builder's own rows (paid facet answers, spend data).

Run:  litwik's Python:  python tests/test_release.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME) and small wikis made
there, each with a database from build.SCHEMA plus facets.DDL. No model is loaded and nothing goes over the network.
Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_release_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["HF_HUB_OFFLINE"] = "1"
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)


def make_wiki(name: str, mode: str | None = None) -> Path:
    """A wiki folder `name` with its wiki.toml (and `mode` when given); returns the wiki.toml."""
    root = T / "wikis" / name
    root.mkdir(parents=True)
    line = f'mode = "{mode}"\n' if mode is not None else ""
    path = root / "wiki.toml"
    path.write_text(f'name = "{name}"\ntitle = "{name.upper()}"\n{line}\n[kb]\ndir = "{(T / "kb" / name).as_posix()}"\n',
                    encoding="utf-8")
    return path


os.environ["LITWIK_WIKI"] = str(make_wiki("home"))

from litwik import build, common, config, facets, release  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def make_db(path: Path) -> None:
    """A database from build.SCHEMA plus facets.DDL, written before its wiki is loaded."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = common.connect(path)
    conn.executescript(build.SCHEMA)
    conn.executescript(facets.DDL)
    conn.commit()
    conn.close()


def meta_rows(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT COUNT(*) FROM meta").fetchone()[0]
    finally:
        conn.close()


def test_published_db_refuses_writes() -> None:
    print("test_published_db_refuses_writes")
    toml = make_wiki("pub", "published")
    db = T / "kb" / "pub" / "pub.sqlite"
    make_db(db)
    wiki = config.load(toml)
    check(wiki.read_only is True, f"mode = \"published\": read_only ({wiki.read_only})")
    check(str(db.resolve()) in config.READ_ONLY, "its database is in config.READ_ONLY")
    conn = common.connect(db)
    try:
        conn.execute("INSERT INTO meta VALUES ('x','y')")
        conn.commit()
        refused = None
    except sqlite3.OperationalError as exc:
        refused = exc
    finally:
        conn.close()
    check(refused is not None, f"the insert raises sqlite3.OperationalError ({refused!r})")
    check(meta_rows(db) == 0, f"the meta row count stays 0 ({meta_rows(db)})")


def test_builder_db_still_writes() -> None:
    print("test_builder_db_still_writes")
    toml = make_wiki("builder")
    db = T / "kb" / "builder" / "builder.sqlite"
    make_db(db)
    wiki = config.load(toml)
    check(wiki.read_only is False, f"no mode: not read_only ({wiki.read_only})")
    conn = common.connect(db)
    try:
        conn.execute("INSERT INTO meta VALUES ('x','y')")
        conn.commit()
        error = None
    except sqlite3.OperationalError as exc:
        error = exc
    finally:
        conn.close()
    check(error is None, f"the insert succeeds ({error!r})")
    check(meta_rows(db) == 1, f"the meta row count is 1 ({meta_rows(db)})")


def test_bad_mode_refused() -> None:
    print("test_bad_mode_refused")
    toml = make_wiki("reader", "reader")
    try:
        config.load(toml)
        message = None
    except config.ConfigError as exc:
        message = str(exc)
    check(message is not None and '"builder" or "published"' in message,
          f'mode = "reader": ConfigError naming "builder" or "published" ({message!r})')


def make_source(name: str) -> Path:
    """A builder database for the strip tests, from build.SCHEMA plus facets.DDL."""
    path = T / "strip" / name / "src.sqlite"
    make_db(path)
    return path


def test_strip_leaves_no_builder_bytes() -> None:
    print("test_strip_leaves_no_builder_bytes")
    src = make_source("bytes")
    conn = sqlite3.connect(src)
    conn.execute("INSERT INTO facet_qa VALUES ('W1', 'q', 'h', 'm', 'SECRET-ANSWER-7731', 'now')")
    conn.execute("INSERT INTO meta VALUES ('facets_eval:x', ?)", ('{"usd": 4.2}',))
    conn.execute("INSERT INTO passages (pid, citekey, kind, text) VALUES ('p1', 'smith2020', 'para', 'kept passage text')")
    conn.commit()
    conn.close()
    dest = T / "strip" / "bytes" / "out" / "dest.sqlite"
    result = release.strip(src, dest)
    data = dest.read_bytes()
    check(b"SECRET-ANSWER-7731" not in data, "dest bytes hold no SECRET-ANSWER-7731")
    check(b"facets_eval" not in data, "dest bytes hold no facets_eval")
    check(b"kept passage text" in data, "dest bytes hold the kept passage text")
    conn = sqlite3.connect(dest)
    try:
        count = conn.execute("SELECT count(*) FROM facet_qa").fetchone()[0]
    finally:
        conn.close()
    check(count == 0, f"SELECT count(*) FROM facet_qa returns 0 ({count})")
    check(result.get("removed", {}).get("facet_qa") == 1, f"removed counts the facet_qa row ({result.get('removed')})")
    check(result.get("bytes") == dest.stat().st_size, f"bytes is the size of dest ({result.get('bytes')})")


def test_strip_keeps_screening_reasons() -> None:
    print("test_strip_keeps_screening_reasons")
    src = make_source("reasons")
    conn = sqlite3.connect(src)
    conn.execute("INSERT INTO candidates (openalex, reason) VALUES ('W2', 'kept because REASON-55')")
    conn.commit()
    conn.close()
    dest = T / "strip" / "reasons" / "dest.sqlite"
    release.strip(src, dest)
    conn = sqlite3.connect(dest)
    try:
        reasons = [r[0] for r in conn.execute("SELECT reason FROM candidates")]
    finally:
        conn.close()
    check(reasons == ["kept because REASON-55"], f"SELECT reason FROM candidates returns the reason ({reasons})")


def test_strip_leaves_source_unchanged() -> None:
    print("test_strip_leaves_source_unchanged")
    src = make_source("unchanged")
    conn = sqlite3.connect(src)
    conn.execute("INSERT INTO facet_qa VALUES ('W1', 'q', 'h', 'm', 'a', 'now')")
    conn.execute("INSERT INTO meta VALUES ('facets_eval:x', '1')")
    conn.commit()
    conn.close()
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    release.strip(src, T / "strip" / "unchanged" / "dest.sqlite")
    after = hashlib.sha256(src.read_bytes()).hexdigest()
    check((before == after) is True, "sha256 of the source is the same before and after")


def test_strip_refuses_existing_dest() -> None:
    print("test_strip_refuses_existing_dest")
    src = make_source("existing")
    dest = T / "strip" / "existing" / "dest.sqlite"
    dest.write_bytes(b"already here")
    try:
        release.strip(src, dest)
        error = None
    except release.ReleaseError as exc:
        error = exc
    check(error is not None, f"strip raises ReleaseError ({error!r})")
    check(dest.read_bytes() == b"already here", "the existing file's bytes are unchanged")


def test_strip_keeps_legacy_vectors() -> None:
    print("test_strip_keeps_legacy_vectors")
    src = make_source("legacy")
    conn = sqlite3.connect(src)
    release._load_vec(conn)
    conn.execute("INSERT INTO meta VALUES ('embed_model', 'test-model')")
    conn.execute("CREATE VIRTUAL TABLE passages_vec USING vec0(embedding float[4] distance_metric=cosine)")
    conn.execute("INSERT INTO passages_vec(rowid, embedding) VALUES (1, ?)", ("[0.1, 0.2, 0.3, 0.4]",))
    conn.commit()
    codes = conn.execute("SELECT count(*) FROM passage_codes").fetchone()[0]
    conn.close()
    check(codes == 0, f"the source's passage_codes is empty ({codes})")
    dest = T / "strip" / "legacy" / "dest.sqlite"
    release.strip(src, dest)
    conn = sqlite3.connect(dest)
    release._load_vec(conn)
    try:
        count = conn.execute("SELECT count(*) FROM passages_vec").fetchone()[0]
    finally:
        conn.close()
    check(count == 1, f"SELECT count(*) FROM passages_vec on dest returns 1 ({count})")


def test_strip_failure_leaves_nothing() -> None:
    print("test_strip_failure_leaves_nothing")
    src = make_source("failure")
    dest = T / "strip" / "failure" / "out" / "dest.sqlite"
    real = release._quick_check
    release._quick_check = lambda conn: "not ok"
    try:
        release.strip(src, dest)
        error = None
    except release.ReleaseError as exc:
        error = exc
    finally:
        release._quick_check = real
    check(error is not None, f"strip raises ReleaseError ({error!r})")
    check(not dest.exists(), "dest does not remain")
    left = sorted(p.name for p in dest.parent.glob("*.staging"))
    check(not left, f"no *.staging file remains ({left})")


def test_strip_cleanup_failure_removes_dest() -> None:
    print("test_strip_cleanup_failure_removes_dest")
    src = make_source("cleanup")
    dest = T / "strip" / "cleanup" / "out" / "dest.sqlite"
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name.endswith(".staging"):
            raise OSError("staging file held open")
        return real(self, missing_ok=missing_ok)

    Path.unlink = unlink
    try:
        release.strip(src, dest)
        error = None
    except OSError as exc:
        error = exc
    finally:
        Path.unlink = real
    check(error is not None, f"the staging unlink failure raises ({error!r})")
    check(not dest.exists(), "dest does not remain after a cleanup failure")
    for leftover in dest.parent.glob("*.staging"):
        leftover.unlink()
    result = release.strip(src, dest)
    check(dest.exists() and result.get("bytes") == dest.stat().st_size, "a rerun writes dest")


if __name__ == "__main__":
    test_published_db_refuses_writes()
    test_builder_db_still_writes()
    test_bad_mode_refused()
    test_strip_leaves_no_builder_bytes()
    test_strip_keeps_screening_reasons()
    test_strip_leaves_source_unchanged()
    test_strip_refuses_existing_dest()
    test_strip_keeps_legacy_vectors()
    test_strip_failure_leaves_nothing()
    test_strip_cleanup_failure_removes_dest()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
