"""Tests for the whole-file .docx export (documents.Documents.export): a temp file in exports/, then a swap; and for the
copy kept by itself (docxcopy.py): the `docx_copy` switch, the 30 s rule, and the Word and LibreOffice owner files.
The copier's looks are called directly with `now`, and modification times are set with os.utime: no thread is started.

Run:  litwik's Python:  python tests/test_docx_copy.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), one small wiki with its
knowledge base, and the documents folder. No model is loaded: documents.coverage is a stand-in. Nothing is downloaded
and no Pandoc of the computer is used. Exit code 0 when every check passes.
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

from litwik import build, common, config, docxcopy, docxwrite, documents, get_pandoc  # noqa: E402
import time  # noqa: E402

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
    os.utime(folder / "document.json", ns=((folder / "draft.html").stat().st_mtime_ns - 10**9,) * 2)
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


def own_doc(title: str, docs: documents.Documents | None = None) -> tuple[documents.Documents, str, Path]:
    """A new document in a documents folder of its own, so a look sees only this test's documents."""
    docs = docs or documents.Documents(config.load(WIKI))
    docs.root = T / "roots" / documents.slugify(title)
    doc = docs.create(title)["id"]
    return docs, doc, docs.folder(doc)


def set_time(path: Path, seconds: float) -> None:
    os.utime(path, (seconds, seconds))


def settle(folder: Path, seconds: float) -> None:
    """document.json's time set to `seconds`: the copy follows the settings too (docxcopy.stamp), so a test that is
    about the draft's time puts the settings' time before it."""
    set_time(folder / "document.json", seconds)


def copy_of(folder: Path) -> Path:
    return folder / "exports" / f"{folder.name}.docx"


def built(title: str, now: float) -> tuple[documents.Documents, str, Path]:
    """A switched-on document with a copy made from a draft of `now - 100`, then the draft newer and quiet (`now - 31`)."""
    docs, doc, folder = own_doc(title)
    docs.save(doc, None, docx_copy=True)
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 100)
    docs.export(doc)
    set_time(folder / "draft.html", now - 31)
    return docs, doc, folder


def test_save_stores_switch():
    docs, doc, folder = own_doc("Switch")
    saved = docs.save(doc, None, docx_copy=True)
    meta = json.loads((folder / "document.json").read_text(encoding="utf-8"))
    check(meta.get("docx_copy") is True, 'save(docx_copy=True) stores "docx_copy": true in document.json')
    check(saved.get("docx_copy") is True, "save returns docx_copy True")
    before = (folder / "document.json").read_bytes()
    try:
        docs.save(doc, None, docx_copy="yes")
        check(False, 'save(docx_copy="yes") raises DocumentError')
    except documents.DocumentError as e:
        check(str(e) == "docx_copy is true or false", 'save(docx_copy="yes") raises DocumentError("docx_copy is true or false")')
    check((folder / "document.json").read_bytes() == before, "a refused docx_copy writes nothing")


def test_rebuilds_after_quiet():
    now = time.time()
    docs, doc, folder = own_doc("Quiet")
    docs.save(doc, None, docx_copy=True)
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 31)
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [doc], f"look(now) rebuilds a draft quiet for 31 s (got {got})")
    out = copy_of(folder)
    check(out.is_file() and out.stat().st_mtime_ns == (folder / "draft.html").stat().st_mtime_ns, "the copy's time is the draft's")
    check(docs.get(doc)["docx_copy_state"] == "current", "the state is current")
    check(docs.get(doc)["docx_copy"] is True, "get reports docx_copy True")


def test_waits_while_typing():
    now = time.time()
    docs, doc, folder = own_doc("Typing")
    docs.save(doc, None, docx_copy=True)
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 5)
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [], f"look(now) waits on a draft changed 5 s ago (got {got})")
    check(not copy_of(folder).exists(), "no copy is made")
    check(docs.get(doc)["docx_copy_state"] == "waiting", "the state is waiting")


def test_off_by_default():
    now = time.time()
    docs, doc, folder = own_doc("Off")
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 31)
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [], f"a new document is not copied (got {got})")
    check(docs.get(doc)["docx_copy_state"] == "off", "the state is off")
    check(docs.get(doc)["docx_copy"] is False, "get reports docx_copy False")


def test_skips_word_owner():
    now = time.time()
    docs, doc, folder = built("Word owner", now)
    out = copy_of(folder)
    before = out.read_bytes()
    (folder / "exports" / f"~${out.name[2:]}").write_bytes(b"owner")
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [], f"a copy open in Word is not rebuilt (got {got})")
    check(out.read_bytes() == before, "the copy's bytes are unchanged")
    check(docs.get(doc)["docx_copy_state"] == "open", "the state is open")


def test_skips_libreoffice_lock():
    now = time.time()
    docs, doc, folder = built("LibreOffice lock", now)
    out = copy_of(folder)
    before = out.read_bytes()
    (folder / "exports" / f".~lock.{out.name}#").write_bytes(b"owner")
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [], f"a copy open in LibreOffice is not rebuilt (got {got})")
    check(out.read_bytes() == before, "the copy's bytes are unchanged")


def test_refused_replace_keeps_copy():
    now = time.time()
    docs, doc, folder = built("Refused replace", now)
    out = copy_of(folder)
    before = out.read_bytes()
    held = documents.os.replace

    def refused(*args, **kwargs):
        raise PermissionError("the file is in use")

    documents.os.replace = refused
    try:
        got = docxcopy.Copier({"a": docs}).look(now)
    finally:
        documents.os.replace = held
    check(got == [], f"a refused swap rebuilds nothing (got {got})")
    check(out.read_bytes() == before, "the copy's bytes are unchanged")
    check(len(list((folder / "exports").iterdir())) == 1, "exports/ holds 1 file")
    check(docs.get(doc)["docx_copy_state"] == "open", "the state is open")


def test_edit_during_build_rebuilds():
    now = time.time()
    docs, doc, folder = own_doc("Edit during build")
    docs.save(doc, None, docx_copy=True)
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 31)
    held = docxwrite.write

    def editing(*args, **kwargs):
        result = held(*args, **kwargs)
        set_time(folder / "draft.html", now + 1)
        return result

    docxwrite.write = editing
    try:
        docxcopy.Copier({"a": docs}).look(now)
        out = copy_of(folder)
        check(out.is_file() and out.stat().st_mtime_ns < (folder / "draft.html").stat().st_mtime_ns,
              "a draft saved during the build is newer than the copy")
        got = docxcopy.Copier({"a": docs}).look(now + 40)
        check(got == [doc], f"the next quiet look rebuilds it (got {got})")
    finally:
        docxwrite.write = held


def test_download_clears_failure():
    now = time.time()
    docs, doc, folder = own_doc("Download clears")
    docs.save(doc, None, docx_copy=True)
    docxcopy.ERRORS[str(folder)] = "boom"
    docs.export(doc)
    meta = json.loads((folder / "document.json").read_text(encoding="utf-8"))
    check(docxcopy.state(folder, meta) == "current", "a copy made by Download is current, whatever ERRORS holds")
    docxcopy.Copier({"a": docs}).look(now)
    check(str(folder) not in docxcopy.ERRORS, "the next look clears the failure")


def test_bad_wiki_value_falls_back():
    now = time.time()
    docs, doc, folder = own_doc("Bad wiki value")
    meta = json.loads((folder / "document.json").read_text(encoding="utf-8"))
    (folder / "document.json").write_text(json.dumps(meta | {"wiki": ["x"], "docx_copy": True}), encoding="utf-8")
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 31)
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [doc], f'"wiki": ["x"] falls back to the first served wiki (got {got})')


def test_uses_document_wiki():
    now = time.time()
    docs_a = documents.Documents(config.load(WIKI))
    docs_b = documents.Documents(config.load(make_wiki("b")))
    docs_a, doc, folder = own_doc("Document wiki", docs_a)
    docs_b.root = docs_a.root
    meta = json.loads((folder / "document.json").read_text(encoding="utf-8"))
    (folder / "document.json").write_text(json.dumps(meta | {"wiki": "b", "docx_copy": True}), encoding="utf-8")
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 31)
    calls = []

    def spy(name):
        def export(doc, *args, **kwargs):
            calls.append(name)
            return {}
        return export

    saved_a, saved_b = docs_a.export, docs_b.export
    docs_a.export, docs_b.export = spy("a"), spy("b")
    try:
        docxcopy.Copier({"a": docs_a, "b": docs_b}).look(now)
    finally:
        docs_a.export, docs_b.export = saved_a, saved_b
    check(calls == ["b"], f'the export runs on docs["b"] (got {calls})')


def test_unreadable_draft_does_not_stop_look():
    now = time.time()
    docs, first, blocked = own_doc("A unreadable draft")
    second = docs.create("B readable draft")["id"]
    fine = docs.folder(second)
    for doc, folder in ((first, blocked), (second, fine)):
        docs.save(doc, None, docx_copy=True)
        settle(folder, now - 100)
        set_time(folder / "draft.html", now - 31)
    is_file = Path.is_file

    def refusing(self):
        if self == blocked / "draft.html":
            raise PermissionError(f"Permission denied: '{self}'")
        return is_file(self)

    Path.is_file = refusing
    try:
        got = docxcopy.Copier({"a": docs}).look(now)
    except Exception as e:
        got = f"{type(e).__name__}: {e}"
    finally:
        Path.is_file = is_file
    check(got == [second], f"a draft that cannot be read does not stop the look (got {got})")
    check("Permission denied" in docxcopy.ERRORS.get(str(blocked), ""), "the error is recorded for that document")



def test_settings_change_rebuilds():
    now = time.time()
    docs, doc, folder = own_doc("Settings change")
    docs.save(doc, None, docx_copy=True)
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 100)
    docs.export(doc)
    check(docs.get(doc)["docx_copy_state"] == "current", "the copy is current")
    settle(folder, now - 31)  # newer than the copy
    check(docs.get(doc)["docx_copy_state"] == "waiting", "a newer document.json makes the state waiting")
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [doc], f"look(now) rebuilds after a settings change quiet for 31 s (got {got})")
    out = copy_of(folder)
    check(out.stat().st_mtime_ns == docxcopy.stamp(folder), "the copy's time is stamp(folder)")
    check(docs.get(doc)["docx_copy_state"] == "current", "the state is current")


def test_settings_wait_quiet():
    now = time.time()
    docs, doc, folder = own_doc("Settings quiet")
    docs.save(doc, None, docx_copy=True)
    set_time(folder / "draft.html", now - 60)
    settle(folder, now - 5)
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [], f"look(now) waits on settings changed 5 s ago (got {got})")
    check(not copy_of(folder).exists(), "no copy is made")


def test_rebuild_warnings_shown():
    now = time.time()
    docs, doc, folder = own_doc("Rebuild warnings")
    docs.save(doc, None, docx_copy=True)
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 100)
    held = documents.Documents._docx

    def warned(self, *args, **kwargs):
        held(self, *args, **kwargs)
        return ["picture left out"]

    documents.Documents._docx = warned
    try:
        got = docxcopy.Copier({"a": docs}).look(now)
    finally:
        documents.Documents._docx = held
    check(got == [doc], f"look(now) rebuilds the copy (got {got})")
    check(docs.get(doc)["docx_copy_state"] == "warnings", "the state is warnings")
    check(docs.get(doc)["docx_copy_warnings"] == ["picture left out"], 'get gives docx_copy_warnings ["picture left out"]')
    set_time(folder / "draft.html", now - 50)
    got = docxcopy.Copier({"a": docs}).look(now)
    check(got == [doc], f"a later look rebuilds the copy without warnings (got {got})")
    check(docs.get(doc)["docx_copy_state"] == "current", "the state is current")
    check(docs.get(doc)["docx_copy_warnings"] == [], "docx_copy_warnings is []")


def test_download_clears_warnings():
    now = time.time()
    docs, doc, folder = own_doc("Download clears warnings")
    docs.save(doc, None, docx_copy=True)
    settle(folder, now - 100)
    set_time(folder / "draft.html", now - 100)
    held = documents.Documents._docx

    def warned(self, *args, **kwargs):
        held(self, *args, **kwargs)
        return ["picture left out"]

    documents.Documents._docx = warned
    try:
        got = docxcopy.Copier({"a": docs}).look(now)
    finally:
        documents.Documents._docx = held
    check(got == [doc], f"look(now) rebuilds the copy with warnings (got {got})")
    check(docs.get(doc)["docx_copy_state"] == "warnings", "the state is warnings")
    docs.export(doc)  # Download: same stamp, no warnings
    check(docs.get(doc)["docx_copy_state"] == "current", "after a clean Download the state is current")
    check(docs.get(doc)["docx_copy_warnings"] == [], "after a clean Download docx_copy_warnings is []")


if __name__ == "__main__":
    test_export_stamps_draft_time()
    test_unless_open_refuses()
    test_failed_export_keeps_old()
    test_save_stores_switch()
    test_rebuilds_after_quiet()
    test_waits_while_typing()
    test_off_by_default()
    test_skips_word_owner()
    test_skips_libreoffice_lock()
    test_refused_replace_keeps_copy()
    test_edit_during_build_rebuilds()
    test_download_clears_failure()
    test_bad_wiki_value_falls_back()
    test_uses_document_wiki()
    test_unreadable_draft_does_not_stop_look()
    test_settings_change_rebuilds()
    test_settings_wait_quiet()
    test_rebuild_warnings_shown()
    test_download_clears_warnings()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
