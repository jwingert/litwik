"""How large a picture stands in a document.

A picture comes into a document at its own size, as Word puts one in: its pixels at the resolution its file records
(96 DPI when it records none, or one no screen or printer uses). It is made smaller, keeping its shape, when it is
wider than the text or, with room for its caption, taller than the page's text. The editor keeps the result as the
figure's share of the text width (data-width); the Word file sets the picture at that share and holds its height
within the page the same way (docxwrite.py), as the editor does on screen (styles.css: --beside).

All lengths are in points.
"""
from __future__ import annotations

import math
from pathlib import Path

DEFAULT_DPI = 96.0
DPI_RANGE = (50.0, 1200.0)  # outside this the recorded resolution is taken to be wrong
CAPTION_ROOM = 72.0  # what is left under a picture for a short caption and the space around it: 6em of 12 pt, as the editor
SHARE_RANGE = (10, 100)  # percent of the text width: the editor's grip goes no narrower


def dpi_of(info: dict) -> float:
    """The resolution an image file records (Pillow's `info`), or 96 DPI."""
    try:
        dpi = float((info.get("dpi") or (DEFAULT_DPI, DEFAULT_DPI))[0] or DEFAULT_DPI)
    except (TypeError, ValueError, IndexError):
        return DEFAULT_DPI
    return dpi if DPI_RANGE[0] <= dpi <= DPI_RANGE[1] else DEFAULT_DPI


def natural_size(path: Path) -> tuple[float, float] | None:
    """A picture's own width and height in points, or None when Pillow cannot read it (an SVG, a broken file)."""
    try:
        from PIL import Image

        with Image.open(path) as im:
            px_w, px_h = im.size
            dpi = dpi_of(im.info)
    except Exception:  # noqa: BLE001 - an unreadable picture keeps the default size
        return None
    if px_w <= 0 or px_h <= 0:
        return None
    return px_w * 72 / dpi, px_h * 72 / dpi


def fit(width: float, height: float, text_width: float, room: float) -> tuple[float, float]:
    """`width` × `height` made smaller, keeping its shape, until it is no wider than `text_width` and no taller than
    `room`; a picture that already fits keeps its size."""
    if width <= 0 or height <= 0:
        return width, height
    scale = min(1.0, text_width / width, max(room, 1.0) / height)
    return width * scale, height * scale


def true_share(path: Path, text_width: float, text_height: float) -> int:
    """The share of the text width (percent) a picture takes at its own size, within the page with room for a
    caption; 100 when its size cannot be read."""
    size = natural_size(path)
    if size is None or text_width <= 0:
        return SHARE_RANGE[1]
    width, _ = fit(*size, text_width, text_height - CAPTION_ROOM)
    return int(min(SHARE_RANGE[1], max(SHARE_RANGE[0], round(width / text_width * 100))))


def caption_room(text: str, width: float, font_size: float, space_after: float) -> float:
    """Room to keep under a picture in the Word file for its caption and the space around it, as the editor keeps
    (styles.css: --beside): at least CAPTION_ROOM. The caption's height is an estimate, from its length at half an em
    a character and 1.2 lines; a little more than Word's own, so the two stay on one page."""
    chars = len(" ".join(text.split()))
    per_line = max(1.0, width / (0.5 * font_size))
    lines = math.ceil(chars / per_line) if chars else 0
    return max(CAPTION_ROOM, lines * font_size * 1.2 + 16 + space_after)
