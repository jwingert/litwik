"""Equations between the writer's LaTeX and Word's own equations (OMML), in batches, through Pandoc. Standard library only.

to_omml() turns (latex, display) pairs into OMML: `<m:oMath>` for an equation in a sentence, `<m:oMathPara>` for one on
its own line, as Pandoc writes them in a Word file's word/document.xml (prefixes m: and w:, no namespace declarations).
from_omml() turns Word's `m:oMath` / `m:oMathPara` elements back into (latex, display) pairs.

A batch is one Pandoc document: item i is a paragraph that starts with the marker text `q{i}` and holds the equation,
so one conversion run carries any number of equations and each result is found again by its marker. Each call makes
two Pandoc runs at most: to_omml() first asks the version of Pandoc's document tree (to write the batch in it), and
each converts once. The run's files are in a temporary folder (prefix `litwik-eq-`) removed when the call ends.

What fails: the result for an item is None when Pandoc could not convert it (LaTeX it cannot read, which it writes as
text; XML that is not one equation element; an equation block holding several equations), and only that item is
affected. When there is no Pandoc, or a run fails, times out (180 s) or gives output that cannot be read, every item
of the batch is None. Nothing is raised.
"""

from __future__ import annotations

import html
import json
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
TIMEOUT = 180

_PARA = re.compile(r"<w:p(?:\s[^>]*)?/>|<w:p(?:\s[^>]*)?>.*?</w:p>", re.S)
_TEXT = re.compile(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>")
_MATH_PARA = re.compile(r"<m:oMathPara(?:\s[^>]*)?>.*?</m:oMathPara>|<m:oMathPara(?:\s[^>]*)?/>", re.S)
_MATH = re.compile(r"<m:oMath(?:\s[^>]*)?>.*?</m:oMath>|<m:oMath(?:\s[^>]*)?/>", re.S)
_DECL = re.compile(r"^\s*<\?xml[^>]*\?>\s*")

_CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                  '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                  '<Default Extension="xml" ContentType="application/xml"/>'
                  '<Override PartName="/word/document.xml" '
                  'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
         'Target="word/document.xml"/></Relationships>')


def _run(args: list[str], stdin: str | None = None) -> str | None:
    """Pandoc's standard output, or None when it could not be started, timed out or failed."""
    try:
        done = subprocess.run(args, input=stdin if stdin is not None else None, stdin=None if stdin is not None else subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    return done.stdout if done.returncode == 0 else None


def _api_version(pandoc: str) -> list | None:
    """The version of Pandoc's document tree (its JSON's `pandoc-api-version`)."""
    out = _run([pandoc, "--from", "markdown", "--to", "json"], "")
    try:
        version = json.loads(out)["pandoc-api-version"] if out is not None else None
    except (ValueError, TypeError, KeyError):
        return None
    return version if isinstance(version, list) else None


def _marker(paragraph: str) -> int | None:
    """The number i of a marker paragraph (its first text starts with `q{i}`), else None."""
    first = _TEXT.search(paragraph)
    m = re.match(r"q(\d+)(?!\d)", html.unescape(first.group(1))) if first else None
    return int(m.group(1)) if m else None


def to_omml(items: list[tuple[str, bool]], pandoc: str | None) -> list[str | None]:
    """Each (latex, display) as Word's OMML (`<m:oMath>…` in-line, `<m:oMathPara>…` display), or None where Pandoc
    could not convert it; every entry None without Pandoc or when a run fails."""
    out: list[str | None] = [None] * len(items)
    if not pandoc or not items:
        return out
    version = _api_version(pandoc)
    if version is None:
        return out
    blocks = [{"t": "Para", "c": [{"t": "Str", "c": f"q{i}"},
                                  {"t": "Math", "c": [{"t": "DisplayMath" if display else "InlineMath"}, latex]}]}
              for i, (latex, display) in enumerate(items)]
    doc = json.dumps({"pandoc-api-version": version, "meta": {}, "blocks": blocks}, ensure_ascii=False)
    with tempfile.TemporaryDirectory(prefix="litwik-eq-") as tmp:
        target = Path(tmp) / "equations.docx"
        if _run([pandoc, "--from", "json", "--to", "docx", "-o", str(target)], doc) is None:
            return out
        try:
            with zipfile.ZipFile(target) as z:
                xml = z.read("word/document.xml").decode("utf-8")
        except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError):
            return out
    # each item's paragraphs: from its marker paragraph through the one before the next marker (display math is the
    # paragraph after the marker, in-line math sits in it); markers are taken in order, so text cannot pose as one
    spans: list[list[str]] = []
    for paragraph in _PARA.findall(xml):
        if _marker(paragraph) == len(spans):
            spans.append([])
        if spans:
            spans[-1].append(paragraph)
    for i, span in enumerate(spans[:len(items)]):
        text = "".join(span)
        found = _MATH_PARA.search(text) or _MATH.search(text)
        out[i] = found.group(0) if found else None
    return out


def _element(xml: str) -> str | None:
    """The text of one `m:oMath` or `m:oMathPara` element (its XML declaration dropped), or None when it is not one, or
    is an equation block holding several equations. The prefixes m: and w: may be left undeclared (as to_omml()
    returns them)."""
    if not isinstance(xml, str):
        return None
    body = _DECL.sub("", xml, count=1)
    try:
        wrapper = ET.fromstring(f'<x xmlns:m="{M_NS}" xmlns:w="{W_NS}">{body}</x>')
    except ET.ParseError:
        return None
    if len(wrapper) != 1 or (wrapper.text or "").strip() or (wrapper[0].tail or "").strip():
        return None
    root = wrapper[0]
    if root.tag == f"{{{M_NS}}}oMathPara":
        if len(root.findall(f"{{{M_NS}}}oMath")) > 1:
            return None
    elif root.tag != f"{{{M_NS}}}oMath":
        return None
    return body.strip()


def _inlines(block) -> list:
    """Every inline node in a Pandoc JSON block, at any depth."""
    found, stack = [], [block]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("t") == "Math":
                found.append(node)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return found


def from_omml(xmls: list[str], pandoc: str | None) -> list[tuple[str, bool] | None]:
    """Each Word equation element (`m:oMath` or `m:oMathPara`, as XML text) as (latex, display), or None where it is
    not one equation or Pandoc could not read it; every entry None without Pandoc or when the run fails."""
    out: list[tuple[str, bool] | None] = [None] * len(xmls)
    if not pandoc:
        return out
    kept = [(i, el) for i, el in enumerate(map(_element, xmls)) if el is not None]
    if not kept:
        return out
    body = "".join(f"<w:p><w:r><w:t>q{i}</w:t></w:r>{el}</w:p>" for i, el in kept)
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:document xmlns:w="{W_NS}" xmlns:m="{M_NS}"><w:body>{body}</w:body></w:document>')
    with tempfile.TemporaryDirectory(prefix="litwik-eq-") as tmp:
        source = Path(tmp) / "equations.docx"
        with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", _CONTENT_TYPES)
            z.writestr("_rels/.rels", _RELS)
            z.writestr("word/document.xml", document)
        result = _run([pandoc, "--from", "docx", "--to", "json", str(source)])
    try:
        blocks = json.loads(result)["blocks"] if result is not None else None
    except (ValueError, TypeError, KeyError):
        return out
    if not isinstance(blocks, list):
        return out
    wanted = {i for i, _ in kept}
    for block in blocks:
        inlines = block.get("c") if isinstance(block, dict) and block.get("t") in ("Para", "Plain") else None
        first = inlines[0] if isinstance(inlines, list) and inlines else None
        m = re.fullmatch(r"q(\d+)", first.get("c", "")) if isinstance(first, dict) and first.get("t") == "Str" and isinstance(first.get("c"), str) else None
        i = int(m.group(1)) if m else None
        if i not in wanted:
            continue
        wanted.discard(i)
        maths = _inlines(inlines)
        try:
            kind, latex = maths[0]["c"] if len(maths) == 1 else (None, None)
            out[i] = (latex, kind.get("t") == "DisplayMath") if isinstance(latex, str) and isinstance(kind, dict) else None
        except (TypeError, ValueError, KeyError):
            out[i] = None
    return out
