"""The Word round trip: send a draft out with hidden anchors, read a reviewed copy back, merge it into the draft.

Standard library only. A .docx is a zip of XML defined by a published standard (ECMA-376, Office Open XML), and
this reads it directly:

  w:ins / w:del          tracked insertions and deletions, each with its author and date
  w:moveTo / w:moveFrom  tracked moves, read as an insertion and a deletion
  w:commentRangeStart    the text a comment is attached to; the comment itself is in word/comments.xml
  w:bookmarkStart        the anchors litwik puts at the start of each paragraph it sends: _lwb0, _lwb1, ...

Sending: `anchor(markdown)` gives the draft with an empty anchored span at the start of every heading, paragraph
and list item, plus the list of those units. Pandoc writes each span as a hidden bookmark, so a returned file can
be matched to the draft paragraph by paragraph however much the text has changed.

Reading: `read(path)` gives every paragraph with the text as sent ("original": deletions kept, insertions left out)
and as the reviewer left it ("revised"), the tracked changes, and the comments.

Merging: `merge(unit_markdown, sent_text, revised_text)` carries the reviewer's changes from Word's plain text over
to the Markdown source, word by word. A change that falls on something the plain text does not have in the same
form, such as a rendered citation, is not guessed at: the merge reports it and leaves the paragraph for the author.
"""

from __future__ import annotations

import collections
import difflib
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
ANCHOR = "lwb"
LIST_ITEM = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)(.*)$")
HEADING = re.compile(r"^(#{1,6}\s+)(.*)$")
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


# ------------------------------------------------------------------------------------------ sending
def anchor(markdown: str) -> tuple[str, list[dict]]:
    """The draft with an anchor at the start of each heading, paragraph and list item, and those units in order:
    {"id": "lwb3", "kind": "paragraph", "markdown": the unit's own text}. Code, tables, images, quotes and HTML
    comments get no anchor."""
    out, units, fenced = [], [], False
    for chunk in re.split(r"(\n\s*\n)", markdown):
        if not chunk.strip():
            out.append(chunk)
            continue
        first = chunk.lstrip("\n").split("\n", 1)[0]
        marks = len(re.findall(r"^\s*(```|~~~)", chunk, flags=re.M))
        if fenced or marks:
            fenced = fenced != (marks % 2 == 1)
            out.append(chunk)
            continue
        if re.match(r"\s*(!\[|\||>|<!--|:::|---\s*$|\[\^)", first):
            out.append(chunk)
            continue

        def mark(kind: str, text: str) -> str:
            units.append({"id": f"{ANCHOR}{len(units)}", "kind": kind, "markdown": text})
            return f"[]{{#{units[-1]['id']}}}"

        if HEADING.match(first) and "\n" not in chunk.strip("\n"):
            m = HEADING.match(chunk.strip("\n"))
            out.append(chunk.replace(m.group(0), f"{m.group(1)}{mark('heading', m.group(2))}{m.group(2)}", 1))
        elif LIST_ITEM.match(first):
            lines = []
            for line in chunk.split("\n"):
                m = LIST_ITEM.match(line)
                lines.append(f"{m.group(1)}{mark('list item', m.group(2))}{m.group(2)}" if m and m.group(2).strip() else line)
            out.append("\n".join(lines))
        else:
            body = chunk.strip("\n")
            out.append(chunk.replace(body, f"{mark('paragraph', body)}{body}", 1))
    return "".join(out), units


# ------------------------------------------------------------------------------------------ reading a .docx
def _attr(node, name: str) -> str:
    return node.get(f"{W}{name}", "")


def _comments(z: zipfile.ZipFile) -> dict[str, dict]:
    if "word/comments.xml" not in z.namelist():
        return {}
    out = {}
    for c in ET.fromstring(z.read("word/comments.xml")).iter(f"{W}comment"):
        text = "\n".join("".join(t.text or "" for t in p.iter(f"{W}t")) for p in c.iter(f"{W}p")).strip()
        out[_attr(c, "id")] = {"id": _attr(c, "id"), "author": _attr(c, "author"), "date": _attr(c, "date")[:10], "text": text}
    return out


def read(path: str | Path, accept: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """Every paragraph of a .docx, in order:

    {"anchor": "lwb3" or None, "original": text as sent, "revised": text as the reviewer left it,
     "changes": [{"kind": "ins" | "del", "text", "author", "date", "at": position in "original"}],
     "comments": [{"id", "author", "date", "text", "quote": the text commented on}],
     "inserted": the whole paragraph is new, "deleted": the whole paragraph was removed}

    Changes by an author in `accept` are taken as made: their insertions are plain text, their deletions are gone.
    """
    with zipfile.ZipFile(path) as z:
        comments = _comments(z)
        body = ET.fromstring(z.read("word/document.xml")).find(f"{W}body")
    out: list[dict] = []
    if body is None:
        return out
    open_comments: dict[str, list[str]] = {}  # a comment's range can run across paragraphs
    for p in body.iter(f"{W}p"):
        para = {"anchor": None, "original": "", "revised": "", "changes": [], "comments": [], "inserted": False, "deleted": False,
                "joined": None}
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
                name = _attr(node, "name").lstrip("_")
                if re.fullmatch(rf"{ANCHOR}\d+", name) and para["anchor"] is None:
                    para["anchor"] = name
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
                    f"{W}noBreakHyphen": "-"}.get(tag)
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
        if para["original"].strip() or para["revised"].strip() or para["comments"]:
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
    """
    def flat(text: str) -> str:
        return " ".join(text.split())

    sent_text = {p["anchor"]: p["original"] for p in sent if p["anchor"]}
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
        best = max(((difflib.SequenceMatcher(None, p["original"], text).ratio(), a) for a, text in sent_text.items() if a not in present),
                   default=(0, None))
        if best[0] > 0.6:
            p["anchor"] = best[1]
            present.add(best[1])
    for p in returned:
        unit = p["anchor"] if p["anchor"] in known else None
        who = {"author": ", ".join(sorted({c["author"] for c in p["changes"] if c["author"]})),
               "date": max((c["date"] for c in p["changes"]), default="")}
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
            items.append({"kind": "comment", "unit": unit or last, "author": c["author"], "date": c["date"], "text": c["text"], "quote": c["quote"]})
    for unit in sorted(known - found, key=lambda u: int(u[len(ANCHOR):])):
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


def merge(markdown: str, sent: str, revised: str) -> tuple[str | None, str]:
    """Carry a reviewer's changes to a paragraph over to its Markdown source, all of them or none.

    `sent` and `revised` are the paragraph's plain text in Word before and after the review; `markdown` is the
    source that produced `sent`. Returns (new markdown, "") or (None, why it cannot be done automatically)."""
    new, skipped = merge_parts(markdown, sent, revised)
    if skipped:
        return None, f"{skipped[0]}: this falls {UNPLACED}, so it has no certain place"
    return new, ""


def merge_parts(markdown: str, sent: str, revised: str) -> tuple[str, list[str]]:
    """Carry over each of a reviewer's changes that has a certain place in the Markdown, and name the ones that do
    not: (new markdown, ['"2014" changed to "2015"', ...]). A change is never guessed at."""
    md, a, b = _md_tokens(markdown), TOKEN.findall(sent), TOKEN.findall(revised)
    # where each token of the plain text sits in the Markdown: only tokens the two share, in order
    to_md: dict[int, int] = {}
    for block in difflib.SequenceMatcher(None, a, md, autojunk=False).get_matching_blocks():
        if block.size == 1 and not a[block.a][0].isalnum() and not (block.a == block.b == 0) \
                and not (block.a + 1 == len(a) and block.b + 1 == len(md)):
            continue  # one stray space or full stop, with nothing matching beside it, is not a place to trust
        for k in range(block.size):
            to_md[block.a + k] = block.b + k
    edits, skipped = [], []  # edits: (start in md tokens, end in md tokens, replacement tokens)
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        place = None
        if i1 < i2:  # words replaced or removed: every one of them must be in the Markdown, side by side
            if all(i in to_md for i in range(i1, i2)) and to_md[i2 - 1] + 1 - to_md[i1] == i2 - i1:
                place = (to_md[i1], to_md[i2 - 1] + 1)
        elif i1 in to_md:  # words added: before a word that is in the Markdown, or after one, or at the very end
            place = (to_md[i1], to_md[i1])
        elif i1 - 1 in to_md:
            place = (to_md[i1 - 1] + 1, to_md[i1 - 1] + 1)
        elif i1 == len(a):
            place = (len(md), len(md))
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
    for start, end, new in sorted(edits, key=lambda e: e[0], reverse=True):
        md[start:end] = new
    return "".join(md), skipped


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
