"""Releases of a wiki for the lab server: a copy of its database without the builder's own rows.

strip() copies a builder database into a new file and leaves out what never leaves the builder's computer: paid facet
answers, spend data, calibration and screening work, the paper-document index, and the meta rows the server does not
need. The source is opened read-only and is never written.

Kept as they are: `cand_emb` (works.similar reads it for works that are not kept, works.py:305-324), and
`candidates.reason`, `candidates.audit` and the `claims` columns `model`, `verifier` and `support_note` (D15).
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import quote

from . import search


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
