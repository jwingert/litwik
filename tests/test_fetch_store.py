"""Tests for fetch_paper's reuse of a PDF kept for the search (<kb dir>/fulltext/<stem>.pdf).

Run:  litwik's Python:  python tests/test_fetch_store.py

A small wiki is made in a temp folder; no real wiki is read or written and nothing goes on the network: OpenAlex,
the PMC dataset and the publisher's page are stand-ins. Exit code 0 when every check passes.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_fetch_store_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
ROOT = T / "wiki"
for sub in ("raw/papers", "wiki/sources", "kb"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "store"\ntitle = "Wiki store"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n',
                                encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(ROOT)

from litwik import fetch_paper  # noqa: E402  (after LITWIK_WIKI is set: the module reads the active wiki)

RESULTS: list[tuple[bool, str]] = []
STORE = ROOT / "kb" / "fulltext"
RAW = ROOT / "raw" / "papers"
CALLS: list[str] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def stand_in_publisher(doi: str):
    CALLS.append(doi)
    return None, "publisher page names no PDF (stand-in)"


fetch_paper.openalex_work = lambda doi: {"doi": f"https://doi.org/{doi}", "type": "article", "ids": {}, "locations": []}
fetch_paper.plan_pmc = lambda *a, **k: []
fetch_paper.plan_openalex = lambda *a, **k: ([], [])
fetch_paper.publisher_pdf = stand_in_publisher


def run(store: bytes | None = None, raw: bytes | None = None) -> int:
    """main() for smith-2020 with a fresh raw/papers/ and store; `store`/`raw`: the files put there first."""
    for folder in (RAW, STORE):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    if store is not None:
        (STORE / "smith-2020.pdf").write_bytes(store)
    if raw is not None:
        (RAW / "smith-2020.pdf").write_bytes(raw)
    CALLS.clear()
    sys.argv = ["fetch_paper", "smith-2020", "--doi", "10.1000/smith.2020"]
    return fetch_paper.main()


def test_store_pdf_reused() -> None:
    code = run(store=b"%PDF-1.4 x")
    dest = RAW / "smith-2020.pdf"
    check(code == 0, "a PDF kept for the search: main() returns 0")
    check(dest.is_file() and dest.read_bytes() == b"%PDF-1.4 x", "raw/papers/smith-2020.pdf holds the store's bytes")
    check(CALLS == [], "the publisher's page is not asked")


def test_store_non_pdf_ignored() -> None:
    code = run(store=b"<html>")
    check(len(CALLS) == 1, "a store file that is not a PDF: the publisher's page is asked once")
    check(not (RAW / "smith-2020.pdf").exists() and code == 1, "nothing is copied from the store")


def test_no_store_falls_back() -> None:
    run()
    check(len(CALLS) == 1, "no store file: the publisher's page is asked once")


def test_existing_raw_kept() -> None:
    code = run(store=b"%PDF-1.4 x", raw=b"%PDF-old")
    check((RAW / "smith-2020.pdf").read_bytes() == b"%PDF-old", "a file in raw/papers/ is never overwritten")
    check(code == 0 and CALLS == [], "the PDF already in raw/papers/ counts: main() returns 0")


class RacyPath(type(Path())):
    """A raw/papers/ path whose file appears after fetch() checks exists(): another ingest made it in between."""

    def exists(self, *a, **k) -> bool:
        return False


def test_writer_never_overwrites() -> None:
    run()
    (RAW / "smith-2020.pdf").write_bytes(b"%PDF-old")
    result = fetch_paper.fetch({"kind": "pdf", "url": "", "dest": RacyPath(RAW / "smith-2020.pdf"), "size": None,
                                "source": "kept for the search", "body": b"%PDF-new"})
    check((RAW / "smith-2020.pdf").read_bytes() == b"%PDF-old", "a file made after the exists() check is not overwritten")
    check(result.startswith("already"), "that file counts as already in raw/")


def test_cut_off_write_leaves_no_file() -> None:
    run()
    real_fsync = fetch_paper.os.fsync

    def disk_full(fd: int) -> None:
        raise OSError(28, "No space left on device")

    fetch_paper.os.fsync = disk_full
    try:
        fetch_paper.fetch({"kind": "pdf", "url": "", "dest": RAW / "smith-2020.pdf", "size": None,
                           "source": "kept for the search", "body": b"%PDF-new"})
        check(False, "a write that fails raises")
    except OSError:
        check(True, "a write that fails raises")
    finally:
        fetch_paper.os.fsync = real_fsync
    check(not (RAW / "smith-2020.pdf").exists(), "a cut-off write leaves no file under the permanent name")
    check(list(RAW.iterdir()) == [], f"and no temp file is left behind (got {sorted(p.name for p in RAW.iterdir())})")
    run(store=b"%PDF-1.4 kept")
    check((RAW / "smith-2020.pdf").read_bytes() == b"%PDF-1.4 kept", "a rerun then copies the store PDF")


for test in (test_store_pdf_reused, test_store_non_pdf_ignored, test_no_store_falls_back, test_existing_raw_kept,
             test_writer_never_overwrites, test_cut_off_write_leaves_no_file):
    print(test.__name__)
    test()

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)
