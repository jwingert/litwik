"""Tests for the size a picture takes in a document (figsize.py): its own size within the page, in the writer and the
Word file; and its caption's width, locked to the picture's or its own.
Run:  litwik's Python:  python tests/test_figure_size.py
Everything happens in a temp folder: a temp wiki with no knowledge base, a document written there, pictures made
here. Exit code 0 when every check passes.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

T = Path(tempfile.mkdtemp(prefix="litwik_figsize_test_"))
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
for name in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(name, None)

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


for sub in ("raw/papers", "wiki/sources", "kb"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "fs"\ntitle = "Figure size test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")

from PIL import Image  # noqa: E402

from litwik import config, docxread, docxwrite, figsize, richdoc  # noqa: E402
from litwik.documents import PAGE, Documents  # noqa: E402

# Letter paper with one-inch margins: the text is 468 pt wide and 648 pt high.
TEXT_W, TEXT_H = 468.0, 648.0


def picture(name: str, size: tuple[int, int], dpi: float | None = None) -> Path:
    path = T / name
    im = Image.new("RGB", size, (30, 90, 160))
    im.save(path, dpi=(dpi, dpi)) if dpi else im.save(path)
    return path


print("== 1. A picture's own size, and its share of the text width")
small = picture("small.png", (900, 600), 300)  # 3 x 2 in: 216 pt wide
wide = picture("wide.png", (3000, 1000), 300)  # 10 in wide
tall = picture("tall.png", (200, 1000), 100)  # 2 x 10 in
plain = picture("plain.png", (400, 300))  # no DPI recorded: 96, so 300 pt wide
wrong = picture("wrong.png", (400, 300), 10)  # a resolution no screen uses: taken as 96


def near(size, want) -> bool:  # a PNG records its DPI as pixels per metre: 300 DPI reads back as 299.9994
    return size is not None and all(abs(a - b) < 0.01 for a, b in zip(size, want))


check(near(figsize.natural_size(small), (216, 144)), "a picture is its pixels at the DPI its file records")
check(near(figsize.natural_size(plain), (300, 225)) and near(figsize.natural_size(wrong), (300, 225)),
      "a file that records no DPI, or a wrong one, counts as 96 DPI")
check(figsize.true_share(small, TEXT_W, TEXT_H) == 46, "a picture smaller than the page keeps its own size (216 of 468 pt: 46%)")
check(figsize.true_share(wide, TEXT_W, TEXT_H) == 100, "one wider than the text takes the text's width")
# 144 x 720 pt; the page holds 648 - 72 = 576 pt of picture under room for a caption: 115.2 pt wide, 25%
check(figsize.true_share(tall, TEXT_W, TEXT_H) == 25, "one taller than the page with its caption is made smaller, keeping its shape")
svg = T / "drawing.svg"
svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>', encoding="utf-8")
check(figsize.true_share(svg, TEXT_W, TEXT_H) == 100, "a picture whose size cannot be read takes the text's width, as before")
check(figsize.fit(100, 50, 468, 576) == (100, 50) and figsize.fit(936, 100, 468, 576) == (468, 50), "fit keeps a picture that fits, and halves one twice too wide")

print("\n== 2. Room for a caption")
check(figsize.caption_room("", 468, 12, 8) == figsize.CAPTION_ROOM, "a picture with no caption keeps the editor's least room (6em)")
long_caption = "word " * 250
check(figsize.caption_room(long_caption, 468, 12, 8) > 200, "a long caption keeps room for all its lines")

print("\n== 3. A figure put in a document takes its own size")
docs = Documents(config.load(config.find(str(ROOT))))
doc = docs.create("Sizes")["id"]
added = docs.add_figure(doc, name="small.png", data=small.read_bytes())
check(added.get("width") == 46, f"an uploaded picture comes back with its share of the text width ({added.get('width')})")
check(docs.add_figure(doc, name="wide.png", data=wide.read_bytes()).get("width") == 100, "an uploaded picture wider than the text takes all of it")
docs.edit(doc, [{"op": "figure", "after": "end", "file": added["file"], "caption": "At its own size."},
                {"op": "figure", "after": "end", "file": added["file"], "caption": "At the width asked for.", "width": 80}])
draft = (docs.folder(doc) / "draft.html").read_text(encoding="utf-8")
check(re.search(r'data-width="46"><img src="figures/small\.png"><figcaption>At its own size\.', draft),
      "a figure an agent places without a width takes the picture's own size")
check(re.search(r'data-width="80"><img src="figures/small\.png"><figcaption>At the width asked for\.', draft), "a width the operation gives is kept")

print("\n== 4. The Word file holds a figure's picture within the page, with its caption")


def extents(html: str, pic: Path) -> list[tuple[float, float]]:
    out = T / "out.docx"
    docxwrite.write(out, richdoc.parse(html), PAGE, "Sizes", files=lambda src: pic)
    xml = zipfile.ZipFile(out).read("word/document.xml").decode("utf-8")
    return [(int(cx) / 12700, int(cy) / 12700) for cx, cy in re.findall(r'<wp:extent cx="(\d+)" cy="(\d+)"/>', xml)]


fig = '<figure data-id="f1" data-width="100"><img src="figures/p.png"><figcaption>{}</figcaption></figure>\n'
short = extents(fig.format("Short."), wide)[0]
check(abs(short[0] - TEXT_W) < 0.1 and abs(short[1] - TEXT_W / 3) < 0.1, f"a picture that fits keeps its share of the text width ({short[0]:.0f} x {short[1]:.0f} pt)")
up = extents(fig.format("Short."), tall)[0]
check(up[1] <= TEXT_H - figsize.CAPTION_ROOM + 0.1 and abs(up[0] / up[1] - 0.2) < 0.001,
      f"one too tall for the page is made smaller, keeping its shape ({up[0]:.0f} x {up[1]:.0f} pt)")
room = TEXT_H - figsize.caption_room(long_caption.strip(), TEXT_W, PAGE["font_size"], PAGE["space_after"])
square = picture("square.png", (1000, 1000), 100)  # 720 pt square: at the text width 468 x 468, too tall with a long caption
with_caption = extents(fig.format(long_caption.strip()), square)[0]
check(abs(with_caption[1] - room) < 0.1 and with_caption[1] < TEXT_W, f"a long caption takes its room from the picture ({with_caption[1]:.0f} pt tall)")

print("\n== 5. A caption locked to its picture's width, or with a width of its own")


def caption_width(html: str, pic: Path) -> tuple[float, dict]:
    """The caption's width in the Word file (points), and the figure's attributes read back from that file."""
    out = T / "caption.docx"
    docxwrite.write(out, richdoc.parse(html), PAGE, "Captions", files=lambda src: pic)
    xml = zipfile.ZipFile(out).read("word/document.xml").decode("utf-8")
    para = re.search(r'<w:p><w:pPr><w:pStyle w:val="Caption"/>(.*?)</w:pPr>', xml).group(1)
    frame = re.search(r'<w:framePr w:w="(\d+)"', para)
    ind = re.search(r'<w:ind w:left="(\d+)" w:right="(\d+)"/>', para)
    within = int(frame.group(1)) / 20 if frame else TEXT_W
    back = next(n.attrs for n in richdoc.parse(docxread.read(out.read_bytes(), "caption.docx")["html"]).walk() if n.tag == "figure")
    return within - (sum(int(x) for x in ind.groups()) / 20 if ind else 0), back


cap = '<figure data-id="f1" data-width="40"{}><img src="figures/p.png"><figcaption>A caption.</figcaption></figure>\n'
locked, back = caption_width(cap.format(""), wide)
check(abs(locked - TEXT_W * 0.4) < 0.5 and "data-caption-width" not in back, f"a locked caption is as wide as its picture, and comes back locked ({locked:.0f} pt)")
own, back = caption_width(cap.format(' data-caption-width="100"'), wide)
check(abs(own - TEXT_W) < 0.5 and back.get("data-caption-width") == "100", f"an unlocked caption runs the text width under a narrower picture, and comes back so ({own:.0f} pt)")
own, back = caption_width(cap.format(' data-caption-width="70"'), wide)
check(abs(own - TEXT_W * 0.7) < 0.5 and back.get("data-caption-width") == "70" and back.get("data-width") == "40", f"a caption keeps a width of its own, the picture its own ({own:.0f} pt)")
framed, back = caption_width(cap.format(' data-caption-width="70" data-wrap="left"'), wide)
check(abs(framed - TEXT_W * 0.7) < 0.5 and back.get("data-caption-width") == "70", f"a wrapped figure's frame is as wide as its caption ({framed:.0f} pt)")
docs.edit(doc, [{"op": "figure", "after": "end", "file": added["file"], "caption": "With its own width.", "caption_width": 90}])
draft = (docs.folder(doc) / "draft.html").read_text(encoding="utf-8")
check(re.search(r'data-width="46" data-caption-width="90"><img src="figures/small\.png"><figcaption>With its own width\.', draft), "an agent can give a caption its own width")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
shutil.rmtree(T, ignore_errors=True)
sys.exit(0 if passed == len(RESULTS) else 1)
