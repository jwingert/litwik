"""Tests for the map of the works in scope: what is laid out, how a layout carries over, and what the app is given.

Run:  litwik's Python:  python tests/test_workmap.py

Everything happens in a temp wiki with its own database; the vectors are made up (three groups of works). Exit code 0
when every check passes.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_workmap_test_"))
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
for name in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(name, None)
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


for sub in ("raw/papers", "raw/inbox", "wiki/sources", "discovery", "kb", "config"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "wm"\ntitle = "Map test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")

from litwik import common, workmap  # noqa: E402  (after LITWIK_WIKI names the temp wiki)
from litwik.works import Works  # noqa: E402

W = common.WIKI
assert str(W.db_path).startswith(str(T)), W.db_path
rng = np.random.default_rng(1)
CENTRES = rng.normal(size=(3, 32))


def vec(group: int) -> bytes:
    return (CENTRES[group] + rng.normal(scale=0.15, size=32)).astype("float32").tobytes()


def add(conn, key: str, group: int, decision: str = "include", duplicate_of: str | None = None, model: str | None = None) -> None:
    conn.execute("INSERT INTO candidates (openalex, doi, pmid, title, year, first_author, venue, cited_by, decision, duplicate_of) "
                 "VALUES (?, '', '', ?, 2020, 'A B', 'J', 1, ?, ?)", (key, f"Work {key}", decision, duplicate_of))
    conn.execute("INSERT INTO cand_emb VALUES (?, ?, ?)", (key, model or W.embed_model, vec(group)))


conn = common.connect()
conn.executescript(common.CANDIDATES_DDL + "CREATE TABLE cand_emb (openalex TEXT PRIMARY KEY, model TEXT, vec BLOB);")
conn.commit()

check(workmap.make(W) == {"works": 0, "new": 0, "made": False} and workmap.read(conn) == {},
      "with no work to place nothing is made, and reading a map that was never made gives nothing")

GROUP = {f"W{i}": i % 3 for i in range(60)}
for key, group in GROUP.items():
    add(conn, key, group)
add(conn, "X1", 0, decision="exclude")
add(conn, "X2", 0, duplicate_of="W0")
add(conn, "X3", 0, model="another-model")
conn.commit()

done = workmap.make(W)
first = workmap.read(conn)
check(done == {"works": 60, "new": 60, "made": True} and set(first) == set(GROUP),
      "the included works with a vector of the wiki's model are placed, one record per work: not an excluded one, a duplicate, or another model's")
xy = np.array([first[k] for k in GROUP])
check(xy.min() >= 0 and xy.max() <= 1 and xy.max() == 1, "places are between 0 and 1, and the longer side fills the range")
groups = np.array(list(GROUP.values()))
mid = np.array([xy[groups == g].mean(axis=0) for g in range(3)])
own = np.array([np.linalg.norm(xy[i] - mid[groups[i]]) for i in range(60)]).mean()
apart = min(np.linalg.norm(mid[a] - mid[b]) for a in range(3) for b in range(a))
check(own * 2 < apart, f"works with close vectors sit together: {own:.2f} from their own group's middle, groups {apart:.2f} apart")

check(workmap.make(W) == {"works": 60, "new": 0, "made": False} and workmap.read(conn) == first,
      "a second run with every work placed makes nothing and moves nothing")

for i in range(60, 66):
    add(conn, f"W{i}", 1)
    GROUP[f"W{i}"] = 1
conn.execute("UPDATE candidates SET decision = 'exclude' WHERE openalex = 'W0'")
conn.commit()
done = workmap.make(W)
second = workmap.read(conn)
check(done == {"works": 65, "new": 6, "made": True} and "W0" not in second and len(second) == 65,
      "new works are placed and a work that left the scope leaves the map")
mid1 = np.array([second[k] for k, g in GROUP.items() if g == 1 and k in first]).mean(axis=0)
new = np.array([second[f"W{i}"] for i in range(60, 66)])
others = [np.array([second[k] for k, g in GROUP.items() if g == other and k in second]).mean(axis=0) for other in (0, 2)]
check(all(np.linalg.norm(p - mid1) < min(np.linalg.norm(p - o) for o in others) for p in new),
      "each new work lands with the works closest to it")

# carrying a layout over, on works that lie along a curved sheet (groups far apart would be free to swap places)
uv = rng.uniform(size=(420, 2))
sheet = (np.column_stack([np.cos(3 * uv[:, 0]), np.sin(3 * uv[:, 0])]) @ rng.normal(size=(2, 32)) + np.outer(uv[:, 1], rng.normal(size=32)) * 1.5
         + rng.normal(scale=0.02, size=(420, 32))).astype("float32")
sheet /= np.linalg.norm(sheet, axis=1, keepdims=True)
names = [f"S{i}" for i in range(420)]
before = workmap.layout(sheet[:400])
had = dict(zip(names[:400], map(tuple, before.tolist())))
init = workmap.start(names, sheet, had)
near = np.argsort(-(sheet[400:] @ sheet[:400].T), axis=1)[:, :5]
check(np.allclose(init[:400], before * 10, atol=1e-4) and np.allclose(init[400:], before[near].mean(axis=1) * 10, atol=0.3),
      "a new layout starts from the last: a placed work where it was, a new work in the middle of the five placed works closest to it")
moved = float(np.median(np.linalg.norm(before - workmap.layout(sheet, init)[:400], axis=1)))
check(moved < 0.2, f"and the placed works stay about where they were when works are added: they move {moved:.2f} of the map's side")
check(workmap.start(names, sheet, dict(list(had.items())[:100])) is None, "with fewer than half the works placed before, the layout starts from nothing")

conn.execute("UPDATE candidates SET decision = 'exclude' WHERE openalex = 'W1'")
conn.commit()
done = workmap.make(W)
check(done["made"] is False and "W1" not in workmap.read(conn) and len(workmap.read(conn)) == 64,
      "when works only leave, they are taken off and the others stay where they are")

check(workmap.make(W, again=True)["made"] is True and len(workmap.read(conn)) == 64, "--again lays everything out from nothing")

few = workmap.layout(np.eye(3, dtype="float32"))
check(few.shape == (3, 2) and len({tuple(p) for p in few.tolist()}) == 3, "a handful of works go on a line: there is nothing to lay out")

# what the app is given
conn.executescript("CREATE TABLE papers (citekey TEXT PRIMARY KEY, openalex TEXT, doi TEXT, authors TEXT);")
conn.execute("UPDATE candidates SET citekey = 'paper-0' WHERE openalex = 'W4'")
add(conn, "W99", 2)
conn.commit()

lib = Works(W)
shown = lib.map()
places = workmap.read(conn)
check(len(shown["points"]) == 64 and shown["unplaced"] == 1 and shown["with_embedding"] == 65,
      "the map gives each placed work as a point, and counts the works with a vector and no place yet")
p = next(x for x in shown["points"] if x["id"] == "W4")
check((p["x"], p["y"]) == places["W4"] and p["title"] == "Work W4" and p["stage"] == "scope" and p["citekey"] == "paper-0" and p["tags"] == [],
      "a point carries its place, title, stage, citekey and tags")
hit = lib.map_match(year_from=2020)
check(hit["total"] == 66 and len(hit["ids"]) == 66 and "X3" in hit["ids"] and lib.map_match(year_from=2021)["ids"] == [],
      "the Library's filters name the works to light up: all that pass, placed or not, and not one page of a list")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
conn.close()
shutil.rmtree(T, ignore_errors=True)
sys.exit(0 if passed == len(RESULTS) else 1)
