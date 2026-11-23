"""The text of a passage as the search models see it: the passage with a line saying which paper it is from.

A paragraph of a paper rarely repeats what the paper is about, so "How much was power reduced during stimulation?"
matches every paper that stimulated something. With the paper's line in front (title, short citation, species, areas)
the same paragraph is found by a question that says which study is meant, and inside that paper the paragraphs compete
on the detail asked for instead of on who repeats the topic. Measured 2026-11-23 on 166 questions over 281 papers: the
right passage among the first five went from 78% to 90% (README, "Search at scale").

Only what is embedded, matched and reranked carries the line. What is stored and returned is the passage, verbatim.
"""

from __future__ import annotations

CONTEXT = "context-1"  # the text of vectors and of the full-text context column; a change means both are made again
CONTEXT_AREAS = 120    # characters of a paper's areas in its line: a whole list of areas would drown the title
EMBED_CHARS = 6000     # a passage's text in its vector; the longest legends go on for tens of thousands of characters
WINDOW, OVERLAP, WINDOWS = 2000, 200, 4  # characters: a long passage is reranked in at most four overlapping pieces


def _bare(field: str | None) -> str:
    """A frontmatter list as plain words: '[mouse, rat]' -> 'mouse, rat'."""
    return " ".join((field or "").strip().strip("[]").replace('"', "").split())


def paper_context(title: str, cite: str, species: str = "", areas: str = "") -> str:
    """A paper in one line: 'Title (Author et al. 2014; mouse; A1, M2)'."""
    named = _bare(areas)
    if len(named) > CONTEXT_AREAS:  # cut between areas, not inside one
        named = named[:CONTEXT_AREAS].rsplit(",", 1)[0].strip()
    inner = "; ".join(x for x in ((cite or "").strip(), _bare(species), named) if x)
    return " ".join(f"{(title or '').strip()} ({inner})".split()) if inner else " ".join((title or "").split())


def _heading(section: str | None, label: str | None) -> str:
    """'Results > Sounds: Figure 2. ' before a passage's text."""
    head = f"{label}. " if label else ""
    return f"{section}: {head}" if section else head


def embed_text(row, context: str = "") -> str:
    """What is embedded for a passage (a row with section, label and text)."""
    text = _heading(row["section"], row["label"]) + row["text"]
    return (f"{context}. {text}" if context else text)[:EMBED_CHARS]


def rerank_texts(row, context: str = "") -> list[str]:
    """What the reranker reads for a passage: one text, or a few overlapping pieces of a long one, each with the
    paper's line and the passage's heading. A passage's relevance is its best piece's, so a long legend is judged by
    the panel that answers and no passage asks for more than a few hundred tokens at a time."""
    head = (f"{context}. " if context else "") + _heading(row["section"], row["label"])
    text = row["text"]
    if len(text) <= WINDOW + OVERLAP:
        return [head + text]
    pieces, start = [], 0
    while start < len(text) and len(pieces) < WINDOWS:
        end = start + WINDOW
        if end < len(text):  # end between words
            cut = text.rfind(" ", start + WINDOW // 2, end)
            end = cut if cut > 0 else end
        pieces.append(head + text[start:end])
        if end >= len(text):
            break
        start = max(end - OVERLAP, start + 1)
        space = text.find(" ", start, end)
        start = space + 1 if space > 0 else start
    return pieces

