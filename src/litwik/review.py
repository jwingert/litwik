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

Merging: `merge_inline(block, sent_text, revised_text)` carries the reviewer's changes from Word's plain text into
the block of the draft, word by word, keeping its formatting. A change that falls on something the plain text does
not have in the same form, such as a formatted citation, is not guessed at: it is named and left for the author.
"""

from __future__ import annotations

import collections
import difflib
import re
import zipfile
import xml.etree.ElementTree as ET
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
     "comments": [{"id", "author", "date", "text", "quote": the text commented on}],
     "inserted": the whole paragraph is new, "deleted": the whole paragraph was removed,
     "note": the paragraph is a footnote's text, "equations": the XML of each of its equations (see _equations)}

    The paragraphs of the body come first, then those of the footnotes. In a paragraph's text, a footnote's number
    reads as NOTE_MARK. Changes by an author in `accept` are taken as made: their insertions are plain text, their
    deletions are gone.
    """
    with zipfile.ZipFile(path) as z:
        comments = _comments(z)
        body = ET.fromstring(part(z, "word/document.xml")).find(f"{W}body")
        notes = ET.fromstring(part(z, "word/footnotes.xml")) if "word/footnotes.xml" in z.namelist() else None
    out: list[dict] = []
    if body is None:
        return out
    open_comments: dict[str, list[str]] = {}  # a comment's range can run across paragraphs
    found = [(p, False) for p in body.iter(f"{W}p")]
    for note in notes.iter(f"{W}footnote") if notes is not None else []:
        if _attr(note, "type") in ("", "normal"):  # not the rule that separates the notes from the text
            found += [(p, True) for p in note.iter(f"{W}p")]
    for p, in_note in found:
        para = {"anchor": None, "original": "", "revised": "", "changes": [], "comments": [], "inserted": False, "deleted": False,
                "joined": None, "note": in_note, "equations": _equations(p)}
        seen: list[str] = []

        def walk(node, state: tuple[str, str, str] | None) -> None:
            tag = node.tag
            if tag in (f"{W}ins", f"{W}moveTo"):
                state = None if _attr(node, "author") in accept else ("ins", _attr(node, "author"), _attr(node, "date")[:10])
            elif tag in (f"{W}del", f"{W}moveFrom"):
                if _attr(node, "author") in accept:
                    return  # an accepted deletion: this text is no longer part of the document
                state = ("del", _attr(node, "author"), _attr(node, "date")[:10])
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
                open_comments[_attr(node, "id")] = []
            elif tag == f"{W}commentRangeEnd":
                cid = _attr(node, "id")
                if cid in comments and cid not in seen:
                    seen.append(cid)
                    para["comments"].append(comments[cid] | {"quote": "".join(open_comments.pop(cid, [])).strip()})
            elif tag == f"{W}commentReference":
                cid = _attr(node, "id")
                if cid in comments and cid not in seen:  # a comment with no range of its own
                    seen.append(cid)
                    para["comments"].append(comments[cid] | {"quote": "".join(open_comments.pop(cid, [])).strip()})
            text = {f"{W}t": node.text or "", f"{W}delText": node.text or "", f"{W}tab": "\t", f"{W}br": "\n",
                    f"{W}noBreakHyphen": "-", f"{W}footnoteReference": NOTE_MARK}.get(tag)
            if text and in_note and not para["original"] and not para["revised"]:
                text = text.lstrip()  # the space Word puts between a note's number and its words
            if text:
                kind = state[0] if state else ("del" if tag == f"{W}delText" else None)
                if kind in ("ins", "del"):
                    last = para["changes"][-1] if para["changes"] else None
                    at = len(para["original"])
                    if last and last["kind"] == kind and last["author"] == state[1] and last["at"] + (len(last["text"]) if kind == "del" else 0) == at:
                        last["text"] += text
                    else:
                        para["changes"].append({"kind": kind, "text": text, "author": state[1] if state else "", "date": state[2] if state else "", "at": at})
                if kind != "ins":
                    para["original"] += text
                if kind != "del":
                    para["revised"] += text
                    for quote in open_comments.values():
                        quote.append(text)
            for child in node:
                walk(child, state)

        walk(p, None)
        para["inserted"] = not para["original"].strip() and bool(para["revised"].strip())
        para["deleted"] = bool(para["original"].strip()) and not para["revised"].strip()
        # a paragraph that holds only an equation (an unnumbered display equation) has no text, but has its anchor
        if para["original"].strip() or para["revised"].strip() or para["comments"] or (para["equations"] and para["anchor"]):
            out.append(para)
    return out


def review(sent: list[dict], returned: list[dict], units: list[dict]) -> list[dict]:
    """What a reviewer did, as items the author decides on, in document order.

    `sent` and `returned` are read() of the file that went out and of the one that came back; `units` are the
    anchored units of the draft as sent. An item is one of:
      {"kind": "edit", "unit": id, "sent": text, "revised": text, "changes": [...], "untracked": bool}
      {"kind": "added", "after": unit id or None, "text": ..., "author", "date"}
      {"kind": "removed", "unit": id, "sent": text, "tracked": bool}
      {"kind": "comment", "unit": id or None, "author", "date", "text", "quote"}
      {"kind": "equation", "unit": id, "index": k, "sent_xml": ..., "revised_xml": ...}   the k-th equation changed
      {"kind": "equation", "unit": id, "index": None}   equations were added to or removed from the paragraph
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
        if p.get("note"):
            who["note"] = True  # the item is about a footnote's text
        if unit:
            found.add(unit)
            last = unit
            was = sent_text.get(unit, p["original"])
            untracked = flat(was) != flat(p["original"])
            if p["deleted"]:
                items.append({"kind": "removed", "unit": unit, "sent": was, "tracked": True} | who)
            elif p["changes"] or untracked:
                items.append({"kind": "edit", "unit": unit, "sent": was, "revised": p["revised"], "changes": p["changes"],
                              "untracked": untracked} | who)
            before, after = sent_equations.get(unit, []), p.get("equations", [])
            if not p["deleted"] and unit in sent_equations and before != after:
                if len(before) == len(after):
                    items += [{"kind": "equation", "unit": unit, "index": k, "sent_xml": x, "revised_xml": y} | who
                              for k, (x, y) in enumerate(zip(before, after)) if x != y]
                else:
                    items.append({"kind": "equation", "unit": unit, "index": None} | who)
        elif p["loose"]:
            if p["changes"]:  # a change in a table, code, a caption or the reference list: shown, applied by hand
                items.append({"kind": "edit", "unit": None, "sent": p["original"], "revised": p["revised"], "changes": p["changes"],
                              "untracked": False} | who)
        elif p["revised"].strip():
            items.append({"kind": "added", "after": last, "text": p["revised"].strip()} | who)
        if p["joined"] and not p["deleted"] and not p["inserted"]:
            items.append({"kind": "comment", "unit": unit or last, "author": p["joined"]["author"], "date": p["joined"]["date"],
                          "text": "This paragraph was joined with the one after it (a tracked change to the paragraph break).",
                          "quote": "", "structural": True})
        for c in p["comments"]:
            items.append({"kind": "comment", "unit": unit or last, "author": c["author"], "date": c["date"], "text": c["text"], "quote": c["quote"]}
                         | ({"note": True} if p.get("note") else {}))
    for unit in (u["id"] for u in units if u["id"] not in found):
        if sent_text.get(unit, "").strip():
            items.append({"kind": "removed", "unit": unit, "sent": sent_text[unit], "tracked": False, "author": "", "date": ""})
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


def plan(have: list[str], a: list[str], b: list[str]) -> tuple[list[tuple[int, int, list[str]]], list[str]]:
    """Where a reviewer's changes go. `have` is the text as the draft holds it, in tokens (something Word shows
    differently, such as a citation, is one token that matches nothing); `a` and `b` are the paragraph's plain text
    in Word before and after the review. Returns the edits, each (start, end, new tokens) on `have`, and the
    changes that have no certain place there, named. A change is never guessed at."""
    # where each token of the plain text sits in the draft: only tokens the two share, in order
    to_have: dict[int, int] = {}
    for block in difflib.SequenceMatcher(None, a, have, autojunk=False).get_matching_blocks():
        if block.size == 1 and not a[block.a][0].isalnum() and not (block.a == block.b == 0) \
                and not (block.a + 1 == len(a) and block.b + 1 == len(have)):
            continue  # one stray space or full stop, with nothing matching beside it, is not a place to trust
        for k in range(block.size):
            to_have[block.a + k] = block.b + k
    edits, skipped = [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        place = None
        if i1 < i2:  # words replaced or removed: every one of them must be in the draft, side by side
            if all(i in to_have for i in range(i1, i2)) and to_have[i2 - 1] + 1 - to_have[i1] == i2 - i1:
                place = (to_have[i1], to_have[i2 - 1] + 1)
        elif i1 in to_have:  # words added: before a word that is in the draft, or after one, or at the very end
            place = (to_have[i1], to_have[i1])
        elif i1 - 1 in to_have:
            place = (to_have[i1 - 1] + 1, to_have[i1 - 1] + 1)
        elif i1 == len(a):
            place = (len(have), len(have))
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
    for start, end, new in sorted(edits, key=lambda e: e[0], reverse=True):
        have[start:end] = new
    return "".join(have), skipped


def merge_inline(holder, sent: str, revised: str) -> list[str]:
    """Carry a reviewer's changes into a block of the draft (a richdoc node whose children are its inline content),
    keeping its formatting: changed words take the formatting of the words they replace or follow. Citations and
    pictures are left as they are. Returns the changes that had no certain place; the block is changed in place."""
    from . import richdoc

    cells: list[tuple] = []  # (token, the formatting around it, the citation or picture it stands for)
    for leaf, marks in richdoc.flatten(holder):
        if isinstance(leaf, str):
            cells += [(token, marks, None) for token in TOKEN.findall(re.sub(r"[ \t\r\n]+", " ", leaf))]
        elif richdoc.is_note(leaf):
            cells.append((NOTE_MARK, marks, leaf))  # in Word's text the note's number reads as this mark, so the two match
        else:
            cells.append((f"\ue000{len(cells)}", marks, leaf))
    edits, skipped = plan([c[0] for c in cells], TOKEN.findall(sent), TOKEN.findall(revised))
    for start, end, new in sorted(edits, key=lambda e: e[0], reverse=True):
        marks = cells[start][1] if start < end else cells[start - 1][1] if start > 0 else cells[start][1] if start < len(cells) else ()
        kept = [c for c in cells[start:end] if c[0] == NOTE_MARK and c[2] is not None]  # footnotes inside the words replaced
        fresh: list[tuple] = []
        for token in new:
            if token != NOTE_MARK:
                fresh.append((token, marks, None))
            elif kept:
                fresh.append(kept.pop(0))  # the same footnote, where the reviewer left its number
            else:  # a footnote the reviewer added: where its number stands is known, its words are a paragraph of their own
                before = "".join(c[0] for c in cells[max(0, start - 6):start] if c[2] is None).strip()[-40:]
                skipped.append(f'a footnote added after "{before}"')
        cells[start:end] = fresh
    holder.children = richdoc.rebuild([(atom if atom is not None else token, marks) for token, marks, atom in cells])
    return [s.replace(NOTE_MARK, "[footnote]") for s in skipped]


def inline_diff(sent: str, revised: str) -> list[dict]:
    """The two texts as runs for display: {"op": "same" | "del" | "ins", "text"}."""
    a, b = TOKEN.findall(sent), TOKEN.findall(revised)
    out: list[dict] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out.append({"op": "same", "text": "".join(a[i1:i2])})
        else:
            if i1 < i2:
                out.append({"op": "del", "text": "".join(a[i1:i2])})
            if j1 < j2:
                out.append({"op": "ins", "text": "".join(b[j1:j2])})
    return out
