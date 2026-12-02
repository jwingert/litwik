"""Tests for figures_link.py: figure images filed after a paper's build are linked to its empty legends, and nothing else
changes.

Run:  litwik's Python:  python tests/test_figures_link.py   (or through tests/run_portable.py)

Everything happens in a temp folder with a small wiki made here: two papers built with `build` (no vectors, no model),
one read from its version of record and one from its preprint, and a supplementary legend. No real wiki or knowledge base
is read or written. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_figures_link_test_"))
ROOT = T / "wiki"
for sub in ("raw/papers", "raw/assets", "wiki/sources", "kb", "home"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "tiny"\ntitle = "Tiny wiki"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ |= {"LITWIK_WIKI": str(ROOT), "LITWIK_HOME": str(ROOT / "home"), "LITWIK_NO_WIKIINDEX": "1"}
sys.path.insert(0, str(SRC))

from litwik import build, common, config, figures, figures_link  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
PAPERS, ASSETS, SOURCES = ROOT / "raw" / "papers", ROOT / "raw" / "assets", ROOT / "wiki" / "sources"
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def article(figs: list[tuple[str, str, str]]) -> str:
    """A small JATS article with these figures: (label, legend, graphic file)."""
    floats = "".join(f'<fig id="F{i}"><label>{label}</label><caption><p>{legend}</p></caption><graphic xlink:href="{href}"/></fig>'
                     for i, (label, legend, href) in enumerate(figs, 1))
    return ('<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta><title-group><article-title>A title'
            "</article-title></title-group><abstract><p>Running suppresses responses in auditory cortex.</p></abstract>"
            "</article-meta></front><body><sec><title>Results</title>"
            "<p>Firing fell during running bouts in every animal of the group (Fig. 1).</p></sec>"
            f"{floats}</body><back></back></article>")


def page(key: str, raw: str) -> None:
    (SOURCES / f"{key}.md").write_text("\n".join([
        "---", "type: source", f'title: "Title of {key}"', f"citekey: {key}", "authors: [Alder A, Other B]", "year: 2014",
        "journal: Journal", f"doi: 10.1/{key}", "species: [mouse]", "areas: [A1]", f"raw: {raw}", "evidence_basis: full-text",
        "---", ""]), encoding="utf-8")


def image(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xd8\xff\xe0 not a real picture")


def rows(conn) -> dict[str, tuple]:
    return {r[0]: tuple(r[1:]) for r in conn.execute("SELECT pid, id, citekey, kind, section, label, text, image, ord, was FROM passages")}


print(f"temp folder: {T}")
print("== 1. Two papers built before their images were filed")
A, B = "alder-2014-running", "birch-2020-pupil"
(PAPERS / f"{A}.xml").write_text(article([("Figure 1", "Firing during bouts.", "elife-1-fig1.jpg"),
                                          ("Figure 2", "Pupil and firing.", "elife-1-fig2.jpg"),
                                          ("Figure 3", "Locomotion onset.", "elife-1-fig3.jpg"),
                                          ("Figure 4", "Summary of the model.", "elife-1-fig4.jpg")]), encoding="utf-8")
page(A, f"raw/papers/{A}.xml")
# B's page was read from the preprint; the version of record's XML and image are on disk beside it
(PAPERS / f"{B}-preprint.xml").write_text(article([("Figure 1", "Preprint legend of the pupil figure.", "biorxiv-fig1.jpg")]), encoding="utf-8")
(PAPERS / f"{B}.xml").write_text(article([("Figure 1", "Published legend of the pupil figure.", "pub-fig1.jpg")]), encoding="utf-8")
page(B, f"raw/papers/{B}-preprint.xml")
image(ASSETS / A / f"{A}-fig1.jpg")   # the only image there at the build
image(ASSETS / B / f"{B}-fig1.jpg")   # the version of record's: not the preprint's figure
with contextlib.redirect_stdout(io.StringIO()):
    build.build([A, B], embed=False)
conn = sqlite3.connect(common.DB_PATH)
img = {pid: image_ for pid, (_id, _k, _kind, _s, _l, _t, image_, _o, _w) in rows(conn).items() if _kind == "figure"}
check(img == {f"{A}#fig1": f"{A}/{A}-fig1.jpg", f"{A}#fig2": "", f"{A}#fig3": "", f"{A}#fig4": "", f"{B}#fig1": ""},
      f"the build linked the one image that was there, and not the published image to the preprint's legend: {img}")
check(conn.execute("SELECT version FROM papers WHERE citekey = ?", (B,)).fetchone()[0] == "preprint", "B is indexed from its preprint")

# a supplementary legend, as parse_supplements stores it (its text is read from a PDF, which this test does not make)
conn.execute("INSERT INTO passages (pid, citekey, kind, section, label, text, image, ord) VALUES (?, ?, 'figure', ?, ?, ?, '', 99)",
             (f"{A}#figS1", A, f"Supplement ({A}-supp-1.pdf)", "Supplementary Fig. 1", "Spike sorting quality."))
conn.execute("INSERT INTO claims (citekey, claim, pid, figure) VALUES (?, 'Running suppresses firing.', ?, 'fig2')", (A, f"{A}#fig2"))
conn.commit()

print("\n== 2. Images filed after the build")
image(ASSETS / A / f"{A}-fig2.jpg")        # named by its label (pdfs.py draws it, or `litwik figures` renamed it)
image(ASSETS / A / "elife-1-fig3.jpg")     # still under the XML's own name
image(ASSETS / A / f"{A}-figS1.png")       # the supplementary figure
image(ASSETS / A / f"{A}-figS7.jpg")       # no legend names it
image(ASSETS / A / f"{A}-preprint-fig4.jpg")  # a preprint's image: never the version of record's figure 4
before = rows(conn)
claims_before = conn.execute("SELECT * FROM claims").fetchall()
plans = {p["citekey"]: p for p in figures_link.link(conn, None, ASSETS, PAPERS)}
check(rows(conn) == before, "a dry run writes nothing")
check(sorted(plans[A]["link"]) == [(f"{A}#fig2", f"{A}/{A}-fig2.jpg"), (f"{A}#figS1", f"{A}/{A}-figS1.png")],
      f"it would link the figure named by its label and the supplementary figure: {plans[A]['link']}")
why = dict(plans[A]["missing"])
check("renames it" in why.get(f"{A}#fig3", "") and f"litwik figures {A}" in why[f"{A}#fig3"],
      f"a file under the XML's own name is reported with the command that renames it: {why.get(f'{A}#fig3')!r}")
check(why.get(f"{A}#fig4", "").startswith("a label without a file"), f"a label with no file of this version is missing: {why.get(f'{A}#fig4')!r}")
check(plans[A]["unnamed"] == [f"{A}-figS7.jpg"], f"a file no legend names is reported (and the preprint's file is not this version's): {plans[A]['unnamed']}")
check(plans[B]["link"] == [] and plans[B]["missing"] and plans[B]["version"] == "preprint",
      f"the preprint's legend does not take the version of record's image: {plans[B]}")

print("\n== 3. --apply fills the empty images and nothing else")
image(ASSETS / B / f"{B}-preprint-fig1.jpg")
conn.execute("UPDATE passages SET image = ? WHERE pid = ?", (f"{A}/kept-by-hand.jpg", f"{A}#fig4"))
image(ASSETS / A / f"{A}-fig4.jpg")  # now there, but fig4's image is not empty
conn.commit()
before = rows(conn)
plans = {p["citekey"]: p for p in figures_link.link(conn, None, ASSETS, PAPERS, apply=True)}
after = rows(conn)
changed = {pid for pid in after if after[pid] != before[pid]}
check(changed == {f"{A}#fig2", f"{A}#figS1", f"{B}#fig1"}, f"three rows changed: {sorted(changed)}")
check(all(after[pid][:6] == before[pid][:6] and after[pid][7:] == before[pid][7:] for pid in after),
      "only the image column: id, kind, section, label, text, order and was are as they were")
check(after[f"{B}#fig1"][6] == f"{B}/{B}-preprint-fig1.jpg", f"the preprint's legend takes the preprint's image: {after[f'{B}#fig1'][6]}")
check(after[f"{A}#fig4"][6] == f"{A}/kept-by-hand.jpg", "a stored image is never replaced")
check(set(after) == set(before) and conn.execute("SELECT * FROM claims").fetchall() == claims_before, "no passage is added or removed; claims unchanged")
check(plans[A]["linked"] == 2 and plans[B]["linked"] == 1, f"the counts say what was written: {plans[A]['linked']}, {plans[B]['linked']}")
again = figures_link.link(conn, None, ASSETS, PAPERS, apply=True)
check(rows(conn) == after and sum(p["linked"] for p in again) == 0, "a second run links nothing and changes nothing")

print("\n== 4. A legend that is no longer the XML's")
(PAPERS / f"{A}.xml").write_text((PAPERS / f"{A}.xml").read_text(encoding="utf-8").replace("Locomotion onset.", "Locomotion onset, revised."), encoding="utf-8")
shutil.move(ASSETS / A / "elife-1-fig3.jpg", ASSETS / A / f"{A}-fig3.jpg")
p = figures_link.plan(conn, A, ASSETS, PAPERS)
check(p["link"] == [] and "build the paper again" in dict(p["missing"]).get(f"{A}#fig3", ""),
      f"an image is not linked to a legend the XML no longer has: {dict(p['missing']).get(f'{A}#fig3')!r}")
(PAPERS / f"{A}.xml").write_text((PAPERS / f"{A}.xml").read_text(encoding="utf-8").replace("Locomotion onset, revised.", "Locomotion onset."), encoding="utf-8")
conn.close()

print("\n== 5. Where images are filed, they are linked")
wiki = config.active()
check(figures_link.after_filing(wiki, "nobody-2000-unbuilt") is None, "a paper not built yet is left to its build")
done = figures_link.after_filing(wiki, A)
check(done is not None and done["linked"] == 1, f"after filing, the paper's new images are linked (fig3): {done and done['link']}")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    figures.link_after(A)
check(out.getvalue() == "", f"`litwik figures` says nothing when there is nothing to link: {out.getvalue()!r}")
check(figures_link.after_filing(type("W", (), {"db_path": T / "none.sqlite", "root": ROOT})(), A) is None, "no knowledge base: nothing to do")

print("\n== 6. The command")
from litwik import cli  # noqa: E402

conn = sqlite3.connect(common.DB_PATH)
conn.execute("UPDATE passages SET image = '' WHERE pid = ?", (f"{A}#fig2",))
conn.commit()
snapshot = rows(conn)
out = io.StringIO()
argv = sys.argv
try:
    sys.argv = ["litwik figures-link", A]
    with contextlib.redirect_stdout(out):
        code = figures_link.main()
finally:
    sys.argv = argv
text = out.getvalue()
check(code == 0 and "would link 1" in text and "nothing written" in text and rows(conn) == snapshot,
      f"without --apply it says what it would do and writes nothing: {text!r}")
check("figures_link" in cli.TOOLS, "litwik lists the command")
conn.close()

failed = [msg for ok, msg in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)
