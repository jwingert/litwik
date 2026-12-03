"""Tests for published wikis: a wiki.toml with `mode = "published"` opens its database read-only, and
release.strip copies a database without the builder's own rows (paid facet answers, spend data), and release.publish
writes a release folder (a stripped database, the pages, the figures they use, the PDFs) that `litwik serve` reads.

Run:  litwik's Python:  python tests/test_release.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME) and small wikis made
there, each with a database from build.SCHEMA plus facets.DDL. No model is loaded and nothing goes over the network.
Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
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


# ------------------------------------------------------------------ publish: a release folder
def make_published_source(name: str) -> "config.Wiki":
    """A builder wiki `name` for the publish tests: one passage whose image is raw/assets/smith-2020/smith-2020-fig1.jpg,
    a source page that embeds smith-2020-fig3.png, an unreferenced smith-2020-fig9.jpg, and one paper with its PDF."""
    toml = make_wiki(name)
    root = toml.parent
    db = T / "kb" / name / f"{name}.sqlite"
    make_db(db)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO passages (pid, citekey, kind, text, image) VALUES "
                 "('p1', 'smith-2020', 'figure', 'figure legend', 'smith-2020/smith-2020-fig1.jpg')")
    conn.execute("INSERT INTO papers (citekey, title) VALUES ('smith-2020', 'A paper')")
    conn.commit()
    conn.close()
    (root / "index.md").write_text("# Index\n", encoding="utf-8")
    (root / "wiki" / "sources").mkdir(parents=True)
    (root / "wiki" / "sources" / "smith-2020.md").write_text("# Smith 2020\n\n![[smith-2020-fig3.png]]\n", encoding="utf-8")
    assets = root / "raw" / "assets" / "smith-2020"
    assets.mkdir(parents=True)
    for fig in ("smith-2020-fig1.jpg", "smith-2020-fig9.jpg", "smith-2020-fig3.png"):
        (assets / fig).write_bytes(b"image " + fig.encode())
    (root / "raw" / "papers").mkdir(parents=True)
    (root / "raw" / "papers" / "smith-2020.pdf").write_bytes(b"%PDF-1.4 test")
    (root / "discovery").mkdir()
    (root / "discovery" / "facet-tags.jsonl").write_text(
        json.dumps({"key": "W1", "tags": ["a/b"], "usd": 0.4, "total_cost": 1}) + "\n", encoding="utf-8")
    return config.load(toml)


def refusal(wiki, to: Path) -> str | None:
    """The message of the ReleaseError publish raises, or None when it does not raise one."""
    try:
        release.publish(wiki, to)
    except release.ReleaseError as exc:
        return str(exc)
    return None


def test_release_layout() -> None:
    print("test_release_layout")
    wiki = make_published_source("layout")
    to = T / "rel" / "layout"
    folder = release.publish(wiki, to)
    rid = release.current(to)
    check(rid is not None and (to / "releases" / rid).is_dir(), f"release.current(to) names a folder in releases ({rid})")
    check(rid is not None and folder == to / "releases" / rid, f"publish returns that folder ({folder})")
    published = config.load(to / "releases" / str(rid) / "wiki.toml")
    check(published.read_only is True, f"its wiki.toml loads with read_only == True ({published.read_only})")
    conn = common.connect(published.db_path)
    try:
        n = conn.execute("SELECT count(*) FROM passages").fetchone()[0]
    finally:
        conn.close()
    check(n == 1, f"connect on its database reads 1 passage ({n})")
    manifest = json.loads((to / "releases" / str(rid) / "manifest.json").read_text(encoding="utf-8"))
    check(manifest.get("release") == rid and manifest.get("pdfs") == 1, f"manifest names the release and 1 PDF ({manifest})")
    check((to / ".litwik-releases").is_file() and not (to / ".lock").exists(), "the marker is made and the lock is gone")
    tags = (to / "releases" / str(rid) / "discovery" / "facet-tags.jsonl").read_text(encoding="utf-8")
    check(json.loads(tags) == {"key": "W1", "tags": ["a/b"]}, f"the Library's tags ship without usd or cost keys ({tags.strip()})")


def test_release_ships_referenced_figures_only() -> None:
    print("test_release_ships_referenced_figures_only")
    wiki = make_published_source("figures")
    to = T / "rel" / "figures"
    folder = release.publish(wiki, to)
    shipped = sorted(p.name for p in (folder / "raw" / "assets" / "smith-2020").iterdir())
    check(shipped == ["smith-2020-fig1.jpg", "smith-2020-fig3.png"], f"the release holds fig1.jpg and fig3.png only ({shipped})")


def test_failed_release_keeps_previous() -> None:
    print("test_failed_release_keeps_previous")
    wiki = make_published_source("failed")
    to = T / "rel" / "failed"
    release.publish(wiki, to)
    first = release.current(to)
    real = release.strip

    def broken(src, dest):
        raise release.ReleaseError("stand-in strip failed")

    release.strip = broken
    try:
        message = refusal(wiki, to)
    finally:
        release.strip = real
    check(message is not None, f"publish raises ReleaseError ({message!r})")
    check(release.current(to) == first, f"current still names the first release ({release.current(to)})")
    left = sorted(p.name for p in (to / "releases").glob("*.partial"))
    check(not left, f"no *.partial remains ({left})")


def test_release_refused_while_run_going() -> None:
    print("test_release_refused_while_run_going")
    wiki = make_published_source("running")
    runs_dir = wiki.kb_dir / "runs"
    runs_dir.mkdir(parents=True)
    started = datetime.now().astimezone().isoformat()
    (runs_dir / "status.json").write_text(json.dumps({"state": "running", "started": started}), encoding="utf-8")
    to = T / "rel" / "running"
    message = refusal(wiki, to)
    check(message is not None and "release when it ends" in message, f"raises ReleaseError with 'release when it ends' ({message!r})")
    check(not (to / "current").exists(), "to/current does not exist")


def test_release_refuses_foreign_folder() -> None:
    print("test_release_refuses_foreign_folder")
    wiki = make_published_source("foreign")
    to = T / "rel" / "foreign"
    to.mkdir(parents=True)
    (to / "notes.txt").write_text("my notes\n", encoding="utf-8")
    message = refusal(wiki, to)
    check(message is not None, f"raises ReleaseError ({message!r})")
    check((to / "notes.txt").read_text(encoding="utf-8") == "my notes\n", "notes.txt is unchanged")
    check(sorted(p.name for p in to.iterdir()) == ["notes.txt"], "nothing else is written into to")


def test_release_keeps_current_previous_and_serving() -> None:
    print("test_release_keeps_current_previous_and_serving")
    wiki = make_published_source("prune")
    to = T / "rel" / "prune"
    release.publish(wiki, to)
    first = release.current(to)
    (to / "serving").write_text(f"{first}\n", encoding="utf-8")
    release.publish(wiki, to)
    release.publish(wiki, to)
    kept = sorted(p.name for p in (to / "releases").iterdir())
    check(len(kept) == 3 and first in kept, f"3 folders remain, the served one among them ({kept})")
    (to / "serving").unlink()
    last = release.publish(wiki, to)
    kept = sorted(p.name for p in (to / "releases").iterdir())
    check(len(kept) == 2, f"after a fourth with serving removed, 2 remain ({kept})")
    check(release.current(to) == last.name, f"current names the last release ({release.current(to)})")


def test_two_releases_in_one_second() -> None:
    print("test_two_releases_in_one_second")
    wiki = make_published_source("second")
    to = T / "rel" / "second"
    fixed = datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is None else fixed.astimezone(tz)

    real = release.datetime
    release.datetime = Frozen
    try:
        a = release.publish(wiki, to).name
        b = release.publish(wiki, to).name
    finally:
        release.datetime = real
    check(a != b, f"two different ids ({a}, {b})")
    check(bool(release.RID.match(a)) and bool(release.RID.match(b)), "both match RID")


def test_release_unreadable_serving_prunes_nothing() -> None:
    print("test_release_unreadable_serving_prunes_nothing")
    wiki = make_published_source("unreadable")
    to = T / "rel" / "unreadable"
    for _ in range(3):
        release.publish(wiki, to)
    before = sorted(p.name for p in (to / "releases").iterdir())
    (to / "serving").mkdir()  # reading it fails with an error that is not FileNotFoundError
    last = release.publish(wiki, to)
    kept = sorted(p.name for p in (to / "releases").iterdir())
    check(kept == sorted(before + [last.name]), f"no release is pruned when serving cannot be read ({before} -> {kept})")
    check(release.current(to) == last.name, f"the new release is current ({release.current(to)})")


def test_release_skips_symlinked_wiki_folder() -> None:
    print("test_release_skips_symlinked_wiki_folder")
    wiki = make_published_source("linkedpages")
    outside = T / "outside-pages"
    (outside / "sub").mkdir(parents=True)
    (outside / "external.md").write_text("# external\n", encoding="utf-8")
    (outside / "sub" / "deep.md").write_text("# deep\n", encoding="utf-8")
    try:
        (wiki.root / "wiki" / "linked").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        print(f"  skip  symlinks are not available ({exc})")
        return
    folder = release.publish(wiki, T / "rel" / "linkedpages")
    check(not (folder / "wiki" / "linked").exists(), "no page reached through a symlinked folder ships")
    check((folder / "wiki" / "sources" / "smith-2020.md").is_file(), "the wiki's own page ships")

    wiki2 = make_published_source("linkedwiki")
    shutil.rmtree(wiki2.root / "wiki")
    (wiki2.root / "wiki").symlink_to(outside, target_is_directory=True)
    folder = release.publish(wiki2, T / "rel" / "linkedwiki")
    check(not (folder / "wiki").exists(), "a symlinked wiki folder ships no page")


def test_release_figure_alias_keeps_path() -> None:
    print("test_release_figure_alias_keeps_path")
    wiki = make_published_source("alias")
    assets = wiki.root / "raw" / "assets"
    (assets / "smith-2020").rename(assets / "shared")
    try:
        (assets / "smith-2020").symlink_to(assets / "shared", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        print(f"  skip  symlinks are not available ({exc})")
        return
    folder = release.publish(wiki, T / "rel" / "alias")
    got = folder / "raw" / "assets" / "smith-2020"
    check((got / "smith-2020-fig1.jpg").is_file() and (got / "smith-2020-fig3.png").is_file(),
          f"figures ship at the path the references name ({sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*.*g'))})")
    check(not (folder / "raw" / "assets" / "shared").exists(), "nothing ships under the alias target's name")


def test_release_lock_errors() -> None:
    print("test_release_lock_errors")
    wiki = make_published_source("lockerr")
    to = T / "rel" / "lockerr"
    real_open = os.open

    def denied(path, *args, **kwargs):
        if str(path).endswith(".lock"):
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, *args, **kwargs)

    os.open = denied
    try:
        message = refusal(wiki, to)
    finally:
        os.open = real_open
    lock = to / ".lock"
    check(message == f"a release into {to} is already running (delete {lock} if none is)",
          f"a lock that cannot be made raises the exact ReleaseError ({message!r})")
    check(not (to / "current").exists(), "to/current does not exist")

    real_unlink = Path.unlink

    def stuck(self, *args, **kwargs):
        if self.name == ".lock":
            raise PermissionError(13, "Permission denied", str(self))
        return real_unlink(self, *args, **kwargs)

    Path.unlink = stuck
    error = None
    try:
        folder = release.publish(wiki, to)
    except Exception as exc:  # noqa: BLE001 - the check reports it
        error, folder = exc, None
    finally:
        Path.unlink = real_unlink
    check(error is None and folder is not None, f"a lock that cannot be deleted after the commit only warns ({error!r})")
    check(folder is not None and release.current(to) == folder.name, f"the release is current ({release.current(to)})")
    (to / ".lock").unlink(missing_ok=True)


def test_release_counts_each_pdf_once() -> None:
    print("test_release_counts_each_pdf_once")
    wiki = make_published_source("pdfonce")
    conn = sqlite3.connect(wiki.db_path)
    conn.execute("INSERT INTO papers (citekey, title) VALUES ('smith-2020-preprint', 'Its preprint as a paper')")
    conn.commit()
    conn.close()
    (wiki.root / "raw" / "papers" / "smith-2020-preprint.pdf").write_bytes(b"%PDF-1.4 preprint")
    folder = release.publish(wiki, T / "rel" / "pdfonce")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    shipped = sorted(p.name for p in (folder / "raw" / "papers").iterdir())
    check(shipped == ["smith-2020-preprint.pdf", "smith-2020.pdf"] and manifest.get("pdfs") == 2,
          f"two PDF files ship and count 2 ({shipped}, pdfs={manifest.get('pdfs')})")


def test_release_prune_metadata_error_warns() -> None:
    print("test_release_prune_metadata_error_warns")
    import contextlib
    import io
    wiki = make_published_source("prunestat")
    to = T / "rel" / "prunestat"
    for _ in range(3):
        release.publish(wiki, to)
    real_is_dir, real_prune = Path.is_dir, release._prune

    def denied(self, *args, **kwargs):
        if self.parent.name == "releases" and self.parent.parent == to:
            raise PermissionError(13, "Permission denied", str(self))
        return real_is_dir(self, *args, **kwargs)

    def prune(*args, **kwargs):  # an entry's metadata cannot be read while pruning
        Path.is_dir = denied
        try:
            return real_prune(*args, **kwargs)
        finally:
            Path.is_dir = real_is_dir

    err = io.StringIO()
    release._prune = prune
    error = folder = None
    try:
        with contextlib.redirect_stderr(err):
            folder = release.publish(wiki, to)
    except Exception as exc:  # noqa: BLE001 - the check reports it
        error = exc
    finally:
        release._prune = real_prune
    check(error is None and folder is not None, f"an entry that cannot be read only warns ({error!r})")
    check("warning: could not prune" in err.getvalue(), f"the warning is printed ({err.getvalue().strip()!r})")
    check(folder is not None and release.current(to) == folder.name, f"the release is current ({release.current(to)})")


def test_failed_release_cleanup_error_warns() -> None:
    print("test_failed_release_cleanup_error_warns")
    import contextlib
    import io
    wiki = make_published_source("cleanfail")
    to = T / "rel" / "cleanfail"
    release.publish(wiki, to)
    first = release.current(to)
    real_strip, real_rmtree = release.strip, shutil.rmtree

    def broken(src, dest):
        real_strip(src, dest)
        raise release.ReleaseError("stand-in strip failed")

    def stuck(path, ignore_errors=False, *args, **kwargs):
        if not ignore_errors:
            raise PermissionError(13, "Permission denied", str(path))

    err = io.StringIO()
    release.strip, release.shutil.rmtree = broken, stuck
    try:
        with contextlib.redirect_stderr(err):
            message = refusal(wiki, to)
    finally:
        release.strip, release.shutil.rmtree = real_strip, real_rmtree
    left = sorted(p.name for p in (to / "releases").glob("*.partial"))
    check(message == "stand-in strip failed", f"the publication failure is raised ({message!r})")
    check(bool(left) and f"warning: could not delete {to / 'releases' / left[0]}" in err.getvalue(),
          f"the folder left behind is named in a warning ({err.getvalue().strip()!r})")
    check(release.current(to) == first, f"current still names the first release ({release.current(to)})")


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
    test_release_layout()
    test_release_ships_referenced_figures_only()
    test_failed_release_keeps_previous()
    test_release_refused_while_run_going()
    test_release_refuses_foreign_folder()
    test_release_keeps_current_previous_and_serving()
    test_two_releases_in_one_second()
    test_release_unreadable_serving_prunes_nothing()
    test_release_skips_symlinked_wiki_folder()
    test_release_figure_alias_keeps_path()
    test_release_lock_errors()
    test_release_counts_each_pdf_once()
    test_release_prune_metadata_error_warns()
    test_failed_release_cleanup_error_warns()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)
