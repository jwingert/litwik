"""Tests for litwik's computer-wide models folder (config.models_root, config.set_models_root, and builder.create's
hf_home line for a new wiki).

Run:  litwik's Python:  python tests/test_models_folder.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME, a fresh one for each
test), the wikis and the documents folder. No model is loaded and nothing leaves the computer. Exit code 0 when every
check passes.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
BASE = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_models_folder_test_")))
atexit.register(shutil.rmtree, BASE, ignore_errors=True)
os.environ["HOME"] = str(BASE / "user")
os.environ["USERPROFILE"] = str(BASE / "user")
os.environ["LITWIK_HOME"] = str(BASE / "home")  # set before litwik is imported
os.environ["LITWIK_DOCUMENTS"] = str(BASE / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_WIKI", "LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)

from litwik import builder, config  # noqa: E402

RESULTS: list[tuple[bool, str]] = []
TOPIC = "auditory cortex and behavior"


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def fresh(name: str) -> Path:
    """A temp folder T of the test's own, with litwik's folder at T/home (no settings file, no wiki registered)."""
    t = BASE / name
    t.mkdir()
    os.environ["LITWIK_HOME"] = str(t / "home")
    return t


def write_settings(text: str) -> None:
    config.home().mkdir(parents=True, exist_ok=True)
    config.settings_file().write_text(text, encoding="utf-8")


def test_models_root_unset() -> None:
    fresh("unset")
    check(not config.settings_file().exists(), "test_models_root_unset: there is no settings file")
    check(config.models_root() is None, "test_models_root_unset: models_root() is None")


def test_set_models_root_roundtrip() -> None:
    t = fresh("roundtrip")
    got = config.set_models_root(str(t / "models"))
    check(got == t / "models", f"test_set_models_root_roundtrip: returns the folder ({got})")
    data = tomllib.loads(config.settings_file().read_text(encoding="utf-8"))
    check(data.get("models", {}).get("dir") == str(t / "models"),
          f"test_set_models_root_roundtrip: settings.toml models.dir is the folder ({data})")


def test_set_models_root_keeps_documents() -> None:
    t = fresh("keeps_documents")
    held = os.environ.pop("LITWIK_DOCUMENTS")
    try:
        write_settings(f'[documents]\ndir = "{(t / "docs").as_posix()}"\n')
        config.set_models_root(str(t / "models"))
        check(config.documents_root() == t / "docs", f"test_set_models_root_keeps_documents: documents_root() is "
                                                     f"still T/docs ({config.documents_root()})")
        check(config.models_root() == t / "models", "test_set_models_root_keeps_documents: models_root() is T/models")
    finally:
        os.environ["LITWIK_DOCUMENTS"] = held


def test_set_models_root_relative_refused() -> None:
    fresh("relative")
    write_settings("# my settings\n")
    before = config.settings_file().read_bytes()
    try:
        config.set_models_root("models")
        check(False, "test_set_models_root_relative_refused: a relative folder is refused")
    except config.ConfigError as exc:
        check(str(exc) == "give the models folder's full path, or leave it empty for the default",
              f"test_set_models_root_relative_refused: the refusal text ({exc})")
    check(config.settings_file().read_bytes() == before, "test_set_models_root_relative_refused: the file is unchanged")


def test_set_models_root_empty_clears() -> None:
    t = fresh("empty_clears")
    config.set_models_root(str(t / "models"))
    check(config.models_root() == t / "models", "test_set_models_root_empty_clears: set first")
    got = config.set_models_root("")
    check(got is None and config.models_root() is None, f"test_set_models_root_empty_clears: models_root() is None ({got})")


def test_new_wiki_uses_models_folder() -> None:
    t = fresh("uses_models")
    config.set_models_root(str(t / "models"))
    wiki = builder.create("aa", "AA", str(t / "wikis" / "aa"), TOPIC)
    check(wiki.hf_home == t / "models", f"test_new_wiki_uses_models_folder: hf_home is T/models ({wiki.hf_home})")


def test_new_wiki_without_setting() -> None:
    t = fresh("without_setting")
    wiki = builder.create("aa", "AA", str(t / "wikis" / "aa"), TOPIC)
    check(wiki.hf_home == wiki.kb_dir / "hf", f"test_new_wiki_without_setting: hf_home is <kb dir>/hf ({wiki.hf_home})")


def test_bad_models_setting_writes_nothing() -> None:
    t = fresh("bad_setting")
    write_settings('[models]\ndir = "relative"\n')
    try:
        builder.create("aa", "AA", str(t / "wikis" / "aa"), TOPIC)
        check(False, "test_bad_models_setting_writes_nothing: a bad [models] dir is refused")
    except builder.BuilderError as exc:
        check("[models] dir is a full path" in str(exc), f"test_bad_models_setting_writes_nothing: BuilderError ({exc})")
    check(not (t / "wikis" / "aa").exists(), "test_bad_models_setting_writes_nothing: T/wikis/aa does not exist")


TESTS = [test_models_root_unset, test_set_models_root_roundtrip, test_set_models_root_keeps_documents,
         test_set_models_root_relative_refused, test_set_models_root_empty_clears, test_new_wiki_uses_models_folder,
         test_new_wiki_without_setting, test_bad_models_setting_writes_nothing]

if __name__ == "__main__":
    for test in TESTS:
        try:
            test()
        except Exception as exc:  # a test that raises fails, and the rest still run
            check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")
    failed = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
