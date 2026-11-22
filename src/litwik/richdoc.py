"""A document as the writer keeps it: draft.html, the HTML the app's editor writes. Standard library only.

The editor is what-you-see-is-what-you-get, so the file holds formatting as well as text, in plain HTML:

  <h1 data-id="b3k2">, <p data-id="..." style="text-align: justify; margin-left: 36pt; text-indent: 18pt;
      margin-top: 0pt; margin-bottom: 8pt; line-height: 1.5">       blocks; data-style="title" names a paragraph style
  <strong> <em> <u> <s> <sub> <sup> <a href> <code>
  <span style="font-family: Arial; font-size: 14pt; color: #c00000; background-color: #ffff00">
  <span data-cite="schneider-2014-corollary-discharge#p7;zhou-2014-scaling-down"></span>      a citation
  <figure data-id="..." data-width="80"><img src="figures/fig1.png"><figcaption>...</figcaption></figure>
  <ul> <ol> <li>, <table> <tr> <th> <td>, <blockquote>, <pre>, <hr>, <div data-page-break="true"></div>

Every block carries a `data-id` that stays with it while it is edited, which is what lets a reviewed Word copy be
matched back to the draft paragraph by paragraph (review.py).

This module reads that HTML into a small tree, writes it back, and gives the views other parts need: the blocks in
order (docxwrite.py), the text with citations as [@key#p7] (the sentence check, and what a chat agent reads), and
the citations in order. `from_markdown` turns an earlier Markdown draft into this form through Pandoc.
"""

from __future__ import annotations

import html
import re
import secrets
import subprocess
from html.parser import HTMLParser

VOID = {"br", "img", "hr", "col", "input", "meta", "link"}
BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "figure", "table", "hr", "blockquote", "ul", "ol", "li", "div"}
TEXT_BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "figcaption"}
IDENTIFIED = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "figure", "table"}
CITE_PART = re.compile(r"^(?P<key>[A-Za-z0-9](?:[A-Za-z0-9_:.-]*[A-Za-z0-9])?)(?:#(?P<pid>[A-Za-z0-9][A-Za-z0-9_.-]*))?$")
LENGTH = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(pt|px|cm|mm|in|em|rem|%)?\s*$")
TO_PT = {"pt": 1.0, "px": 0.75, "cm": 72 / 2.54, "mm": 72 / 25.4, "in": 72.0, "em": 12.0, "rem": 12.0, "": 1.0}


class Node:
    """An element: its tag, its attributes, and its children (elements and strings of text)."""

    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None, children: list | None = None):
        self.tag, self.attrs, self.children = tag, attrs or {}, children if children is not None else []

    def find(self, tag: str) -> list["Node"]:
        """Every descendant with this tag, in document order."""
        out = []
        for child in self.children:
            if isinstance(child, Node):
                if child.tag == tag:
                    out.append(child)
                out += child.find(tag)
        return out

    def walk(self):
        """Every descendant element, in document order."""
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.walk()

    def style(self) -> dict[str, str]:
        """The element's inline style as {property: value}."""
        out = {}
        for part in self.attrs.get("style", "").split(";"):
            name, sep, value = part.partition(":")
            if sep and name.strip():
                out[name.strip().lower()] = value.strip()
        return out

    def __repr__(self) -> str:
        return f"<{self.tag} {self.attrs} {len(self.children)} children>"


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("body")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: (v if v is not None else "") for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Node(tag, {k: (v if v is not None else "") for k, v in attrs}))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if data:
            self.stack[-1].children.append(data)


def parse(text: str) -> Node:
    """The document as a tree under a <body> root. Whitespace between blocks is dropped."""
    reader = _Reader()
    reader.feed(text)
    reader.close()

    def tidy(node: Node) -> None:
        holds_blocks = node.tag in ("body", "ul", "ol", "table", "tbody", "thead", "tr", "blockquote", "figure") or (
            node.tag in ("li", "td", "th", "div") and any(isinstance(c, Node) and c.tag in BLOCKS for c in node.children))
        if holds_blocks:
            node.children = [c for c in node.children if isinstance(c, Node) or c.strip()]
        for child in node.children:
            if isinstance(child, Node):
                tidy(child)

    tidy(reader.root)
    return reader.root


def serialize(node: Node, inner: bool = True) -> str:
    """The tree as HTML: the node's children (the default, for the root), or the node itself."""
    def out(n) -> str:
        if isinstance(n, str):
            return html.escape(n, quote=False)
        attrs = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in n.attrs.items())
        if n.tag in VOID:
            return f"<{n.tag}{attrs}>"
        return f"<{n.tag}{attrs}>{''.join(out(c) for c in n.children)}</{n.tag}>"

    if inner:
        return "".join(out(c) + ("\n" if isinstance(c, Node) and c.tag in BLOCKS else "") for c in node.children)
    return out(node)


def new_id() -> str:
    return "b" + secrets.token_hex(4)


def ensure_ids(root: Node) -> bool:
    """Give every block that lacks one a `data-id`, and a new one to a second block carrying the same id. Returns
    whether anything changed."""
    seen, changed = set(), False
    for node in root.walk():
        if node.tag in IDENTIFIED:
            current = node.attrs.get("data-id", "")
            if not re.fullmatch(r"[A-Za-z0-9]{1,32}", current) or current in seen:
                node.attrs["data-id"] = current = new_id()
                changed = True
            seen.add(current)
    return changed


def length_pt(value: str | None, default: float = 0.0) -> float:
    """A CSS length in points: '36pt', '1.27cm', '0.5in', '48px'."""
    m = LENGTH.match(value or "")
    if not m or m.group(2) == "%":
        return default
    return float(m.group(1)) * TO_PT[m.group(2) or ""]


# ------------------------------------------------------------------------------------------ citations
def cite_parts(value: str) -> list[tuple[str, str | None]]:
    """The citations in one `data-cite` value: [(key, passage part or None), ...]."""
    out = []
    for part in re.split(r"[;\s]+", value.strip()):
        m = CITE_PART.match(part.lstrip("@"))
        if m:
            out.append((m.group("key"), m.group("pid")))
    return out


def is_cite(node) -> bool:
    return isinstance(node, Node) and node.tag == "span" and "data-cite" in node.attrs


def citation_groups(root: Node) -> list[list[tuple[str, str | None]]]:
    """Each citation of the document, in order, as its list of (key, passage)."""
    return [parts for node in root.walk() if is_cite(node) and (parts := cite_parts(node.attrs["data-cite"]))]


def cite_markdown(parts: list[tuple[str, str | None]], passages: bool = True) -> str:
    return "[" + "; ".join(f"@{k}#{p}" if p and passages else f"@{k}" for k, p in parts) + "]"


# ------------------------------------------------------------------------------------------ text views
def inline_text(node, cite=None, marks: bool = False) -> str:
    """The text of inline content. `cite(parts)` gives what a citation reads as (default: [@key#p7]); with `marks`,
    bold and italic are written as Markdown."""
    if isinstance(node, str):
        return node
    if is_cite(node):
        parts = cite_parts(node.attrs["data-cite"])
        return (cite or cite_markdown)(parts) if parts else ""
    if node.tag == "br":
        return "\n"
    if node.tag == "img":
        return ""
    inner = "".join(inline_text(c, cite, marks) for c in node.children)
    if marks and inner.strip():
        if node.tag in ("strong", "b"):
            return f"**{inner}**"
        if node.tag in ("em", "i"):
            return f"*{inner}*"
        if node.tag == "code":
            return f"`{inner}`"
    return inner


def units(root: Node) -> list[dict]:
    """The blocks a reader sees, in order, each with its id, kind and inline content:
    {"id", "kind": heading | paragraph | list item | caption | code | cell, "level", "node"}. A table cell's and a
    list item's paragraphs are units of their own."""
    out = []

    def visit(node: Node, inside: str = "") -> None:
        for child in node.children:
            if not isinstance(child, Node):
                continue
            if child.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                out.append({"id": child.attrs.get("data-id", ""), "kind": "heading", "level": int(child.tag[1]), "node": child})
            elif child.tag == "p":
                kind = "list item" if inside == "li" else "cell" if inside == "cell" else "paragraph"
                out.append({"id": child.attrs.get("data-id", ""), "kind": kind, "level": 0, "node": child})
            elif child.tag == "pre":
                out.append({"id": child.attrs.get("data-id", ""), "kind": "code", "level": 0, "node": child})
            elif child.tag == "figure":
                for caption in child.find("figcaption"):
                    out.append({"id": child.attrs.get("data-id", ""), "kind": "caption", "level": 0, "node": caption})
            elif child.tag == "li":
                visit(child, "li")
            elif child.tag in ("td", "th"):
                visit(child, "cell")
            else:
                visit(child, inside)

    visit(root)
    return out


def to_markdown(root: Node, passages: bool = True) -> str:
    """The document as plain Markdown with [@key#p7] citations: what the sentence check works on and what an agent
    reads. Direct formatting (fonts, sizes, indents) has no place in it and is left out."""
    lines: list[str] = []

    def block(node: Node, prefix: str = "") -> None:
        for child in node.children:
            if not isinstance(child, Node):
                continue
            text = lambda n: " ".join(inline_text(n, lambda p: cite_markdown(p, passages), True).split())  # noqa: E731
            if child.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                lines.append(f"{'#' * int(child.tag[1])} {text(child)}")
            elif child.tag == "p":
                if text(child) or not prefix:
                    lines.append(prefix + text(child))
            elif child.tag in ("ul", "ol"):
                for n, item in enumerate((c for c in child.children if isinstance(c, Node) and c.tag == "li"), 1):
                    mark = f"{n}. " if child.tag == "ol" else "- "
                    first = len(lines)
                    block(item, prefix + "  ")
                    if len(lines) > first:
                        lines[first] = prefix + mark + lines[first].strip()
                    continue
            elif child.tag == "figure":
                img = next(iter(child.find("img")), None)
                caption = next(iter(child.find("figcaption")), None)
                lines.append(f"![{text(caption) if caption else ''}]({img.attrs.get('src', '') if img else ''})")
            elif child.tag == "table":
                for i, row in enumerate(child.find("tr")):
                    cells = [text(c).replace("|", "/") for c in row.children if isinstance(c, Node) and c.tag in ("td", "th")]
                    lines.append("| " + " | ".join(cells) + " |")
                    if i == 0:
                        lines.append("|" + "---|" * len(cells))
            elif child.tag == "pre":
                lines.append("```\n" + inline_text(child) + "\n```")
            elif child.tag == "blockquote":
                first = len(lines)
                block(child, prefix)
                lines[first:] = ["> " + line for line in lines[first:]]
            elif child.tag == "hr":
                lines.append("---")
            else:
                block(child, prefix)

    block(root)
    out, previous = [], ""
    for line in lines:  # blank lines between blocks, none inside a list or a table
        tight = (re.match(r"\s*([-*]|\d+\.) ", line) and re.match(r"\s*([-*]|\d+\.) ", previous)) or (line.startswith("|") and previous.startswith("|"))
        if out and not tight:
            out.append("")
        out.append(line)
        previous = line
    return "\n".join(out).strip() + "\n"


def plain_text(root: Node) -> str:
    return "\n".join(" ".join(inline_text(u["node"], lambda p: "").split()) for u in units(root))


# ------------------------------------------------------------------------------------------ from Markdown
def from_markdown(markdown: str, pandoc: str | None) -> str:
    """An earlier Markdown draft as draft.html. Pandoc does the conversion; without it, paragraphs and headings
    are carried over as plain text."""
    if pandoc:
        done = subprocess.run([pandoc, "--from", "markdown", "--to", "html", "--wrap=none"], input=markdown, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode == 0:
            root = parse(done.stdout)
            for node in list(root.walk()):
                if node.tag == "span" and "citation" in node.attrs.get("class", "").split():
                    keys = [k for k in node.attrs.get("data-cites", "").split() if CITE_PART.match(k)]
                    node.attrs, node.children = {"data-cite": ";".join(keys)}, []
                elif node.tag == "figcaption":
                    node.attrs.pop("aria-hidden", None)
                elif node.tag in ("h1", "h2", "h3", "h4", "h5", "h6", "div", "section"):
                    node.attrs.pop("id", None)
                    node.attrs.pop("class", None)
            ensure_ids(root)
            return serialize(root)
    parts = []
    for chunk in re.split(r"\n\s*\n", markdown):
        chunk = " ".join(chunk.split())
        if not chunk:
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", chunk)
        tag, text = (f"h{len(m.group(1))}", m.group(2)) if m else ("p", chunk)
        parts.append(f'<{tag} data-id="{new_id()}">{html.escape(text, quote=False)}</{tag}>')
    return "\n".join(parts) + "\n"


# ------------------------------------------------------------------------------------------ changing a block
def path_to(root: Node, block_id: str) -> list[Node] | None:
    """The elements from the root down to the block with this id, or None."""
    for child in root.children:
        if isinstance(child, Node):
            if child.attrs.get("data-id") == block_id:
                return [root, child]
            below = path_to(child, block_id)
            if below:
                return [root, *below]
    return None


def text_holder(block: Node) -> Node:
    """The element whose inline content is a block's text: a figure's caption, otherwise the block itself."""
    if block.tag == "figure":
        caption = next(iter(block.find("figcaption")), None)
        if caption is None:
            caption = Node("figcaption")
            block.children.append(caption)
        return caption
    return block


def insert_after(path: list[Node], new: Node) -> None:
    """Put a new paragraph after the block at the end of `path`: as a list item after a list item, otherwise as the
    next block."""
    block, parent = path[-1], path[-2]
    if parent.tag == "li" and len(path) >= 3:
        items = path[-3]
        items.children.insert(items.children.index(parent) + 1, Node("li", {}, [new]))
    else:
        parent.children.insert(parent.children.index(block) + 1, new)


def remove(path: list[Node]) -> None:
    """Take the block at the end of `path` out, with the list item and the list it leaves empty."""
    for depth in range(len(path) - 1, 0, -1):
        node, parent = path[depth], path[depth - 1]
        parent.children.remove(node)
        if parent.tag not in ("li", "ul", "ol") or any(isinstance(c, Node) for c in parent.children):
            break


def flatten(node: Node, marks: tuple = ()) -> list[tuple]:
    """A block's inline content as leaves in order: (a string, or a citation, picture or line break; the inline
    elements around it, outermost first, each as (tag, attributes))."""
    out = []
    for child in node.children:
        if isinstance(child, str) or is_cite(child) or child.tag in ("br", "img"):
            out.append((child, marks))
        else:
            out += flatten(child, marks + ((child.tag, tuple(child.attrs.items())),))
    return out


def rebuild(leaves: list[tuple]) -> list:
    """Inline content from leaves: neighbours that share formatting share its elements again."""
    def build(items: list[tuple], depth: int) -> list:
        out, i = [], 0
        while i < len(items):
            leaf, marks = items[i]
            if len(marks) <= depth:
                if isinstance(leaf, str) and out and isinstance(out[-1], str):
                    out[-1] += leaf
                else:
                    out.append(leaf)
                i += 1
                continue
            j = i
            while j < len(items) and len(items[j][1]) > depth and items[j][1][depth] == marks[depth]:
                j += 1
            out.append(Node(marks[depth][0], dict(marks[depth][1]), build(items[i:j], depth + 1)))
            i = j
        return out

    return build(leaves, 0)


def insert_inline(holder: Node, after: str, node: Node) -> bool:
    """Put an inline node (a citation) into a block, after the first place its text reads `after` (formatting
    aside), or, with no `after`, at the end of the block before its closing full stop. A space is put before it
    when the text does not already end in one. False when `after` is not in the block."""
    leaves = flatten(holder)
    text = "".join(leaf if isinstance(leaf, str) else "\ue000" for leaf, _ in leaves)
    words = after.split()
    if words:
        m = re.search(r"\s+".join(map(re.escape, words)), text)
        if not m:
            return False
        pos = m.end()
    else:
        stripped = text.rstrip()
        pos = len(stripped) - (1 if stripped.endswith((".", "!", "?")) else 0)
    gap = [(" ", ())] if pos > 0 and not text[pos - 1].isspace() else []
    out, seen, placed = [], 0, False
    for leaf, marks in leaves:
        size = len(leaf) if isinstance(leaf, str) else 1
        if placed or pos > seen + size:
            out.append((leaf, marks))
        elif isinstance(leaf, str):
            head, tail = leaf[:pos - seen], leaf[pos - seen:]
            out += ([(head, marks)] if head else []) + gap + [(node, ())] + ([(tail, marks)] if tail else [])
            placed = True
        else:
            out += [(leaf, marks)] if pos > seen else []
            out += gap + [(node, ())]
            out += [] if pos > seen else [(leaf, marks)]
            placed = True
        seen += size
    if not placed:
        out += gap + [(node, ())]
    holder.children = rebuild(out)
    return True
