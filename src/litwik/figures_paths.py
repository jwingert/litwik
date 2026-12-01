"""Store figure image paths relative to raw/assets, once, for a database built before 2026-12-01.

Usage:
  litwik figures-paths           count the rows: how many are absolute, how many would change (nothing is written)
  litwik figures-paths --apply   rewrite them

Databases built before 2026-12-01 hold each figure's image as the absolute path of the machine that built them
(C:\\Users\\...\\raw\\assets\\<citekey>\\<citekey>-fig2.jpg). Every reader maps those onto the wiki's own raw/assets
(common.figure_path), so this is not needed for figures to show; it makes the stored values the same on every machine,
which is what a database moved to another system or shared as a copy should hold. A row is rewritten only when its
value names a file that is there, inside this wiki's raw/assets; any other row is counted and left as it is.

Order matters: litwik from before 2026-12-01 opens a relative value against its current folder and loses the figure.
Before running --apply, and before the first build with this code (which also stores relative values), restart every
process that reads the database on the new code: the service, the MCP server, a running ingest, and any lab machine
reading a shared copy. On Opal that means holding both until the move, while the old working copy still runs.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from .common import figure_path, figure_value


def relative_image_paths(conn: sqlite3.Connection, assets: Path, apply: bool = False) -> dict[str, int]:
    """Counts of passages.image values by what they are, and (with apply) the absolute ones that name a file inside
    `assets` rewritten as "<citekey>/<file>". The caller's connection; committed here when anything changed."""
    root = assets.resolve()
    counts = {"with_image": 0, "relative": 0, "rewritten" if apply else "to_rewrite": 0, "missing": 0, "outside": 0}
    changes = []
    for rid, stored in conn.execute("SELECT id, image FROM passages WHERE coalesce(image, '') != ''").fetchall():
        counts["with_image"] += 1
        path = figure_path(stored, assets)
        if path is None:
            counts["outside"] += 1
            continue
        try:
            value = figure_value(path.resolve(), root)
        except ValueError:  # an existing file somewhere else: not this wiki's to move
            counts["outside"] += 1
            continue
        if not path.is_file():
            counts["missing"] += 1
        elif value == stored:
            counts["relative"] += 1
        else:
            changes.append((value, rid))
    counts["rewritten" if apply else "to_rewrite"] = len(changes)
    if apply and changes:
        with conn:
            conn.executemany("UPDATE passages SET image = ? WHERE id = ?", changes)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Store figure image paths relative to raw/assets (a one-time rewrite "
                                                 "for a database built before 2026-12-01). Without --apply, only counts.")
    parser.add_argument("--apply", action="store_true", help="rewrite the rows (default: count them and write nothing)")
    args = parser.parse_args()
    from .common import ASSETS, DB_PATH

    if not DB_PATH.exists():
        print(f"no knowledge base at {DB_PATH}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(DB_PATH, timeout=120)
    try:
        counts = relative_image_paths(conn, ASSETS, apply=args.apply)
    finally:
        conn.close()
    print(f"{DB_PATH}: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in counts.items()))
    if not args.apply and counts["to_rewrite"]:
        print("nothing written: run again with --apply to rewrite them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
