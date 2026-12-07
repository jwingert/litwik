"""Tests for the whole-file .docx export (documents.Documents.export): a temp file in exports/, then a swap.

Run:  litwik's Python:  python tests/test_docx_copy.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), one small wiki with its
knowledge base, and the documents folder. No model is loaded: documents.coverage is a stand-in. Nothing is downloaded
and no Pandoc of the computer is used. Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_docx_copy_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["LITWIK_NO_DOWNLOADS"] = "1"
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)


def make_wiki(name: str) -> Path:
    root = T / "wikis" / name
    root.mkdir(parents=True)
    kb = T / "kb" / name
    (root / "wiki.toml").write_text(f'name = "{name}"\ntitle = "Wiki {name}"\n\n[kb]\ndir = "{kb.as_posix()}"\n', encoding="utf-8")
    return root / "wiki.toml"


WIKI = make_wiki("a")
os.environ["LITWIK_WIKI"] = str(WIKI)  # common.py reads the active wiki when it is imported

from litwik import build, common, config, docxwrite, documents, get_pandoc  # noqa: E402

documents.coverage = lambda statement, passages, *args, **kwargs: [0.9 for _ in passages]  # no model
documents.pandoc = lambda: None  # no Pandoc of the computer is found
get_pandoc.ensure = lambda: None  # and none is downloaded

wiki = config.load(WIKI)
wiki.kb_dir.mkdir(parents=True, exist_ok=True)
conn = common.connect(wiki.db_path)
conn.executescript(build.SCHEMA)
conn.commit()
conn.close()

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def new_doc(title: str) -> tuple[documents.Documents, str, Path]:
    docs = documents.Documents(config.load(WIKI))
    doc = docs.create(title)["id"]
    return docs, doc, docs.folder(doc)


def test_export_stamps_draft_time():
    docs, doc, folder = new_doc("Stamped")
    out = folder / "exports" / f"{doc}.docx"
    try:
        docs.export(doc)
    except Exception as e:
        check(False, f"a new document exports ({type(e).__name__}: {e})")
        return
    check(out.is_file(), "export writes exports/<doc>.docx")
    check(out.is_file() and out.stat().st_mtime_ns == (folder / "draft.html").stat().st_mtime_ns,
          "the .docx's modification time is draft.html's")


def test_unless_open_refuses():
    docs, doc, folder = new_doc("Open in Word")
    out = folder / "exports" / f"{doc}.docx"
    docs.export(doc)
    before = out.read_bytes()
    seen = []

    def f(path):
        seen.append(path)
        raise PermissionError("open in Word")

    try:
        docs.export(doc, unless_open=f)
        check(False, "export with unless_open raising PermissionError raises PermissionError")
    except PermissionError:
        check(True, "export with unless_open raising PermissionError raises PermissionError")
    except Exception as e:
        check(False, f"export with unless_open raising PermissionError raises PermissionError (got {type(e).__name__}: {e})")
    check(seen == [out], "unless_open is called with the final exports/<doc>.docx path")
    check(out.read_bytes() == before, "the old .docx is unchanged")
    check(len(list((folder / "exports").iterdir())) == 1, "exports/ holds 1 file (the temp file is removed)")


def test_failed_export_keeps_old():
    docs, doc, folder = new_doc("Failed build")
    out = folder / "exports" / f"{doc}.docx"
    docs.export(doc)
    before = out.read_bytes()
    held = docxwrite.write

    def broken(out, *args, **kwargs):
        Path(out).write_bytes(b"PK")
        raise RuntimeError("build failed")

    docxwrite.write = broken
    try:
        docs.export(doc)
        check(False, "an export whose Word build fails raises")
    except RuntimeError:
        check(True, "an export whose Word build fails raises")
    except Exception as e:
        check(False, f"an export whose Word build fails raises RuntimeError (got {type(e).__name__}: {e})")
    finally:
        docxwrite.write = held
    check(out.read_bytes() == before, "the old .docx is unchanged")
    check(len(list((folder / "exports").iterdir())) == 1, "exports/ holds 1 file (the temp file is removed)")


if __name__ == "__main__":
    test_export_stamps_draft_time()
    test_unless_open_refuses()
    test_failed_export_keeps_old()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
