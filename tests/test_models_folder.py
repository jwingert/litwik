"""Tests for litwik's computer-wide models folder (config.models_root, config.set_models_root, and builder.create's
hf_home line for a new wiki), and `litwik get-models` (get_models.main), which fills it.

Run:  litwik's Python:  python tests/test_models_folder.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME, a fresh one for each
test), the wikis and the documents folder. No model is loaded and nothing leaves the computer: get-models runs with
install.download and install.cached replaced by fakes. Exit code 0 when every
check passes.
"""
from __future__ import annotations

import atexit
import contextlib
import io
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

from litwik import builder, config, get_models, install  # noqa: E402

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


def run_get_models(argv: list[str], download=None, cached=None) -> tuple[int, str, str]:
    """get_models.main(argv) with install.download and install.cached replaced when given: (code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    saved = install.download, install.cached
    if download is not None:
        install.download = download
    if cached is not None:
        install.cached = cached
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = get_models.main(argv)
    finally:
        install.download, install.cached = saved
    return code, out.getvalue(), err.getvalue()


def test_get_models_no_folder() -> None:
    fresh("gm_no_folder")
    code, _, err = run_get_models([])
    check(code == 2, f"test_get_models_no_folder: returns 2 ({code})")
    check("no models folder: give --dir DIR" in err, f"test_get_models_no_folder: stderr says so ({err!r})")


def test_get_models_dir_no_download() -> None:
    t = fresh("gm_dir_no_download")
    code, out, err = run_get_models(["--dir", " " + str(t / "m") + " ", "--no-download"])
    check(code == 0, f"test_get_models_dir_no_download: returns 0 ({code}, {err!r})")
    check(config.models_root() == t / "m", f"test_get_models_dir_no_download: models_root() is T/m ({config.models_root()})")
    check((t / "m").is_dir(), "test_get_models_dir_no_download: T/m exists")
    check(f"models folder: {t / 'm'}" in out, f"test_get_models_dir_no_download: the folder is printed ({out!r})")


def test_get_models_unmakeable_dir() -> None:
    t = fresh("gm_unmakeable")
    (t / "file").write_text("x", encoding="utf-8")
    before = config.models_root()
    code, _, err = run_get_models(["--dir", str(t / "file" / "m")])
    check(code == 2, f"test_get_models_unmakeable_dir: returns 2 ({code}, {err!r})")
    check(config.models_root() == before, f"test_get_models_unmakeable_dir: models_root() unchanged ({config.models_root()})")


def test_get_models_progress_lines() -> None:
    t = fresh("gm_progress")
    folder = config.set_models_root(str(t / "models"))
    seen: list = []

    def fake(model, hf_home=None, report=None):
        seen.append(hf_home)
        report(5_000_000, 10_000_000)
        report(10_000_000, 10_000_000)
        return Path(hf_home)

    code, out, err = run_get_models([], download=fake, cached=lambda *a: False)
    lines = out.splitlines()
    check(code == 0, f"test_get_models_progress_lines: returns 0 ({code}, {err!r})")
    want = ["25", "# Qwen/Qwen3-Embedding-0.6B: 5 MB of 10 MB", "75"]
    at, ordered = 0, True
    for line in want:
        if line in lines[at:]:
            at = lines.index(line, at) + 1
        else:
            ordered = False
    check(ordered, f"test_get_models_progress_lines: 25, the 5 MB of 10 MB line, then 75, in order ({lines})")
    check(lines[-2:] == ["100", f"# models ready in {folder}"], f"test_get_models_progress_lines: ends with 100 and "
                                                                f"the ready line ({lines[-2:]})")
    check(len(seen) == 2 and all(h == folder for h in seen), f"test_get_models_progress_lines: hf_home is the folder "
                                                              f"both times ({seen})")


def test_get_models_ignores_hf_hub_cache() -> None:
    t = fresh("gm_hf_hub_cache")
    folder = config.set_models_root(str(t / "models"))
    hubs: list = []

    def fake(model, hf_home=None, report=None):
        hubs.append(install.hub_dir(folder))
        return folder

    os.environ["HF_HUB_CACHE"] = str(t / "elsewhere")
    try:
        code, out, _ = run_get_models([], download=fake, cached=lambda *a: False)
    finally:
        os.environ.pop("HF_HUB_CACHE", None)
    check(code == 0, f"test_get_models_ignores_hf_hub_cache: returns 0 ({code})")
    check(hubs and all(h == folder / "hub" for h in hubs), f"test_get_models_ignores_hf_hub_cache: hub_dir is "
                                                            f"folder/hub ({hubs})")
    check(f"# HF_HUB_CACHE ignored: the models go to {folder}" in out, "test_get_models_ignores_hf_hub_cache: it says so")


def test_get_models_cached_skips() -> None:
    t = fresh("gm_cached")
    config.set_models_root(str(t / "models"))
    calls: list = []
    code, out, _ = run_get_models([], download=lambda *a, **k: calls.append(a), cached=lambda *a: True)
    check(code == 0, f"test_get_models_cached_skips: returns 0 ({code})")
    check(len(calls) == 0, f"test_get_models_cached_skips: download is not called ({len(calls)} calls)")
    check(out.count("already downloaded") == 2, f"test_get_models_cached_skips: two already-downloaded lines ({out!r})")


def test_get_models_failure() -> None:
    t = fresh("gm_failure")
    config.set_models_root(str(t / "models"))

    def fake(model, hf_home=None, report=None):
        raise OSError("disk full")

    code, _, err = run_get_models([], download=fake, cached=lambda *a: False)
    check(code == 1, f"test_get_models_failure: returns 1 ({code})")
    check("Qwen/Qwen3-Embedding-0.6B: download failed: disk full" in err, f"test_get_models_failure: stderr ({err!r})")


TESTS = [test_models_root_unset, test_set_models_root_roundtrip, test_set_models_root_keeps_documents,
         test_set_models_root_relative_refused, test_set_models_root_empty_clears, test_new_wiki_uses_models_folder,
         test_new_wiki_without_setting, test_bad_models_setting_writes_nothing, test_get_models_no_folder,
         test_get_models_dir_no_download, test_get_models_unmakeable_dir, test_get_models_progress_lines,
         test_get_models_ignores_hf_hub_cache, test_get_models_cached_skips, test_get_models_failure]

if __name__ == "__main__":
    for test in TESTS:
        try:
            test()
        except Exception as exc:  # a test that raises fails, and the rest still run
            check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")
    failed = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
