"""Opening a wiki's sqlite database, and finding the file a stored figure value names. Nothing here reads the active
wiki when it is imported: a call that gives no path or assets folder reads the active wiki's (common.DB_PATH,
common.ASSETS) then, so a process with no wiki of this computer (a member who writes only on a lab server wiki) can
import the modules that use these."""

from __future__ import annotations

import re
import sqlite3
import urllib.parse
from pathlib import Path

from . import config


def connect(path: Path | None = None) -> sqlite3.Connection:
    """A connection to the database at `path` (default: the active wiki's, common.DB_PATH), with sqlite-vec loaded."""
    import sqlite_vec

    if path is None:
        from . import common

        path = common.DB_PATH
    resolved = Path(path).resolve()
    if str(resolved) in config.READ_ONLY:  # a published wiki's database (wiki.toml mode = "published") is never written
        conn = sqlite3.connect(f"file:{urllib.parse.quote(resolved.as_posix())}?mode=ro&immutable=1", uri=True, timeout=120)
    else:
        conn = sqlite3.connect(path, timeout=120)  # long-running discovery steps can hold brief write locks
    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("PRAGMA temp_store = MEMORY")  # a search keeps the passages it is limited to in a temporary table
    return conn


# passages.image names a figure's file. Since 2026-12-01 it is stored relative to the wiki's raw/assets with forward
# slashes ("<citekey>/<citekey>-fig2.jpg"), so a database copied to another machine or system still finds its figures.
# Older rows hold the absolute path of the machine that built them (C:\Users\...\raw\assets\...); figure_path reads both.
_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/])")  # a Windows or POSIX absolute path, on either system
_IN_ASSETS = re.compile(r"^.*[\\/]raw[\\/]assets[\\/](.+)$", re.I)


def figure_path(stored: str | None, assets: Path | None = None) -> Path | None:
    """The file a stored passages.image value names, for the wiki whose raw/assets is `assets` (default: this process's
    wiki, common.ASSETS; a service serving several wikis passes the right one). A relative value is under raw/assets.
    An absolute value with a raw/assets segment (either kind of slash) is first moved onto this wiki's raw/assets, and
    that file wins when it is there: a stale copy left in the old folder (the G: vault after the move, or the original
    of a local clone) must not be read in place of the active wiki's own file. The stored path itself is used only when
    the moved one is missing and the stored one exists. None for an empty value or a path that climbs out with '..'.
    The file may still be missing: callers check."""
    if not stored:
        return None
    if assets is None:
        from . import common

        assets = common.ASSETS
    text = str(stored)
    if _ABSOLUTE.match(text):
        m = _IN_ASSETS.match(text)
        if not m:
            return Path(text)
        mapped = _under_assets(m.group(1), assets)
        if mapped is not None and mapped.exists():
            return mapped
        if Path(text).is_absolute() and Path(text).exists():
            return Path(text)
        return mapped
    return _under_assets(text, assets)


def _under_assets(text: str, assets: Path) -> Path | None:
    """`text`, a path relative to raw/assets with either kind of slash, under `assets`; None if empty or it climbs out."""
    parts = [p for p in re.split(r"[\\/]", text) if p and p != "."]
    if not parts or ".." in parts:
        return None
    return assets.joinpath(*parts)
