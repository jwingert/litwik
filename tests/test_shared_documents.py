"""Tests for litwik's one documents folder, shared by every wiki (config.documents_root, config.set_documents_root).

Run:  litwik's Python:  python tests/test_shared_documents.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), two small wikis with
their knowledge bases, and the documents folder. No model is loaded: documents.coverage is a stand-in. Exit code 0
when every check passes.
"""
from __future__ import annotations

import atexit
import contextlib
import os
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_shared_documents_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)


def make_wiki(name: str, extra: str = "") -> Path:
    root = T / "wikis" / name
    root.mkdir(parents=True)
    kb = T / "kb" / name
    (root / "wiki.toml").write_text(f'name = "{name}"\ntitle = "Wiki {name}"\n\n[kb]\ndir = "{kb.as_posix()}"\n{extra}', encoding="utf-8")
    return root / "wiki.toml"


WIKI_A = make_wiki("alpha")
WIKI_B = make_wiki("beta", '\n[writer]\ndir = "x"\n')
os.environ["LITWIK_WIKI"] = str(WIKI_A)  # common.py reads the active wiki when it is imported

from litwik import build, common, config, documents  # noqa: E402

documents.coverage = lambda statement, passages, *args, **kwargs: [0.9 for _ in passages]  # no model

for path in (WIKI_A, WIKI_B):
    wiki = config.load(path)
    wiki.kb_dir.mkdir(parents=True, exist_ok=True)
    conn = common.connect(wiki.db_path)
    conn.executescript(build.SCHEMA)
    conn.commit()
    conn.close()

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


@contextlib.contextmanager
def fresh_home(name: str):
    """A litwik folder of its own, and LITWIK_DOCUMENTS unset: the settings file decides. Both are restored after."""
    held_home, held_docs = os.environ["LITWIK_HOME"], os.environ.pop("LITWIK_DOCUMENTS", None)
    os.environ["LITWIK_HOME"] = str(T / "homes" / name)
    try:
        yield T / "homes" / name
    finally:
        os.environ["LITWIK_HOME"] = held_home
        if held_docs is not None:
            os.environ["LITWIK_DOCUMENTS"] = held_docs


def test_root_default() -> None:
    print("test_root_default")
    with fresh_home("default"):
        check(not config.settings_file().exists(), "there is no settings file")
        check(config.documents_root() == T / "user" / "Documents" / "litwik", f"the default is <Documents>/litwik ({config.documents_root()})")


def test_root_from_settings() -> None:
    print("test_root_from_settings")
    with fresh_home("settings"):
        got = config.set_documents_root(str(T / "docs"))
        check(got == T / "docs", f"set_documents_root returns the folder ({got})")
        check(config.documents_root() == T / "docs", "documents_root reads the settings file")
        with config.settings_file().open("rb") as f:
            check(tomllib.load(f) == {"documents": {"dir": str(T / "docs")}}, "settings.toml holds [documents] dir")
        check(config.set_documents_root("") == T / "user" / "Documents" / "litwik", "an empty folder goes back to the default")
        with config.settings_file().open("rb") as f:
            check("dir" not in tomllib.load(f).get("documents", {}), "an empty folder removes dir")
        try:
            config.set_documents_root("relative/docs")
            check(False, "a relative folder is refused")
        except config.ConfigError as exc:
            check("full path" in str(exc), f"a relative folder is refused ({exc})")


def test_root_env_wins() -> None:
    print("test_root_env_wins")
    with fresh_home("env"):
        config.set_documents_root(str(T / "a"))
        os.environ["LITWIK_DOCUMENTS"] = str(T / "b")
        try:
            check(config.documents_root() == T / "b", "LITWIK_DOCUMENTS wins over the settings file")
        finally:
            os.environ.pop("LITWIK_DOCUMENTS")


def test_bad_settings_kept() -> None:
    print("test_bad_settings_kept")
    with fresh_home("bad") as home:
        home.mkdir(parents=True)
        config.settings_file().write_text("[documents", encoding="utf-8")
        try:
            config.set_documents_root(str(T / "x"))
            check(False, "a settings file that is not TOML refuses the change")
        except config.ConfigError as exc:
            check(str(config.settings_file()) in str(exc) and "not valid TOML" in str(exc), f"the change is refused, by file ({exc})")
        check(config.settings_file().read_text(encoding="utf-8") == "[documents", "the file is left as it was")
        try:
            config.documents_root()
            check(False, "documents_root refuses an unreadable settings file")
        except config.ConfigError:
            check(True, "documents_root refuses an unreadable settings file")
        config.settings_file().write_text('[documents]\ndir = "relative"\n', encoding="utf-8")
        try:
            config.documents_root()
            check(False, "a relative dir in settings.toml is refused")
        except config.ConfigError as exc:
            check("[documents] dir is a full path" in str(exc), f"a relative dir in settings.toml is refused ({exc})")
        config.settings_file().write_text('documents = 3\n', encoding="utf-8")
        try:
            config.documents_root()
            check(False, "a [documents] that is not a table is refused")
        except config.ConfigError as exc:
            check("[documents] is a table" in str(exc), f"a [documents] that is not a table is refused ({exc})")
        left = list(home.iterdir())
        check(sorted(p.name for p in left) == ["settings.toml"], f"no temp file is left ({[p.name for p in left]})")


def test_two_wikis_one_folder() -> None:
    print("test_two_wikis_one_folder")
    a, b = config.load(WIKI_A), config.load(WIKI_B)
    check(a.documents_dir == config.documents_root() and b.documents_dir == config.documents_root(),
          f"both wikis use the one folder, [writer] dir or not ({a.documents_dir}, {b.documents_dir})")
    with fresh_home("two"):
        config.set_documents_root(str(T / "shared"))
        check(config.load(WIKI_B).documents_dir == T / "shared", "a wiki with [writer] dir follows settings.toml")


def test_document_seen_from_both() -> None:
    print("test_document_seen_from_both")
    made = documents.Documents(config.load(WIKI_A)).create("Draft")
    seen = [d["id"] for d in documents.Documents(config.load(WIKI_B)).listing()]
    check(made["id"] in seen, f"a document made in one wiki is listed in the other ({made['id']} in {seen})")


if __name__ == "__main__":
    test_root_default()
    test_root_from_settings()
    test_root_env_wins()
    test_bad_settings_kept()
    test_two_wikis_one_folder()
    test_document_seen_from_both()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
