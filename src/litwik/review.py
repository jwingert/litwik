"""The Word round trip: send a draft out with hidden anchors, read a reviewed copy back, merge it into the draft.

Standard library only. A .docx is a zip of XML defined by a published standard (ECMA-376, Office Open XML), and
this reads it directly:

  w:ins / w:del          tracked insertions and deletions, each with its author and date
  w:moveTo / w:moveFrom  tracked moves, read as an insertion and a deletion
  w:commentRangeStart    the text a comment is attached to; the comment itself is in word/comments.xml
  w:bookmarkStart        the bookmark litwik puts at the start of each block it sends: _lw_<block id>
  w:footnoteReference    a footnote's number in the text; the notes themselves are in word/footnotes.xml and are
                         read like paragraphs of the body, each matched to its footnote of the draft by its bookmark
  m:oMathPara / m:oMath  Word's equations; each paragraph keeps their XML, so a changed equation is found by comparing

Sending is the document writer's job (docxwrite.py): it puts a hidden bookmark, _lw_<block id>, at the start of
every block of the draft, so a returned file can be matched to the draft paragraph by paragraph however much the
text has changed.

Reading: `read(path)` gives every paragraph with the text as sent ("original": deletions kept, insertions left out)
and as the reviewer left it ("revised"), the tracked changes, and the comments.

Splitting: `hunks(sent, kept, changes)` makes single edits of what was done to a paragraph, each a place in the text
as sent and the words that go there, and `review` lists them as the items the author decides on, one by one.

Merging: `merge_inline(block, sent_text, revised_text)` carries the reviewer's changes from Word's plain text into
the block of the draft, word by word, keeping its formatting. A change that falls on something the plain text does
not have in the same form, such as a formatted citation, is not guessed at: it is named and left for the author.

Drawing: `spots` gives the places where `merge_inline` would make those changes, and `span` the place of a comment, in
units of the block (see `edges`), so that what the page shows is what Accept does.
"""

from __future__ import annotations

import collections
import difflib
import functools
import itertools
import re
import zipfile
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

from .docxread import part  # a part of a Word file, refused when it would unpack to too much

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
BOOKMARK = "_lw_"  # a block's bookmark is _lw_<its id> (docxwrite.py writes them)
NOTE_MARK = "\u203b"  # stands for a footnote's number in a paragraph's text (the reference mark, a sign prose does not use)
TOKEN = re.compile(r"\s+|\w+|[^\w\s]")
# Markdown that Word shows in another form, or not at all. Each is one token in the merge, so that a word a reviewer
# changed is never matched to the inside of a citation key, a link's address, an attribute, code or maths.
OPAQUE = re.compile(
    r"\[[^\]\[\n]*@[^\]\[\n]*\]"                 # [@key], [see @key, p. 3; @other]
    r"|(?<![\w.])@\w[\w:.#$%&+?~/-]*"            # @key in running text
    r"|(?<=\])\([^)\n]*\)"                       # the address of a link or image
    r"|\{[^}\n]*\}"                              # attributes: {#fig:one width=50%}
    r"|`[^`\n]+`"                                # code
    r"|\$(?!\s)[^$\n]+(?<!\s)\$(?!\d)"           # maths
    r"|<!--.*?-->|<(?:/?[A-Za-z][^>\n]*|https?://[^>\s]+)>", re.S)


# ------------------------------------------------------------------------------------------ reading a .docx
def _attr(node, name: str) -> str:
    return node.get(f"{W}{name}", "")


def _comments(z: zipfile.ZipFile) -> dict[str, dict]:
    if "word/comments.xml" not in z.namelist():
        return {}
    out = {}
    for c in ET.fromstring(part(z, "word/comments.xml")).iter(f"{W}comment"):
        text = "\n".join("".join(t.text or "" for t in p.iter(f"{W}t")) for p in c.iter(f"{W}p")).strip()
        out[_attr(c, "id")] = {"id": _attr(c, "id"), "author": _attr(c, "author"), "date": _attr(c, "date")[:10], "text": text}
    return out


def _equations(paragraph) -> list[str]:
    """The XML of each equation of a paragraph, in order: each m:oMathPara, and each m:oMath not inside one."""
    out: list[str] = []

    def visit(node) -> None:
        for child in node:
            if child.tag in (f"{M}oMathPara", f"{M}oMath"):
                out.append(ET.tostring(child, encoding="unicode"))
            elif child.tag != f"{W}p":  # a paragraph inside this one (a text box) is read on its own
                visit(child)

    visit(paragraph)
    return out


def read(path: str | Path, accept: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """Every paragraph of a .docx, in order:

    {"anchor": "lwb3" or None, "original": text as sent, "revised": text as the reviewer left it,
     "changes": [{"kind": "ins" | "del", "text", "author", "date", "at": position in "original"}],
     "comments": [{"id", "author", "date", "text", "quote": the text commented on, "start", "end": its place in "original"}],
     "inserted": the whole paragraph is new, "deleted": the whole paragraph was removed,
     "note": the paragraph is a footnote's text, "equations": the XML of each of its equations (see _equations)}

    The paragraphs of the body come first, then those of the footnotes. In a paragraph's text, a footnote's number
    reads as NOTE_MARK. Changes by an author in `accept` are taken as made: their insertions are plain text, their
    deletions are gone. Text one person put in and another took out again was never sent and is not in the result, so
    it is in neither text.
    """
    with zipfile.ZipFile(path) as z:
        comments = _comments(z)
        body = ET.fromstring(part(z, "word/document.xml")).find(f"{W}body")
        notes = ET.fromstring(part(z, "word/footnotes.xml")) if "word/footnotes.xml" in z.namelist() else None
    out: list[dict] = []
    if body is None:
        return out
    open_comments: dict[str, dict] = {}  # a comment's range can run across paragraphs: {"para", "start", "words"}
    found = [(p, False) for p in body.iter(f"{W}p")]
    for note in notes.iter(f"{W}footnote") if notes is not None else []:
        if _attr(note, "type") in ("", "normal"):  # not the rule that separates the notes from the text
            found += [(p, True) for p in note.iter(f"{W}p")]
    for p, in_note in found:
        para = {"anchor": None, "original": "", "revised": "", "changes": [], "comments": [], "inserted": False, "deleted": False,
                "joined": None, "note": in_note, "equations": _equations(p)}
        seen: list[str] = []

        def comment(cid: str) -> None:
            """The comment `cid` ends here: at the end of its range, or at its reference when it has no range."""
            if cid in comments and cid not in seen:
                seen.append(cid)
                end = len(para["original"])
                was = open_comments.pop(cid, {"para": para, "start": end, "words": []})
                para["comments"].append(comments[cid] | {"quote": "".join(was["words"]).strip(),
                                                         "start": was["start"] if was["para"] is para else 0, "end": end})

        def walk(node, state: tuple[str, str, str] | None) -> None:
            tag = node.tag
            lost = state is not None and state[0] == "gone"  # whatever is tracked inside text that is gone is gone with it
            if tag in (f"{W}ins", f"{W}moveTo") and not lost:
                state = None if _attr(node, "author") in accept else ("ins", _attr(node, "author"), _attr(node, "date")[:10])
            elif tag in (f"{W}del", f"{W}moveFrom") and not lost:
                if _attr(node, "author") in accept:
                    return  # an accepted deletion: this text is no longer part of the document
                # put in by one person and taken out by another: no text of it is read, but a comment in it is
                state = ("gone" if state and state[0] == "ins" else "del", _attr(node, "author"), _attr(node, "date")[:10])
            elif tag == f"{W}pPr":
                # a tracked paragraph mark lives here; the text runs tell us what changed, except for one case:
                # a deleted mark with the text on both sides kept means two paragraphs were joined
                mark = node.find(f"{W}rPr/{W}del")
                if mark is not None and _attr(mark, "author") not in accept:
                    para["joined"] = {"author": _attr(mark, "author"), "date": _attr(mark, "date")[:10]}
                return
            elif tag == f"{W}bookmarkStart":
                name = _attr(node, "name")
                if para["anchor"] is None and name.startswith(BOOKMARK) and len(name) > len(BOOKMARK):
                    para["anchor"] = name[len(BOOKMARK):]
            elif tag == f"{W}commentRangeStart":
                open_comments[_attr(node, "id")] = {"para": para, "start": len(para["original"]), "words": []}
            elif tag in (f"{W}commentRangeEnd", f"{W}commentReference"):
                comment(_attr(node, "id"))
            text = {f"{W}t": node.text or "", f"{W}delText": node.text or "", f"{W}tab": "\t", f"{W}br": "\n",
                    f"{W}noBreakHyphen": "-", f"{W}footnoteReference": NOTE_MARK}.get(tag)
            if state and state[0] == "gone":
                text = None
            if text and in_note and not para["original"] and not para["revised"]:
                text = text.lstrip()  # the space Word puts between a note's number and its words
            if text:
                kind = state[0] if state else ("del" if tag == f"{W}delText" else None)
                if kind in ("ins", "del"):
                    last = para["changes"][-1] if para["changes"] else None
                    at = len(para["original"])
                    if last and last["kind"] == kind and last["author"] == state[1] and last["at"] + (len(last["text"]) if kind == "del" else 0) == at:
                        last["text"], last["date"] = last["text"] + text, max(last["date"], state[2])
                    else:
                        para["changes"].append({"kind": kind, "text": text, "author": state[1] if state else "", "date": state[2] if state else "", "at": at})
                if kind != "ins":
                    para["original"] += text
                if kind != "del":
                    para["revised"] += text
                    for c in open_comments.values():
                        c["words"].append(text)
            for child in node:
                walk(child, state)

        walk(p, None)
        para["inserted"] = not para["original"].strip() and bool(para["revised"].strip())
        para["deleted"] = bool(para["original"].strip()) and not para["revised"].strip()
        # a paragraph that holds only an equation (an unnumbered display equation) has no text, but has its anchor
        if para["original"].strip() or para["revised"].strip() or para["comments"] or (para["equations"] and para["anchor"]):
            out.append(para)
    return out


def shared(a: str, b: str) -> int:
    """How many characters the two texts have in common from their start."""
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def without_repeat(sent: str, kept: str) -> int:
    """Where the text that only repeats the paragraph's own ending starts in `kept`; len(kept) when there is none."""
    if sent == kept:
        return len(kept)

    def score(text: str) -> int:
        return min(shared(sent, text) + shared(sent[::-1], text[::-1]), len(sent), len(text)) - abs(len(text) - len(sent))

    def grown(n: int) -> bool:
        """Only letters or digits added to the last word or number (10 made 100): an edit, unless a whole text that is
        no number stands twice."""
        return bool(re.fullmatch(r"\w+", kept[-n:]) and re.match(r"\w", kept[:-n][-1:])) and (kept[:-n] != sent or kept[-n:] != sent or sent.isdigit())

    most = shared(sent[::-1], kept[::-1])
    fits = [n for n in range(1, most + 1) if kept[:-n].endswith(kept[len(kept) - min(n, 10):]) and not grown(n)]
    best = max([0, *fits], key=lambda n: (score(kept[:len(kept) - n]), -n))
    return len(kept) - best if kept[len(kept) - best:].strip() else len(kept)


def _opcodes(a: str, b: str) -> list[tuple[str, int, int, int, int]]:
    """How text `a` becomes text `b`, token by token, as SequenceMatcher's opcodes in character positions."""
    x, y = TOKEN.findall(a), TOKEN.findall(b)
    at_x, at_y = [0, *itertools.accumulate(map(len, x))], [0, *itertools.accumulate(map(len, y))]
    return [(op, at_x[i1], at_x[i2], at_y[j1], at_y[j2])
            for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes()]


def hunks(sent: str, kept: str, changes: list[dict]) -> tuple[list[dict], str, Callable[[int], int]]:
    """The single edits a reviewer made to one paragraph.

    `sent` is the paragraph as sent; `kept` its text in the returned copy with deletions kept and insertions left out
    (read()'s "original"); `changes` its tracked changes. Returns
      the edits, in order: {"start", "end", "new", "author", "date", "untracked"}, sent[start:end] is replaced by "new";
      the text at the end of `kept` that only repeats the paragraph's own ending ("" when there is none);
      a function that gives the position in `sent` for a position in `kept`.
    Where `kept` differs from `sent`, something was changed without tracking: that is an edit with no author. A tracked
    deletion that touches such words belongs to that edit, so that no edit takes out words that were never sent. No
    two edits overlap, except where the repeated ending was itself edited.
    """
    cut = without_repeat(sent, kept)
    ops = _opcodes(sent, kept[:cut])

    def at(x: int) -> int:
        if x > cut:
            return max(0, len(sent) - (len(kept) - x))
        for op, i1, i2, j1, j2 in ops:
            if x <= j2:
                return i1 + (x - j1) if op == "equal" else i1 if x == j1 else i2
        return len(sent)

    found = [(i1, i2, j1, j2) for op, i1, i2, j1, j2 in ops if op != "equal" and (sent[i1:i2].strip() or kept[j1:j2].strip())]
    gone = [(c["at"], c["at"] + len(c["text"])) for c in changes if c["kind"] == "del"]
    first = 2 * cut - len(kept)  # where the first of two equal endings starts
    # that one deleted with tracking and the second one left: the second is the ending as sent, which stays in the draft
    second = cut < len(kept) and first >= 0 and kept[first:cut] == kept[cut:] \
        and all(any(x <= i < y for x, y in gone) for i in range(first, cut))

    def place(x: int) -> int:
        """at(x) for a tracked change."""
        return min(at(x), len(sent) - (len(kept) - cut)) if second and x <= cut else at(x)

    # A deletion that runs over the start of the repeat, and ends on earlier words of the ending than it starts on, has
    # no single place in `sent`: it is two, one up to the end of the text and one from the start of its ending.
    parts = []
    for c in changes:
        x, y = c["at"], c["at"] + len(c["text"])
        if c["kind"] == "del" and x < cut < y and place(y) < place(x):
            parts += [c | {"text": c["text"][:cut - x]}, c | {"text": c["text"][cut - x:], "at": cut}]
        else:
            parts.append(c)
    changes = parts
    gone = [(c["at"], c["at"] + len(c["text"])) for c in changes if c["kind"] == "del"]

    taken: set[int] = set()  # where the tracked deletions start that are part of a region
    grown = []
    for i1, i2, j1, j2 in found:
        for x, y in gone:
            if x < j2 and y > j1:
                taken.add(x)
                i1, j1, j2 = min(i1, place(x)), min(j1, x), max(j2, y)
                i2 = place(y) if y > cut else max(i2, place(y))  # past the start of the repeat: what follows it there stays
        grown.append((i1, i2, j1, j2))
    regions: list[tuple[int, int, int, int]] = []
    for r in sorted(grown, key=lambda r: (r[2], r[0])):
        if regions and (r[2] < regions[-1][3] or r[0] < regions[-1][1]):
            last = regions.pop()
            r = (min(last[0], r[0]), max(last[1], r[1]), min(last[2], r[2]), max(last[3], r[3]))
        regions.append(r)

    edits: list[dict] = []
    for i1, i2, j1, j2 in regions:
        put = collections.defaultdict(str)
        for c in changes:
            if c["kind"] == "ins":
                put[c["at"]] += c["text"]
        new = "".join((put[x] if x > j1 else "") + ("" if any(a <= x < b for a, b in gone) else kept[x]) for x in range(j1, j2))
        edits.append({"start": i1, "end": i2, "new": new, "author": "", "date": "", "untracked": True})
    before: dict | None = None  # the tracked edit before this one
    ended = 0  # where that one ends in `kept`
    for c in changes:
        x = c["at"]
        if x in taken if c["kind"] == "del" else any(j1 < x < j2 for _, _, j1, j2 in regions):
            continue
        start = end = place(x)
        if c["kind"] == "del":
            end = place(x + len(c["text"]))
            if x == cut and x + len(c["text"]) < len(kept):  # inside the repeated ending: the same words of the ending as sent
                start = max(0, len(sent) - (len(kept) - x))
            # words taken out without tracking just before these are an edit of their own
            start = max([start, *(i2 for i1, i2, j1, j2 in regions if j1 == j2 == x and i1 == start)])
            end = max(start, end)
        text = c["text"] if c["kind"] == "ins" else ""
        if before and before["author"] == c["author"] and start >= before["end"] and re.fullmatch(r"\w*", sent[before["end"]:start]) \
                and not any(i1 < start and i2 > before["end"] or ended <= j1 < j2 <= x for i1, i2, j1, j2 in regions):
            before["new"] += sent[before["end"]:start] + text
            before["end"], before["date"] = end, max(before["date"], c["date"])
            ended = x + (len(c["text"]) if c["kind"] == "del" else 0)
            continue
        before = {"start": start, "end": end, "new": text, "author": c["author"], "date": c["date"], "untracked": False}
        ended = x + (len(c["text"]) if c["kind"] == "del" else 0)
        edits.append(before)
    edits = sorted((e for e in edits if e["new"] != sent[e["start"]:e["end"]]), key=lambda e: (e["start"], e["end"]))
    # Words taken out from between two spaces take the one after them along, unless the next edit starts there. Nor when
    # the edits before leave no space in front of them ("dog" put in just before "cat" is taken out): all edits made must
    # give the reviewer's text, "The dog sat.", and not "The dogsat."
    left, done = "", 0  # the text in front of an edit with the edits before it made, and how far in `sent` it goes
    for e in edits:
        left += sent[done:e["start"]]
        if not e["new"] and e["start"] and sent[e["start"] - 1] == " " == sent[e["end"]:e["end"] + 1] \
                and left[-1:] == " " and not any(o is not e and o["start"] == e["end"] for o in edits):
            e["end"] += 1
        left, done = left + e["new"], max(done, e["end"])
    return edits, kept[cut:], at


def review(sent: list[dict], returned: list[dict], units: list[dict]) -> list[dict]:
    """What a reviewer did, as items the author decides on, in document order.

    `sent` and `returned` are read() of the file that went out and of the one that came back; `units` are the
    anchored units of the draft as sent. An item is one of:
      {"kind": "edit", "unit": id or None, "sent": text, "revised": the text with only this edit made, "start", "end",
       "old": sent[start:end], "new": what replaces it, "author", "date"}
      {"kind": "added", "after": unit id or None, "text": ..., "author", "date"}
      {"kind": "removed", "unit": id, "sent": text, "tracked": bool}
      {"kind": "comment", "unit": id or None, "author", "date", "text", "quote", "start", "end": its place in the text as sent}
      {"kind": "equation", "unit": id, "index": k, "sent_xml": ..., "revised_xml": ...}   the k-th equation changed
      {"kind": "equation", "unit": id, "index": None}   equations were added to or removed from the paragraph
    Every item but a comment has "untracked": whether any of it was done without change tracking. A paragraph that came
    back with its own ending repeated has that text as p["repeat"] in `returned`; the repeat is no item.
    """
    def flat(text: str) -> str:
        return " ".join(text.split())

    sent_text = {p["anchor"]: p["original"] for p in sent if p["anchor"]}
    sent_note = {p["anchor"]: bool(p.get("note")) for p in sent if p["anchor"]}
    sent_equations = {p["anchor"]: p.get("equations", []) for p in sent if p["anchor"]}
    known = {u["id"] for u in units}
    items, last, found = [], None, set()
    # paragraphs that never had an anchor (table cells, code, captions, the reference list) are matched by their text
    loose = collections.Counter(flat(p["original"]) for p in sent if not p["anchor"])
    for p in returned:
        p["loose"] = False
        if not p["anchor"] and not p["inserted"] and loose[flat(p["original"])] > 0:
            loose[flat(p["original"])] -= 1
            p["loose"] = True
    # an anchored paragraph whose anchor was lost on the way (pasted over, retyped) is matched by its wording
    present = {p["anchor"] for p in returned if p["anchor"]}
    for p in returned:
        if p["anchor"] or p["inserted"] or p["loose"]:
            continue
        best = max(((difflib.SequenceMatcher(None, p["original"], text).ratio(), a) for a, text in sent_text.items()
                    if a not in present and sent_note[a] == bool(p.get("note"))), default=(0, None))
        if best[0] > 0.6:
            p["anchor"] = best[1]
            present.add(best[1])
    for p in returned:
        unit = p["anchor"] if p["anchor"] in known else None
        who = {"author": ", ".join(sorted({c["author"] for c in p["changes"] if c["author"]})),
               "date": max((c["date"] for c in p["changes"]), default="")}
        note = {"note": True} if p.get("note") else {}  # the item is about a footnote's text
        who |= note
        if unit:
            found.add(unit)
            last = unit
        placed: list[tuple[int, int, dict]] = []  # (where it is in the paragraph, edits before comments, the item)
        at = None
        if unit or p["loose"]:
            was = sent_text.get(unit, "") if unit else p["original"]  # a paragraph sent empty is not in sent_text
            edits, p["repeat"], at = hunks(was, p["original"], p["changes"])
            if unit and p["deleted"]:
                items.append({"kind": "removed", "unit": unit, "sent": was, "tracked": True, "untracked": False} | who)
            else:  # in a table, code, a caption or the reference list (no unit): shown, applied by hand
                placed += [(e["start"], 0, {"kind": "edit", "unit": unit, "sent": was, "revised": was[:e["start"]] + e["new"] + was[e["end"]:],
                                            "old": was[e["start"]:e["end"]]} | e | note) for e in edits]
        elif p["revised"].strip():
            items.append({"kind": "added", "after": last, "text": p["revised"].strip(), "untracked": not p["inserted"]} | who)
        close = len(sent_text.get(unit or last, ""))  # the end of the paragraph that a comment with no place of its own names
        for c in p["comments"]:
            end = at(c["end"]) if unit else close
            start = min(at(c["start"]), end) if unit else close
            placed.append((start, 1, {"kind": "comment", "unit": unit or last, "author": c["author"], "date": c["date"], "text": c["text"],
                                      "quote": c["quote"], "start": start, "end": end} | note))
        items += [item for _, _, item in sorted(placed, key=lambda x: x[:2])]
        before, after = sent_equations.get(unit, []), p.get("equations", [])
        if unit in sent_equations and not p["deleted"] and before != after:
            if len(before) == len(after):
                items += [{"kind": "equation", "unit": unit, "index": k, "sent_xml": x, "revised_xml": y, "untracked": True} | who
                          for k, (x, y) in enumerate(zip(before, after)) if x != y]
            else:
                items.append({"kind": "equation", "unit": unit, "index": None, "untracked": True} | who)
        if p["joined"] and not p["deleted"] and not p["inserted"]:
            items.append({"kind": "comment", "unit": unit or last, "author": p["joined"]["author"], "date": p["joined"]["date"],
                          "text": "This paragraph was joined with the one after it (a tracked change to the paragraph break).",
                          "quote": "", "start": close, "end": close, "structural": True} | note)
    for unit in (u["id"] for u in units if u["id"] not in found):
        if sent_text.get(unit, "").strip():
            items.append({"kind": "removed", "unit": unit, "sent": sent_text[unit], "tracked": False, "untracked": True, "author": "", "date": ""}
                         | ({"note": True} if sent_note[unit] else {}))
    for i, item in enumerate(items):
        item["id"] = f"i{i}"
    return items


# ------------------------------------------------------------------------------------------ merging into Markdown
def _md_tokens(markdown: str) -> list[str]:
    """Markdown as tokens, with each citation, link address, attribute, code span and formula as one token."""
    out, pos = [], 0
    for m in OPAQUE.finditer(markdown):
        out += TOKEN.findall(markdown[pos:m.start()])
        out.append(m.group(0))
        pos = m.end()
    return out + TOKEN.findall(markdown[pos:])


UNPLACED = "on a citation, on formatting, or on words that are no longer in the draft"


@functools.lru_cache(maxsize=1024)
def _aligned(a: tuple[str, ...], have: tuple[str, ...]) -> dict[int, int]:
    """Where each token of the plain text `a` sits in the draft's tokens `have`: only tokens the two share, in order.
    The answer is kept for the next call, so it is not to be changed."""
    to_have: dict[int, int] = {}
    for block in difflib.SequenceMatcher(None, a, have, autojunk=False).get_matching_blocks():
        if block.size == 1 and not a[block.a][0].isalnum() and not (block.a == block.b == 0) \
                and not (block.a + 1 == len(a) and block.b + 1 == len(have)):
            continue  # one stray space or full stop, with nothing matching beside it, is not a place to trust
        for k in range(block.size):
            to_have[block.a + k] = block.b + k
    return to_have


def _between(to_have: dict[int, int], i: int, a: int, have: int) -> int | None:
    """Where words put in before token `i` of the plain text (`a` tokens) go among the draft's `have` tokens: before a
    word that is in the draft, or after one, or at the very end."""
    if i in to_have:
        return to_have[i]
    if i - 1 in to_have:
        return to_have[i - 1] + 1
    return have if i == a else None


def plan(have: list[str], a: list[str], b: list[str]) -> tuple[list[tuple[int, int, list[str]]], list[str]]:
    """Where a reviewer's changes go. `have` is the text as the draft holds it, in tokens (something Word shows
    differently, such as a citation, is one token that matches nothing); `a` and `b` are the paragraph's plain text
    in Word before and after the review. Returns the edits, each (start, end, new tokens) on `have`, and the
    changes that have no certain place there, named. A change is never guessed at. The edits are in order; two can have
    one start (words put in, then words replaced), so they are made from the last to the first."""
    to_have = _aligned(tuple(a), tuple(have))
    edits, skipped = [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        place = None
        if i1 < i2:  # words replaced or removed: every one of them must be in the draft, side by side
            if all(i in to_have for i in range(i1, i2)) and to_have[i2 - 1] + 1 - to_have[i1] == i2 - i1:
                place = (to_have[i1], to_have[i2 - 1] + 1)
        elif (at := _between(to_have, i1, len(a), len(have))) is not None:  # words added
            place = (at, at)
        if place:
            edits.append((*place, b[j1:j2]))
            continue
        old, new = "".join(a[i1:i2]).strip(), "".join(b[j1:j2]).strip()
        if old and new:
            skipped.append(f'"{old[:60]}" changed to "{new[:60]}"')
        elif old:
            skipped.append(f'"{old[:60]}" removed')
        elif new:
            skipped.append(f'"{new[:60]}" added after "{"".join(a[max(0, i1 - 6):i1]).strip()[-40:]}"')
    return edits, skipped


def merge_parts(text: str, sent: str, revised: str) -> tuple[str, list[str]]:
    """Carry a reviewer's changes over to text held as Markdown: (new text, the changes with no certain place).
    Citations ([@key]), link addresses, attributes, code and maths are left as they are."""
    have = _md_tokens(text)
    edits, skipped = plan(have, TOKEN.findall(sent), TOKEN.findall(revised))
    for start, end, new in reversed(edits):
        have[start:end] = new
    return "".join(have), skipped


def cells(holder) -> list[tuple]:
    """A block of the draft (a richdoc node whose children are its inline content) as the merge sees it, in order:
    (token, the formatting around it, the citation, footnote, equation, picture or line break it stands for, or None)."""
    from . import richdoc

    out: list[tuple] = []
    for leaf, marks in richdoc.flatten(holder):
        if isinstance(leaf, str):
            out += [(token, marks, None) for token in TOKEN.findall(re.sub(r"[ \t\r\n]+", " ", leaf))]
        elif richdoc.is_note(leaf):
            out.append((NOTE_MARK, marks, leaf))  # in Word's text the note's number reads as this mark, so the two match
        else:
            out.append((f"\ue000{len(out)}", marks, leaf))
    return out


def _changes(held: list[tuple], sent: str, revised: str) -> tuple[list[tuple[int, int, list[str]]], list[str]]:
    """`plan` on cells, from the last edit to the first, and the changes with no certain place. A footnote the reviewer
    added is one of those: where its number stands is known, its words are a paragraph of their own. A NOTE_MARK left
    in an edit's new tokens is a footnote of the words it replaces."""
    edits, skipped = plan([c[0] for c in held], TOKEN.findall(sent), TOKEN.findall(revised))
    out = []
    for start, end, new in reversed(edits):
        kept = sum(1 for c in held[start:end] if c[0] == NOTE_MARK and c[2] is not None)
        fresh = []
        for token in new:
            if token == NOTE_MARK and not kept:
                before = "".join(c[0] for c in held[max(0, start - 6):start] if c[2] is None).strip()[-40:]
                skipped.append(f'a footnote added after "{before}"')
                continue
            kept -= token == NOTE_MARK
            fresh.append(token)
        out.append((start, end, fresh))
    return out, [s.replace(NOTE_MARK, "[footnote]") for s in skipped]


def merge_inline(holder, sent: str, revised: str) -> list[str]:
    """Carry a reviewer's changes into a block of the draft (a richdoc node whose children are its inline content),
    keeping its formatting: changed words take the formatting of the words they replace or follow. Citations and
    pictures are left as they are. Returns the changes that had no certain place; the block is changed in place."""
    from . import richdoc

    held = cells(holder)
    edits, skipped = _changes(held, sent, revised)
    for start, end, new in edits:
        marks = held[start][1] if start < end else held[start - 1][1] if start > 0 else held[start][1] if start < len(held) else ()
        kept = [c for c in held[start:end] if c[0] == NOTE_MARK and c[2] is not None]  # footnotes inside the words replaced
        held[start:end] = [kept.pop(0) if token == NOTE_MARK else (token, marks, None) for token in new]
    holder.children = richdoc.rebuild([(atom if atom is not None else token, marks) for token, marks, atom in held])
    return skipped


def reads_as(held: list[tuple], sent: str, revised: str) -> str:
    """Which text a block with the cells `held` has at the places where the two differ: "sent" or "revised" when it is
    that one, and not the other, at every such place; "both" when at least half of the words that `revised` takes out
    still stand in the block all the same, and "" when it is unclear. A place is the differing words with the word
    before and the word after them, side by side. A citation, equation or picture of the draft can stand for that word
    before or after, and a place with no differing words at the start or end of the text is there in the block too."""
    def tokens(all_of: list[str]) -> list[str]:  # white space as one space, and none at the start and end
        out: list[str] = []
        for token in all_of:
            blank = not token.strip()
            if not blank or (out and out[-1] != " "):
                out.append(" " if blank else token)
        return out[:-1] if out[-1:] == [" "] else out

    a, b, have = tokens(TOKEN.findall(sent)), tokens(TOKEN.findall(revised)), tokens([c[0] for c in held])

    def stands(words: list[str], i: int, j: int) -> bool:
        to_have = _aligned(tuple(words), tuple(have))
        start, end = i - 1, j
        while start > 0 and words[start] == " ":
            start -= 1
        while end < len(words) - 1 and words[end] == " ":
            end += 1
        on = [(k, to_have.get(k)) for k in range(max(start, 0), min(end + 1, len(words)))]
        # the word at either end may be the text of a citation, which matches nothing
        first = on[0][1] is None and start >= 0 if on else False
        last = on[-1][1] is None and end < len(words) if on else False
        inside = [x for k, x in on if not (first and k < i) and not (last and k >= j)]
        if not inside or None in inside or any(y != x + 1 for x, y in zip(inside, inside[1:])):
            return not on and not have
        before, after = [t for t in have[:inside[0]] if t != " "][-1:], [t for t in have[inside[-1] + 1:] if t != " "][:1]
        if (first and not (before and before[0][0] == "\ue000")) or (last and not (after and after[0][0] == "\ue000")):
            return False
        return i < j or ((start >= 0 or not before) and (end < len(words) or not after))

    places = [x[1:] for x in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if x[0] != "equal"]
    found = [(stands(a, i1, i2), stands(b, j1, j2)) for i1, i2, j1, j2 in places]
    if set(found) == {(True, False)}:
        return "sent"
    in_a = _aligned(tuple(a), tuple(have))
    for (_, as_revised), (i1, i2, j1, j2) in zip(found, places):
        out = [k for k in range(i1, i2) if a[k][0].isalnum()] or [k for k in range(i1, i2) if a[k] != " "]
        still = sum(k in in_a for k in out)
        # a few words can match elsewhere in the block, and the author can have changed a few: half of them decide
        if still and 2 * still >= len(out) and (not as_revised or j1 == j2):
            return "both"
    return "revised" if set(found) == {(False, True)} else ""


# ------------------------------------------------------------------------------------------ places to draw
def edges(held: list[tuple]) -> list[int]:
    """How many units of the block come before each of its cells, and its size in units last. A character is one unit,
    and so is a run of spaces, tabs and line ends, also across a change of formatting, and each citation, equation,
    picture, footnote and line break. Such a run counts nothing at the start or end of the block and right after a line
    break: the editor drops those spaces when it reads the draft."""
    out, n = [0], 0
    drop, last = True, False  # a space here counts nothing; the last unit counted is a space
    for token, _, atom in held:
        if atom is not None:
            n, drop, last = n + 1, atom.tag == "br", False
        else:
            for char in token:
                blank = char in " \t\r\n"
                if not (blank and drop):
                    n, last = n + 1, blank
                drop = blank
        out.append(n)
    return [min(x, n - last) for x in out]


def content(holder) -> list[tuple]:
    """What a block of the draft holds, to compare: its text and its citations, footnotes and the like, each with the
    formatting around it, without the spaces that count nothing (see edges)."""
    from . import richdoc

    held, out = cells(holder), []
    at = edges(held)
    for k, (token, marks, atom) in enumerate(held):
        if at[k] == at[k + 1]:
            continue
        if atom is not None:
            out.append((richdoc.serialize(atom, inner=False), marks, True))
        elif out and out[-1][1:] == (marks, False):
            out[-1] = (out[-1][0] + token, marks, False)
        else:
            out.append((token, marks, False))
    return out


def without_lost_spaces(text: str) -> str:
    """A paragraph's text in Word without the spaces that count nothing in the draft (see edges); line breaks stay."""
    return re.sub(r"(^|\n) ", r"\1", re.sub(r"[ \t\r]+", " ", text)).rstrip(" ")


def spots(held: list[tuple], sent: str, revised: str) -> tuple[list[dict], list[str]]:
    """Where merge_inline would make a reviewer's changes in a block with the cells `held`: the runs {"from", "to",
    "new"}, in units and in order, and the changes with no certain place."""
    edits, skipped = _changes(held, sent, revised)
    at, runs = edges(held), []

    def blank(k: int) -> bool:
        return 0 <= k < len(held) and held[k][2] is None and not held[k][0].strip(" \t\r\n")

    for start, end, tokens in reversed(edits):
        new = "".join(tokens)
        # a space that counts nothing, at the end of the block or before its first word, does count beside new words
        if new.strip() and blank(start - 1) and 0 < at[start] == at[-1] and new[0] != " ":
            new = " " + new
        if new.strip() and blank(end) and at[end] == at[end + 1] < at[-1] and new[-1] != " ":
            new += " "
        runs.append({"from": at[start], "to": at[end], "new": new})
    return runs, skipped


def span(held: list[tuple], sent: str, start: int, end: int) -> tuple[int, int] | None:
    """The units of the block that sent[start:end] is on: from the first to the last word of it that is in the draft.
    For an empty span, the place where words put in there would go. None when there is no such place."""
    words = TOKEN.findall(sent)
    to_have, at = _aligned(tuple(words), tuple(c[0] for c in held)), edges(held)
    stops = [0, *itertools.accumulate(map(len, words))]
    if start >= end:
        place = _between(to_have, sum(1 for stop in stops[1:] if stop <= start), len(words), len(held))
        return None if place is None else (at[place], at[place])
    on = [to_have[i] for i in range(len(words)) if stops[i] < end and stops[i + 1] > start and i in to_have]
    return (at[on[0]], at[on[-1] + 1]) if on else None
