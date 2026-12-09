"""Tests for OCR of scanned PDFs and the lint of a PDF's text (ocr.py).

Run:  python tests/test_ocr.py
The PDFs are made here (tests/paperpdf.py; a Japanese one with a ToUnicode map) and read with Poppler; the scan is
OCR'd with the Tesseract programs.tesseract() finds (`litwik get-tesseract` installs it). Without Poppler or Tesseract
the checks FAIL, not skip. Exit code 0 when every check passes.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import paperpdf  # noqa: E402

from litwik import ocr, pdftext, programs  # noqa: E402

RESULTS: list[tuple[bool, str]] = []
T = Path(tempfile.mkdtemp(prefix="litwik_ocr_test_"))
TITLE = "Pupil-linked arousal sharpens tone responses in mouse auditory cortex"
JAPANESE = ["日本語", "テキスト", "研究", "聴覚", "皮質", "神経", "反応", "音声"]


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def pdftotext_of(pdf: Path, first_page_only: bool = False) -> str:
    tool = pdftext.poppler()
    pages = ["-l", "1"] if first_page_only else []
    done = subprocess.run([tool[0], "-enc", "UTF-8", *pages, str(pdf), "-"], capture_output=True, timeout=120)
    return done.stdout.decode("utf-8", "replace")


def japanese_pdf(words: list[str]) -> bytes:
    """A one-page PDF of `words`, ten to a line, set in a CID font (not embedded) whose ToUnicode map gives each code
    its character: the shape a Japanese paper's text layer has, as far as pdftotext is concerned."""
    chars = sorted(set("".join(words)) | {" "})
    code = {c: i + 1 for i, c in enumerate(chars)}
    lines = [" ".join(words[i:i + 10]) for i in range(0, len(words), 10)]
    content = " ".join(f"BT /F1 14 Tf 54 {740 - 24 * n} Td <{''.join(f'{code[c]:04X}' for c in line)}> Tj ET"
                       for n, line in enumerate(lines)).encode("ascii")
    bfchar = "\n".join(f"<{code[c]:04X}> <{ord(c):04X}>" for c in chars)
    cmap = ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
            "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
            f"{len(chars)} beginbfchar\n{bfchar}\nendbfchar\n"
            "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n").encode("ascii")
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        4: b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        5: b"<< /Type /Font /Subtype /Type0 /BaseFont /MSGothic /Encoding /Identity-H /DescendantFonts [6 0 R] /ToUnicode 7 0 R >>",
        6: (b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /MSGothic /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) "
            b"/Supplement 0 >> /FontDescriptor 8 0 R /DW 1000 >>"),
        7: b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream",
        8: (b"<< /Type /FontDescriptor /FontName /MSGothic /Flags 4 /FontBBox [0 -120 1000 880] /ItalicAngle 0 /Ascent 880 "
            b"/Descent -120 /CapHeight 700 /StemV 80 >>"),
    }
    out, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), {}
    for i in sorted(objects):
        offsets[i] = len(out)
        out += b"%d 0 obj\n" % i + objects[i] + b"\nendobj\n"
    xref, size = len(out), max(objects) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size + b"".join(b"%010d 00000 n \n" % offsets[i] for i in range(1, size))
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)
    return bytes(out)


def scanned_article() -> Path:
    """paperpdf.article() rendered at 150 dpi and saved by Pillow as a PDF of images only: a scan, with no text layer."""
    from PIL import Image

    src = T / "article.pdf"
    src.write_bytes(paperpdf.article())
    pages = T / "scan_pages"
    pages.mkdir()
    pdftoppm = Path(pdftext.poppler()[0]).with_name("pdftoppm" + (".exe" if os.name == "nt" else ""))
    subprocess.run([str(pdftoppm), "-r", "150", "-png", str(src), str(pages / "p")], check=True, timeout=300)
    images = [Image.open(p).convert("RGB") for p in sorted(pages.glob("p-*.png"))]
    scan = T / "scan.pdf"
    images[0].save(scan, save_all=True, append_images=images[1:], resolution=150)
    return scan


def test_clean_text_ok() -> None:
    pdf = T / "clean.pdf"
    pdf.write_bytes(paperpdf.article())
    q = ocr.text_quality(pdftotext_of(pdf))
    check(q["ok"] is True and q["clean"] >= 0.80, f"test_clean_text_ok: a paperpdf.article's text is clean: {q}")


def test_garbled_text_fails() -> None:
    cycle = ["tbe", "rn0del", "c0rtex,", "~", "l1ke"]
    q = ocr.text_quality(" ".join(cycle[i % len(cycle)] for i in range(300)))
    check(q["clean"] < 0.80 and q["ok"] is False and q["words"] == 300, f"test_garbled_text_fails: garbled OCR fails the lint: {q}")


def test_non_latin_skipped() -> None:
    q = ocr.text_quality(" ".join(JAPANESE[i % len(JAPANESE)] for i in range(300)))
    check(q["latin"] < 0.80 and q["ok"] is True, f"test_non_latin_skipped: 300 Japanese words are not linted: {q}")
    pdf = T / "japanese.pdf"
    pdf.write_bytes(japanese_pdf([JAPANESE[i % len(JAPANESE)] for i in range(50)]))
    quality = ocr.pdf_quality(pdf)
    check(quality["letters"] > 0 and quality["latin"] < 0.80, f"test_non_latin_skipped: the Japanese PDF's text is read: {quality}")
    got = ocr.needs_ocr(pdf)
    check(got == "", f"test_non_latin_skipped: a PDF of 50 Japanese words needs no OCR: {got!r}")


def test_no_ascii_words() -> None:
    try:
        q = ocr.text_quality("日本語 テキスト")
    except Exception as exc:  # noqa: BLE001 - the check is that nothing is raised
        check(False, f"test_no_ascii_words: raised {exc!r}")
        return
    check(q["clean"] == 0.0 and q["words"] == 2, f"test_no_ascii_words: no token holds an ASCII letter: clean 0.0: {q}")


def test_scan_ocr() -> None:
    scan = scanned_article()
    got = ocr.needs_ocr(scan)
    check(got == "no text", f"test_scan_ocr: an image-only PDF needs OCR for 'no text': {got!r}")
    out = T / "scan.ocr.pdf"
    q = ocr.ocr_pdf(scan, out)
    first = " ".join(pdftotext_of(out, first_page_only=True).split())
    check(TITLE in first, f"test_scan_ocr: the OCR'd first page holds the title: {first[:160]!r}")
    check(q["ok"] is True and q["engine"] == f"Tesseract {programs.version_of(programs.tesseract())}" and q["engine"] != "Tesseract ",
          f"test_scan_ocr: the OCR'd text passes the lint, and the engine is named: {q}")


def test_ocr_out_exists() -> None:
    scan = T / "scan.pdf" if (T / "scan.pdf").exists() else scanned_article()
    out = T / "taken.pdf"
    out.write_bytes(b"already here")
    try:
        ocr.ocr_pdf(scan, out)
        raised = None
    except ocr.Failed as exc:
        raised = exc
    check(raised is not None and out.read_bytes() == b"already here",
          f"test_ocr_out_exists: an existing out is refused (Failed: {raised}) and left as it was")


check(pdftext.poppler() is not None, "Poppler's pdftotext is installed (these tests need it)")
check(programs.tesseract() is not None, "Tesseract is installed (these tests need it: litwik get-tesseract)")
test_clean_text_ok()
test_garbled_text_fails()
test_non_latin_skipped()
test_no_ascii_words()
test_scan_ocr()
test_ocr_out_exists()

shutil.rmtree(T, ignore_errors=True)
failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)
