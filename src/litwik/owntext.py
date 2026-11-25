"""What in a paper's files is not the paper's own text, or not about its work, known by what it says.

A search returns passages as the paper's own words, and a claim rests on them. A paper's files hold other text too:

- supplements that are a peer-review file, the authors' reply to the reviewers, or a reporting form (supplement_is);
- in the XML, review sections in the article's back matter (eNeuro prints a "Synthesis" of the reviews and the "Author
  Response": review_section), and sub-articles (decision letters, reviews, replies), whose figures and tables carry
  labels of their own (outside);
- in a PDF that a journal prints with its reviews (eLife's reviewed preprints), the assessment, the public reviews and
  the reply to them (REVIEW_HEADING, OWN_HEADING);
- markup: the LaTeX source a publisher puts beside a formula (text_of, tex_text), and Word's field codes (FIELD).

And they hold text about the paper rather than its work: back matter (funding, contributions, competing interests, where
the data are: back_matter), and the stamp a preprint server prints on every page (STAMP).

Such passages are kept and marked, not dropped: they are read by their IDs like any other, with the kind THEIRS or BACK,
and are left out of the search (config.Wiki.left_out; build.put_paper, build.settle). Markup is taken out of the text.

Everything here goes by content, never by a file's name: supplements are numbered as the publisher lists them. What is
left out of the search is said in the build's output (parse.Paper.left_out).

Measured 2026-11-24 on the AC wiki's 288 supplement files, each read and labelled by hand: 44 peer-review files and
replies and 45 forms are recognised, and none of the 180 others with text. The weakest review file has 1.9 markers per
1,000 words and opens as one; no other file has an opening or more than one marker.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .config import MARKED

THEIRS, BACK = MARKED  # the kinds of passages that are read by their IDs and not searched


def figures(prefix: str = "") -> str:
    """The SQL condition that a passage is a figure or a table, those of reviews and replies included."""
    return f"({prefix}kind IN ('figure', 'table') OR ({prefix}kind = '{THEIRS}' AND {prefix}label != ''))"


# ------------------------------------------------------------------------------------------------------- supplements
# What reviewers, editors and authors write to each other. A paper's own supplement has none of it, or one mention.
REVIEW = re.compile(
    r"\b(?:reviewer|referee)s?\s*(?:#|no\.?|number)?\s*\d\b|remarks to the authors?\b|"
    r"\b(?:reviewer|referee)s?['’]?s?\s+(?:comments?|reports?)\b|comments? (?:of|from|by) (?:the )?(?:reviewer|referee)|"
    r"\bthank(?:ful|s)? (?:to )?(?:the|this|all|both|our|each) (?:\w+ ){0,3}(?:reviewer|referee)|"
    r"\b(?:the|this|our|all|both) (?:reviewer|referee)s?\b|\bauthors?['’]? rebuttal|"
    r"\b(?:responses?|reply|replies) to (?:the )?(?:reviewer|referee)|\bpoint[- ]by[- ]point (?:response|reply)|"
    r"\bdecision letter|\bpeer[- ]review (?:file|information|report|process|record|history)|\breview process file|"
    r"\beditorial note\b|\breview(?:ing)? editor\b|\brevised (?:version of (?:the|our) )?manuscript\b", re.I)
REVIEW_OPENING = re.compile(
    r"\bpeer[- ]review (?:file|information|report|process file|record|history)|\btransparent peer review|"
    r"\breview process file|\breview history\b|\btransaction report\b|"
    r"\breview(?:er|ers['’]?|er['’]s)? (?:reports?|comments?)\b|\b(?:reviewer|referee)s?\s*(?:#|no\.?)?\s*\d|"
    r"\bremarks to the authors?\b|\bdear (?:dr\b|prof|editor|reviewer|referee|sir|academic editor|members of the editorial)|"
    r"\beditorial note\s*:|\bdecision letter|\b(?:responses?|reply|replies) to (?:the )?(?:reviewer|referee|editor)|"
    r"\breview of [\"“'‘]", re.I)
REPLY_OPENING = re.compile(r"\bdear (?:dr\b|prof|editor|reviewer|referee|sir|academic editor|members of the editorial)|"
                           r"\b(?:responses?|reply|replies) to (?:the )?(?:reviewer|referee|editor)|\bauthors?['’]? rebuttal", re.I)
OPENING_WORDS = 120   # an opening stands in the first words of the file, after its title
DENSITY = 1.0         # markers per 1,000 words of a file that opens as a review
NO_OPENING = (8, 4.0)  # markers, and per 1,000 words, of a file that does not (a scan of a letter without its head)

# What a journal's form says of itself. One of these in a file's first 3,000 characters is enough.
FORM = re.compile(
    r"wishes to improve the reproducibility of the work (?:that )?we publish|"
    r"policy information about (?:availability of|studies (?:involving|with)|antibodies|cell lines|animals|clinical|dual use|shared)|"
    r"for all statistical analyses, confirm that the following items|\breporting checklist\b|#\s*main figures|"
    r"\blife sciences reporting summary|transparent reporting form|"
    r"encourage authors to provide detailed information within their submission to facilitate the interpretation and replication|"
    r"materials,? design,? analysis,? (?:and )?reporting \(mdar\)|\bmdar (?:framework|checklist|reproducibility)|"
    r"\barrive (?:guidelines )?(?:essential 10|checklist)|"
    r"\b(?:consort|prisma|strobe|stard|coreq|spirit|tripod|cheers|cobidas|sager|moose|squire)\b[^.]{0,60}\bchecklist|"
    r"\bicmje (?:form|disclosure form)|\beditorial policy checklist|\bcode (?:and|&) software submission checklist|"
    r"\binclusivity in global research\b|\bhuman participants research checklist", re.I)
# The page a PDF viewer shows in place of a form it cannot open (Adobe's dynamic forms).
PLACEHOLDER = re.compile(r"please wait\W+if this message is not eventually replaced by the proper contents of the document", re.I)
FORM_HEAD = 3000


def supplement_is(text: str) -> str:
    """'' when a supplement is the paper's own, else what it is: 'peer review', 'reply to the reviewers', 'reporting
    form' or 'form that cannot be shown'."""
    flat = " ".join(text.split())
    if not flat:
        return ""
    if PLACEHOLDER.search(flat[:FORM_HEAD]):
        return "form that cannot be shown"
    if FORM.search(flat[:FORM_HEAD]):
        return "reporting form"
    words = flat.split()
    found = len(REVIEW.findall(flat))
    per_thousand = 1000 * found / len(words)
    opening = " ".join(words[:OPENING_WORDS])
    if (REVIEW_OPENING.search(opening) and found and per_thousand >= DENSITY) or (
            found >= NO_OPENING[0] and per_thousand >= NO_OPENING[1]):
        first = REVIEW_OPENING.search(opening)
        return "reply to the reviewers" if first and REPLY_OPENING.match(first.group(0)) else "peer review"
    return ""


# ---------------------------------------------------------------------------------------------------------- JATS XML
REVIEW_TITLE = re.compile(r"(synthesis(?: statement)?(?: for authors?)?|synthesis of reviews?)|"
                          r"(author(?:s|['’]s|s['’])? responses?|(?:responses?|repl(?:y|ies)) to (?:the )?(?:reviewers?|referees?)(?: comments)?)|"
                          r"((?:peer[- ])?review(?:er)?s?['’]? (?:reports?|comments?)|decision letter|public reviews?|"
                          r"editor(?:ial)?['’]?s? (?:assessment|decision letter)|elife assessment)", re.I)


def review_section(sec: ET.Element) -> str:
    """'' when a section is the paper's own, else 'review' or 'reply to the reviewers'. A section named "Synthesis" is
    the reviews' only when it speaks of them: a paper may have one of its own."""
    title = " ".join("".join(sec.find("title").itertext()).split()).strip(" .:") if sec.find("title") is not None else ""
    named = REVIEW_TITLE.fullmatch(title)
    if not named:
        return ""
    text = " ".join("".join(sec.itertext()).split())
    said = r"reviewer|referee|reviewing editor"
    if named.group(2):  # a reply may speak of "the comments on our manuscript" and name nobody
        said += r"|manuscript|revised|revision|comments?|editors?"
    if not REVIEW.search(text) and not re.search(rf"\b(?:{said})\b", text, re.I):
        return ""
    return "reply to the reviewers" if named.group(2) else "review"


def outside(root: ET.Element) -> set[ET.Element]:
    """The elements of an article's XML that are not the article's: everything inside a sub-article or a response
    (decision letters, reviews, replies, translations), and inside a review section of the back matter."""
    out: set[ET.Element] = set()
    for el in root.iter():
        if el.tag in ("sub-article", "response") or (el.tag == "sec" and el not in out and review_section(el)):
            out.update(el.iter())
    return out


# -------------------------------------------------------------------------------------------------------- back matter
# A section's whole title, without its number. "Data availability and quality" is none; "Funding and disclosures" is two.
_THING = r"(?:(?:raw|source|underlying|original|experimental|computer|analysis|additional|study|research)\s+)*(?:data(?:\s?sets?)?|codes?|software|materials?|resources?|reagents?|scripts?|stimuli|tools?|protocols?|models?)"
_THINGS = rf"{_THING}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*|\s*/\s*|\s+or\s+|\s+){_THING})*"
_STATEMENT = r"(?:statements?|declarations?|disclosures?|information)"
_OWN_INTEREST = r"(?:(?:potential|competing|conflicting|financial|commercial)\s+)*(?:conflicts?\s+of\s+(?:interests?)|interests?)(?:['’]s)?"
BACK_TITLE = re.compile("|".join((
    r"acknowledge?ments?(?: of (?:support|funding))?",
    r"(?:credit )?author(?:s|['’]s|s['’])?(?:hip)? contributions?(?: statements?)?", r"credit (?:author(?:ship)? )?(?:contributions? )?statements?",
    r"contributions? of (?:the )?authors?", r"contributors(?:hip)?(?: statement)?",
    r"fund(?:ing|ers)(?: (?:information|statements?|sources?|support|disclosures?|acknowledge?ments?))?", r"funding/support", r"sources? of (?:funding|support)",
    r"grants?(?: (?:support|information|sponsors?|numbers?))?", r"financial (?:support|disclosures?)(?: statements?)?",
    rf"(?:potential )?conflicts? of interests?(?: {_STATEMENT})?", rf"(?:competing|conflicting)(?: (?:financial|commercial))? interests?(?: {_STATEMENT})?",
    rf"(?:statements?|declarations?|disclosures?) (?:of|on) {_OWN_INTEREST}(?: statements?)?", r"(?:author )?disclosures?(?: statements?)?", r"declarations",
    rf"(?:statements? (?:of|on) )?{_THINGS}(?: and)? (?:ava[il]+ab\w*|accessib\w*|access|sharing|deposition|archiving)(?: {_STATEMENT})?",
    rf"(?:availability|accessibility|sharing|deposition) of {_THINGS}(?: {_STATEMENT})?", r"major datasets", r"underlying data", r"accession (?:codes?|numbers?)",
    r"(?:lead|technical) contacts?(?: and (?:materials?|resources?|reagents?) ava[il]+ab\w*)?", r"contact for (?:reagents?|resources?)(?: and (?:reagents?|resources?))? sharing",
    r"open[-‐ ](?:practices?|data|science|research|materials)(?: (?:statements?|badges))?",
    r"publisher['’]?s['’]? note", r"(?:author )?disclaimers?", r"(?:transparent )?peer review(?: (?:information|history|overview.*))?", r"provenance and peer review",
    r"reprints(?: and permissions?)?(?: information)?", r"rights and permissions", r"how to cite(?: this article)?", r"reporting summary", r"consent (?:for|to) publi\w+",
    rf"(?:generative )?(?:ai|artificial intelligence)(?: (?:use|usage))? {_STATEMENT}",
    r"(?:statements?|declarations?|disclosures?) (?:of|on|regarding) (?:the )?(?:use of )?(?:generative )?(?:ai\b|artificial intelligence).*", r"use of (?:generative )?(?:ai|artificial intelligence)\b.*",
    r"orcids?(?: ids?)?", r"author (?:notes?|orcids?)", r"citation diversity(?: statement)?")), re.I)
# Titles that say too little: such a section is back matter when its text reads as one.
BACK_MAYBE = re.compile(r"additional information|notes|footnotes|endnotes?", re.I)
BACK_TEXT = re.compile(r"\bthank|\bgrateful|\backnowledg|\bsupported (?:by|in part)|\bfund(?:ed|ing)\b|\bgrants?\b|(?:competing|conflicts?|financial) (?:of |financial )?interests?|"
                       r"how to cite|cite this article|\breprints?\b|publisher['’]s note|jurisdictional claims|accompanies this paper|\bcorrespondence\b|peer review|"
                       r"\bauthors? (?:declare|report)|\bcontributed (?:equally|to)|creative commons|\bavailable (?:at|from|on|upon|in)\b", re.I)
# What a paragraph under such a title says, where headings are only made out by their print (a PDF): the reference list
# or a legend may follow without a heading of its own.
BACK_SAYS = re.compile(r"\bthank|\bgrateful|\backnowledg|\bsupport(?:ed|s)?\b|\bfund(?:s|ed|ing|ation)\b|\bgrants?\b|\bawards?\b|\bfellowships?\b|\bscholarships?\b|\bfoundation\b|"
                       r"\bdeclare|\bconflicts?\b|\binterests?\b|\bdisclos|\bpatents?\b|\bconsult|\bemploye[ed]|\bcontribut|\bconceiv|\bconceptuali|\bsupervis|\bdesigned\b|\bwrote\b|\bwriting\b|"
                       r"\bperformed (?:the )?(?:experiment|research|stud|analys|surg|imaging|recording)|\banaly[sz]ed (?:the )?data|\bcollected (?:the )?data|\bdata curation|\binvestigation\b|\bapproved the (?:final|manuscript)|"
                       r"\bavailab|\bdeposit|\brepositor|\bupon (?:reasonable )?request|github|zenodo|figshare|dryad|\bosf\b|\baccession\b", re.I)
# An entry of a reference list, or words that cite one: no statement about the paper.
REFERENCE = re.compile(r"\((?:19|20)\d\d[a-z]?\)|\bet al\b|doi\.org/10\.(?!5281|6084|5061|17605|12751|7910)\d{4}|^\W*\d{1,3}\. [A-Z]|^\W{0,2}(?:[a-h]|fig(?:ure)?\b.{0,6})[.)] ", re.I)


def _title(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"^(?:\d+(?:\.\d+)*\.?|[ivx]+\.)\s+", "", (text or "").strip())).strip(" .:;*★")


def back_title(title: str) -> bool:
    """Whether a section's title is back matter's, alone or as several in one ("Acknowledgements and funding")."""
    title = _title(title)
    if BACK_TITLE.fullmatch(title):
        return True
    parts = [x for x in re.split(r"\s*(?:,|;|/|&|\band\b)\s*", title) if x]
    return len(parts) > 1 and all(BACK_TITLE.fullmatch(x) for x in parts)


def back_matter(path: list[str], text: str) -> bool:
    """Whether a paragraph that stands in these sections (outermost first) is about the paper, not its work: funding,
    contributions, competing interests, where the data are, the publisher's notes. A section goes by its own title; one
    with no title of its own, by the one it stands in."""
    titles = [t for t in path if t]
    if not titles:
        return False
    return back_title(titles[-1]) or bool(BACK_MAYBE.fullmatch(_title(titles[-1])) and BACK_TEXT.search(text))


# The lines a preprint server prints along every page, in the words they are made of.
_STAMP_WORDS = set("biorxiv medrxiv preprint first posted online doi https http org dx this version the copyright holder for which was not certified by peer review is are "
                   "author authors funder it who has have granted a license licence to display in perpetuity made available under an international unported cc by nc nd sa "
                   "all rights reserved no reuse allowed without permission of any kind public domain article us government work january february march april may june july "
                   "august september october november december jan feb mar apr jun jul aug sep sept oct nov dec usc and also use".split())


def stamp(text: str) -> bool:
    """Whether a passage is a preprint server's stamp and nothing else."""
    if not re.match(r"\W*(?:bio|med)rxiv preprint\b", text, re.I):
        return False
    words = re.findall(r"[a-z]+", re.sub(r"\S*\d\S*", " ", text.lower()))
    return bool(words) and sum(w not in _STAMP_WORDS for w in words) <= len(words) // 25


# ------------------------------------------------------------------------------------------------------ PDFs read whole
REVIEW_HEADING = re.compile(r"^(?:elife assessment|editor['’]?s['’]? (?:evaluation|assessment)|(?:joint |consensus )?public reviews?(?: \(.*\))?|"
                            r"reviewer\s*#?\s*\d+\s*\((?:public review|recommendations).*|recommendations for the authors|"
                            r"author response(?: to .*)?|authors['’] response|peer review(?: reports?| file)|reviewer comments?|decision letter)\s*[:.]?$", re.I)
# A heading after which the text is the paper's again (reviews have a "Summary" of their own, so that word is not one).
OWN_HEADING = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+)?(?:abstract|introduction|background|significance(?: statement)?|results(?: and discussion)?|discussion|"
                         r"(?:materials and |online |star[ ★+*]*|experimental )?methods(?: and materials)?|experimental procedures|"
                         r"acknowledge?ments?|references(?: and notes| cited)?)\s*[:.]?$", re.I)


# ------------------------------------------------------------------------------------------------------------- formulas
SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ",
    "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ",
    "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ",
    "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "times": "×", "cdot": "·", "cdots": "…", "ldots": "…", "dots": "…", "pm": "±", "mp": "∓", "leq": "≤", "le": "≤", "leqslant": "≤",
    "geq": "≥", "ge": "≥", "geqslant": "≥", "ll": "≪", "gg": "≫", "neq": "≠", "ne": "≠", "approx": "≈", "sim": "~", "simeq": "≃",
    "equiv": "≡", "propto": "∝", "infty": "∞", "sum": "∑", "prod": "∏", "int": "∫", "partial": "∂", "nabla": "∇", "sqrt": "√",
    "deg": "°", "circ": "°", "ast": "*", "star": "*", "mid": "|", "vert": "|", "Vert": "‖", "in": "∈", "notin": "∉", "subset": "⊂",
    "cup": "∪", "cap": "∩", "forall": "∀", "exists": "∃", "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔",
    "Rightarrow": "⇒", "langle": "⟨", "rangle": "⟩", "lbrace": "{", "rbrace": "}", "lpar": "(", "rpar": ")", "lbrack": "[", "rbrack": "]",
    "amp": "&", "prime": "′", "dagger": "†", "perp": "⊥", "wedge": "∧", "vee": "∨", "ell": "ℓ", "hbar": "ℏ", "Re": "Re", "Im": "Im",
    "degree": "°", "textdegree": "°", "percent": "%", "lt": "<", "gt": ">", "angle": "∠", "oplus": "⊕", "otimes": "⊗", "div": "÷"}
SYMBOLS |= {f"up{k}": v for k, v in SYMBOLS.items() if k.islower() and len(v) == 1 and "α" <= v <= "ω"}
SYMBOLS |= {f"var{k}": v for k, v in SYMBOLS.items() if k in ("Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon", "Phi", "Psi", "Omega")}
# Commands about how a formula looks: they go, what they apply to stays.
DRESS = set("left right big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr limits nolimits displaystyle textstyle scriptstyle nonumber notag "
            "text textrm textbf textit textsf textnormal mathrm mathbf mathit mathsf mathtt mathcal mathbb mathfrak mathscr mathop "
            "operatorname boldsymbol bm mbox hbox rm bf it sf tt cal frac dfrac tfrac cfrac over underset overset stackrel underbrace overbrace overline "
            "underline hat widehat bar vec tilde widetilde dot ddot acute grave breve check phantom hfill hskip quad qquad space kern hspace vspace "
            "label tag begin end array matrix cases aligned gathered split substack operatornamewithlimits middle".split())


def _group(text: str, at: int) -> tuple[str, int]:
    """The braced group (or the single character) at a place of a formula, and the place after it."""
    while at < len(text) and text[at].isspace():
        at += 1
    if at >= len(text):
        return "", at
    if text[at] != "{":
        m = re.compile(r"\\[a-zA-Z]+|.", re.S).match(text, at)
        return m.group(0), m.end()
    depth = 0
    for i in range(at, len(text)):
        depth += (text[i] == "{") - (text[i] == "}")
        if depth == 0:
            return text[at + 1:i], i + 1
    return text[at + 1:], len(text)


def _fractions(text: str) -> str:
    """Every fraction as 'a/b', with brackets round a part that is more than a word."""
    while True:
        m = re.search(r"\\[dtc]?frac(?![a-zA-Z])", text)
        if not m:
            return text
        top, at = _group(text, m.end())
        bottom, at = _group(text, at)
        parts = [p if re.fullmatch(r"\s*(?:\\?\w+|\\[a-zA-Z]+\s*\w*)\s*", p) else f"({p})" for p in (top, bottom)]
        text = text[:m.start()] + f" {parts[0]}/{parts[1]} " + text[at:]


def tex_text(source: str) -> str:
    """A formula's LaTeX source as characters: 'F(2,40)=7.943, η2=0.284'. The preamble, the delimiters and the commands
    about its looks go; letters, numbers and symbols stay, as the text of a formula in MathML has them."""
    body = re.sub(r"^.*?\\begin\s*\{document\}", "", source or "", flags=re.S)
    body = re.sub(r"\\end\s*\{document\}.*$", "", body, flags=re.S)
    body = re.sub(r"^\s*\}\{\}", "", body)
    body = re.sub(r"\\(?:begin|end)\s*\{[a-zA-Z]+\*?\}(?:\{[lcr|@{}\s]*\})?", " ", body)
    body = re.sub(r"\\(?:label|tag|hspace|vspace)\*?\s*\{[^{}]*\}|\\(?:kern|hskip)\s*-?[\d.]+\s*(?:em|ex|pt|mu)", " ", body)
    body = _fractions(body)
    body = body.replace("\\{", "\ue010").replace("\\}", "\ue011").replace("\\$", "\ue012").replace("\\%", "%").replace("\\&", "\ue013").replace("\\_", "\ue014")
    body = re.sub(r"\\\\(?:\[[^\]]*\])?", " ", body)  # a new line, with the space it asks for
    body = re.sub(r"\$+|\\[\[\]()]|\\[,;:!> ]|~|&+|\\quad|\\qquad", " ", body)

    def command(m: re.Match) -> str:
        name = m.group(1)
        if name in SYMBOLS:
            return SYMBOLS[name]
        if name in DRESS:
            return ""
        return f" {name} "

    body = re.sub(r"\\([a-zA-Z]+)\*?\s*", command, body)
    body = re.sub(r"[{}_^\\]", "", body)
    for mark, char in (("\ue010", "{"), ("\ue011", "}"), ("\ue012", "$"), ("\ue013", "&"), ("\ue014", "_")):
        body = body.replace(mark, char)
    return " ".join(body.split())


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _texts(el: ET.Element):
    if el.text:
        yield el.text
    names = {_local(child) for child in el}
    for child in el:
        name = _local(child)
        if name == "tex-math":
            if "math" not in names:  # (beside MathML, the LaTeX source says the same again)
                yield f" {tex_text(''.join(child.itertext()))} "
        elif not (name == "textual-form" and "math" in names):
            yield from _texts(child)
        if child.tail:
            yield child.tail


def text_of(el: ET.Element | None) -> str:
    """An element's text with single spaces. A formula is read once: its LaTeX source only where no MathML stands beside
    it, and then as characters."""
    if el is None:
        return ""
    plain = next(el.iter("tex-math"), None) is None and next(el.iter("textual-form"), None) is None
    return " ".join("".join(el.itertext() if plain else _texts(el)).split())


PREAMBLE = re.compile(r"\\documentclass.*?\\end\s*\{document\}", re.S)


def without_markup(text: str) -> list[str]:
    """A quotation taken from a passage while passages still held LaTeX sources and Word's field codes, as the passage
    may say it now: the sources left out (MathML stood beside them), or as characters. [text] when it has none."""
    if "\\documentclass" not in text and "\\begin{document}" not in text:
        return [text]
    tidy = lambda t: " ".join(t.split())  # noqa: E731
    return [tidy(PREAMBLE.sub("", text)), tidy(PREAMBLE.sub(lambda m: f" {tex_text(m.group(0))} ", text))]


# ------------------------------------------------------------------------------------------------------------ Word files
FIELD = ("\ue000", "\ue001")  # a field's instruction stands between these in supplement_text's output
_FIELDS = re.compile(f"{FIELD[0]}[^{FIELD[1]}]*{FIELD[1]}")


def with_fields(text: str) -> str:
    """Text as it was read until 2026-11-24, with Word's field instructions in it: what passages are numbered by."""
    return text.replace(FIELD[0], "").replace(FIELD[1], "")


def without_fields(text: str) -> str:
    """Text without Word's field instructions ('ADDIN CSL_CITATION {...}', 'PAGEREF _Toc...', 'SEQ Figure')."""
    return _FIELDS.sub(" ", text) if FIELD[0] in text else text
