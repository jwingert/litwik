"""Tests for reading a paper from its PDF (pdftext.py).

Run:  litwik's Python, with LITWIK_WIKI naming a wiki (nothing of it is read or written):  python tests/test_pdftext.py

The PDFs are made here (tests/paperpdf.py) and read with Poppler; without Poppler the tests are skipped. Exit code 0
when every check passes.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import paperpdf  # noqa: E402

from litwik import pdftext  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


if pdftext.poppler() is None:
    print("skipped: Poppler's pdftotext is not installed")
    sys.exit(0)
T = Path(tempfile.mkdtemp(prefix="litwik_pdftext_test_"))
PDF = T / "paper.pdf"
PDF.write_bytes(paperpdf.article())

print("\n== 1. Which program reads")
tool, version = pdftext.poppler()
check(Path(tool).name.lower().startswith("pdftotext") and version[:1].isdigit(), "Poppler's pdftotext is found, with its version")

print("\n== 2. What each block is")
got = pdftext.read(PDF, paperpdf.ABSTRACT)
items = got["items"]
kinds = [it["kind"] for it in items]
text = " ".join(it["text"] for it in items)
check(kinds == ["abstract", "body", "body", "body", "figure", "body", "body", "body", "figure"] and got["pages"] == 3
      and got["reader"] == pdftext.READER and got["poppler"] == version,
      "the paper comes out as its abstract, six paragraphs and two legends, in order; the reading says what made it")
check(items[0]["text"] == paperpdf.ABSTRACT and "Lovelace" not in text and "Department of Imaginary" not in text and "Pupil-linked arousal sharpens" not in text,
      "the abstract is the block that repeats the record's abstract; the title, authors and address before it are left out")
check("Journal of Imaginary Results" not in text and "Downloaded from" not in text and "Some University" not in text
      and not any(it["text"].strip() in ("101", "102", "103") for it in items),
      "running heads, page numbers and the download stamp, which names the reader's institution, are dropped")
check("Pupil diameter (% max)" not in text and "Frequency (kHz)" not in text and "4 8 16 32 64" not in text,
      "print inside a figure (axis labels, tick values, panel letters) is dropped")
check([it["section"] for it in items] == ["Abstract", "Introduction", "Introduction", "Results", "Figures", "Discussion", "Discussion", "Methods", "Figures"],
      "a short line before a paragraph is a heading, and names the section of what follows")

print("\n== 3. A paragraph the page's end broke")
mended = items[2]["text"]
check(mended.startswith("Pupil diameter gives a moment by moment readout") and mended.endswith("no movement confounds the measure.")
      and "the contribution of neuromodulatory input" in mended and items[2]["page"] == 1,
      "its two parts are one paragraph again, and the word the page broke is whole")
check("relates to tone-evoked activity" in mended, "a hyphen at a line end stays when the paper writes the word with it elsewhere")
check(pdftext._mend("contribu-", "tion", {"cortex"}) == "contribution" and pdftext._mend("tone-", "evoked", {"tone-evoked"}) == "tone-evoked"
      and pdftext._mend("state-", "dependent", {"state", "dependent"}) == "state-dependent"
      and pdftext._mend("moment-to-", "moment", set()) == "moment-to-moment" and pdftext._mend("in-", "creased", {"in", "increased"}) == "increased",
      "the hyphen's fate is decided by how the paper writes the word: joined, kept in a compound, kept after another hyphen")

print("\n== 4. Legends and references")
figs = [it for it in items if it["kind"] == "figure"]
check([(f["id"], f["label"]) for f in figs] == [("fig1", "Figure 1"), ("fig2", "Figure 2")] and figs[0]["text"] == paperpdf.LEGEND_1
      and figs[1]["text"] == paperpdf.LEGEND_2,
      "a block that opens with 'Figure 1.' is that figure's legend, whole; so is one printed after the reference list")
refs = got["references"]
check(len(refs) == 10 and refs[0]["text"].startswith("1. Author1, A. B.") and refs[0]["year"] == "1999" and refs[9]["text"].startswith("10. Author10")
      and all(r["text"].endswith(").") for r in refs),
      "the reference list is ten references, one per entry, each with its year")
check("Author3" not in text and "J. Imag. Res." not in text, "no reference is among the passages")
bare = T / "bare.pdf"
bare.write_bytes(paperpdf.article(references=12, heading=False))
unheaded = pdftext.read(bare, paperpdf.ABSTRACT)
check(len(unheaded["references"]) == 12 and "Author3" not in " ".join(it["text"] for it in unheaded["items"])
      and [it["kind"] for it in unheaded["items"]] == kinds,
      "a reference list printed without a heading is found by its run of numbered entries")
check(pdftext._citations("Angelaki, D.E., Gu, Y., and Deangelis, G.C. (2011). Visual and vestibular cue integration. Curr. Opin. Neurobiol. 21, 448.")
      and pdftext._citations("M. J. McGinley et al., Waking state. Neuron 87, 1143 (2015). 2. D. L. Ringach, Spontaneous activity. Curr. Opin. 19, 439 (2009).")
      and not pdftext._citations("Locomotion suppresses tone-evoked responses in mouse auditory cortex (Zhou et al., 2014; Schneider et al., 2014), "
                                 "whereas it raises the gain of visual responses (Niell and Stryker, 2010)."),
      "a block of references is known by its authors' names with initials; running text that cites by 'et al.' is not one")

print("\n== 5. The paper, with its passage IDs")
from litwik.parse import WINDOW  # noqa: E402

paper = pdftext.paper("lovelace-2024-pupil-arousal", got)
ids = [p.pid.split("#")[1] for p in paper.passages]
check(ids == ["a1", "p1", "p2", "p3", "fig1", "p4", "p5", "p6", "fig2"] and [p.kind for p in paper.passages] == kinds
      and all(p.pid.startswith("lovelace-2024-pupil-arousal#") for p in paper.passages) and len(paper.references) == 10,
      "the abstract is #a1, paragraphs are #p1 onwards in order, legends go by their figure: the IDs a paper read from XML has")
check(paper.passages[3].figs == ["fig1"] and paper.passages[4].label == "Figure 1" and paper.passages[1].figs == [],
      "a paragraph that mentions a figure whose legend was found is linked to it")
long_words = " ".join(f"word{n} follows the last one and" for n in range(WINDOW))
block, _ = paperpdf.para(54, 735, long_words, 9, 110)
(T / "long.pdf").write_bytes(paperpdf.pdf([block]))
long_paper = pdftext.paper("k", pdftext.read(T / "long.pdf"))
check(len(long_paper.passages) > 1 and [p.pid for p in long_paper.passages][:2] == ["k#p1.1", "k#p1.2"],
      "a long paragraph is cut into windows, #p1.1 and #p1.2, as for XML")

print("\n== 6. A reading is kept")
kept = T / "paper.pdf.json"
first = pdftext.parse_pdf("k", PDF, paperpdf.ABSTRACT, kept=kept)
check(kept.is_file() and pdftext.load(kept) == got, "the reading is written beside the PDF")
PDF.write_bytes(paperpdf.article(references=3))  # (the file changes under it)
again = pdftext.parse_pdf("k", PDF, paperpdf.ABSTRACT, kept=kept)
check([(p.pid, p.text) for p in again.passages] == [(p.pid, p.text) for p in first.passages] and len(again.references) == 10,
      "while the kept reading is there, the paper's passages and IDs are what they were")
kept.unlink()
fresh = pdftext.parse_pdf("k", PDF, paperpdf.ABSTRACT, kept=kept)
check(len(fresh.references) == 3 and kept.is_file(), "without it the PDF is read again, and the new reading kept")

print("\n== 7. A PDF that prints its reviews (eLife's reviewed preprints)")
REVIEW = ("This study addresses an important question, and its methods are sound. The claim that tuning follows arousal alone is not yet "
          "supported, because the authors did not measure the movements of the face in the same trials as the pupil.")
REPLY = ("The reviewer is right that movements of the face were not measured, and we say so in the revised text. We have added a control "
         "in which trials with any movement of the wheel were left out, and the result did not change.")


def reviewed(with_reviews: bool) -> bytes:
    one: list = [(54, 735, 12, "Abstract")]
    block, y = paperpdf.para(54, 717, paperpdf.ABSTRACT, 10, 95)
    one += block
    if with_reviews:
        one += [(54, y, 12, "eLife assessment")]
        block, y = paperpdf.para(54, y - 18, REVIEW, 10, 95)
        one += block
    one += [(54, y, 12, "Introduction")]
    block, _ = paperpdf.para(54, y - 18, paperpdf.INTRO_1, 10, 95)
    one += block
    two: list = [(54, 735, 12, "Discussion")]
    block, y = paperpdf.para(54, 717, paperpdf.DISCUSSION + " " + paperpdf.RESULTS_1 + " " + paperpdf.METHODS, 10, 95)
    two += block
    if with_reviews:
        for head, text in (("Reviewer #1 (Public Review):", ""), ("Summary:", REVIEW), ("Author response:", REPLY)):
            two += [(54, y, 12, head)]
            block, y = paperpdf.para(54, y - 18, text, 10, 95) if text else ([], y - 22)
            two += block
    return paperpdf.pdf([one, two])


(T / "reviewed.pdf").write_bytes(reviewed(True))
(T / "alone.pdf").write_bytes(reviewed(False))
seen = pdftext.read(T / "reviewed.pdf", paperpdf.ABSTRACT)
bare_reading = pdftext.read(T / "alone.pdf", paperpdf.ABSTRACT)
check([bool(it.get("review")) for it in seen["items"]] == [False, True, False, False, True, True]
      and [it["text"] for it in seen["items"] if not it.get("review")] == [it["text"] for it in bare_reading["items"]],
      f"the assessment, the review and the reply are marked, and nothing else: {[bool(it.get('review')) for it in seen['items']]}")
printed = pdftext.paper("k", seen)
check([(p.pid, p.kind) for p in printed.passages] == [("k#a1", "abstract"), ("k#p1", "review"), ("k#p2", "body"), ("k#p3", "body"), ("k#p4", "review"), ("k#p5", "review")] and [str(x) for x in printed.left_out] == ["reviews printed with the paper (peer review, 3 passages)"]
      and not pdftext.paper("k", bare_reading).left_out, "they keep their numbers and are marked")

first: list = [(54, 735, 12, "eLife Assessment")]
block, y = paperpdf.para(54, 717, REVIEW, 10, 95)
first += block
block, y = paperpdf.para(54, y, paperpdf.ABSTRACT, 10, 95)
first += block + [(54, y, 12, "Introduction")]
block, _ = paperpdf.para(54, y - 18, paperpdf.INTRO_1 + " " + paperpdf.DISCUSSION + " " + paperpdf.RESULTS_1, 10, 95)
(T / "before.pdf").write_bytes(paperpdf.pdf([first + block]))
kinds_now = [(it["kind"], bool(it.get("review"))) for it in pdftext.read(T / "before.pdf", paperpdf.ABSTRACT)["items"]]
check(kinds_now[-2:] == [("abstract", False), ("body", False)], f"an assessment printed before the abstract ends with it: {kinds_now}")

print("\n== 8. What cannot be read")
(T / "thin.pdf").write_bytes(paperpdf.pdf([[(54, 700, 10, "Only a few words here")], [(54, 700, 10, "and a second page")]]))
(T / "not.pdf").write_bytes(b"<html><body>Please enable JavaScript</body></html>")
said = []
for name in ("thin.pdf", "not.pdf"):
    try:
        pdftext.read(T / name)
        said.append("")
    except pdftext.Unreadable as exc:
        said.append(str(exc))
check("no text to speak of" in said[0] and said[1] and "Poppler could not read" in said[1],
      "a PDF with no text to speak of (a scan) and a file that is no PDF are refused, with the reason")
without = pdftext.read(T / "bare.pdf")
check(without["items"][0]["kind"] == "body" and not any(it["kind"] == "abstract" for it in without["items"])
      and len(without["references"]) == 12,
      "with no abstract known for the paper, nothing is called the abstract and nothing before it is left out")

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)
