"""Tests for what of a paper's files is its own text (owntext, parse, pdftext, build, claims): reviews, replies, forms and
markup left out, numbers that stay, legends that end where they end, and claims that find text that moved.

Run:  litwik's Python:  python tests/test_owntext.py
Everything happens in a temp folder with a small wiki made here: no real wiki is read or written, no model is loaded and
no GPU is used. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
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
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ |= {"LITWIK_WIKI": str(ROOT), "LITWIK_HOME": str(ROOT / "home"), "LITWIK_NO_WIKIINDEX": "1"}
sys.path.insert(0, str(SRC))
from litwik import build, claims, common, owntext, parse, pdftext  # noqa: E402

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
check([n for n in pids if n.startswith("p")] == ["p1", "p2", "p3", "p8"], f"the reviews' paragraphs are gone and their numbers unused: {[n for n in pids if n.startswith('p')]}")
check(pids["p3"].section == "Synthesis" and pids["p8"].section == "Data availability", "a paper's own section of that name stays, and so does what follows the reviews")
check(pids["p2"].text == "An effect (ηp2) was found in every animal of the group.", "no LaTeX in a passage")
check([p.pid.split("#")[1] for p in paper.passages if p.kind in ("figure", "table")] == ["fig1"], "figures and tables of replies are not the paper's")
check([r.ref_id for r in paper.references] == ["B1"], "nor are a reply's references")
said = [(x.where, x.what, x.passages) for x in paper.left_out]
check(("section 'Synthesis'", "review", 2) in said and ("section 'Author Response'", "reply to the reviewers", 2) in said
      and ("figures and tables of reviews and replies", "peer review", 3) in said and len(said) == 3, f"what was left out is said: {said}")

print("\n== 4. Supplements: what is left out keeps its numbers, legends end where they end")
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
parse.supplement_text = lambda path: FILES.get(path) or real_text(path)
left: list = []
got = {p.pid.split("#")[1]: p for p in parse.parse_supplements(KEY2, [], False, left)}
check([n for n in got] == ["s1", "s2", "figS1", "s9", "figS2", "s10", "s11", "s5"], f"IDs: {list(got)}")
check(got["s5"].text.startswith("Third own paragraph"), "two windows of the review file come between (the form never had numbers): the paragraph after it is still #s5")
check(got["figS1"].text.startswith("Firing in the two states.") and "probes" not in got["figS1"].text and got["figS1"].kind == "figure", "a legend ends at the next heading")
check(got["s9"].was == f"{KEY2}#figS1" and "probes" in got["s9"].text, "what follows it is numbered after all else, and says where it stood")
check(got["figS2"].text.startswith("Speed and firing.") and got["figS2"].was == f"{KEY2}#figS1" and got["figS2"].label == "Supplementary Fig. 2", "the next figure's label opens its legend")
check("figS7" not in got, "a label in a review file makes no figure")
check([(x.where.split("-supp-")[1], x.what) for x in left] == [("2.pdf", "peer review"), ("3.pdf", "reporting form"), ("5.pdf", "reply to the reviewers")], "the files left out are named with what they are")
check(left[0].passages == 3, f"and with what they would have made ({left[0].passages})")
FILES[PAPERS / f"{KEY2}-supp-2.pdf"] = TWO.replace("Peer Review File", "Supplementary Text").replace("Reviewer #1 (Remarks to the Author)", "Text").replace("reviewer", "reader")
again = {p.pid.split("#")[1]: p for p in parse.parse_supplements(KEY2, [])}
check(all(again[n].text == got[n].text for n in ("s1", "s2", "s5")) and {"s3", "s4", "figS7"} <= set(again), "a file that is the paper's after all gets its old numbers back")
FILES[PAPERS / f"{KEY2}-supp-2.pdf"] = TWO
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

print("\n== 5. The build says what it leaves out; claims find text that moved, and keep what the build did not change")
conn = common.connect()
with conn:
    conn.executescript(build.SCHEMA)
    conn.execute("ALTER TABLE passages DROP COLUMN was")  # a knowledge base from before
claims.migrate(conn)
check("was" in {r[1] for r in conn.execute("PRAGMA table_info(passages)")}, "an older knowledge base gets the column")
old_parse = parse.parse
OLD = {f"{KEY2}#s1": got["s1"].text, f"{KEY2}#figS1": got["figS1"].text + " " + got["s9"].text, f"{KEY2}#s3": f"We thank the reviewer. {words(20, 's')}",
       f"{KEY2}#p1": words(20, "b")}
with conn:
    conn.execute("INSERT INTO papers (citekey, title, source_page, version) VALUES (?, 't', 'wiki/sources/x.md', 'published')", (KEY2,))
    for n, (pid, text) in enumerate(OLD.items()):
        conn.execute("INSERT INTO passages (pid, citekey, kind, section, label, text, image, ord) VALUES (?, ?, ?, '', '', ?, '', ?)",
                     (pid, KEY2, "figure" if "fig" in pid else "supplement", text, n))
    for cid, pid, span, claim in (("c1", "figS1", "We recorded with probes, and the rate of each unit was the mean over trials in that state", "Probes were used."),
                                  ("c2", "s3", f"We thank the reviewer. {words(8, 's')}", "A reply."),
                                  ("c3", "s1", f"First own paragraph {words(12, 'x')}", "It has 99 units."),
                                  ("c4", "figS1", "Firing in the two states.", "Two states, two firing levels."),
                                  ("c5", "p1", f"An effect ({TEX}ηp2) was b0 b1", "An effect.")):
        conn.execute("INSERT INTO claims (citekey, cid, kind, claim, span, pid, context_pids, figure, verified_span, verified_support, support_verdict, version) "
                     "VALUES (?, ?, 'finding', ?, ?, ?, '', '', 1, 1, 'supported', 'published')", (KEY2, cid, claim, span, f"{KEY2}#{pid}"))
real_recheck = claims.recheck


def stopped(*args, **kwargs):
    raise KeyboardInterrupt


claims.recheck = stopped
with contextlib.suppress(KeyboardInterrupt):
    quiet(build.build, [KEY2], False)
claims.recheck = real_recheck
conn.rollback()
check({r[0] for r in conn.execute("SELECT pid FROM passages WHERE citekey = ?", (KEY2,))} == set(OLD), "a build that stops before its claims are checked leaves the paper as it was")
_, said = quiet(build.build, [KEY2], False)
check(f"{KEY2}: left out, not the paper's own text: {KEY2}-supp-2.pdf (peer review, 3 passages); {KEY2}-supp-3.pdf (reporting form, 1 passage); {KEY2}-supp-5.pdf (reply" in said,
      "the build's output names the files left out")
rows = {r["cid"]: r for r in conn.execute("SELECT * FROM claims WHERE citekey = ?", (KEY2,))}
check(rows["c1"]["verified_span"] == 1 and rows["c1"]["pid"] == f"{KEY2}#s9", f"a claim on text that left a legend has the passage it stands in now ({rows['c1']['pid']})")
check(rows["c4"]["verified_span"] == 1 and rows["c4"]["pid"] == f"{KEY2}#figS1", "one on the legend keeps the legend")
check(rows["c2"]["verified_span"] == 0 and "no passage" in rows["c2"]["span_note"], "one on a left-out file fails, and says so")
check(rows["c3"]["verified_span"] == 1, "one that failed before for another reason (a number its quotation lacks) keeps its verdict")
check("1 of 5 claims no longer pass" in said, "the build counts the claims it broke, and no others")
check("failed today's span check before this build too" in said, "and says how many failed before")
claims.recheck(conn, KEY2)
check(conn.execute("SELECT verified_span FROM claims WHERE citekey = ? AND cid = 'c3'", (KEY2,)).fetchone()[0] == 0, "`litwik claims recheck` holds them all to today's rules")
check(claims.recheck(conn, KEY2)[1] >= 2 and claims.paragraphs(conn, KEY2)[f"{KEY2}#s9"]["was"] == f"{KEY2}#figS1", "where the text stood is kept in the knowledge base")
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
build.delete_paper(conn, KEY2)
conn.commit()
check(not conn.execute("SELECT 1 FROM passages WHERE citekey = ?", (KEY2,)).fetchone(), "a paper's rows go as a unit")

print("\n== 6. A PDF that prints its reviews")
item = lambda kind, text, **kw: {"kind": kind, "id": "", "section": "Results", "text": text, "label": "", "page": 1} | kw  # noqa: E731
reading = {"reader": 1, "items": [item("abstract", "We studied running."), item("body", "An assessment by the editors of this study.", review=True), item("body", "Firing fell in the second state."),
                                  item("body", words(700, "r"), review=True), item("body", "It rose again in the third.")], "references": []}
paper = pdftext.paper("elm-2024-preprint", reading)
check([p.pid.split("#")[1] for p in paper.passages] == ["a1", "p2", "p4"], f"numbers stay: {[p.pid.split('#')[1] for p in paper.passages]}")
check([(x.what, x.passages) for x in paper.left_out] == [("peer review", 4)], f"what was left out is said: {[str(x) for x in paper.left_out]}")
for text, is_review in (("eLife assessment", True), ("Reviewer #1 (Public Review):", True), ("Author response", True), ("Public Reviews:", True), ("Reviewer #2 (Recommendations For The Authors):", True),
                        ("Results", False), ("Assessment of hearing", False), ("Responses to sounds", False), ("Author contributions", False)):
    check(bool(owntext.REVIEW_HEADING.match(text)) == is_review, f"heading {text!r}: {'a review' if is_review else 'the paper'}")
check(owntext.OWN_HEADING.match("Introduction") and not owntext.OWN_HEADING.match("Summary:"), "a review's own Summary does not end it")

bad = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(bad)} of {len(RESULTS)} checks passed")
for m in bad:
    print("  FAILED:", m)
sys.exit(1 if bad else 0)
