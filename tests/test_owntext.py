"""Tests for what of a paper's files is its own text (owntext, parse, pdftext, build, claims): reviews, replies, forms and
back matter marked and left out of the search, formulas read once, numbers that stay, legends that end where they end,
claims that find text that moved, marking without building, and its undo.

Run:  litwik's Python:  python tests/test_owntext.py
Everything happens in a temp folder with a small wiki made here: no real wiki is read or written, no model is loaded and
no GPU is used. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_owntext_test_"))
ROOT = T / "wiki"
for sub in ("raw/papers", "raw/assets", "wiki/sources", "config", "kb", "home"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "tiny"\ntitle = "Tiny wiki"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")
# The Xpdf `litwik get-xpdf` installed in this account's litwik home is a program of this machine, like LITWIK_XPDF's:
# the temp LITWIK_HOME below would hide it, so it is named.
_own = Path(os.environ.get("LITWIK_HOME") or Path.home() / ".litwik") / "programs" / "xpdf" / "bin" / ("pdftotext.exe" if os.name == "nt" else "pdftotext")
if not os.environ.get("LITWIK_XPDF") and _own.is_file():
    os.environ["LITWIK_XPDF"] = str(_own)
for name in [k for k in os.environ if k.startswith("LITWIK_") and k != "LITWIK_XPDF"]:  # LITWIK_XPDF names a program, not a wiki
    del os.environ[name]
os.environ |= {"LITWIK_WIKI": str(ROOT), "LITWIK_HOME": str(ROOT / "home"), "LITWIK_NO_WIKIINDEX": "1"}
os.environ["LITWIK_NO_DOWNLOADS"] = "1"  # no network in the tests: litwik must not fetch Xpdf by itself here
sys.path.insert(0, str(SRC))
import numpy as np  # noqa: E402

from litwik import build, claims, common, config, kb, owntext, parse, pdftext, vectors  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
PAPERS, ASSETS, SOURCES = ROOT / "raw" / "papers", ROOT / "raw" / "assets", ROOT / "wiki" / "sources"
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def quiet(fn, *args, **kwargs):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fn(*args, **kwargs)
    return result, out.getvalue()


def docx(name: str, paragraphs: list[str]) -> Path:
    """A Word file. A paragraph's stretches between « and » are field instructions, as Word keeps them."""
    body = ""
    for p in paragraphs:
        runs = ""
        for i, part in enumerate(p.replace("»", "«").split("«")):
            tag = "w:instrText" if i % 2 else "w:t"
            runs += f'<w:r><{tag} xml:space="preserve">{escape(part)}</{tag}></w:r>' if part else ""
        body += f"<w:p>{runs}</w:p>"
    path = PAPERS / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="w"><w:body>{body}</w:body></w:document>')
    return path


def page(key: str) -> None:
    (SOURCES / f"{key}.md").write_text("\n".join([
        "---", "type: source", f'title: "Title of {key}"', "tags: [species/mouse]", f"citekey: {key}", "authors: [Alder A, Other B]", "year: 2014",
        "journal: Journal", f"doi: 10.1/{key}", "species: [mouse]", "areas: [A1]", f"raw: raw/papers/{key}.xml", "evidence_basis: full-text", "---", ""]), encoding="utf-8")


def article(body: str, back: str = "", more: str = "") -> str:
    return (f'<article xmlns:mml="m" xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta><title-group><article-title>A title</article-title></title-group>'
            f"<abstract><p>Running suppresses responses.</p></abstract></article-meta></front><body>{body}</body><back>{back}</back>{more}</article>")


def words(n: int, stem: str = "word") -> str:
    return " ".join(f"{stem}{i}" for i in range(n))


print(f"temp folder: {T}")
print("== 1. A supplement that is not the paper's own, known by what it says")
filler = "The responses were measured again and the new analysis is described in the text of the paper in more detail. " * 30
REVIEWS = {
    "a peer-review file": "Peer Review File. Sounds in cortex. Corresponding Author: A. Alder. Reviewer comments, first round. Reviewer #1 (Remarks to the Author): "
                          "This is a solid study. " + filler + "We thank the reviewer for this point. " + filler + "Reviewer #2 (Remarks to the Author): The authors should show the raw data.",
    "reports of a journal that names them": "REVIEWER REPORTS: ABC-D-24-02638R1 Reviewer #1 Review of 'Sounds in cortex' In their manuscript the authors record. " + filler + "The reviewer asks for a control.",
    "an editor's note alone": "Editorial Note: This manuscript has been previously reviewed at another journal that is not operating a transparent peer review scheme. "
                              "This document only contains reviewer comments and rebuttal letters for versions considered at this journal.",
    "a process file": "Review Process File. Review Timeline: submission date 1 May. Transaction Report: letters and reports are not edited. Referee #1: The paper is clear. " + filler + "Referee #2: I agree.",
}
for what, text in REVIEWS.items():
    check(owntext.supplement_is(text) == "peer review", f"{what}: {owntext.supplement_is(text)!r}")
LETTER = "Dear Dr. Smith, dear editorial team, dear reviewers, We would like to thank you for the opportunity to revise our manuscript. Reviewer 1 asks for a control. " + filler + "We thank the reviewer."
check(owntext.supplement_is(LETTER) == "reply to the reviewers", "a letter to the editor and the reviewers")
check(owntext.supplement_is("Response to the reviewers. Point 1. The reviewer is right. " + filler) == "reply to the reviewers", "a response to the reviewers")
check(owntext.supplement_is(("The reviewer wants more animals. We added them, as reviewer 2 asked. " * 6) + filler) == "peer review", "a file that opens otherwise and is full of it")
FORMS = {
    "Nature's reporting summary": "Corresponding author(s): A. Alder. Reporting Summary. Nature Portfolio wishes to improve the reproducibility of the work that we publish. " + filler,
    "its later pages": "Data nature portfolio | reporting summary Policy information about availability of data All manuscripts must include a statement. " + filler,
    "an older checklist": "Corresponding Author: A. Alder # Main Figures: 7 nature neuroscience | reporting checklist " + filler,
    "eLife's form": "eLife's transparent reporting form We encourage authors to provide detailed information within their submission to facilitate the interpretation and replication of experiments. " + filler,
    "the MDAR checklist": "Materials Design Analysis Reporting (MDAR) Checklist for Authors The MDAR framework establishes a minimum set of requirements. " + filler,
    "the ARRIVE checklist": "The ARRIVE Essential 10: author checklist. Item 1. Study design. " + filler,
}
for what, text in FORMS.items():
    check(owntext.supplement_is(text) == "reporting form", f"{what}: {owntext.supplement_is(text)!r}")
check(owntext.supplement_is("Please wait... If this message is not eventually replaced by the proper contents of the document, your PDF viewer may not be able to display it.")
      == "form that cannot be shown", "the page a viewer shows for a form it cannot open")
OWN = {
    "methods that thank a reviewer once": "Supplementary Methods. " + filler * 3 + "We thank an anonymous reviewer for suggesting this control.",
    "methods that followed a guideline": "Supplementary Information. All procedures followed the ARRIVE guidelines. Further information is in the Reporting Summary linked to this article. " + filler,
    "scores by a blinded reviewer": "Supplementary Note 1. Two reviewers blinded to the condition scored each video. " + filler * 3 + "The reviewer saw no sound.",
    "a contents page": "Supplementary information. Sounds in cortex. In the format provided by the authors and unedited. Supplementary Figures 1-8. Supplementary Table 1. " + filler,
    "an empty one": "   ",
}
for what, text in OWN.items():
    check(owntext.supplement_is(text) == "", f"own: {what}")

print("\n== 2. Formulas are read once, without their source; Word's field codes are not read")
PRE = r"\documentclass[12pt]{minimal} \usepackage{amsmath} \usepackage{wasysym} \setlength{\oddsidemargin}{-69pt} \begin{document}"
TEX = PRE + r"$${\eta }_{p}^{2}$$\end{document}"
P = owntext.ET.fromstring(f'<p xmlns:mml="m">An effect (<inline-formula><alternatives><tex-math>{TEX}</tex-math><mml:math><mml:mi>η</mml:mi><mml:mn>p2</mml:mn></mml:math>'
                          "<inline-graphic/></alternatives></inline-formula>) was found.</p>")
check(owntext.text_of(P) == "An effect (ηp2) was found.", f"beside MathML the source goes: {owntext.text_of(P)!r}")
ALONE = owntext.ET.fromstring(f"<p>Power (<inline-formula><tex-math>{PRE}$(F(2,40)=7.943, p=0.001)$\\end{{document}}</tex-math></inline-formula>) rose.</p>")
check(owntext.text_of(ALONE) == "Power ( (F(2,40)=7.943, p=0.001) ) rose.", f"alone it is read as characters: {owntext.text_of(ALONE)!r}")
TWICE = owntext.ET.fromstring('<p xmlns:mml="m">constant <alternatives><mml:math>τ</mml:math><textual-form>τ</textual-form></alternatives> here</p>')
check(owntext.text_of(TWICE) == "constant τ here", "a formula given as MathML and as text is read once")
for source, want in {r"$65\deg $": "65°", r"}{}$\chi^2$": "χ2", r"$$\frac{a+b}{c}$$": "(a+b)/c", r"$\textrm{speed} = |c| \times 2$": "speed = |c| ×2",
                     r"\begin{equation*} y\sim \mathrm{sex}+\left(1|\mathrm{subject}\right) \end{equation*}": "y~sex+(1|subject)", r"$p<0.05\;\%$": "p<0.05 %"}.items():
    got = owntext.tex_text(PRE + source + r"\end{document}")
    check(got == want, f"{source} -> {got!r}")
check(owntext.without_markup("plain words") == ["plain words"] and owntext.without_markup(f"An effect ({TEX}ηp2) was found.")[0] == "An effect (ηp2) was found.",
      "a quotation taken while passages held the source")
path = PAPERS / "fields-2014-b-supp-1.docx"
with zipfile.ZipFile(path, "w") as z:
    z.writestr("word/document.xml", '<w:document xmlns:w="w"><w:body><w:p><w:r><w:t>Rates fell </w:t></w:r><w:r><w:fldChar><w:fldData xml:space="preserve">PEVuZE5vdGU+\nPENpdGU+</w:fldData></w:fldChar></w:r>'
               "<w:r><w:t>(Smith, 2010).</w:t></w:r></w:p></w:body></w:document>")
check(" ".join(owntext.without_fields(parse.supplement_text(path)).split()) == "Rates fell (Smith, 2010).", "nor is the data it keeps for itself")
path = docx("fields-2014-a-supp-1.docx", ["We smoothed the maps«ADDIN CSL_CITATION { \"title\" : \"Another paper\", \"abstract\" : \"Its words\" }» (Smith, 2010) as before.", "", "Fig«SEQ Fig»ure 1"])
text = parse.supplement_text(path)
check("Another paper" not in owntext.without_fields(text) and "(Smith, 2010) as before." in owntext.without_fields(text), "a reference manager's data is not text")
check("Another paper" in owntext.with_fields(text) and owntext.FIELD[0] not in owntext.with_fields(text), "what passages were numbered by is still known")
marked = f"start {owntext.FIELD[0]}ADDIN {words(700, 'data')}{owntext.FIELD[1]} (Smith, 2010) {words(500, 'own')}"
kept = parse.numbered_windows(marked)
plain = parse.windows(owntext.with_fields(marked))
check(len(kept) == len(plain) and not any("data" in w for w in kept), f"windows stay where they were, {sum(not w for w in kept)} of {len(kept)} of them empty now")
check(set(words(500, "own").split()) <= set(" ".join(kept).split()), "and nothing of the text is lost")
check(all(set(a.split()) <= set(b.split()) | {"start"} for a, b in zip(kept, plain)), "each holds words of the window it was")
for head, tail in (("", ""), ("a b ", " c d"), (words(345), ""), (words(349), " end")):  # marks at the ends count for no word
    text = f"{head} {owntext.FIELD[0]} SEQ {owntext.FIELD[1]} {tail} {owntext.FIELD[0]}{owntext.FIELD[1]}"
    check(len(parse.numbered_windows(text)) == len(parse.windows(owntext.with_fields(text))), f"as many windows as were numbered ({len(head.split())} words before a field)")

print("\n== 3. The XML: review sections, sub-articles, formulas")
KEY = "alder-2014-running"
BODY = (f"<sec><title>Results</title><p>Firing fell ({words(6, 'a')}).</p><p>An effect (<inline-formula><alternatives><tex-math>{TEX}</tex-math><mml:math>ηp2</mml:math></alternatives>"
        "</inline-formula>) was found in every animal of the group.</p></sec>"
        '<sec><title>Synthesis</title><p>Taken together, sounds and movements meet in cortex.</p></sec>'
        '<fig id="F1"><label>Figure 1</label><caption><p>Firing during bouts.</p></caption></fig>')
BACK = ("<sec><title>Synthesis</title><p>Reviewing Editor: C. Editor, University. Decisions are customarily a result of the Reviewing Editor and the peer reviewers.</p>"
        "<p>Reviewer 1 asks for more animals.</p></sec>"
        "<sec><title>Author Response</title><p>We thank the reviewer for the careful reading.</p><p>We added two animals."
        '<fig id="R9"><label>Figure R9</label><caption><p>A figure for the reviewers.</p></caption></fig></p></sec>'
        "<sec><title>Data availability</title><p>All data are available from the authors on request.</p></sec>"
        '<ref-list><ref id="B1"><element-citation><article-title>One</article-title></element-citation></ref></ref-list>')
SUB = ('<sub-article article-type="reply"><front-stub/><body><p>We thank the reviewers.</p><fig id="S1"><label>Author response image 1.</label><caption><p>For the reviewers.</p></caption></fig>'
       '<table-wrap id="S2"><label>Author response table 1.</label><table><tr><td>Mismatch</td><td>2.25</td></tr></table></table-wrap></body>'
       '<back><ref-list><ref id="SB1"><element-citation><article-title>Two</article-title></element-citation></ref></ref-list></back></sub-article>')
(PAPERS / f"{KEY}.xml").write_text(article(BODY, BACK, SUB), encoding="utf-8")
page(KEY)
paper = parse.parse(KEY)
pids = {p.pid.split("#")[1]: p for p in paper.passages}
check({n: p.kind for n, p in pids.items() if n.startswith("p")} == {"p1": "body", "p2": "body", "p3": "body", "p4": "review", "p5": "review", "p6": "review", "p7": "review", "p8": "back"},
      f"the reviews' paragraphs keep their numbers and are marked: {[(n, p.kind) for n, p in pids.items() if n.startswith('p')]}")
check(pids["p3"].section == "Synthesis" and pids["p3"].kind == "body" and pids["p4"].section == "Synthesis", "a paper's own section of that name stays its own")
check(pids["p8"].section == "Data availability" and pids["p8"].kind == "back", "a data statement is back matter")
check(pids["p2"].text == "An effect (ηp2) was found in every animal of the group.", "no LaTeX in a passage")
theirs = {p.pid.split("#")[1]: p for p in paper.passages if p.kind == "review" and p.section in ("Figures", "Tables")}
check([p.pid.split("#")[1] for p in paper.passages if p.kind in ("figure", "table")] == ["fig1"] and {p.label for p in theirs.values()} == {"Figure R9", "Author response image 1", "Author response table 1"},
      f"figures and tables of replies are marked, not the paper's: {[(n, p.label) for n, p in theirs.items()]}")
check([r.ref_id for r in paper.references] == ["B1"], "a reply's references are not the paper's")
said = [(x.where, x.what, x.passages) for x in paper.left_out]
check(("section 'Synthesis'", "review", 2) in said and ("section 'Author Response'", "reply to the reviewers", 2) in said
      and ("figures and tables of reviews and replies", "peer review", 3) in said and len(said) == 3, f"what is not searched is said: {said}")
TITLES = {"Author contributions": True, "Authors’ contributions": True, "CRediT authorship contribution statement": True, "Funding": True, "Funding information": True, "Grants": True,
          "Acknowledgements": True, "Acknowledgments and funding": True, "Conflict of interest statement": True, "Declaration of Competing Interest": True, "Competing financial interests": True,
          "Disclosures": True, "Data availability": True, "Data and code availability": True, "Data, Materials, and Software Availability": True, "Availability of data and material": True,
          "Code accessibility": True, "Data/code availability": True, "Lead contact": True, "Contact for Reagent and Resource Sharing": True, "Publisher’s note": True, "Reporting summary": True,
          "Generative AI statement": True, "Declaration of generative AI and AI-assisted technologies in the writing process": True, "ORCID iDs": True, "Peer review": True, "5.12.3 Software availability": True,
          "Significance statement": False, "Highlights": False, "Key points": False, "Ethics statement": False, "Supplementary information": False, "Extended data": False, "Key resources table": False,
          "Data analysis": False, "Data availability and quality": False, "Contributions of the basal ganglia": False, "Synthesis": False, "Abbreviations": False, "Materials and methods": False,
          "Data records": False, "Motor contributions to the temporal precision of auditory attention": False, "Interests of the animal": False, "Resources": False, "Data": False, "Open field": False,
          "Peer review of sounds by listeners": False, "Access to water": False, "Funding and the brain": False}
wrong = {title: owntext.back_title(title) for title, want in TITLES.items() if owntext.back_title(title) != want}
check(not wrong, f"back matter is known by a section's whole title ({len(TITLES)} titles) {wrong}")
check(owntext.back_matter(["STAR Methods", "Resource availability", "Lead contact"], "Ask the lead contact.") and not owntext.back_matter(["Data and software availability", "Processing of imaging data"], "Frames."),
      "a section goes by its own title, not by the one it stands in")
check(owntext.back_matter(["Data availability", ""], "On request.") and not owntext.back_matter([], "On request.") and not owntext.back_matter(["", ""], "x"), "one with no title by the one it stands in")
check(owntext.back_matter(["Additional information"], "How to cite this article: Alder, A. Sounds. J 1.") and not owntext.back_matter(["Notes"], "aThe recording was repeated in separate blocks."),
      "a title that says too little goes by the text")
STAMP = ("bioRxiv preprint doi: https://doi.org/10.1101/2022.06.29.498156 ; this version posted June 29, 2022. The copyright holder for this preprint (which was not certified by peer review) is the author/funder, "
         "who has granted bioRxiv a license to display the preprint in perpetuity. It is made available under a CC-BY-NC 4.0 International license .")
check(owntext.stamp(STAMP) and owntext.stamp(STAMP + " " + STAMP) and owntext.stamp(STAMP.replace("bioRxiv", "medRxiv")), "a preprint server's stamp, once or twice")
check(not owntext.stamp(STAMP + " Firing fell when the animal ran, and rose when it stood still again.") and not owntext.stamp("Rate of the units " + STAMP) and not owntext.stamp("We posted a bioRxiv preprint."),
      "not a paragraph that has one in it")

print("\n== 4. Supplements: what is marked keeps its numbers, legends end where they end")
KEY2 = "birch-2018-supplements"
(PAPERS / f"{KEY2}.xml").write_text(article(f"<sec><title>Results</title><p>{words(20, 'b')}</p></sec>"), encoding="utf-8")
page(KEY2)
sup = lambda n, text, ext="pdf": (PAPERS / f"{KEY2}-supp-{n}.{ext}", text)  # noqa: E731
ONE = "\n".join(["Supplementary Information", "", f"First own paragraph {words(12, 'x')}.", "", f"Second own paragraph {words(12, 'y')}.", "",
                 "Supplementary Figure 1. Firing in the two states. (a) The rate of each unit in the first state and in the second.", "",
                 "Supplementary Methods", "", f"We recorded with probes, and the rate of each unit was the mean over trials in that state {words(8, 'm')}.", "",
                 "Supplementary Fig. 2: Speed and firing. (a) The speed of the animal on the wheel is shown for each of the sessions.", "",
                 "Supplementary Table 1. Numbers of animals and of units in each of the groups that were compared here.", "",
                 "References", "", "1. Smith J. A paper on the subject of this work. Journal 1, 1-9 (2010). 2. Jones K. Another one. Journal 2, 2 (2011)."])
TWO = "Peer Review File\n\nReviewer #1 (Remarks to the Author): " + words(400, "r") + "\n\nSupplementary Figure 7. The reviewer asks what this figure shows in the second state of the animal.\n\n" + \
      f"We thank the reviewer. {words(20, 's')}"
THREE = f"Nature Portfolio wishes to improve the reproducibility of the work that we publish. Reporting Summary {words(30, 'f')}"
FOUR = f"Third own paragraph {words(12, 'z')}."
FILES = dict([sup(1, ONE), sup(2, TWO), sup(3, THREE), sup(4, FOUR), sup(5, LETTER)])
for p in FILES:
    p.write_bytes(b"%PDF")
real_text = parse.supplement_text
parse.supplement_text = lambda path, strict=False, reader=None: FILES.get(path) or real_text(path, strict, reader)
left: list = []
got = {p.pid.split("#")[1]: p for p in parse.parse_supplements(KEY2, [], False, left)}
check({n: p.kind for n, p in got.items()} == {"s1": "supplement", "s2": "supplement", "figS1": "figure", "s9": "supplement", "figS2": "figure", "s10": "supplement", "s11": "supplement",
                                              "s3": "review", "s4": "review", "figS7": "review", "s5": "supplement", "s6": "review", "s7": "review", "s8": "review"}, f"IDs and kinds: {[(n, p.kind) for n, p in got.items()]}")
check(got["s3"].text.startswith("Reviewer #1 (Remarks to the Author)") and got["s6"].text.startswith("Dear Dr. Smith"), "the letters' words are there, under their IDs")
check(got["s5"].text.startswith("Third own paragraph"), "two windows of the review file come between (the form never had numbers, and has no passages): the paragraph after it is still #s5")
check(got["figS1"].text.startswith("Firing in the two states.") and "probes" not in got["figS1"].text and got["figS1"].kind == "figure", "a legend ends at the next heading")
check(got["s9"].was == f"{KEY2}#figS1" and "probes" in got["s9"].text, "what follows it is numbered after all else, and says where it stood")
check(got["figS2"].text.startswith("Speed and firing.") and got["figS2"].was == f"{KEY2}#figS1" and got["figS2"].label == "Supplementary Fig. 2", "the next figure's label opens its legend")
check(got["figS7"].label == "Supplementary Fig. 7" and "We thank the reviewer." in got["figS7"].text, "a label in a review file makes no figure of the paper's, and its passage stays")
check([(x.where.split("-supp-")[1], x.what) for x in left] == [("2.pdf", "peer review"), ("3.pdf", "reporting form"), ("5.pdf", "reply to the reviewers")], "the files that are not searched are named with what they are")
check(left[0].passages == 3, f"and with their passages ({left[0].passages})")
FILES[PAPERS / f"{KEY2}-supp-2.pdf"] = TWO.replace("Peer Review File", "Supplementary Text").replace("Reviewer #1 (Remarks to the Author)", "Text").replace("reviewer", "reader")
again = {p.pid.split("#")[1]: p for p in parse.parse_supplements(KEY2, [])}
check(all(again[n].text == got[n].text for n in ("s1", "s2", "s5", "s6")) and again["s3"].kind == "supplement" and again["figS7"].kind == "figure", "a file that is the paper's after all only changes its kind")
FILES[PAPERS / f"{KEY2}-supp-2.pdf"] = TWO.replace("Supplementary Figure 7.", "Supplementary Figure 1.")
mine = {p.pid.split("#")[1]: p for p in parse.parse_supplements(KEY2, [])}
check(mine["figS1"].kind == "figure" and mine["figS1"].text == got["figS1"].text and "figS7" not in mine, "a label in a letter never takes the place of the paper's own figure")
FILES[PAPERS / f"{KEY2}-supp-2.pdf"] = TWO
FLD = PAPERS / "fir-2019-form-supp-1.docx"
with zipfile.ZipFile(FLD, "w") as z:
    z.writestr("word/document.xml", '<w:document xmlns:w="w"><w:body><w:p><w:r><w:t>One paragraph of the form that has a reference in it </w:t></w:r><w:r><w:fldChar><w:fldData xml:space="preserve">PEVuZE5vdGU+\r\n'
               'PENpdGU+\r\n</w:fldData></w:fldChar></w:r><w:r><w:t>(Smith, 2010).</w:t></w:r></w:p><w:p></w:p><w:p><w:r><w:t>A second paragraph of the same form, of at least eight words.</w:t></w:r></w:p></w:body></w:document>')
form = {p.pid.split("#")[1]: p.text for p in parse.parse_supplements("fir-2019-form", [])}
check(list(form) == ["s1", "s2"] and form["s2"].startswith("A second") and "(Smith, 2010)." in form["s1"] and "PEVu" not in form["s1"], f"the lines of a field's data are no paragraphs of their own: {list(form)}")
LONG = "Supplementary Figure 1. " + " ".join(f"Panel {i} shows the rate of the unit in the state of the animal in that session." for i in range(160))
check(len(LONG) > 10_000, "a legend of 10,000 characters")
cut = parse.split_legend("1", [LONG.split(". ", 1)[1]])
check([n for n, _ in cut] == ["1", ""] and len(cut[0][1][0]) <= parse.LEGEND_CHARS and cut[0][1][0].endswith("."), "one that runs on is cut at a sentence")
check(" ".join(cut[0][1] + cut[1][1]) == LONG.split(". ", 1)[1], "and no word of it is lost")
for lines, want, what in (
        (["The rate is given in the text (see", "", "Supplementary Fig. 3. The rate of the units in each of the states of the animal)."], ["1"], "a label that a sentence broke off before is a reference"),
        (["The rate of the units in each of the states of the animal.", "", "Supplementary Figure 3 shows the same for the other group of the animals."], ["1"], "so is one that goes on with a verb"),
        (["Time from tone onset (ms) Time from tone onset (ms) Rate", "", "Supplementary Fig. 3: The rate of the units in each of the states."], ["1", "3"], "print inside a figure does not hide a label"),
        (["The rate of the units in each of the states of the animal.", "", "Supplementary Figure 1. The rate of the units is the same in both."], ["1"], "the figure's own label again is not the next figure's"),
        (["The rate of the units in each of the states of the animal.", "", "REFERENCES", "", "1. Smith J. A paper on the subject of this work. Journal 1, 1-9 (2010)."], ["1", ""], "a reference list is not a legend")):
    check([n for n, _ in parse.split_legend("1", lines)] == want, f"{what}: {[n for n, _ in parse.split_legend('1', lines)]}")
heads = ["The rate of the units in each of the states of the animal is shown", "", "Supplementary Information", "", "for each of the sessions, and the mean over all of them is in black."]
check([n for n, _ in parse.split_legend("1", heads)] == ["1", ""] and [n for n, _ in parse.split_legend("1", heads, frozenset({"supplementary information"}))] == ["1"],
      "a running head inside a legend that goes over a page is no heading")
KEY3 = "cedar-2020-contents"
toc = ["Contents", "", "Supplementary Figure 1. Speeds. «PAGEREF _Toc1 \\h »2", "Supplementary Figure 2. Traces of units. «PAGEREF _Toc2 \\h »3", "",
       "Supplementary Figure «SEQ Supplementary_Figure \\* ARABIC »1. Speeds. The time that the animal spent at each of the speeds in the arena, with the mean of the group.", "",
       "Supplementary Figure «SEQ Supplementary_Figure \\* ARABIC »2. Traces of units. The trace of each of the units is shown with the speed of the animal, for the first session."]
docx(f"{KEY3}-supp-1.docx", toc)
fig = {p.pid.split("#")[1]: p for p in parse.parse_supplements(KEY3, [])}
check(fig["figS1"].text.startswith("Speeds. The time that") and fig["figS2"].text.startswith("Traces of units. The trace of each") and not any("PAGEREF" in p.text for p in fig.values()),
      "a contents list is not the legends: each figure has its own, without Word's codes")
check(not [n for n in fig if n.startswith("s")], "and the contents lines, which the legends repeat, are no passages")

print("\n== 5. The build says what is not searched; claims find text that moved, and keep the passage they rest on")
conn = common.connect()
with conn:
    conn.executescript(build.SCHEMA)
    conn.execute("ALTER TABLE passages DROP COLUMN was")  # a knowledge base from before
claims.migrate(conn)
check("was" in {r[1] for r in conn.execute("PRAGMA table_info(passages)")}, "an older knowledge base gets the column")
OLD = {f"{KEY2}#s1": got["s1"].text, f"{KEY2}#figS1": got["figS1"].text + " " + got["s9"].text, f"{KEY2}#s3": got["s3"].text, f"{KEY2}#s4": got["s4"].text,
       f"{KEY2}#figS7": got["figS7"].text, f"{KEY2}#p1": words(20, "b")}
with conn:
    conn.execute("INSERT INTO papers (citekey, title, source_page, version) VALUES (?, 't', 'wiki/sources/x.md', 'published')", (KEY2,))
    for n, (pid, text) in enumerate(OLD.items()):
        conn.execute("INSERT INTO passages (pid, citekey, kind, section, label, text, image, ord) VALUES (?, ?, ?, '', '', ?, '', ?)",
                     (pid, KEY2, "figure" if "fig" in pid else "supplement", text, n))
    for cid, pid, span, claim in (("c1", "figS1", "We recorded with probes, and the rate of each unit was the mean over trials in that state", "Probes were used."),
                                  ("c2", "figS7", f"We thank the reviewer. {words(8, 's')}", "A reply."),
                                  ("c3", "s1", f"First own paragraph {words(12, 'x')}", "It has 99 units."),
                                  ("c4", "figS1", "Firing in the two states.", "Two states, two firing levels."),
                                  ("c6", "figS7", f"We thank the reviewer. {words(8, 's')}", "A reply, with a figure.")):
        conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, context_pids, figure, verified_span, verified_support, support_verdict, version) "
                     "VALUES (?, ?, 'finding', ?, ?, ?, '', ?, 1, 1, 'supported', 'published')", (KEY2, cid, claim, span, f"{KEY2}#{pid}", "Supplementary Fig. 7" if cid == "c6" else ""))
if parse.xpdf() is None:
    # KEY2's passages above were read with Poppler's pdftotext, the one here: say so, as a build here would have, or its
    # rebuild (strict: it is indexed already) waits for the Xpdf that never read it and keeps the paper as it was
    print("  note  no Xpdf 4 pdftotext here: the paper's supplements are read with Poppler's, as above "
          "(`litwik get-xpdf` installs Xpdf 4, which reads them as on Opal)")
    with conn:
        build.record_reader(conn, KEY2, "poppler")
_, said = quiet(build.build, [KEY2], False)
check(f"{KEY2}: not searched, not the paper's own text: {KEY2}-supp-2.pdf (peer review, 3 passages); {KEY2}-supp-3.pdf (reporting form, 1 passage); {KEY2}-supp-5.pdf (reply" in said,
      "the build's output names the files that are not searched")
check(f"{KEY2}: 16 passages (6 not searched)" in said, f"and counts their passages: {[x for x in said.splitlines() if 'not searched), ' in x]}")
rows = {r["cid"]: r for r in conn.execute("SELECT * FROM claims WHERE citekey = ?", (KEY2,))}
check(rows["c1"]["verified_span"] == 1 and rows["c1"]["pid"] == f"{KEY2}#s9", f"a claim on text that left a legend has the passage it stands in now ({rows['c1']['pid']})")
check(rows["c4"]["verified_span"] == 1 and rows["c4"]["pid"] == f"{KEY2}#figS1", "one on the legend keeps the legend")
check(rows["c2"]["verified_span"] == 1 and rows["c2"]["pid"] == f"{KEY2}#figS7" and rows["c6"]["verified_span"] == 1, "one on a letter to the reviewers, or on a figure in it, keeps its passage")
check(rows["c3"]["verified_span"] == 0 and "numbers not in" in rows["c3"]["span_note"] and "1 of 5 claims no longer pass" in said, "one that fails today's rules is flagged, as by every build")
check(claims.paragraphs(conn, KEY2)[f"{KEY2}#s9"]["was"] == f"{KEY2}#figS1", "where the text stood is kept in the knowledge base")
check("figS7" in claims.figure_set(conn, KEY2) and "figS7" not in claims.figure_set(conn, KEY2, own=True), "a letter's figure is one for a claim that has it, and none for a new claim")
paras = claims.paragraphs(conn, KEY2)
res = claims.check_claim({"id": "x", "kind": "finding", "claim": "Probes were used.", "span": "We recorded with probes, and the rate of each unit", "pid": f"{KEY2}#s1"}, KEY2, paras, {}, claims.settings())
check("span not found" in " ".join(res["problems"]), "a wrong passage is still a wrong passage")
NUM = {f"{KEY2}#fig1": {"pid": f"{KEY2}#fig1", "text": "A legend.", "was": ""}, f"{KEY2}#s1": {"pid": f"{KEY2}#s1", "text": "There were 41 units in all of the groups.", "was": f"{KEY2}#fig1"},
       f"{KEY2}#p1": {"pid": f"{KEY2}#p1", "text": "The units fired at a low rate in all of the groups.", "was": ""}}
res = claims.check_claim({"id": "x", "kind": "finding", "claim": "41 units fired at a low rate.", "span": "The units fired at a low rate", "pid": f"{KEY2}#p1", "context_pids": [f"{KEY2}#fig1"]}, KEY2, NUM, {}, claims.settings())
check(not res["problems"], f"a context passage's numbers are found where its text is now {res['problems']}")
(PAPERS / f"{KEY}.xml").write_text(article(BODY, BACK, SUB), encoding="utf-8")
quiet(build.build, [KEY], False)
with conn:
    conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, context_pids, figure, verified_span, verified_support, version) VALUES "
                 "(?, 'c1', 'finding', 'An effect.', ?, ?, '', '', 1, 1, 'published')", (KEY, f"An effect ({TEX}ηp2) was found in every animal", f"{KEY}#p2"))
claims.recheck(conn, KEY)
r = conn.execute("SELECT span, verified_span FROM claims WHERE citekey = ?", (KEY,)).fetchone()
check(r["verified_span"] == 1 and r["span"] == "An effect (ηp2) was found in every animal", f"a quotation with a formula's source in it finds the words as they are now ({r['span']!r})")
KEY4 = "dogwood-2021-labels"
(PAPERS / f"{KEY4}.xml").write_text(article(f"<sec><title>Results</title><p>{words(20, 'd')}</p></sec>"), encoding="utf-8")
page(KEY4)
docx(f"{KEY4}-supp-1.docx", ["Supplementary Fig. 14: Tuning of the units in each of the layers.", "", "Supplementary Table 2: Numbers of the units in each of the layers."])
quiet(build.build, [KEY4], False)
check({"figS14", "tableS2"} <= set(claims.figure_set(conn, KEY4)), f"a labelled figure of a supplement exists, passage of its own or not: {list(claims.figure_set(conn, KEY4))}")

print("\n== 6. Marked passages are read by their IDs and not searched; the setting puts them back; marking needs no build")


def found(word: str) -> list[str]:
    return sorted(r[0].split("#")[1] for r in conn.execute("SELECT p.pid FROM passages_fts f JOIN passages p ON p.id = f.rowid WHERE passages_fts MATCH ? AND p.citekey = ?", (word, KEY2)))


asked: list[int] = []


def encode(texts):
    asked.append(len(texts))
    return np.ones((len(texts), common.EMBED_DIM), dtype="float32")


def with_vector() -> set[str]:
    return {r[0].split("#")[1] for r in conn.execute("SELECT p.pid FROM passages p JOIN passage_codes c ON c.id = p.id WHERE p.citekey = ?", (KEY2,))}


theirs = {"s3", "s4", "figS7", "s6", "s7", "s8"}
check(found("remarks") == [] and found("r7") == [] and found("x3") == ["s1"], f"no word of a letter is in the full-text table: {found('remarks')}")
build.embed_paper(conn, KEY2, encode)
check(asked == [10] and with_vector() == {"p1", "a1", "s1", "s2", "figS1", "s9", "figS2", "s10", "s11", "s5"}, f"and none has a vector ({asked}, {sorted(with_vector())})")
check(KEY2 not in build.missing_vectors(conn), "which is not missing")
base = kb.Kb(common.WIKI)
hit = base.get_passage(f"{KEY2}#s3", context=0)
check(hit[0]["kind"] == "review" and hit[0]["text"].startswith("Reviewer #1"), "by its ID it is read, and its kind says what it is")
check("The reviewer asks" in base.get_figure(f"{KEY2}#figS7")[0] and f"{KEY2}#figS7" not in [f["id"] for f in base.get_paper(KEY2)["figures"]],
      "a letter's figure is read by its ID and is none of the paper's figures")
stats = base.corpus_stats()
check(stats["passages_not_searched"] == conn.execute("SELECT count(*) FROM passages WHERE kind IN ('review', 'back')").fetchone()[0] and stats["passages_without_vectors"] >= 0
      and stats["passages"] + stats["passages_not_searched"] == conn.execute("SELECT count(*) FROM passages").fetchone()[0], "the counts keep them apart")
before = conn.execute("SELECT id, pid, kind, text, ord FROM passages WHERE citekey = ? ORDER BY ord", (KEY2,)).fetchall()
keep = build.WIKI
build.WIKI = dataclasses.replace(keep, left_out=())
n_out, n_back = build.settle(conn)
check(n_out == 0 and n_back == conn.execute("SELECT count(*) FROM passages WHERE kind IN ('review', 'back')").fetchone()[0] and found("remarks") == ["s3"], f"with nothing left out, they are searched again ({n_back} put back)")
asked.clear()
missing = build.missing_vectors(conn)
build.embed_paper(conn, KEY2, encode, missing=True)
check(missing.get(KEY2) == 6 and asked == [6] and theirs <= with_vector(), f"and get the vectors they lack, no other passage is embedded again ({asked})")
build.WIKI = dataclasses.replace(keep, left_out=("back",))
check(build.settle(conn)[1] == 0 and found("remarks") == ["s3"], "a kind at a time")
build.WIKI = keep
out, _ = build.settle(conn)
check(out == n_back - sum(r[0] for r in conn.execute("SELECT count(*) FROM passages WHERE kind = 'back'")), f"and out again ({out})")
check(found("remarks") == [] and not theirs & with_vector() and build.settle(conn) == (0, 0), "with no word and no vector left; a second time changes nothing")
check([tuple(r) for r in before] == [tuple(r) for r in conn.execute("SELECT id, pid, kind, text, ord FROM passages WHERE citekey = ? ORDER BY ord", (KEY2,))], "the rows are as they were")
plain_toml = (ROOT / "wiki.toml").read_text(encoding="utf-8")
(ROOT / "wiki.toml").write_text(plain_toml + '[search]\nleave_out = ["review"]\n', encoding="utf-8")
check(config.load(ROOT / "wiki.toml").left_out == ("review",) and config.load(ROOT / "wiki.toml").searched("p.kind") == "p.kind NOT IN ('review')", "the setting is read from wiki.toml")
(ROOT / "wiki.toml").write_text((ROOT / "wiki.toml").read_text(encoding="utf-8").replace('["review"]', '["review", "supplement"]'), encoding="utf-8")
try:
    config.load(ROOT / "wiki.toml")
    check(False, "a kind that cannot be left out is refused")
except config.ConfigError as exc:
    check("supplement" in str(exc), "a kind that cannot be left out is refused")
(ROOT / "wiki.toml").write_text(plain_toml, encoding="utf-8")
check(keep.left_out == ("review", "back") and dataclasses.replace(keep, left_out=()).searched() == "1", "both kinds are left out when nothing is said")

# a knowledge base from before: the same rows under their old kinds, all of them searched
with conn:
    for pid, kind in (("s3", "supplement"), ("s4", "supplement"), ("figS7", "figure"), ("s6", "supplement"), ("s7", "supplement"), ("s8", "supplement")):
        conn.execute("UPDATE passages SET kind = ? WHERE pid = ?", (kind, f"{KEY2}#{pid}"))
    conn.execute("UPDATE passages SET text = 'First own paragraph as an older parser read it' WHERE pid = ?", (f"{KEY2}#s1",))
build.settle(conn)
build.embed_paper(conn, KEY2, encode, missing=True)
check(found("remarks") == ["s3"] and theirs <= with_vector(), "an index from before")
claims_before = [tuple(r) for r in conn.execute("SELECT * FROM claims WHERE citekey = ? ORDER BY id", (KEY2,))]
ids = dict(conn.execute("SELECT pid, id FROM passages WHERE citekey = ?", (KEY2,)).fetchall())
counts, said = quiet(build.mark, [KEY2])
check(counts["marked"] == 6 and counts["out"] == 6 and counts["back again"] == 0 and found("remarks") == [] and not theirs & with_vector(), f"marking takes them out of the search: {counts}")
check(dict(conn.execute("SELECT pid, id FROM passages WHERE citekey = ?", (KEY2,)).fetchall()) == ids and claims_before == [tuple(r) for r in conn.execute("SELECT * FROM claims WHERE citekey = ? ORDER BY id", (KEY2,))],
      "no row moves and no claim is touched")
check("older parser" in conn.execute("SELECT text FROM passages WHERE pid = ?", (f"{KEY2}#s1",)).fetchone()[0] and f"{KEY2} 1" in said and counts["differing"] == 1, "a passage that the parser reads otherwise now is left as it is, and named")
check(f"{KEY2}-supp-2.pdf (peer review, 3 passages)" in said, "marking names the files too")
check(quiet(build.mark, [KEY2])[0]["changed"] == 0, "a second time changes nothing")
with conn:  # a build of 2026-11-24 dropped them
    conn.execute("UPDATE passages SET text = ? WHERE pid = ?", (got["s1"].text, f"{KEY2}#s1"))
    for pid in theirs:
        conn.execute("DELETE FROM passages WHERE pid = ?", (f"{KEY2}#{pid}",))
    for n, r in enumerate(conn.execute("SELECT id FROM passages WHERE citekey = ? ORDER BY ord", (KEY2,)).fetchall()):
        conn.execute("UPDATE passages SET ord = ? WHERE id = ?", (n, r["id"]))
asked.clear()
counts, said = quiet(build.mark, [KEY2])
after = conn.execute("SELECT pid, kind, text, ord, label FROM passages WHERE citekey = ? ORDER BY ord", (KEY2,)).fetchall()
check(counts["back again"] == 6 and [r["pid"] for r in after] == [r["pid"] for r in before] and [r["ord"] for r in after] == list(range(len(after))), f"those a build had dropped come back, in their places: {[r['pid'].split('#')[1] for r in after]}")
check({r["pid"]: (r["kind"], r["text"]) for r in after} == {r["pid"]: (r["kind"], r["text"]) for r in before} and found("remarks") == [] and not asked, "with their words, unsearched, and nothing is embedded")
check(quiet(build.mark, ["nobody-2000-none"])[0]["papers"] == 0, "a paper that is not there is said")
with conn:
    conn.execute("UPDATE papers SET version = 'preprint' WHERE citekey = ?", (KEY2,))
    conn.execute("UPDATE passages SET kind = 'supplement' WHERE pid = ?", (f"{KEY2}#s3",))
counts, said = quiet(build.mark, [KEY2])
check(counts["papers"] == 0 and "no file of the version that is indexed" in said and conn.execute("SELECT kind FROM passages WHERE pid = ?", (f"{KEY2}#s3",)).fetchone()[0] == "supplement",
      "a paper indexed from another version than its page reads now is left as it is")
with conn:
    conn.execute("UPDATE papers SET version = 'published' WHERE citekey = ?", (KEY2,))
quiet(build.mark, [KEY2])
quiet(claims.cmd_prepare, conn, [KEY2], claims.settings())
given = (claims.WORK / "input" / f"{KEY2}.txt").read_text(encoding="utf-8")
check("Reviewer #1" not in given and "figS7" not in given and "First own paragraph" in given, "an extractor is given no letter and no figure of one")
from litwik import eval as ev  # noqa: E402

_, said = quiet(ev.validate, conn, [{"q": "What did reviewer 1 ask for in the first round of the reviews?", "citekey": KEY2, "must": ["Reviewer #1 (Remarks to the Author)"], "set": "v2"}])
check("NOT SEARCHED" in said and "1 missing" in said, f"a gold question whose answer is not searched is told: {said.strip()[:90]}")
build.delete_paper(conn, KEY2)
conn.commit()
check(not conn.execute("SELECT 1 FROM passages WHERE citekey = ?", (KEY2,)).fetchone(), "a paper's rows go as a unit")

print("\n== 7. A PDF that prints its reviews, its back matter and a server's stamp")
item = lambda kind, text, **kw: {"kind": kind, "id": "", "section": "Results", "text": text, "label": "", "page": 1} | kw  # noqa: E731
reading = {"reader": 1, "items": [item("abstract", "We studied running."), item("body", "An assessment by the editors of this study.", review=True), item("body", "Firing fell in the second state."),
                                  item("body", words(700, "r"), review=True), item("body", "It rose again in the third.")], "references": []}
paper = pdftext.paper("elm-2024-preprint", reading)
check({p.pid.split("#")[1]: p.kind for p in paper.passages} == {"a1": "abstract", "p1": "review", "p2": "body", "p3.1": "review", "p3.2": "review", "p3.3": "review", "p4": "body"},
      f"numbers stay, and kinds say what is the paper's: {[(p.pid.split('#')[1], p.kind) for p in paper.passages]}")
check([(x.what, x.passages) for x in paper.left_out] == [("peer review", 4)], f"what is not searched is said: {[str(x) for x in paper.left_out]}")
ack = lambda text: item("body", text, section="Acknowledgements")  # noqa: E731
reading = {"reader": 1, "items": [item("abstract", "We studied running."), item("body", "Firing fell."), item("body", STAMP), ack("We thank B. Birch for help with the surgeries."), ack(STAMP), ack("Supported by a grant of the fund."),
                                  ack("Birch B, Cedar C (2010) Sounds in cortex and the support of it. J Neurosci 30:1-9."), ack("We thank is a phrase that a legend may hold, too.")], "references": []}
paper = pdftext.paper("fir-2025-preprint", reading)
check([p.kind for p in paper.passages] == ["abstract", "body", "back", "back", "back", "back", "body", "body"],
      f"a stamp and back matter are marked; what follows without a heading of its own is not: {[p.kind for p in paper.passages]}")
for text, is_review in (("eLife assessment", True), ("Reviewer #1 (Public Review):", True), ("Author response", True), ("Public Reviews:", True), ("Reviewer #2 (Recommendations For The Authors):", True),
                        ("Results", False), ("Assessment of hearing", False), ("Responses to sounds", False), ("Author contributions", False)):
    check(bool(owntext.REVIEW_HEADING.match(text)) == is_review, f"heading {text!r}: {'a review' if is_review else 'the paper'}")
check(owntext.OWN_HEADING.match("Introduction") and not owntext.OWN_HEADING.match("Summary:"), "a review's own Summary does not end it")

bad = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(bad)} of {len(RESULTS)} checks passed")
for m in bad:
    print("  FAILED:", m)
sys.exit(1 if bad else 0)
