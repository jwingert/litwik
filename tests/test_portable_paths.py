"""Tests for figure image paths a copied database still finds (common.figure_path, parse, kb, search, the one-time
rewrite in figures_paths) and for the embedder's precision on the processor.

Run:  litwik's Python:  python tests/test_portable_paths.py   (or through tests/run_portable.py)

Everything happens in a temp folder with a small wiki made here: no real wiki or knowledge base is read or written and no
model is loaded (the embedder check stands a recorder in for sentence_transformers). Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import types
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_portable_paths_test_"))
ROOT = T / "wiki"
for sub in ("raw/papers", "raw/assets", "wiki/sources", "kb", "home"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "tiny"\ntitle = "Tiny wiki"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ |= {"LITWIK_WIKI": str(ROOT), "LITWIK_HOME": str(ROOT / "home"), "LITWIK_NO_WIKIINDEX": "1"}
sys.path.insert(0, str(SRC))
from PIL import Image as PILImage  # noqa: E402

from litwik import build, common, config, figures_paths, parse, search  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
PAPERS, ASSETS, SOURCES = ROOT / "raw" / "papers", ROOT / "raw" / "assets", ROOT / "wiki" / "sources"
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


print(f"temp folder: {T}")
print("== 1. A stored value, read on this machine")
KEY = "alder-2014-running"
(ASSETS / KEY).mkdir()
FIG = ASSETS / KEY / f"{KEY}-fig1.jpg"
PILImage.new("RGB", (40, 30), (200, 10, 10)).save(FIG, format="JPEG")
fp = common.figure_path
check(fp("") is None and fp(None) is None, "an empty value names no file")
check(fp(f"{KEY}/{KEY}-fig1.jpg") == FIG and fp(f"{KEY}\\{KEY}-fig1.jpg") == FIG, "a relative value is under raw/assets, either slash")
check(fp(str(FIG)) == FIG, "an absolute path that exists is used as it is")
WIN_OLD = f"C:\\Users\\someone\\Wikis\\AC_wiki\\raw\\assets\\{KEY}\\{KEY}-fig1.jpg"
POSIX_OLD = f"/home/someone/wikis/ac/raw/assets/{KEY}/{KEY}-fig1.jpg"
check(fp(WIN_OLD) == FIG, "a Windows path of another machine is moved onto this wiki's raw/assets (backslashes on any system)")
check(fp(POSIX_OLD) == FIG, "so is a POSIX path of another machine")
check(fp("C:/elsewhere/raw/Assets/x/y.jpg") == ASSETS / "x" / "y.jpg", "forward slashes and another case of the segment")
check(fp("C:\\elsewhere\\pictures\\y.jpg") == Path("C:\\elsewhere\\pictures\\y.jpg") and not fp("C:\\elsewhere\\pictures\\y.jpg").exists(),
      "an absolute path with no raw/assets segment stays what it was (and is not there)")
OTHER = T / "other-assets"
check(fp(f"{KEY}/{KEY}-fig1.jpg", OTHER) == OTHER / KEY / f"{KEY}-fig1.jpg" and fp(WIN_OLD, OTHER) == OTHER / KEY / f"{KEY}-fig1.jpg",
      "another wiki's raw/assets, when one is named (a service with several wikis)")
STALE = T / "old-vault" / "raw" / "assets" / KEY  # the folder a wiki moved out of, still there (or the original of a clone)
STALE.mkdir(parents=True)
PILImage.new("RGB", (40, 30), (10, 10, 200)).save(STALE / f"{KEY}-fig1.jpg", format="JPEG")
PILImage.new("RGB", (40, 30), (10, 10, 200)).save(STALE / f"{KEY}-only-old.jpg", format="JPEG")
check(fp(str(STALE / f"{KEY}-fig1.jpg")) == FIG, "when both the old folder's file and this wiki's own exist, this wiki's own wins")
check(fp(str(STALE / f"{KEY}-only-old.jpg")) == STALE / f"{KEY}-only-old.jpg", "the stored path is used only when this wiki has no such file")
check(fp("../wiki.toml") is None and fp("C:\\x\\raw\\assets\\..\\..\\wiki.toml") is None, "a value that climbs out names no file")
check(common.figure_value(FIG) == f"{KEY}/{KEY}-fig1.jpg", "what is stored: relative to raw/assets with forward slashes")

print("\n== 2. Parse stores the relative form")
(PAPERS / f"{KEY}.xml").write_text(
    '<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta><title-group><article-title>A title</article-title></title-group>'
    "<abstract><p>Running suppresses responses.</p></abstract></article-meta></front><body><sec><title>Results</title>"
    "<p>Firing fell during running bouts in every animal of the group (Fig. 1).</p></sec>"
    '<fig id="F1"><label>Figure 1</label><caption><p>Firing during bouts.</p></caption><graphic xlink:href="elife-1-fig1.jpg"/></fig>'
    '<fig id="F2"><label>Figure 2</label><caption><p>No file for this one.</p></caption><graphic xlink:href="elife-1-fig2.jpg"/></fig>'
    "</body><back></back></article>", encoding="utf-8")
(SOURCES / f"{KEY}.md").write_text("\n".join([
    "---", "type: source", f'title: "Title of {KEY}"', f"citekey: {KEY}", "authors: [Alder A, Other B]", "year: 2014", "journal: Journal",
    f"doi: 10.1/{KEY}", "species: [mouse]", "areas: [A1]", f"raw: raw/papers/{KEY}.xml", "evidence_basis: full-text", "---", ""]), encoding="utf-8")
paper = parse.parse(KEY)
figs = {p.pid.split("#")[1]: p for p in paper.passages if p.kind == "figure"}
check(figs.get("fig1") and figs["fig1"].image == f"{KEY}/{KEY}-fig1.jpg", f"a figure's image is stored as <citekey>/<file>: {figs.get('fig1') and figs['fig1'].image!r}")
check(figs.get("fig2") is not None and figs["fig2"].image == "", "a figure whose file is not there has none")

print("\n== 3. Readers, with old and new rows side by side")
conn = common.connect()
conn.executescript(build.SCHEMA)
conn.execute("INSERT INTO papers (citekey, cite, title, species, areas, source_page) VALUES (?, 'Alder 2014', 'T', 'mouse', 'A1', ?)",
             (KEY, f"wiki/sources/{KEY}.md"))
rows = [(f"{KEY}#fig1", f"{KEY}/{KEY}-fig1.jpg"), (f"{KEY}#fig3", WIN_OLD), (f"{KEY}#fig4", POSIX_OLD), (f"{KEY}#fig8", str(STALE / f"{KEY}-fig1.jpg")),
        (f"{KEY}#fig5", f"C:\\Users\\someone\\raw\\assets\\{KEY}\\gone.jpg"), (f"{KEY}#fig6", "C:\\nowhere\\pictures\\x.jpg"), (f"{KEY}#fig7", "")]
conn.executemany("INSERT INTO passages (pid, citekey, kind, section, label, text, image, ord) VALUES (?, ?, 'figure', 'Figures', ?, 'A legend.', ?, ?)",
                 [(pid, KEY, pid.split("#")[1], image, n) for n, (pid, image) in enumerate(rows)])
conn.commit()
ids = [r[0] for r in conn.execute("SELECT id FROM passages ORDER BY ord")]
hits = search.hydrate(conn, ids)
check([h["image"] for h in hits[:3]] == [str(FIG)] * 3, "a search hit gives the file's full path, for a new row and for old ones")
check(hits[-1]["image"] is None, "and none for a figure without a file")
check(search.hydrate(conn, ids[:1], OTHER)[0]["image"] == str(OTHER / KEY / f"{KEY}-fig1.jpg"), "a hit read against another wiki's raw/assets")

from litwik.kb import Kb  # noqa: E402

kb = Kb(config.active())
for pid in (f"{KEY}#fig1", f"{KEY}#fig3"):
    got = kb.get_figure(pid)
    check(len(got) == 2 and f"Image file: {FIG}" in got[0], f"get_figure shows the picture and its full path ({pid.split('#')[1]})")
check(len(kb.get_figure(f"{KEY}#fig5")) == 1, "get_figure gives the legend alone when the file is not there")

print("\n== 4. The one-time rewrite")
before = dict(conn.execute("SELECT pid, image FROM passages"))
out = io.StringIO()
counts = figures_paths.relative_image_paths(conn, ASSETS)
check(counts == {"with_image": 6, "relative": 1, "to_rewrite": 3, "missing": 1, "outside": 1}, f"a dry run counts: {counts}")
check(dict(conn.execute("SELECT pid, image FROM passages")) == before, "and writes nothing")
counts = figures_paths.relative_image_paths(conn, ASSETS, apply=True)
check(counts["rewritten"] == 3, f"--apply rewrites the rows that name a file in raw/assets, a stale old-folder copy included: {counts}")
after = dict(conn.execute("SELECT pid, image FROM passages"))
check(after[f"{KEY}#fig3"] == after[f"{KEY}#fig4"] == after[f"{KEY}#fig8"] == f"{KEY}/{KEY}-fig1.jpg", "as <citekey>/<file>")
check(all(after[p] == before[p] for p in (f"{KEY}#fig1", f"{KEY}#fig5", f"{KEY}#fig6", f"{KEY}#fig7")), "every other row is left as it was")
check(figures_paths.relative_image_paths(conn, ASSETS)["to_rewrite"] == 0, "a second run has nothing to do")
conn.close()
sys.argv = ["litwik figures_paths"]
with contextlib.redirect_stdout(out):
    code = figures_paths.main()
check(code == 0 and "to rewrite 0" in out.getvalue(), f"the command counts the active wiki's database: {out.getvalue().strip()}")

print("\n== 5. The embedder keeps full precision on the processor and on cards without bf16")
made: list[dict] = []


class Recorder:
    def __init__(self, model, **kwargs):
        made.append(kwargs)


real = sys.modules.get("sentence_transformers")
sys.modules["sentence_transformers"] = types.SimpleNamespace(SentenceTransformer=Recorder)
real_device = search.device
try:
    import torch

    real_cuda = torch.cuda

    def card(cap):
        """torch.cuda for a card of this capability (bf16 from 8.0), so that no card is needed."""
        return types.SimpleNamespace(get_device_capability=lambda *_: cap, device=lambda _: contextlib.nullcontext(),
                                     is_bf16_supported=lambda including_emulation=True: cap >= (8, 0))

    for on, cap in (("cpu", None), ("cuda", (12, 0)), ("cuda:0", (5, 2))):
        search._MODELS.pop(("embed", f"standin-{on}"), None)
        search.device = lambda on=on: on
        torch.cuda = card(cap) if cap else real_cuda
        try:
            search.embedder(f"standin-{on}")
        finally:
            torch.cuda = real_cuda
    check(made[0].get("model_kwargs") == {"dtype": torch.float32} and made[0]["device"] == "cpu", f"on the processor, fp32: {made[0]}")
    check(not made[1].get("model_kwargs") and made[1]["device"] == "cuda", f"on a graphics card with bf16, what the model asks for: {made[1]}")
    check(made[2].get("model_kwargs") == {"dtype": torch.float32} and made[2]["device"] == "cuda:0",
          f"on a card without bf16 (a GTX 980 Ti, 5.2), fp32: {made[2]}")
finally:
    search.device = real_device
    for on in ("cpu", "cuda", "cuda:0"):
        search._MODELS.pop(("embed", f"standin-{on}"), None)
        search._RESTING.pop(("embed", f"standin-{on}"), None)
    if real is None:
        sys.modules.pop("sentence_transformers", None)
    else:
        sys.modules["sentence_transformers"] = real

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)
