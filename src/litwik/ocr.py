"""When a PDF needs OCR, OCR it with Tesseract, and lint the text either way.

A PDF's text layer can be missing (a scan of paper pages) or poor (an old OCR a publisher made). Its first pages are read
with Poppler's pdftotext and the text is measured:

- MIN_WORDS = 200: fewer whitespace-separated words than this on the first PAGES pages is "no text" (the floor
  pdftext.read keeps for a paper read from its PDF);
- LATIN = 0.80: the share of letters that are ASCII letters. Text under it is in another script (Japanese, Chinese,
  Russian ...) and is not linted: WORD below describes English words only;
- CLEAN = 0.80: the share of the tokens holding an ASCII letter that look like a word (WORD: an optional opening
  bracket or quote, a letter, lower-case letters, hyphen- or apostrophe-joined parts, closing punctuation). Text under
  it is "poor text": OCR misreadings such as "tbe", "rn0del" and "c0rtex" do not match;
- DPI = 300: the resolution pages are rendered at for Tesseract;
- PAGES = 6: how many pages from the start are read for the measure.

LATIN and CLEAN were measured on the 601 PDFs in the store on 2026-12-08: 16 were in a non-Latin script; of the 585 in
Latin script, 2 had a clean share under 0.80, and old publisher scans with their own OCR came out at 0.89-0.97.

needs_ocr(pdf) says why a PDF needs OCR ("no text", "poor text") or "" when it does not; ocr_pdf(pdf, out) writes a
Tesseract-OCR'd copy of it to `out`, never over an existing file. Missing: Tesseract is not installed; Failed: a
program failed, or `out` exists.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import pdftext, programs

MIN_WORDS = 200
LATIN = 0.80
CLEAN = 0.80
DPI = 300
PAGES = 6
WORD = re.compile(r"^[\(\[\"']?[A-Za-z][a-z]*(?:[-'][a-z]+)*[\)\]\"',.;:?!]*$")


class Missing(Exception):
    """Tesseract is not installed."""


class Failed(Exception):
    """A program failed, its output could not be read, or the output file exists."""


def text_quality(text: str) -> dict:
    """The measure of a text: words, letters, the ASCII share of the letters (latin), the share of the tokens holding an
    ASCII letter that match WORD (clean), and whether it passes (ok): non-Latin text passes unlinted, else it needs
    MIN_WORDS words and a clean share of CLEAN."""
    tokens = text.split()
    letters = sum(1 for c in text if c.isalpha())
    ascii_letters = sum(1 for c in text if c.isascii() and c.isalpha())
    latin = ascii_letters / letters if letters else 0.0
    lettered = [t for t in tokens if any(c.isascii() and c.isalpha() for c in t)]
    clean = sum(1 for t in lettered if WORD.match(t)) / len(lettered) if lettered else 0.0
    if letters > 0 and latin < LATIN:
        ok = True
    else:
        ok = len(tokens) >= MIN_WORDS and clean >= CLEAN
    return {"words": len(tokens), "letters": letters, "latin": latin, "clean": clean, "ok": ok}


def pdf_quality(pdf: Path) -> dict:
    """text_quality of the first PAGES pages of a PDF, read by Poppler's pdftotext (never Xpdf's). Failed when Poppler
    is not installed or pdftotext fails."""
    tool = pdftext.poppler()
    if tool is None:
        raise Failed("Poppler's pdftotext is not installed")
    try:
        done = subprocess.run([tool[0], "-enc", "UTF-8", "-l", str(PAGES), str(pdf), "-"], capture_output=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Failed(f"pdftotext could not read {pdf.name}: {exc}") from exc
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip()[:300]
        raise Failed(f"pdftotext could not read {pdf.name} (exit {done.returncode}): {said}")
    return text_quality(done.stdout.decode("utf-8", "replace"))


def needs_ocr(pdf: Path) -> str:
    """Why a PDF needs OCR: "no text" (under MIN_WORDS words), "poor text" (a clean share under CLEAN), or "" when it
    does not (its text passes, or is in a non-Latin script)."""
    q = pdf_quality(pdf)
    if q["letters"] > 0 and q["latin"] < LATIN:
        return ""
    if q["words"] < MIN_WORDS:
        return "no text"
    if q["clean"] < CLEAN:
        return "poor text"
    return ""


def _page_number(png: Path) -> int:
    return int(png.stem.rsplit("-", 1)[1])


def ocr_pdf(pdf: Path, out: Path) -> dict:
    """OCR a PDF with Tesseract: its pages rendered at DPI, read as English, written as a PDF with a text layer to `out`
    (never over an existing file). The pdf_quality of the result, with "engine": "Tesseract <version>". Missing when
    Tesseract is not installed; Failed, with nothing left at `out`, when a program fails, the result cannot be read, or
    `out` exists."""
    tesseract = programs.tesseract()
    if tesseract is None:
        raise Missing("Tesseract is not installed: run litwik get-tesseract")
    out = Path(out)
    if out.exists():  # (checked again by the write itself; this saves the OCR's time)
        raise Failed(f"{out} exists")
    tool = pdftext.poppler()
    if tool is None:
        raise Failed("Poppler is not installed")
    pdftoppm = Path(tool[0]).with_name("pdftoppm" + (".exe" if os.name == "nt" else ""))  # Poppler's, beside its pdftotext
    with tempfile.TemporaryDirectory(prefix="litwik_ocr_") as tmp:
        work = Path(tmp)
        try:
            render = subprocess.run([str(pdftoppm), "-r", str(DPI), "-png", str(pdf), str(work / "p")], capture_output=True)
        except OSError as exc:
            raise Failed(f"pdftoppm could not be run: {exc}") from exc
        if render.returncode != 0:
            raise Failed(f"pdftoppm could not render {pdf.name} (exit {render.returncode}): "
                         f"{render.stderr.decode('utf-8', 'replace').strip()[:300]}")
        pngs = sorted(work.glob("p-*.png"), key=_page_number)
        if not pngs:
            raise Failed(f"pdftoppm rendered no pages of {pdf.name}")
        (work / "pages.txt").write_text("".join(f"{p}\n" for p in pngs), encoding="utf-8")
        try:
            read = subprocess.run([tesseract, str(work / "pages.txt"), str(work / "ocr"), "-l", "eng", "pdf"], capture_output=True)
        except OSError as exc:
            raise Failed(f"Tesseract could not be run: {exc}") from exc
        if read.returncode != 0:
            raise Failed(f"Tesseract could not read {pdf.name} (exit {read.returncode}): "
                         f"{read.stderr.decode('utf-8', 'replace').strip()[:300]}")
        made = work / "ocr.pdf"
        if not made.is_file():
            raise Failed(f"Tesseract wrote no ocr.pdf for {pdf.name}")
        quality = pdf_quality(made)
        data = made.read_bytes()
        try:
            handle = open(out, "xb")
        except FileExistsError as exc:
            raise Failed(f"{out} exists") from exc
        except OSError as exc:
            raise Failed(f"{out} could not be written: {exc}") from exc
        try:
            with handle:
                handle.write(data)
        except OSError as exc:
            out.unlink(missing_ok=True)
            raise Failed(f"{out} could not be written: {exc}") from exc
    return {**quality, "engine": f"Tesseract {programs.version_of(tesseract)}"}
