import type { JSX } from 'react';

/** How high the scroll's upper edge stands in the drawing (its lower edge is at 270; the letters stand on 236). */
const TOP = 40;

/** The drawing's box: from just left of the upper roll to just right of the lower one, and a little above the upper
    edge and below the lower one. */
const BOX = { x: 58, y: TOP - 5, width: 404, height: 280 - TOP };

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
        <path d={`M392 236 V${TOP} H70 a16 16 0 0 0 0 32 a8 8 0 0 0 0 -16`} />
        <path d="M436 118 L392 178 L436 236" />
        <path d={`M118 ${TOP + 18} V270 H462 a16 16 0 0 0 0 -32 a8 8 0 0 0 0 16`} />
        <path d="M170 176 V236" />
        <path d="M214 120 V236 M196 176 H234" />
        <path d="M250 176 L268 236 L286 190 L304 236 L322 176" />
        <path d="M354 176 V236" />
        <g stroke="var(--flame, #ffab1a)" strokeWidth={weight - 1}>
          <path d="M170 136 C171.5 142 178 145 178 152 A8 8 0 0 1 162 152 C162 145 168.5 142 170 136 Z" />
          <path d="M354 136 C355.5 142 362 145 362 152 A8 8 0 0 1 346 152 C346 145 352.5 142 354 136 Z" />
        </g>
      </g>
    </svg>
  );
}
