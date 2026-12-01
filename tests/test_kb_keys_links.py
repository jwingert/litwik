"""Tests for three things a Linux builder needs: [kb] paths in wiki.toml read against the wiki folder, key files that
only their owner can read from the first byte (keyfiles.write_private, builder.save_key), and a publisher page's PDF
link that is only ever http(s) (fetch_paper.pdf_link). Also: a Windows drive or UNC path in wiki.toml is refused on
Linux (config._place), and fetch_paper.request opens nothing but http(s).

Run:  litwik's Python:  python tests/test_kb_keys_links.py   (or through tests/run_portable.py)

Everything happens in a temp folder: litwik's own folder (LITWIK_HOME), the wikis and their key files. Nothing leaves
the computer. Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_kb_keys_test_"))
atexit.register(shutil.rmtree, T, ignore_errors=True)  # it holds test key files: leave none behind, pass or fail
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)
ROOT = T / "wikis" / "demo"
ROOT.mkdir(parents=True)
(ROOT / "wiki.toml").write_text('name = "demo"\n\n[kb]\ndir = "../../kb/demo"\nhf_home = "models"\n\n[keys]\nopenalex = "oa_key.txt"\n'
                                '\n[writer]\ndir = "docs"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(ROOT / "wiki.toml")

from litwik import builder, config, fetch_paper, keyfiles  # noqa: E402

RESULTS: list[tuple[bool, str]] = []
POSIX = os.name != "nt"


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


print("== [kb] paths are read against the wiki folder, not the current one")
elsewhere = T / "elsewhere"
elsewhere.mkdir()
here = os.getcwd()
os.chdir(elsewhere)
try:
    wiki = config.load(ROOT / "wiki.toml")
finally:
    os.chdir(here)
check(wiki.kb_dir.resolve() == (T / "kb" / "demo").resolve(), f"a relative [kb] dir is relative to the wiki folder ({wiki.kb_dir})")
check(wiki.hf_home.resolve() == (ROOT / "models").resolve(), f"a relative hf_home is relative to the wiki folder ({wiki.hf_home})")
check(wiki.db_path.resolve() == (T / "kb" / "demo" / "demo.sqlite").resolve(), "db stays relative to the kb dir")
check(wiki.keys["openalex"].resolve() == (T / "kb" / "demo" / "oa_key.txt").resolve(), "[keys] stay relative to the kb dir")
check(wiki.documents_dir == Path(os.environ["LITWIK_DOCUMENTS"]), "LITWIK_DOCUMENTS still overrides [writer] dir")
held = os.environ.pop("LITWIK_DOCUMENTS")
try:
    check(config.load(ROOT / "wiki.toml").documents_dir == ROOT / "docs", "a relative [writer] dir is relative to the wiki folder")
finally:
    os.environ["LITWIK_DOCUMENTS"] = held
ABS = T / "abs_kb"
(T / "wikis" / "abs").mkdir(parents=True)
(T / "wikis" / "abs" / "wiki.toml").write_text(f'name = "abs"\n\n[kb]\ndir = "{ABS.as_posix()}"\n', encoding="utf-8")
check(config.load(T / "wikis" / "abs" / "wiki.toml").kb_dir == ABS, "an absolute [kb] dir is kept as it is")
(T / "wikis" / "tilde").mkdir(parents=True)
(T / "wikis" / "tilde" / "wiki.toml").write_text('name = "tilde"\n\n[kb]\ndir = "~/kb_somewhere"\n', encoding="utf-8")
check(config.load(T / "wikis" / "tilde" / "wiki.toml").kb_dir == Path.home() / "kb_somewhere", "a ~ [kb] dir is the home folder's")
(T / "wikis" / "none").mkdir(parents=True)
(T / "wikis" / "none" / "wiki.toml").write_text('name = "none"\n', encoding="utf-8")
check(config.load(T / "wikis" / "none" / "wiki.toml").kb_dir == T / "home" / "kb" / "none", "with no [kb] dir, ~/.litwik/kb/<name>")
os.environ["LITWIK_KB_DIR"] = str(T / "env_kb")
try:
    check(config.load(ROOT / "wiki.toml").kb_dir == T / "env_kb", "LITWIK_KB_DIR still overrides the file")
finally:
    os.environ.pop("LITWIK_KB_DIR")

print("\n== A Windows path in wiki.toml stops a Linux builder instead of landing inside the wiki folder")
WIN = T / "wikis" / "win"
WIN.mkdir(parents=True)
was, held = config.POSIX, os.environ.pop("LITWIK_DOCUMENTS")  # LITWIK_DOCUMENTS would hide [writer] dir
config.POSIX = True  # as on Linux, whatever this computer is
try:
    for table, line in (("kb", 'dir = "C:/Users/x/.litwik/kb/win"'), ("kb", 'hf_home = "D:\\\\models"'),
                        ("files", 'scope = "C:/wiki/config/scope.json"'), ("writer", 'dir = "\\\\\\\\server\\\\share\\\\docs"'),
                        ("keys", 'openalex = "C:/keys/oa_key.txt"')):
        (WIN / "wiki.toml").write_text(f'name = "win"\n\n[{table}]\n{line}\n', encoding="utf-8")
        setting = f"[{table}] {line.split(' =')[0]}"
        try:
            config.load(WIN / "wiki.toml")
            check(False, f"{setting} as a Windows path is refused")
        except config.ConfigError as exc:
            check(setting in str(exc) and "Windows path" in str(exc), f"{setting} as a Windows path is refused, by name")
    (WIN / "wiki.toml").write_text('name = "win"\n\n[kb]\ndir = "~/kb_win"\n\n[writer]\ndir = "docs"\n', encoding="utf-8")
    check(config.load(WIN / "wiki.toml").kb_dir == Path.home() / "kb_win", "~ and relative paths still load")
finally:
    config.POSIX = was
    os.environ["LITWIK_DOCUMENTS"] = held
if not POSIX:
    (WIN / "wiki.toml").write_text('name = "win"\n\n[kb]\ndir = "C:/Users/x/kb_win"\n', encoding="utf-8")
    check(config.load(WIN / "wiki.toml").kb_dir == Path("C:/Users/x/kb_win"), "on Windows a drive-letter [kb] dir is kept as it is")

print("\n== Key files are private from the first byte")
loose = T / "loose" / "svc_key.txt"
loose.parent.mkdir()
loose.write_text("OLD\n", encoding="utf-8")
if POSIX:
    loose.chmod(0o644)
keyfiles.write_private(loose, "NEW-KEY\n")
check(loose.read_bytes() == b"NEW-KEY\n", "the key is written as given, with a bare \\n line end on every system")
check(sorted(p.name for p in loose.parent.iterdir()) == ["svc_key.txt"], "no temp file is left beside it")
if POSIX:
    check(mode(loose) == 0o600, f"an existing world-readable key file becomes 0o600 ({oct(mode(loose))})")
fresh = T / "home" / "keys" / "openalex_key.txt"
keyfiles.write_private(fresh, "K1")
check(fresh.read_text(encoding="utf-8") == "K1", "a key file is made with its folder when neither exists")
if POSIX:
    check(mode(fresh) == 0o600 and mode(fresh.parent) == 0o700, "a new key file is 0o600 and litwik's keys folder 0o700")
    old = os.umask(0o000)
    try:
        keyfiles.write_private(T / "umask" / "x_key.txt", "K2")
    finally:
        os.umask(old)
    check(mode(T / "umask" / "x_key.txt") == 0o600, "even with a umask of 0, a new key file is 0o600")

saved = builder.save_key(wiki, "openalex", "  pasted-key-123  ", "wiki")
path = Path(saved["saved_to"])
check(path == wiki.keys["openalex"] and path.read_bytes() == b"pasted-key-123\n", "save_key writes the pasted key, trimmed, on one line")
if POSIX:
    check(mode(path) == 0o600, f"save_key's file is 0o600 ({oct(mode(path))})")
check("pasted-key-123" not in repr(saved), "save_key does not return the key")

print("\n== A publisher page's PDF link is http(s) only")
PAGE = "https://www.publisher.example/doi/10.1/x"


def page(link: str) -> str:
    return f'<html><head><meta name="citation_pdf_url" content="{link}"></head></html>'


check(fetch_paper.pdf_link(page("https://www.publisher.example/x.pdf"), PAGE) == "https://www.publisher.example/x.pdf", "an https link is taken")
check(fetch_paper.pdf_link(page("http://cdn.example/x.pdf?a=1&amp;b=2"), PAGE) == "http://cdn.example/x.pdf?a=1&b=2", "an http link is taken, &amp; undone")
check(fetch_paper.pdf_link(page("/doi/pdf/10.1/x"), PAGE) == "https://www.publisher.example/doi/pdf/10.1/x", "a relative link is made absolute")
for bad in ("file:///dev/zero", "FILE:///etc/passwd", "file://C:/Windows/win.ini", "data:application/pdf;base64,JVBERi0=",
            "ftp://ftp.example/x.pdf", "javascript:alert(1)", " file:///dev/zero"):
    check(fetch_paper.pdf_link(page(bad), PAGE) is None, f"refused: {bad!r}")
check(fetch_paper.pdf_link(page("/x.pdf"), "file:///tmp/page.html") is None, "a relative link on a non-http page is refused")
check(fetch_paper.pdf_link("<html></html>", PAGE) is None, "no tag, no link")
local = T / "local.pdf"
local.write_bytes(b"%PDF-local")
for bad in (local.as_uri(), "file:///dev/zero", "ftp://ftp.example/x.pdf", "data:application/pdf;base64,JVBERi0=", "https://", "", None):
    check(fetch_paper.request(bad) == (0, b""), f"request() opens no {bad!r}")

failed = [m for ok_, m in RESULTS if not ok_]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED:", m)
sys.exit(1 if failed else 0)
