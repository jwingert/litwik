"""Tests for the batch conversion between LaTeX and Word's equations (equations.py), and for the writer's equation
palette (web/src/lib/equationPalette.json), each entry of which Pandoc must be able to convert.
Run:  litwik's Python:  python tests/test_equations.py
Needs Pandoc (programs.pandoc(): on PATH, or litwik's own); a missing Pandoc fails the script. Exit code 0 when every
check passes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from litwik import equations, programs  # noqa: E402

PALETTE = Path(__file__).resolve().parents[1] / "web" / "src" / "lib" / "equationPalette.json"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


PANDOC = programs.pandoc()
check(PANDOC, f"Pandoc is found ({PANDOC})")
GOOD: list = []


def test_to_omml_inline_and_display() -> None:
    out = equations.to_omml([("\\frac{a}{b}", False), ("\\sum_i x_i", True)], PANDOC)
    check(len(out) == 2 and isinstance(out[0], str) and out[0].startswith("<m:oMath>"), f"an in-line equation becomes <m:oMath> ({str(out[0])[:40]})")
    check(len(out) == 2 and isinstance(out[1], str) and out[1].startswith("<m:oMathPara>"), f"a display equation becomes <m:oMathPara> ({str(out[1])[:40]})")
    GOOD[:] = out


def test_bad_latex_alone() -> None:
    out = equations.to_omml([("a", False), ("\\frac{a}{", False), ("b", True)], PANDOC)
    check(len(out) == 3 and isinstance(out[0], str) and out[1] is None and isinstance(out[2], str),
          f"LaTeX Pandoc cannot convert is None, and only it ({[None if x is None else x[:14] for x in out]})")


def test_from_omml_round_trip() -> None:
    out = equations.from_omml(list(GOOD), PANDOC) if len(GOOD) == 2 and all(GOOD) else None
    check(out == [("\\frac{a}{b}", False), ("\\sum_{i}^{}x_{i}", True)], f"Word's equations come back as LaTeX ({out})")


def test_from_omml_refuses() -> None:
    good = GOOD[0] if GOOD and GOOD[0] else "<m:oMath/>"
    two = (f'<m:oMathPara xmlns:m="{M}"><m:oMath><m:r><m:t>a</m:t></m:r></m:oMath>'
           f'<m:oMath><m:r><m:t>b</m:t></m:r></m:oMath></m:oMathPara>')
    out = equations.from_omml(["<m:oMath", good, two], PANDOC)
    check(out == [None, ("\\frac{a}{b}", False), None], f"broken XML and a block of two equations are None, the good one comes back ({out})")


def test_no_pandoc() -> None:
    check(equations.to_omml([("x", False)], None) == [None], "without Pandoc to_omml gives None")
    good = GOOD[0] if GOOD and GOOD[0] else "<m:oMath/>"
    check(equations.from_omml([good], None) == [None], "without Pandoc from_omml gives None")


def test_palette_converts() -> None:
    groups = json.loads(PALETTE.read_text(encoding="utf-8"))
    items = [item for group in groups for item in group["items"]]
    check(len(items) == 58, f"the palette holds 58 items ({len(items)})")
    check(all(isinstance(g["group"], str) and all(isinstance(i["label"], str) and isinstance(i["latex"], str) for i in g["items"]) for g in groups),
          "every palette group and item has its fields")
    out = equations.to_omml([(item["latex"].replace("\\placeholder{}", "x"), False) for item in items], PANDOC)
    bad = [item["latex"] for item, o in zip(items, out) if o is None]
    check(len(out) == len(items) and not bad, f"Pandoc converts every palette item ({bad})")


if PANDOC:
    for test in (test_to_omml_inline_and_display, test_bad_latex_alone, test_from_omml_round_trip, test_from_omml_refuses, test_no_pandoc,
                 test_palette_converts):
        print(f"== {test.__name__}")
        test()

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
sys.exit(0 if passed == len(RESULTS) else 1)
