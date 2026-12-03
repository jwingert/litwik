"""Tests for published wikis: a wiki.toml with `mode = "published"` opens its database read-only.

Run:  litwik's Python:  python tests/test_release.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME) and small wikis made
there, each with a database from build.SCHEMA plus facets.DDL. No model is loaded and nothing goes over the network.
Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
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

from litwik import build, common, config, facets  # noqa: E402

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


if __name__ == "__main__":
    test_published_db_refuses_writes()
    test_builder_db_still_writes()
    test_bad_mode_refused()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
