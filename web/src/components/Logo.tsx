import type { JSX } from 'react';

/** How high the scroll's upper edge stands in the drawing (its lower edge is at 270; the letters stand on 236, the t
    reaches up to 120). At 104 the edge is just above the letters: the L, the t and the K's arm are one height. */
const TOP = 104;

/** Where the L begins, a little under the upper edge. */
const L_TOP = TOP + 14;

/** Where the upper edge ends and rolls up. The roll stands as near the L (at 118) as the lower roll stands to the
    K's foot: 18 units between the roll's inner turn and the letter. */
const ROLL = 92;

/** The radius of a flame's round part. The flame stands on the height 160, above its i, and is three radii tall. */
const FLAME = 9.5;

/** The drawing's box: from just left of the upper roll to just right of the lower one, and a little above the upper
    edge and below the lower one. */
const BOX = { x: 69, y: TOP - 5, width: 396, height: 280 - TOP };

/** The outline of the flame over the i that stands at `x`: a point above, a round part below. */
function flame(x: number): string {
  const k = FLAME / 8; // (drawn first with a radius of 8: these are that drawing's measures)
  const y = 160 - FLAME;
  const n = (value: number): number => Math.round(value * 100) / 100;
  return (
    `M${x} ${n(y - 16 * k)} C${n(x + 1.5 * k)} ${n(y - 10 * k)} ${n(x + 8 * k)} ${n(y - 7 * k)} ${n(x + 8 * k)} ${y} ` +
    `A${FLAME} ${FLAME} 0 0 1 ${n(x - 8 * k)} ${y} C${n(x - 8 * k)} ${n(y - 7 * k)} ${n(x - 1.5 * k)} ${n(y - 10 * k)} ${x} ${n(y - 16 * k)} Z`
  );
}

/**
 * The litwik mark: the name drawn as a scroll, in one line weight. The capital L is the scroll's left side and its
 * foot the lower edge, which rolls up at the right. The K's stem is the right side and carries the upper edge back to
 * the roll at the upper left. "itwi" stands inside, and the dot of each i is a flame: lit, as in literature and as in
 * a lit wick. The lines take the current text colour; the flames take --flame.
 *
 * Sharpness. The mark is drawn on a grid of half pixels: at its natural size, the one it has in the rail, two units
 * of the drawing are one pixel. A line is 6 units wide, so 3 pixels, and the horizontal lines (the two edges, the bar
 * of the t) lie at even heights over an odd origin, so each fills three whole rows of pixels. Drawn at any other
 * size the same lines spread over four rows, two of them grey, and on a plain 1× screen the mark looks soft: it did
 * at 192 px. So when the drawing changes, keep TOP even and the box's width and height even, and let the stylesheet
 * leave the mark at its natural size. The leaning lines cannot lie on the grid; they stay smoothed.
 *
 * `weight` is the line's width in the drawing's units: 6 is three pixels at the natural size.
 */
export function Logo({ weight = 6, label = 'litwik' }: { weight?: number; label?: string }): JSX.Element {
  return (
    <svg
      className="logo"
      role="img"
      aria-label={label}
      width={BOX.width / 2}
      height={BOX.height / 2}
      viewBox={`${BOX.x} ${BOX.y} ${BOX.width} ${BOX.height}`}
      fill="none"
      stroke="currentColor"
      strokeWidth={weight}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <g transform="translate(16 0) skewX(-8)">
        <path d={`M392 236 V${TOP} H${ROLL} a16 16 0 0 0 0 32 a8 8 0 0 0 0 -16`} />
        <path d="M436 118 L392 178 L436 236" />
        <path d={`M118 ${L_TOP} V270 H462 a16 16 0 0 0 0 -32 a8 8 0 0 0 0 16`} />
        <path d="M170 176 V236" />
        <path d="M214 120 V236 M196 176 H234" />
        <path d="M250 176 L268 236 L286 190 L304 236 L322 176" />
        <path d="M354 176 V236" />
        <g stroke="var(--flame, #ffab1a)" strokeWidth={weight - 1}>
          <path d={flame(170)} />
          <path d={flame(354)} />
        </g>
      </g>
    </svg>
  );
}
