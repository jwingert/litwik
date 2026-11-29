"""A script in place of the editors of the remove-papers-by-page workflow, for tests and trials of removal_set.py.

It takes the leaving papers out of a page by rule, which is cruder than an editor: a sentence, list item or table row
that cites only leaving papers goes; one that cites other papers too keeps them and loses the leaving papers' links
(with a figure panel that follows a link); a callout goes when none of its lines is left; a heading goes when nothing
is left under it. It does not reword, so what it leaves can say more than the remaining papers support: it stands in
for the editors only where the question is what the tool does with an edited page.

`approve_all` stands in for the blind checkers in the same way: it approves every edited page and judges nothing, so
that `apply`, which refuses a page without an approval, can be tried.
"""
from __future__ import annotations

import json
import os
import re

TAIL = re.compile(r",?\s*(?:Extended Data |Supplementary )?Figs?\.[^;)\]|]*")  # a figure panel after a link


def without_links(R, text: str, leaving: set[str]) -> str:
    """A text without its links to leaving papers, and without the separator that joined each to its neighbour."""
    spans: list[list[int]] = []
    for m in R.LINK.finditer(text):
        if R.Finder.target(m.group(2)) not in leaving:
            continue
        a, b = m.span()
        tail = TAIL.match(text, b)
        b = tail.end() if tail else b
        if text[:a].endswith("; "):
            a -= 2
        elif text[b:b + 2] == "; ":
            b += 2
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(b, spans[-1][1])
        else:
            spans.append([a, b])
    for a, b in reversed(spans):
        text = text[:a] + text[b:]
    return re.sub(r"\s*\(\s*\)", "", text)


def edited(R, page, find, leaving: set[str]) -> bytes:
    """The page (a removal.Page) without the leaving papers, as bytes with LF line endings (as an agent's tools write).
    find: a removal_set.Several for the leaving papers."""
    topics, sources, doc = R.topics, R.source_names(), page.doc
    lines, keep = list(doc.lines), [True] * len(doc.lines)

    def staying(text: str) -> list[str]:
        return [k for k in topics.cited(text, sources) if k not in leaving]

    def fix(line: str) -> str | None:
        """The line without the leaving papers; None when nothing of it is left."""
        if not find.hits(line):
            return line
        if line.lstrip().startswith("|"):
            first = R.LINK.search(line)
            if (first and R.Finder.target(first.group(2)) in leaving) or not staying(line):
                return None
            return without_links(R, line, leaving)
        if topics.HEADING.match(line):
            return line  # (left for the check to name)
        marker = R.MARKER.match(line).group(0)
        left = []
        for part in R.SENTENCE.split(line[len(marker):]):
            if not find.hits(part):
                left.append(part)
            elif staying(part):
                left.append(without_links(R, part, leaving))
        return marker + " ".join(left) if left else None

    i = 0
    while i < len(lines):
        if doc.in_region(i) or not lines[i].strip():
            i += 1
            continue
        if R.CALLOUT.match(lines[i]):
            j = i + 1
            while j < len(lines) and lines[j].lstrip().startswith(">") and not R.CALLOUT.match(lines[j]) and not doc.in_region(j):
                j += 1
            if find.hits("\n".join(lines[i:j])):
                body = 0
                for k in range(i + 1, j):
                    new = None if find.hits(lines[i]) else fix(lines[k])
                    if new is None or not new.strip(" >\t"):
                        keep[k] = False
                    else:
                        lines[k], body = new, body + 1
                keep[i] = bool(body)
            i = j
            continue
        new = fix(lines[i])
        if new is None:
            keep[i] = False
        else:
            lines[i] = new
        i += 1
    # a blank line that followed a deleted line goes with it when a blank line (or nothing) stands before
    last = ""
    for i, line in enumerate(lines):
        if not keep[i]:
            if not last.strip() and i + 1 < len(lines) and not lines[i + 1].strip() and not doc.in_region(i + 1):
                keep[i + 1] = False
            continue
        last = line
    new = R.Page(page.encode(page.head + "\n".join(line for i, line in enumerate(lines) if keep[i])))
    had = set(R.empty_headings(page))
    while True:  # headings with nothing left under them
        d = new.doc
        gone = None
        for k, (i, level, _) in enumerate(d.heads):
            end = next((j for j, lv, _ in d.heads[k + 1:] if lv <= level), len(d.lines))
            if not any(x.strip() for x in d.lines[i + 1:end]) and d.lines[i].strip() not in had and not d.in_region(i):
                gone = i
                break
        if gone is None:
            break
        body = d.lines[:gone] + d.lines[gone + (2 if gone + 1 < len(d.lines) and not d.lines[gone + 1].strip() else 1):]
        new = R.Page(new.encode(new.head + "\n".join(body)))
    for k in sorted(leaving):
        new = new.without_source(k)
    return (new.bom + new.text).encode("utf-8")


def edit_all(R, RS, name: str, only: list[str] | None = None) -> list[str]:
    """Write out/<page>.md for every page of a set's plan (or for some), from the copies under in/. Returns the pages."""
    plan = RS.read_plan(name)
    leaving, done = set(plan["keys"]), []
    everyone = RS.finder({k: p["naming"] for k, p in plan["papers"].items()})
    for e in plan["pages"]:
        if only and e["page"] not in only:
            continue
        page = R.load(RS.WORK / name / "in" / f"{e['page']}.md")
        (RS.WORK / name / "out" / f"{e['page']}.md").write_bytes(edited(R, page, everyone.within(page.text), leaving))
        done.append(e["page"])
    return done


def approve_all(tool, name: str, only: list[str] | None = None) -> list[str]:
    """Write review/<page>.json, approving, for every edited page of a plan (or for some), as the page stands: the verdict
    is not older than the page. `tool` is removal_set (a set's name) or removal (a citekey). Returns the pages."""
    done = []
    for e in tool.read_plan(name)["pages"]:
        review, page = tool.WORK / name / "review" / f"{e['page']}.json", tool.WORK / name / "out" / f"{e['page']}.md"
        if (only and e["page"] not in only) or not page.is_file():
            continue
        review.parent.mkdir(parents=True, exist_ok=True)
        review.write_text(json.dumps({"approve": True, "problems": []}), encoding="utf-8")
        at = max(review.stat().st_mtime_ns, page.stat().st_mtime_ns)
        os.utime(review, ns=(at, at))
        done.append(e["page"])
    return done
