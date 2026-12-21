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


WIKI_A = make_wiki("a")
WIKI_B = make_wiki("b", '\n[writer]\ndir = "x"\n')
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
    """A litwik folder of its own, and LITWIK_DOCUMENTS unset: the settings file decides. Both are restored after.
    On Windows the Documents folder comes from the shell (it may be redirected, as to OneDrive), not from HOME or
    USERPROFILE, so there config.documents_folder names the temp user's Documents folder while this runs."""
    held_home, held_docs = os.environ["LITWIK_HOME"], os.environ.pop("LITWIK_DOCUMENTS", None)
    held_folder = config.documents_folder
    os.environ["LITWIK_HOME"] = str(T / "homes" / name)
    if os.name == "nt":
        config.documents_folder = lambda: T / "user" / "Documents"
    try:
        yield T / "homes" / name
    finally:
        config.documents_folder = held_folder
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
            check(str(exc) == f"{config.settings_file()}: [documents] is a table", f"a [documents] that is not a table is refused ({exc})")
        if os.name != "nt":  # on Windows "~name" names a folder beside the home folder and does not fail
            config.settings_file().write_text('[documents]\ndir = "~litwik_nonexistent_user/docs"\n', encoding="utf-8")
            try:
                config.documents_root()
                check(False, "a dir naming an unknown user's home is refused")
            except config.ConfigError as exc:
                want = f"{config.settings_file()}: [documents] dir is a full path, not '~litwik_nonexistent_user/docs'"
                check(str(exc) == want, f"a dir naming an unknown user's home is refused ({exc})")
            config.settings_file().write_text("", encoding="utf-8")
            try:
                config.set_documents_root("~litwik_nonexistent_user/docs")
                check(False, "set_documents_root refuses an unknown user's home")
            except config.ConfigError as exc:
                check("full path" in str(exc), f"set_documents_root refuses an unknown user's home ({exc})")
            check(config.settings_file().read_text(encoding="utf-8") == "", "the refused change leaves the file as it was")
        for bad, fault in (('documents = 3\n', "[documents] is a table"), ('[documents]\ndir = 3\n', "[documents] dir is a full path"),
                           ('[documents]\ndir = "relative"\n', "[documents] dir is a full path")):
            config.settings_file().write_text(bad, encoding="utf-8")
            try:
                config.set_documents_root(str(T / "x"))
                check(False, f"set_documents_root refuses settings {bad!r}")
            except config.ConfigError as exc:
                check(fault in str(exc), f"set_documents_root refuses settings {bad!r} ({exc})")
            check(config.settings_file().read_text(encoding="utf-8") == bad, f"settings {bad!r} are left as they were")
        for form in (f'documents.dir = "{(T / "prev").as_posix()}"\n', f'documents = {{ dir = "{(T / "prev").as_posix()}" }}\n'):
            for asked in ("", str(T / "y")):
                config.settings_file().write_text(form, encoding="utf-8")
                try:
                    config.set_documents_root(asked)
                    check(False, f"set_documents_root({asked!r}) refuses settings {form!r} it cannot change")
                except config.ConfigError as exc:
                    check("as a table" in str(exc), f"set_documents_root({asked!r}) refuses settings {form!r} ({exc})")
                check(config.settings_file().read_text(encoding="utf-8") == form, f"settings {form!r} are left as they were")
        # A "[documents]" line inside a multiline string is not the table: no other setting may change.
        real = (T / "real").as_posix()
        tricky = f'note = """\n[documents]\ndir = "{(T / "old").as_posix()}"\n"""\n\n[documents]\ndir = "{real}"\n'
        for asked in (real, (T / "other").as_posix()):
            config.settings_file().write_text(tricky, encoding="utf-8")
            try:
                config.set_documents_root(asked)
                done = True
            except config.ConfigError:
                done = False
            with config.settings_file().open("rb") as f:
                data = tomllib.load(f)
            check(data["note"] == f'[documents]\ndir = "{(T / "old").as_posix()}"\n',
                  f"set_documents_root({asked!r}) leaves a string that holds [documents] as it was (done: {done})")
            if asked == real:
                check(config.settings_file().read_text(encoding="utf-8") == tricky, "setting the folder it already has writes nothing")
        left = list(home.iterdir())
        check(sorted(p.name for p in left) == ["settings.toml"], f"no temp file is left ({[p.name for p in left]})")
        # A settings link whose file cannot be reached (a mount that is away) is not "no settings": it is refused, and
        # the link is kept.
        config.settings_file().unlink()
        gone = T / "away" / "settings.toml"
        try:
            os.symlink(gone, config.settings_file())
            linked = True
        except (OSError, NotImplementedError):  # Windows without the right to make links
            linked = False
        if linked:
            for call in (config.documents_root, lambda: config.set_documents_root(str(T / "x"))):
                try:
                    call()
                    check(False, "a settings link to a file that cannot be reached is refused")
                except config.ConfigError as exc:
                    check(str(config.settings_file()) in str(exc), f"a settings link to a file that cannot be reached is refused ({exc})")
            check(config.settings_file().is_symlink() and Path(os.readlink(config.settings_file())) == gone,
                  "the settings link is kept")
            config.settings_file().unlink()


def test_two_wikis_one_folder() -> None:
    print("test_two_wikis_one_folder")
    a, b = config.load(WIKI_A), config.load(WIKI_B)
    check(a.documents_dir == config.documents_root() and b.documents_dir == config.documents_root(),
          f"both wikis use the one folder, [writer] dir or not ({a.documents_dir}, {b.documents_dir})")
    with fresh_home("two"):
        config.set_documents_root(str(T / "shared"))
        check(config.load(WIKI_B).documents_dir == T / "shared", "a wiki with [writer] dir follows settings.toml")


def test_doctor_documents() -> None:
    print("test_doctor_documents")
    from litwik import doctor

    with fresh_home("doctor") as home:
        home.mkdir(parents=True)
        gone = T / "wikis" / "gone"
        (home / "wikis.toml").write_text(f'[wikis]\na = "{WIKI_A.as_posix()}"\nb = "{WIKI_B.as_posix()}"\n'
                                         f'gone = "{gone.as_posix()}"\n', encoding="utf-8")
        doctor.RESULTS.clear()
        doctor.check_documents()
        got = {r["id"]: r for r in doctor.RESULTS}
        check(got.get("documents", {}).get("state") == "ok", f"the documents folder is reported ({got.get('documents')})")
        check("writer-b" in got and "writer-a" not in got, f"the wiki with [writer] dir is noted ({sorted(got)})")
        missing = got.get("wiki-gone", {})
        check(missing.get("state") == "optional" and "gone" in missing.get("detail", "") and str(gone) in missing.get("detail", ""),
              f"a registered wiki not on this computer is reported by name ({missing})")
        doctor.RESULTS.clear()


def test_document_seen_from_both() -> None:
    print("test_document_seen_from_both")
    made = documents.Documents(config.load(WIKI_A)).create("Draft")
    seen = [d["id"] for d in documents.Documents(config.load(WIKI_B)).listing()]
    check(made["id"] in seen, f"a document made in one wiki is listed in the other ({made['id']} in {seen})")


def add_paper(path: Path, citekey: str, family: str, year: int, doi: str = "") -> None:
    """A paper in a wiki's knowledge base, by default with no DOI: cite builds its entry from the row and looks nothing
    up. With a DOI, the tests that give one replace the lookup (documents.csl_by_doi) by one that finds nothing."""
    conn = common.connect(config.load(path).db_path)
    conn.execute("INSERT OR REPLACE INTO papers (citekey, title, authors, year, journal, doi) VALUES (?, ?, ?, ?, ?, ?)",
                 (citekey, f"A paper by {family}", f"[{family} A]", year, "Journal", doi))
    conn.commit()
    conn.close()


def test_dangling_link_refuses() -> None:
    """A refs.json or document.json that is a link to a file that cannot be reached is unreadable, never no file: cite
    and save refuse (409) and the link is left as it is."""
    print("test_dangling_link_refuses")
    add_paper(WIKI_A, "smith-2020", "Smith", 2020)
    docs = documents.Documents(config.load(WIKI_A))
    doc = docs.create("Dangling link")["id"]
    folder = config.documents_root() / doc
    for name, work in (("refs.json", lambda: docs.cite(doc, citekey="smith-2020")),
                       ("document.json", lambda: docs.save(doc, None, title="New title"))):
        path = folder / name
        path.unlink()
        try:
            path.symlink_to(T / "gone" / name)
        except OSError:  # a system that does not let this user make links (Windows without the right): nothing to test
            print(f"  skip  {name}: cannot make a link here")
            path.write_text("[]\n" if name == "refs.json" else "{}\n", encoding="utf-8")
            continue
        try:
            work()
            check(False, f"a {name} that links to a missing file is refused")
        except documents.DocumentError as exc:
            check(exc.status == 409 and name in str(exc), f"a {name} that links to a missing file is refused ({exc.status}: {exc})")
        check(path.is_symlink() and os.readlink(path) == str(T / "gone" / name), f"the {name} link is left as it was")
        path.unlink()
        path.write_text("[]\n" if name == "refs.json" else "{}\n", encoding="utf-8")


def test_bad_refs_refuses() -> None:
    print("test_bad_refs_refuses")
    add_paper(WIKI_A, "smith-2020", "Smith", 2020)
    docs = documents.Documents(config.load(WIKI_A))
    doc = docs.create("Bad refs")["id"]
    refs = config.documents_root() / doc / "refs.json"
    refs.write_text("[{", encoding="utf-8")
    try:
        docs.cite(doc, citekey="smith-2020")
        check(False, "cite refuses a refs.json that is not JSON")
    except documents.DocumentError as exc:
        check(exc.status == 409 and "refs.json" in str(exc) and doc in str(exc), f"cite refuses a refs.json that is not JSON ({exc.status}: {exc})")
    check(refs.read_text(encoding="utf-8") == "[{", "refs.json is left as it was")
    refs.write_text('{"id": "x"}', encoding="utf-8")
    try:
        docs.cite(doc, citekey="smith-2020")
        check(False, "cite refuses a refs.json that is not a list of objects")
    except documents.DocumentError as exc:
        check(exc.status == 409, f"cite refuses a refs.json that is not a list of objects ({exc.status}: {exc})")
    check(refs.read_text(encoding="utf-8") == '{"id": "x"}', "that refs.json is left as it was")
    folder = config.documents_root() / doc
    draft = folder / "draft.html"
    before = draft.read_text(encoding="utf-8")
    try:
        docs.edit(doc, [{"op": "insert", "after": "end", "markdown": "New text [@smith-2020]."}])
        check(False, "edit refuses a refs.json that cannot be read")
    except documents.DocumentError as exc:
        check(exc.status == 409, f"edit refuses a refs.json that cannot be read ({exc.status}: {exc})")
    check(draft.read_text(encoding="utf-8") == before and not (folder / "history").exists(), "edit changed nothing (draft, history)")
    (folder / "history").mkdir()
    (folder / "history" / "20260101-000000-copy.html").write_text("<p>old</p>\n", encoding="utf-8")
    try:
        docs.restore(doc, "20260101-000000-copy.html")
        check(False, "restore refuses a refs.json that cannot be read")
    except documents.DocumentError as exc:
        check(exc.status == 409, f"restore refuses a refs.json that cannot be read ({exc.status}: {exc})")
    check(draft.read_text(encoding="utf-8") == before and len(list((folder / "history").iterdir())) == 1, "restore changed nothing")
    shutil.rmtree(folder / "history")
    refs.write_text("[]\n", encoding="utf-8")
    meta = folder / "document.json"
    meta.write_text("{", encoding="utf-8")
    try:
        docs.save(doc, None, title="New title")
        check(False, "save refuses a document.json that is not JSON")
    except documents.DocumentError as exc:
        check(exc.status == 409 and "document.json" in str(exc), f"save refuses a document.json that is not JSON ({exc.status}: {exc})")
    check(meta.read_text(encoding="utf-8") == "{", "document.json is left as it was")
    try:
        docs.save(doc, "<p>new text</p>\n", title="New title")
        check(False, "save of new text refuses a document.json that is not JSON")
    except documents.DocumentError as exc:
        check(exc.status == 409, f"save of new text refuses a document.json that is not JSON ({exc.status}: {exc})")
    check(draft.read_text(encoding="utf-8") == before, "the draft is left as it was")
    for name, work in (("cite", lambda: docs.cite(doc, citekey="smith-2020")),
                       ("add_figure", lambda: docs.add_figure(doc, name="fig.png", data=b"\x89PNG")),
                       ("receive", lambda: docs.receive(doc, 0, "back.docx", b"PK\x03\x04")),
                       ("decide", lambda: docs.decide(doc, 1, 0, "i1", "accept"))):
        try:
            work()
            check(False, f"{name} refuses a document.json that is not JSON")
        except documents.DocumentError as exc:
            check(exc.status == 409 and "document.json" in str(exc), f"{name} refuses a document.json that is not JSON ({exc.status}: {exc})")
    check(refs.read_text(encoding="utf-8") == "[]\n" and not any((folder / "figures").iterdir()) and not (folder / "reviews").exists(),
          "cite, add_figure, receive and decide changed nothing (refs.json, figures, reviews)")
    old = config.documents_root() / "bad-old-md"
    old.mkdir()
    (old / "draft.md").write_text("Old text.\n", encoding="utf-8")
    (old / "refs.json").write_text("[{", encoding="utf-8")
    try:
        docs.get(old.name)
        check(False, "a Markdown draft is not converted while refs.json cannot be read")
    except documents.DocumentError as exc:
        check(exc.status == 409 and not (old / "draft.html").exists(),
              f"a Markdown draft is not converted while refs.json cannot be read ({exc.status}: {exc})")
    shutil.rmtree(old)
    left = sorted(p.name for p in folder.iterdir() if p.is_file())
    check(left == ["document.json", "draft.html", "refs.json"], f"no temp file is left ({left})")


def test_parallel_cites_both_kept() -> None:
    print("test_parallel_cites_both_kept")
    import threading
    import time

    add_paper(WIKI_A, "smith-2020", "Smith", 2020)
    add_paper(WIKI_B, "jones-2019", "Jones", 2019)
    a, b = documents.Documents(config.load(WIKI_A)), documents.Documents(config.load(WIKI_B))
    doc = a.create("Two wikis cite")["id"]
    held = documents.Documents._refs

    def slow(self, folder):  # each read of refs.json takes a while, so that two cites overlap
        refs = held(self, folder)
        time.sleep(0.3)
        return refs

    documents.Documents._refs = slow
    errors: list = []

    def run(docs, key):
        try:
            docs.cite(doc, citekey=key)
        except Exception as exc:  # noqa: BLE001 - reported as a failed check
            errors.append(exc)

    try:
        threads = [threading.Thread(target=run, args=(a, "smith-2020")), threading.Thread(target=run, args=(b, "jones-2019"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        documents.Documents._refs = held
    check(not errors, f"both cites ran ({errors})")
    ids = {r.get("id") for r in a._refs(config.documents_root() / doc)}
    check(ids == {"smith-2020", "jones-2019"}, f"refs.json keeps both entries ({ids})")


def test_reads_hold_the_lock() -> None:
    print("test_reads_hold_the_lock")
    import threading

    docs = documents.Documents(config.load(WIKI_A))
    doc = docs.create("Read under the lock")["id"]
    folder = config.documents_root() / doc
    old = folder / "old-md"
    old.mkdir()
    (old / "draft.md").write_text("Old text.\n", encoding="utf-8")
    for name in ("document.json", "refs.json"):
        shutil.copy(folder / name, old / name)
    seen: dict = {}

    def run(name, work):
        try:
            seen[name] = work()
        except Exception as exc:  # noqa: BLE001 - reported as a failed check
            seen[name] = exc

    with documents.lock_for(folder):
        t = threading.Thread(target=run, args=("get", lambda: docs.get(doc)))
        t.start()
        t.join(0.3)
        check(t.is_alive(), "get waits while the document's lock is held")
    t.join()
    check(isinstance(seen.get("get"), dict), f"get then runs ({seen.get('get')!r})")
    with documents.lock_for(old):
        t = threading.Thread(target=run, args=("draft", lambda: docs.draft(old)))
        t.start()
        t.join(0.3)
        check(t.is_alive() and not (old / "draft.html").exists(), "a Markdown draft is not converted while the lock is held")
        documents.Documents._write(old / "draft.html", "<p>newer</p>\n")
    t.join()
    check((old / "draft.html").read_text(encoding="utf-8") == "<p>newer</p>\n", "a draft written meanwhile is kept")


def test_parallel_creates() -> None:
    """Two creates of one title at once each get a folder of their own; a fill (as import_word gives) runs under the
    new folder's lock, so a reader of that document waits for it."""
    print("test_parallel_creates")
    import threading
    import time

    a, b = documents.Documents(config.load(WIKI_A)), documents.Documents(config.load(WIKI_B))
    made: list = []
    errors: list = []

    def run(docs):
        try:
            made.append(docs.create("Same title at once")["id"])
        except Exception as exc:  # noqa: BLE001 - reported as a failed check
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(d,)) for d in (a, b, a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(not errors, f"every create ran ({errors})")
    check(len(set(made)) == 4, f"each create has its own document ({sorted(made)})")

    seen: list = []
    readers: list = []

    def fill(folder):
        reader = threading.Thread(target=lambda: seen.append(b.get(folder.name)["html"]))
        reader.start()
        readers.append(reader)
        time.sleep(0.3)  # the reader is blocked on the lock while the draft is filled
        a._write(folder / "draft.html", "<p>filled</p>\n")

    a.create("Filled while locked", fill=fill)
    for reader in readers:
        reader.join()
    check(seen == ["<p>filled</p>\n"], f"a reader waits for the fill and sees the whole document ({seen})")


@contextlib.contextmanager
def no_lookup():
    """documents.csl_by_doi finds nothing while this runs: no network, and the entry is built from the wiki's row."""
    held = documents.csl_by_doi
    documents.csl_by_doi = lambda doi: None
    try:
        yield
    finally:
        documents.csl_by_doi = held


def add_passage(path: Path, pid: str, text: str) -> None:
    conn = common.connect(config.load(path).db_path)
    conn.execute("INSERT OR REPLACE INTO passages (pid, citekey, kind, section, label, text, ord) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (pid, pid.split("#")[0], "body", "Results", "", text, 1))
    conn.commit()
    conn.close()


def set_cutoff(path: Path, value: float | None) -> None:
    """A wiki's calibrated cutoff (meta novelty_cutoff); None removes it, so the default 0.5 holds."""
    conn = common.connect(config.load(path).db_path)
    if value is None:
        conn.execute("DELETE FROM meta WHERE key = 'novelty_cutoff'")
    else:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('novelty_cutoff', ?)", (str(value),))
    conn.commit()
    conn.close()


def add_figure_row(path: Path, citekey: str, pid: str, image: str, data: bytes) -> None:
    """A figure passage of a paper, its image a file under the wiki's raw/assets."""
    wiki = config.load(path)
    assets = wiki.root / "raw" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / image).write_bytes(data)
    conn = common.connect(wiki.db_path)
    conn.execute("UPDATE papers SET cite = ? WHERE citekey = ?", (f"{citekey} ({wiki.name})", citekey))
    conn.execute("INSERT OR REPLACE INTO passages (pid, citekey, kind, section, label, text, image, ord) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (pid, citekey, "figure", "Results", "Figure 1", "A figure.", image, 2))
    conn.commit()
    conn.close()


def test_figure_name_taken_by_other_wiki() -> None:
    """a and b each have a smith-2020 with a figure file smith-2020-fig1.jpg, different images: inserting a's, then b's,
    keeps both, and b's caption goes with b's image."""
    print("test_figure_name_taken_by_other_wiki")
    add_paper(WIKI_A, "smith-2020", "Smith", 2020, "10.1/a")
    add_paper(WIKI_B, "smith-2020", "Smith", 2021, "10.1/b")
    add_figure_row(WIKI_A, "smith-2020", "smith-2020#f1", "smith-2020-fig1.jpg", b"image of a")
    add_figure_row(WIKI_B, "smith-2020", "smith-2020#f1", "smith-2020-fig1.jpg", b"image of b")
    a, b = documents.Documents(config.load(WIKI_A)), documents.Documents(config.load(WIKI_B))
    doc = a.create("Figures from two wikis")["id"]
    figures = config.documents_root() / doc / "figures"
    got_a = a.add_figure(doc, figure_id="smith-2020#f1")
    got_b = b.add_figure(doc, figure_id="smith-2020#f1")
    check(got_a["file"] != got_b["file"], f"b's figure gets a file of its own ({got_a['file']}, {got_b['file']})")
    check((figures.parent / got_a["file"]).read_bytes() == b"image of a", "a's file holds a's image")
    check((figures.parent / got_b["file"]).read_bytes() == b"image of b", "b's file holds b's image")
    check("(b)" in got_b["caption"], f"b's caption goes with b's image ({got_b['caption']})")
    again = a.add_figure(doc, figure_id="smith-2020#f1")
    check(again["file"] == got_a["file"] and len(list(figures.iterdir())) == 2, f"a's figure again reuses its file ({again['file']})")


def two_wiki_document(title: str) -> tuple[str, "documents.Documents", "documents.Documents"]:
    """A document made in a that cites smith-2020 from a (DOI 10.1/a), then from b (DOI 10.1/b)."""
    add_paper(WIKI_A, "smith-2020", "Smith", 2020, "10.1/a")
    add_paper(WIKI_B, "smith-2020", "Smith", 2021, "10.1/b")
    a, b = documents.Documents(config.load(WIKI_A)), documents.Documents(config.load(WIKI_B))
    doc = a.create(title)["id"]
    with no_lookup():
        a.cite(doc, citekey="smith-2020")
        b.cite(doc, citekey="smith-2020")
    return doc, a, b


def test_cite_tags_wiki() -> None:
    print("test_cite_tags_wiki")
    add_paper(WIKI_A, "smith-2020", "Smith", 2020, "10.1/a")
    docs = documents.Documents(config.load(WIKI_A))
    doc = docs.create("Cite tags wiki")["id"]
    with no_lookup():
        got = docs.cite(doc, citekey="smith-2020")
        again = docs.cite(doc, citekey="smith-2020")
    refs = docs._refs(config.documents_root() / doc)
    check(len(refs) == 1 and refs[0].get("wiki") == "a" and refs[0].get("citekey") == "smith-2020",
          f"the entry has wiki 'a' and citekey 'smith-2020' ({refs})")
    check(got["key"] == "smith-2020" and again["key"] == "smith-2020", f"a second cite from the same wiki finds the entry ({got['key']}, {again['key']})")
    shown = docs.get(doc)["refs"]
    check(shown and shown[0].get("wiki") == "a" and shown[0].get("citekey") == "smith-2020", f"get gives each ref its wiki and citekey ({shown})")


def test_cite_key_taken_by_other_wiki() -> None:
    print("test_cite_key_taken_by_other_wiki")
    doc, a, b = two_wiki_document("Key taken by other wiki")
    refs = a._refs(config.documents_root() / doc)
    check([r.get("id") for r in refs] == ["smith-2020", "smith-2020-2"], f"ids ({[r.get('id') for r in refs]})")
    check([r.get("wiki") for r in refs] == ["a", "b"], f"wikis ({[r.get('wiki') for r in refs]})")
    check([r.get("citekey") for r in refs] == ["smith-2020", "smith-2020"], f"each keeps its wiki's citekey ({[r.get('citekey') for r in refs]})")
    with no_lookup():
        again = b.cite(doc, citekey="smith-2020")
    check(again["key"] == "smith-2020-2" and len(a._refs(config.documents_root() / doc)) == 2,
          f"citing it again from b finds b's entry ({again['key']})")


def test_doi_cite_from_two_wikis() -> None:
    print("test_doi_cite_from_two_wikis")
    a, b = documents.Documents(config.load(WIKI_A)), documents.Documents(config.load(WIKI_B))
    doc = a.create("DOI from two wikis")["id"]
    held = documents.csl_by_doi
    documents.csl_by_doi = lambda doi: {"title": "External paper", "author": [{"family": "Jones"}],
                                        "issued": {"date-parts": [[2019]]}, "DOI": doi, "type": "article-journal"}
    try:
        first = b.cite(doc, doi="10.9/ext")
        second = b.cite(doc, doi="https://doi.org/10.9/EXT")
    finally:
        documents.csl_by_doi = held
    documents.csl_by_doi = lambda doi: None  # the lookup is down: the entry already in refs.json is still found
    try:
        third = a.cite(doc, doi="10.9/ext")
        fourth = b.cite(doc, doi="10.9/ext")
    finally:
        documents.csl_by_doi = held
    refs = a._refs(config.documents_root() / doc)
    check(first["key"] == second["key"] == third["key"] == fourth["key"] and len(refs) == 1,
          f"one entry for one DOI, cited from b, b, a, b ({[r.get('id') for r in refs]})")


def test_check_uses_entry_wiki() -> None:
    print("test_check_uses_entry_wiki")
    doc, _, b = two_wiki_document("Check uses entry wiki")
    a = documents.Documents(config.load(WIKI_A), {"a": config.load(WIKI_A), "b": b.wiki})  # the wikis the app serves
    add_passage(WIKI_B, "smith-2020#p1", "Neurons in auditory cortex respond to sounds during running.")
    a.edit(doc, [{"op": "insert", "after": "end", "markdown": "Auditory cortex neurons respond to sounds while animals run [@smith-2020-2#p1]."}])
    got = a.check(doc)
    cited = [c for s in got["sentences"] for c in s["citations"]]
    flags = [f for s in got["sentences"] for f in s["flags"]]
    check(not any("no such passage" in f for f in flags), f"no 'no such passage' flag ({flags})")
    check(len(cited) == 1 and cited[0].get("pid") == "smith-2020#p1" and cited[0].get("wiki") == "b",
          f"the citation is read in b's knowledge base ({cited})")
    check(cited and cited[0].get("in_corpus") is True and "cutoff" in cited[0], f"the citation has in_corpus and cutoff ({cited})")
    # the cutoff is b's too: a's is above the stand-in's 0.9, b's below it, so a's would flag the sentence and b's does not
    set_cutoff(WIKI_A, 0.95)
    set_cutoff(WIKI_B, 0.4)
    try:
        got = a.check(doc)
        cited = [c for s in got["sentences"] for c in s["citations"]]
        flags = [f for s in got["sentences"] for f in s["flags"]]
        check(len(cited) == 1 and cited[0].get("cutoff") == 0.4, f"the citation is held to b's cutoff, 0.4 ({cited})")
        check(not any("does not clearly match" in f for f in flags), f"relevance 0.9 clears b's cutoff: no flag ({flags})")
        check(got.get("cutoff") == 0.95, f"the check's own cutoff stays a's, 0.95 ({got.get('cutoff')})")
    finally:
        set_cutoff(WIKI_A, None)
        set_cutoff(WIKI_B, None)
    # a knowledge base of the cited wiki that cannot be read refuses the check: it is never read as one with no papers
    held = documents.Kb.conn

    class Locked:
        def execute(self, *args, **kwargs):
            raise documents.sqlite3.OperationalError("database is locked")

    documents.Kb.conn = lambda kb: Locked() if kb.wiki.name == "b" else held(kb)
    try:
        a.check(doc)
        check(False, "check refuses when b's knowledge base cannot be read")
    except documents.DocumentError as exc:
        check(exc.status == 503 and "wiki 'b'" in str(exc), f"check names the wiki it could not read ({exc.status}: {exc})")
    finally:
        documents.Kb.conn = held


def test_legacy_entry_uses_document_wiki() -> None:
    print("test_legacy_entry_uses_document_wiki")
    docs = documents.Documents(config.load(WIKI_A))
    check(docs.wiki_of({"id": "smith-2020"}, {"wiki": "b"}) == "b", "an entry without wiki takes the document's")
    check(docs.wiki_of({"id": "smith-2020"}, {}) == "a", "with neither, the wiki that opened it")
    check(docs.wiki_of({"id": "smith-2020", "wiki": "b"}, {"wiki": "a"}) == "b", "the entry's own wiki comes first")


def test_unknown_wiki_named() -> None:
    print("test_unknown_wiki_named")
    add_paper(WIKI_A, "smith-2020", "Smith", 2020, "10.1/a")
    add_passage(WIKI_A, "smith-2020#p1", "Neurons in auditory cortex respond to sounds during running.")
    docs = documents.Documents(config.load(WIKI_A))
    doc = docs.create("Unknown wiki")["id"]
    docs.edit(doc, [{"op": "insert", "after": "end", "markdown": "Auditory cortex neurons respond to sounds while animals run [@smith-2020#p1]."}])
    folder = config.documents_root() / doc
    documents.Documents._write(folder / "refs.json", '[{"id": "smith-2020", "wiki": "gone", "citekey": "smith-2020", "title": "A paper"}]\n')
    got = docs.check(doc)
    flags = [f for s in got["sentences"] for f in s["flags"]]
    want = "smith-2020: cited from wiki 'gone', which is not on this computer"
    check(want in flags, f"the wiki is named ({flags})")
    cited = [c for s in got["sentences"] for c in s["citations"]]
    check(cited and "relevance" not in cited[0] and cited[0].get("wiki") == "gone", f"nothing is scored ({cited})")


def test_edit_refuses_clash() -> None:
    print("test_edit_refuses_clash")
    add_paper(WIKI_A, "smith-2020", "Smith", 2020, "10.1/a")
    add_paper(WIKI_B, "smith-2020", "Smith", 2021, "10.1/b")
    a, b = documents.Documents(config.load(WIKI_A)), documents.Documents(config.load(WIKI_B))
    doc = a.create("Edit refuses clash")["id"]
    with no_lookup():
        a.cite(doc, citekey="smith-2020")
    a.edit(doc, [{"op": "insert", "after": "end", "markdown": "A sentence that cites a paper of b."}])
    block = a.outline(doc)["blocks"][-1]["id"]
    draft = config.documents_root() / doc / "draft.html"
    before = draft.read_text(encoding="utf-8")
    # a "cite" operation makes the citation itself; an inserted [@key] in Markdown becomes one only through Pandoc
    insert = {"op": "cite", "block": block, "after": "paper of b", "citation": "[@smith-2020]"}
    try:
        with no_lookup():
            b.edit(doc, [insert])
        check(False, "edit from b refuses [@smith-2020] that names a's paper")
    except documents.DocumentError as exc:
        want = "smith-2020 in this document is a paper of wiki 'a'; this wiki's smith-2020 is [@smith-2020-2] in this document"
        check(exc.status == 409 and want in str(exc), f"edit from b is refused and names b's key ({exc.status}: {exc})")
    check(draft.read_text(encoding="utf-8") == before, "the draft is left as it was")
    refs = a._refs(config.documents_root() / doc)
    check([(r.get("id"), r.get("wiki")) for r in refs] == [("smith-2020", "a"), ("smith-2020-2", "b")],
          f"the refusal added b's entry ({[(r.get('id'), r.get('wiki')) for r in refs]})")
    # the agent retries with the key the refusal named: the citation is made, and it is b's paper
    b.edit(doc, [dict(insert, citation="[@smith-2020-2]")])
    check('data-cite="smith-2020-2"' in draft.read_text(encoding="utf-8"), "the retry with b's key is made")
    before = draft.read_text(encoding="utf-8")
    a.edit(doc, [insert])
    check('data-cite="smith-2020"' in draft.read_text(encoding="utf-8"), "the same citation from a is made")
    # a citation taken out of one block and put into another keeps the document's count: it is still an insert
    a.edit(doc, [{"op": "insert", "after": "end", "markdown": "Another sentence about the paper of b."}])
    blocks = [x["id"] for x in a.outline(doc)["blocks"]]
    before = draft.read_text(encoding="utf-8")
    moved = [{"op": "replace", "block": block, "markdown": "A sentence that cites a paper of b."},
             {"op": "cite", "block": blocks[-1], "after": "the paper of b", "citation": "[@smith-2020]"}]
    try:
        b.edit(doc, moved)
        check(False, "edit from b refuses [@smith-2020] moved to another block")
    except documents.DocumentError as exc:
        check(exc.status == 409, f"edit from b that moves [@smith-2020] is refused ({exc.status}: {exc})")
    check(draft.read_text(encoding="utf-8") == before, "the draft is left as it was after the moved citation")
    # a block rewritten with a claim that cites the same key keeps the document's count: it is still written, so refused
    rewrite = [{"op": "replace", "block": blocks[-1], "markdown": "A new claim about the paper of b [@smith-2020#p2]."}]
    try:
        b.edit(doc, rewrite)
        check(False, "edit from b refuses a rewritten block that cites [@smith-2020]")
    except documents.DocumentError as exc:
        check(exc.status == 409, f"edit from b that rewrites a block citing [@smith-2020] is refused ({exc.status}: {exc})")
    check(draft.read_text(encoding="utf-8") == before, "the draft is left as it was after the rewritten block")
    # a knowledge base that cannot be read refuses the edit: the clash guard is never skipped
    held = documents.connect

    def locked(*args, **kwargs):
        raise documents.sqlite3.OperationalError("database is locked")

    documents.connect = locked
    try:
        b.edit(doc, [{"op": "cite", "block": blocks[-1], "after": "the paper of b", "citation": "[@smith-2020]"}])
        check(False, "edit from b refuses when b's knowledge base cannot be read")
    except (documents.DocumentError, documents.sqlite3.OperationalError) as exc:
        check(True, f"edit from b is refused when its knowledge base cannot be read ({exc})")
    finally:
        documents.connect = held
    check(draft.read_text(encoding="utf-8") == before, "the draft is left as it was when the knowledge base cannot be read")


SERVICE: list[str] = []  # the address of the one service the folder-route tests share, once started


def folder_call(body: dict) -> tuple[int, dict]:
    """PUT /api/documents/folder on a service made by create_app with wiki a alone, started on first use."""
    import json
    import socket
    import threading
    import time
    import urllib.error
    import urllib.request

    from litwik import service, servicetoken

    if not SERVICE:
        import uvicorn

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = service.create_app({"a": config.load(WIKI_A)}, port)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        SERVICE.append(f"http://127.0.0.1:{port}")
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(urllib.request.Request(SERVICE[0] + "/api/health", headers=servicetoken.header()), timeout=5):
                    break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.2)
    req = urllib.request.Request(SERVICE[0] + "/api/documents/folder", data=json.dumps(body).encode("utf-8"), method="PUT",
                                 headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:  # an answer that is not JSON (no such route): its text, for the message
        return status, {"error": raw.decode("utf-8", "replace")}


def test_folder_route_sets_root() -> None:
    print("test_folder_route_sets_root")
    held = os.environ.pop("LITWIK_DOCUMENTS", None)  # the settings file decides here
    try:
        status, got = folder_call({"dir": str(T / "new")})
        check(status == 200, f"the folder is set ({status} {got})")
        check(got.get("folder") == str(T / "new"), f"the answer names the folder ({got.get('folder')})")
        check(got.get("not_reloaded") == [], f"every wiki was reloaded ({got.get('not_reloaded')})")
        check(config.documents_root() == T / "new", "settings.toml holds the folder")
    finally:
        if held is not None:
            os.environ["LITWIK_DOCUMENTS"] = held
        config.settings_file().unlink(missing_ok=True)


def test_folder_route_names_unreadable_wiki() -> None:
    """A served wiki whose wiki.toml is gone when the folder changes: the route still answers, names it in
    not_reloaded, and the folder is set."""
    print("test_folder_route_names_unreadable_wiki")
    folder_call({"dir": ""})  # the shared service is running before a's wiki.toml is moved away
    aside = WIKI_A.with_name("wiki.toml.aside")
    WIKI_A.rename(aside)
    try:
        status, got = folder_call({"dir": str(T / "newer")})
        check(status == 200, f"the folder is set although a's wiki.toml is gone ({status} {got})")
        check(got.get("not_reloaded") == ["a"], f"a is named as not reloaded ({got.get('not_reloaded')})")
    finally:
        aside.rename(WIKI_A)
        config.settings_file().unlink(missing_ok=True)


def test_folder_route_refuses_relative() -> None:
    print("test_folder_route_refuses_relative")
    status, got = folder_call({"dir": "docs"})
    check(status == 400, f"a relative folder is refused ({status})")
    check(got.get("error") == "give the documents folder's full path, or leave it empty for the default", f"with the setting's words ({got})")


def test_folder_route_refuses_missing() -> None:
    print("test_folder_route_refuses_missing")
    existed = config.settings_file().exists()
    status, got = folder_call({})
    check(status == 400, f"a request with no dir is refused ({status} {got})")
    check(not existed and not config.settings_file().exists(), "the settings file is not created")


if __name__ == "__main__":
    test_root_default()
    test_root_from_settings()
    test_root_env_wins()
    test_bad_settings_kept()
    test_two_wikis_one_folder()
    test_doctor_documents()
    test_document_seen_from_both()
    test_bad_refs_refuses()
    test_dangling_link_refuses()
    test_parallel_cites_both_kept()
    test_reads_hold_the_lock()
    test_parallel_creates()
    test_cite_tags_wiki()
    test_cite_key_taken_by_other_wiki()
    test_doi_cite_from_two_wikis()
    test_check_uses_entry_wiki()
    test_legacy_entry_uses_document_wiki()
    test_unknown_wiki_named()
    test_edit_refuses_clash()
    test_figure_name_taken_by_other_wiki()
    test_folder_route_sets_root()
    test_folder_route_names_unreadable_wiki()
    test_folder_route_refuses_relative()
    test_folder_route_refuses_missing()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
