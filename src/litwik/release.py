"""Releases of a wiki for the lab server: a copy of its database without the builder's own rows, and the release
folder `litwik serve` reads.

strip() copies a builder database into a new file and leaves out what never leaves the builder's computer: paid facet
answers, spend data, calibration and screening work, the paper-document index, and the meta rows the server does not
need. The source is opened read-only and is never written.

Kept as they are: `cand_emb` (works.similar reads it for works that are not kept, works.py:305-324), and
`candidates.reason`, `candidates.audit` and the `claims` columns `model`, `verifier` and `support_note` (D15).

publish() writes one release into a folder litwik owns (it holds `.litwik-releases`): releases/<id>/ with the stripped
database, the pages, the figures they use, the PDFs, the Library's tags, a wiki.toml with `mode = "published"` and a
manifest. The file `current` names the release to serve; writing it is the commit point. The builder's database and
wiki folder are only read.

  litwik release --to DIR [--no-pdfs]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from . import common, config, runs, search, tomlfile


class ReleaseError(Exception):
    """A release step refused or failed; nothing of it is left behind."""


# Tables whose rows are the builder's own work: emptied in the copy (the table stays, with its schema).
BUILDER_ROWS = ("facet_qa", "facet_answers", "facet_requests", "pair_qa", "calib", "dedupe_prior", "preprint_links",
                "work_links", "screen_items", "screen_rounds", "paper_docs", "paper_docs_state", "paperdoc_codes",
                "paperdoc_vecs")
# Virtual tables dropped and made again empty, so no index of the builder's text stays in their shadow tables.
BUILDER_VIRTUAL = ("paper_docs_fts",)
# The only meta keys a release keeps.
META_KEPT = ("built", "embed_model", "embed_text", "wiki_embed_model", "novelty_cutoff", "novelty_calibration",
             "vectors:passage")


def _quick_check(conn: sqlite3.Connection) -> str:
    """The first line of `PRAGMA quick_check` (`ok` for a sound database)."""
    return conn.execute("PRAGMA quick_check").fetchone()[0]


def _load_vec(conn: sqlite3.Connection) -> None:
    import sqlite_vec

    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)


def _exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None


def strip(src: Path, dest: Path) -> dict:
    """Write to `dest` a copy of the database `src` without the builder's own rows; `src` is never written.

    Returns {"bytes": size of dest, "removed": {table: rows removed}, "meta": the kept meta keys, sorted}.
    Raises ReleaseError when `dest` exists or the copy fails its quick_check; a failure leaves no staging file and,
    once the copy into `dest` began, no `dest`.
    """
    src, dest = Path(src), Path(dest)
    if dest.exists():
        raise ReleaseError(f"{dest} already exists")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, staging_name = tempfile.mkstemp(prefix=dest.name + ".", suffix=".staging", dir=dest.parent)
    os.close(fd)
    staging = Path(staging_name)
    src_conn = staging_conn = dest_conn = None
    writing_dest = False
    try:
        try:
            src_conn = sqlite3.connect(f"file:{quote(src.as_posix())}?mode=ro", uri=True)
            staging_conn = sqlite3.connect(staging)
            _load_vec(staging_conn)
            src_conn.backup(staging_conn)

            removed: dict[str, int] = {}
            for name in BUILDER_ROWS:
                if not _exists(staging_conn, name):
                    continue
                removed[name] = staging_conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                staging_conn.execute(f'DELETE FROM "{name}"')

            virtual = list(BUILDER_VIRTUAL)
            # passages_vec is emptied only when search reads the signs instead; a legacy ("vec0") wiki keeps its vectors.
            if search.has_vectors(staging_conn) == "signs":
                virtual.append("passages_vec")
            for name in virtual:
                row = staging_conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()
                if row is None:
                    continue
                staging_conn.execute(f'DROP TABLE "{name}"')
                staging_conn.execute(row[0])

            marks = ", ".join("?" for _ in META_KEPT)
            staging_conn.execute(f"DELETE FROM meta WHERE key NOT IN ({marks})", META_KEPT)
            kept = sorted(r[0] for r in staging_conn.execute("SELECT key FROM meta"))

            for table in ("passages_fts", "wiki_fts"):
                if _exists(staging_conn, table):
                    staging_conn.execute(f'INSERT INTO "{table}"("{table}") VALUES(\'optimize\')')

            staging_conn.commit()
            writing_dest = True
            staging_conn.execute("VACUUM INTO ?", (str(dest),))

            dest_conn = sqlite3.connect(f"file:{quote(dest.as_posix())}?mode=ro", uri=True)
            _load_vec(dest_conn)
            result = _quick_check(dest_conn)
            if result != "ok":
                raise ReleaseError(f"quick_check failed on {dest}")
            return {"bytes": dest.stat().st_size, "removed": removed, "meta": kept}
        finally:
            try:
                for conn in (dest_conn, staging_conn, src_conn):
                    if conn is not None:
                        conn.close()
            finally:
                staging.unlink(missing_ok=True)
    except BaseException:
        # Also reached when the cleanup above fails, so a rerun is never refused by a half-made dest.
        if writing_dest:
            dest.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------------------------------- publish: a release folder
RID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
MARKER = ".litwik-releases"  # a release folder holding this file is litwik's own
EMBED = re.compile(r"!\[\[([^\]|/\\:]+\.(?:jpg|jpeg|png|gif))")  # a figure a page embeds: ![[<citekey>-fig2.jpg]]
CITEKEY = re.compile(r"^[A-Za-z0-9._-]+$")
# the Library's tags (works.Works._tags_file), relative to the wiki folder. Do 8 reads "the file the Library tags route
# reads"; that file is under wiki.root, not wiki.kb_dir, and the published Library reads it at the same path under the
# release folder, so it ships to part/discovery, not part/kb.
TAGS = Path("discovery") / "facet-tags.jsonl"
PRIVATE_KEY = re.compile(r"usd|cost")  # keys of a tags line that say what the builder paid


def current(to: Path) -> str | None:
    """The release `to/current` names, when it is a release id whose folder is in `to/releases`; else None."""
    try:
        rid = (Path(to) / "current").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return rid if RID.match(rid) and (Path(to) / "releases" / rid).is_dir() else None


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _refuse(wiki: config.Wiki, to: Path) -> None:
    """The checks before a release takes the lock: raises ReleaseError with a one-line reason."""
    where = to.resolve()
    for folder in (wiki.root, wiki.kb_dir, config.home()):
        if _inside(where, Path(folder).resolve()):
            raise ReleaseError(f"{to} is inside {folder}; release into a folder of its own")
    if to.exists() and (not to.is_dir() or any(to.iterdir())) and not (to / MARKER).is_file():
        raise ReleaseError(f"{to} is not empty and is not a litwik release folder (it has no {MARKER})")
    if (to / "releases").is_symlink():
        raise ReleaseError(f"{to / 'releases'} is a symlink; a release folder keeps its releases in it")
    latest = runs.status(wiki)["latest"]
    if isinstance(latest, dict) and latest.get("state") == "running" and not latest.get("stale"):
        raise ReleaseError(f"a run of {wiki.name} is going; release when it ends")


def _copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _through_symlink(path: Path, top: Path) -> bool:
    """True when `path` or a folder between it and `top` is a symlink."""
    while path != top and top in path.parents:
        if path.is_symlink():
            return True
        path = path.parent
    return False


def _copy_pages(wiki: config.Wiki, part: Path) -> list[Path]:
    """index.md and every *.md under wiki/, at their paths relative to the wiki folder; symlinks are skipped.
    Returns the copies."""
    found = [wiki.root / "index.md"]
    pages = wiki.root / "wiki"
    if pages.is_dir() and not pages.is_symlink():
        found += sorted(pages.rglob("*.md"))
    copied = []
    for page in found:
        if not page.is_file() or _through_symlink(page, wiki.root):
            continue
        dest = part / page.relative_to(wiki.root)
        _copy(page, dest)
        copied.append(dest)
    return copied


def _relative(path: Path, bases: tuple[Path, ...]) -> Path | None:
    """`path` relative to the first of `bases` it lies under (no '..'); None when under none."""
    for base in bases:
        try:
            rel = path.relative_to(base)
        except ValueError:
            continue
        if rel.parts and ".." not in rel.parts:
            return rel
    return None


def _copy_figures(wiki: config.Wiki, part: Path, pages: list[Path]) -> int:
    """The figures the stripped database and the copied pages use, into part/raw/assets at their paths relative to
    raw/assets. Returns how many distinct references give no file inside raw/assets."""
    assets = wiki.root / "raw" / "assets"
    real = assets.resolve()
    conn = sqlite3.connect(f"file:{quote((part / 'kb' / f'{wiki.name}.sqlite').as_posix())}?mode=ro", uri=True)
    try:
        stored = [r[0] for r in conn.execute("SELECT DISTINCT image FROM passages WHERE image IS NOT NULL AND image != ''")]
    finally:
        conn.close()
    refs: dict[tuple[str, str], Path | None] = {}
    for value in stored:
        refs[("image", value)] = common.figure_path(value, assets)
    folders = [f for f in assets.iterdir() if f.is_dir()] if assets.is_dir() else []
    for page in pages:
        for name in EMBED.findall(page.read_text(encoding="utf-8", errors="replace")):
            if ("embed", name) in refs:
                continue
            # as the /asset route finds it: raw/assets/<folder>/<name>, the name starting with "<folder>-"
            refs[("embed", name)] = next((f / name for f in folders if name.startswith(f.name + "-") and (f / name).is_file()), None)
    missing = 0
    for path in refs.values():
        rel = _relative(path, (assets, real)) if path is not None else None
        if rel is None or path.is_symlink() or not path.is_file() or not _inside(path.resolve(), real):
            missing += 1
            continue
        # the path the reference names, not the resolved one: the database and the pages still name it
        dest = part / "raw" / "assets" / rel
        if not dest.exists():
            _copy(path, dest)
    return missing


def _copy_pdfs(wiki: config.Wiki, part: Path) -> int:
    """raw/papers/<citekey>.pdf and <citekey>-preprint.pdf of each paper in the stripped database; returns the count."""
    conn = sqlite3.connect(f"file:{quote((part / 'kb' / f'{wiki.name}.sqlite').as_posix())}?mode=ro", uri=True)
    try:
        keys = [r[0] for r in conn.execute("SELECT citekey FROM papers") if isinstance(r[0], str) and CITEKEY.match(r[0])]
    finally:
        conn.close()
    # each file once: the preprint of `smith` is also the PDF of a paper whose citekey is `smith-preprint`
    names = sorted({name for key in keys for name in (f"{key}.pdf", f"{key}-preprint.pdf")})
    n = 0
    for name in names:
        src = wiki.root / "raw" / "papers" / name
        if src.is_file() and not src.is_symlink():
            _copy(src, part / "raw" / "papers" / name)
            n += 1
    return n


def _copy_tags(wiki: config.Wiki, part: Path) -> None:
    """The Library's tags file without any key that says what the builder paid (`usd`, `cost` in its name)."""
    src = wiki.root / TAGS
    if not src.is_file() or src.is_symlink():
        return
    lines = []
    for line in src.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if isinstance(row, dict):
            row = {k: v for k, v in row.items() if not PRIVATE_KEY.search(k)}
        lines.append(json.dumps(row, ensure_ascii=False))
    dest = part / TAGS
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def _wiki_toml(wiki: config.Wiki) -> str:
    f = tomlfile.fmt
    return "\n".join([
        f"name = {f(wiki.name)}", f"title = {f(wiki.title)}", f"mode = {f('published')}", "",
        "[kb]", f"dir = {f('kb')}", f"hf_home = {f(str(Path(os.path.abspath(wiki.hf_home))))}", "",
        "[models]", f"embed = {f(wiki.embed_model)}", f"rerank = {f(wiki.rerank_model)}", "",
        "[layers]", f"wiki = {f(wiki.builds_wiki())}", "",
        "[search]", f"leave_out = {f(list(wiki.left_out))}", ""])


def _prune(to: Path, keep: set[str]) -> None:
    """Delete every release folder but those in `keep`, and every leftover *.partial; a failure only warns."""
    releases = to / "releases"
    try:
        entries = sorted(releases.iterdir())
    except OSError as exc:
        print(f"warning: could not prune {releases}: {exc}", file=sys.stderr)
        return
    for entry in entries:
        if entry.name in keep:
            continue
        try:  # is_dir() can raise too (a PermissionError on the entry)
            if not (entry.is_dir() or entry.name.endswith(".partial")):
                continue
            shutil.rmtree(entry)
        except OSError as exc:
            print(f"warning: could not prune {entry}: {exc}", file=sys.stderr)


def publish(wiki: config.Wiki, to: Path, pdfs: bool = True) -> Path:
    """Write a release of `wiki` into the release folder `to` and make it current; returns its folder.

    Raises ReleaseError when `to` is not a folder to release into, a run of the wiki is going, or another release
    into `to` holds its lock. Until `current` is replaced the previous release stays current and nothing of this one
    remains (a folder that cannot be deleted is named in a warning); after that, a failure to prune old releases only warns."""
    to = Path(to)
    _refuse(wiki, to)
    lock = to / ".lock"
    held = f"a release into {to} is already running (delete {lock} if none is)"
    try:
        to.mkdir(parents=True, exist_ok=True)  # the lock file needs its folder
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except OSError:
        raise ReleaseError(held) from None
    os.close(fd)
    try:
        if not (to / MARKER).exists():
            (to / MARKER).write_text("litwik release folder: `litwik serve` serves the release named in `current`\n",
                                     encoding="utf-8")
        before = current(to)
        rid = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
        part = to / "releases" / f"{rid}.partial"
        final = to / "releases" / rid
        made = part
        try:
            strip(wiki.db_path, part / "kb" / f"{wiki.name}.sqlite")
            pages = _copy_pages(wiki, part)
            missing = _copy_figures(wiki, part, pages)
            n_pdfs = _copy_pdfs(wiki, part) if pdfs else 0
            _copy_tags(wiki, part)
            (part / "wiki.toml").write_text(_wiki_toml(wiki), encoding="utf-8")
            counted = [p for p in part.rglob("*") if p.is_file() and p.relative_to(part).as_posix() not in ("wiki.toml", "manifest.json")]
            manifest = {"release": rid, "wiki": wiki.name, "title": wiki.title,
                        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": len(counted),
                        "bytes": sum(p.stat().st_size for p in counted), "pdfs": n_pdfs, "missing_figures": missing}
            (part / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            os.rename(part, final)
            made = final
            fd, temp = tempfile.mkstemp(prefix=".current.", suffix=".tmp", dir=to)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                    fh.write(rid + "\n")
                os.replace(temp, to / "current")  # the commit point
            except BaseException:
                Path(temp).unlink(missing_ok=True)
                raise
        except BaseException:
            if os.path.lexists(made):
                try:
                    shutil.rmtree(made)
                except OSError as exc:  # say what is left behind; the publication failure is the error raised
                    print(f"warning: could not delete {made}: {exc}", file=sys.stderr)
            raise
        try:
            serving = (to / "serving").read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            serving = ""
        except (OSError, UnicodeDecodeError) as exc:
            # which release is served is unknown: deleting any could take it from under `litwik serve`
            print(f"warning: could not prune {to / 'releases'}: cannot read {to / 'serving'}: {exc}", file=sys.stderr)
            return final
        _prune(to, {rid} | {name for name in (before, serving) if name})
        return final
    finally:
        try:
            lock.unlink(missing_ok=True)
        except OSError as exc:  # after the commit point the release stands; before it, the first error is raised
            print(f"warning: could not delete {lock}: {exc}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik release", description=(
        "Publish a read-only snapshot of the wiki for `litwik serve`: its database without the builder's own rows, "
        "its pages, the figures they use and the PDFs, as a new release in DIR, which becomes the current one."))
    parser.add_argument("--to", required=True, metavar="DIR", help="the release folder (litwik's own, or empty)")
    parser.add_argument("--no-pdfs", action="store_true", help="leave the papers' PDFs out")
    args = parser.parse_args(argv)
    wiki = config.active()
    to = Path(args.to).expanduser()
    try:
        folder = publish(wiki, to, pdfs=not args.no_pdfs)
    except ReleaseError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    print(f"release {manifest['release']} of {wiki.name}: {manifest['files']} files, {manifest['bytes'] / 1e6:.1f} MB "
          f"in {to}; restart litwik serve to serve it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
