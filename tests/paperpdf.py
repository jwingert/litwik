"""A paper as a PDF, for tests: text set at positions in Helvetica, the way a journal sets a page.

`pdf(pages)` writes any pages; `article()` is a three-page paper with what a reader of PDFs has to tell apart: running
heads, page numbers, a download stamp, a title block, an abstract, headings, paragraphs (one broken by the page's end,
in the middle of a word), print inside a figure, two legends (one after the reference list, as in an author's
manuscript) and a numbered reference list.
"""
from __future__ import annotations

import textwrap

LEFT, WIDE = 54, 46  # the text's left edge, and the characters of a narrow line


def pdf(pages: list[list[tuple[float, float, float, str]]], doi: str = "") -> bytes:
    """A PDF with one page per list of (x, y, size, text) lines; y is measured from the page's foot, in points."""
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"}
    kids, n = [], 4
    for lines in pages:
        data = " ".join(f"BT /F1 {size:g} Tf {x:g} {y:g} Td ({esc(text)}) Tj ET" for x, y, size, text in lines).encode("latin-1")
        objects[n] = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (n + 1)
        objects[n + 1] = b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"
        kids.append(n)
        n += 2
    objects[2] = b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] /Count %d >>" % len(kids)
    out, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), {}
    for i in sorted(objects):
        offsets[i] = len(out)
        out += b"%d 0 obj\n" % i + objects[i] + b"\nendobj\n"
    xref, size = len(out), max(objects) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size + b"".join(b"%010d 00000 n \n" % offsets[i] for i in range(1, size))
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)
    return bytes(out)


def para(x: float, y: float, text: str | list[str], size: float = 10, chars: int = WIDE, indent: float = 0) -> tuple[list, float]:
    """A paragraph's lines from (x, y) downwards, and the height its next neighbour starts at. A list is taken line by
    line as it stands; `indent` sets every line after the first further in (a reference's hanging indent)."""
    lines = text if isinstance(text, list) else textwrap.wrap(text, chars)
    out = [(x + (indent if i else 0), y - i * size * 1.2, size, line) for i, line in enumerate(lines)]
    return out, y - len(lines) * size * 1.2 - size * 1.1


ABSTRACT = ("Arousal changes how sensory cortex responds to sound, but its effect on frequency tuning is unsettled. We imaged "
            "layer 2/3 neurons in the auditory cortex of awake mice while tracking pupil diameter. Tone-evoked responses were "
            "largest at intermediate pupil size, and tuning was sharpest there. The result held when locomotion was excluded.")
INTRO_1 = ("Behavioral state shapes sensory processing across the cortex. In the visual system, locomotion raises the gain "
           "of responses, whereas in the auditory system it lowers them. Whether these opposite effects share one cause is "
           "not known, and the part played by arousal alone has been hard to separate from that of movement.")
# a paragraph the page's end breaks in the middle of a word; "tone-" at a line end is a hyphen that belongs to the word
INTRO_2_FIRST = ["Pupil diameter gives a moment by moment readout", "of arousal. Here we ask how it relates to tone-",
                "evoked activity, and we estimate the contribu-"]
INTRO_2_REST = ["tion of neuromodulatory input to cortical gain", "during quiet wakefulness, when the animal sits", "still and no movement confounds the measure."]
RESULTS_1 = ("We recorded from 412 neurons in 6 mice. Responses to tones grew with pupil diameter up to about half of its "
             "range and fell beyond it, an inverted-U relation. Tuning width followed the opposite course, so that tuning "
             "was sharpest at intermediate arousal (Figure 1). Tone-evoked suppression was weakest in the same range.")
LEGEND_1 = ("Figure 1. Arousal sharpens tuning. (A) Tuning curves of one example neuron at three pupil sizes. (B) Tuning "
            "width against pupil diameter for all neurons; n = 412 neurons from 6 mice. Error bars show SEM.")
DISCUSSION = ("Our results separate arousal from locomotion in the auditory cortex. The inverted-U relation agrees with "
              "earlier work on membrane potential and suggests an optimal state for sound detection. A limit of the study "
              "is that pupil diameter also follows luminance, which we held constant but could not remove entirely.")
DISCUSSION_2 = ("Future work should record the activity of cholinergic and noradrenergic axons in the same animals, "
                "to learn which of the two carries the signal that pupil diameter reports in these experiments.")
METHODS = ("Mice were head-fixed on a wheel and imaged with a two-photon microscope at 30 Hz. Pure tones of 4 to 64 kHz "
           "were played at 60 dB SPL in random order. Pupil diameter was measured from video of the eye at 30 Hz, and "
           "trials with running speed above 1 cm per second were excluded from every analysis in this paper.")
LEGEND_2 = ("Figure 2. Tone responses during locomotion. (A) Mean response of all neurons while the mouse ran and while it "
            "sat still. (B) The difference between the two states for each neuron, sorted by best frequency.")


def reference(n: int) -> str:
    return (f"{n}. Author{n}, A. B., Writer{n}, C. & Scholar{n}, D. E. A study of state number {n} and its effect on "
            f"sensory cortex. J. Imag. Res. {n + 10}, {n}00-{n}12 ({1998 + n}).")


def article(doi: str = "10.5555/test.2024.1", title: str = "Pupil-linked arousal sharpens tone responses in mouse auditory cortex",
            references: int = 10, name_doi: bool = True, heading: bool = True) -> bytes:
    """The three-page paper, in one column. `name_doi` False leaves the DOI off its first page: the paper is then known
    by its title. `heading` False prints the reference list without its heading, as PNAS does."""
    def furniture(page: int) -> list:
        return [(LEFT, 765, 8, f"Journal of Imaginary Results 12(3), {100 + page}"), (300, 28, 8, str(100 + page)),
                (LEFT, 14, 6, "Downloaded from https://example.org by Some University on 1 May 2026")]

    one = furniture(1)
    block, y = para(LEFT, 735, title, 18, 52)
    one += block
    one += [(LEFT, y, 10, "Ada B. Lovelace, Charles Babbage and Grace M. Hopper")]
    one += [(LEFT, y - 14, 8, "Department of Imaginary Neuroscience, University of Testing, Testville" + (f". doi: {doi}" if name_doi else ""))]
    block, y = para(LEFT, y - 40, ABSTRACT, 10, 95)
    one += block
    one += [(LEFT, y, 12, "Introduction")]
    block, y = para(LEFT, y - 18, INTRO_1, 10, 95)
    one += block
    block, _ = para(LEFT, y, INTRO_2_FIRST)  # the page's end breaks this paragraph in the middle of a word
    one += block

    two = furniture(2)
    block, y = para(LEFT, 735, INTRO_2_REST)
    two += block
    two += [(LEFT, y, 12, "Results")]
    block, y = para(LEFT, y - 18, RESULTS_1, 10, 95)
    two += block
    y -= 30  # a figure: its panel letters, axis labels and tick values
    two += [(70, y, 12, "A"), (330, y, 12, "B"), (60, y - 20, 8, "1.0"), (60, y - 60, 8, "0.5"), (90, y - 120, 7, "0"), (130, y - 120, 7, "25"),
            (170, y - 120, 7, "50"), (210, y - 120, 7, "75"), (250, y - 120, 7, "100"), (110, y - 134, 8, "Pupil diameter (% max)"),
            (350, y - 120, 7, "4 8 16 32 64"), (360, y - 134, 8, "Frequency (kHz)")]
    block, _ = para(LEFT, y - 160, LEGEND_1, 8, 120)
    two += block

    three = furniture(3)
    three += [(LEFT, 735, 12, "Discussion")]
    block, y = para(LEFT, 717, DISCUSSION, 10, 95)
    three += block
    block, y = para(LEFT, y, DISCUSSION_2, 10, 95)
    three += block
    three += [(LEFT, y, 12, "Methods")]
    block, y = para(LEFT, y - 18, METHODS, 10, 95)
    three += block
    if heading:
        three += [(LEFT, y, 12, "References")]
        y -= 18
    for n in range(1, references + 1):
        block, y = para(LEFT, y, reference(n), 8, 110, indent=12)
        three += block
        y += 4
    block, _ = para(LEFT, y - 24, LEGEND_2, 8, 120)  # as in an author's manuscript: a legend after the reference list
    three += block
    return pdf([one, two, three])
