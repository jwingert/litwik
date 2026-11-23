import type { JSX } from 'react';

/**
 * The litwik mark: the name drawn as a scroll, in one line weight. The capital L is the scroll's left side and its
 * foot the lower edge, which rolls up at the right. The K's stem is the right side and carries the upper edge back to
 * the roll at the upper left. "itwi" stands inside, and the dot of each i is a flame: lit, as in literature and as in
 * a lit wick. The lines take the current text colour; the flames take --flame.
 *
 * `weight` is the line's width in the drawing's own units (the drawing is 416 wide): heavier for a smaller mark.
 */
export function Logo({ weight = 6, label = 'litwik' }: { weight?: number; label?: string }): JSX.Element {
  return (
    <svg className="logo" role="img" aria-label={label} viewBox="52 32 416 246" fill="none" stroke="currentColor" strokeWidth={weight} strokeLinecap="round" strokeLinejoin="round">
      <g transform="translate(16 0) skewX(-8)">
        <path d="M392 236 V40 H70 a16 16 0 0 0 0 32 a8 8 0 0 0 0 -16" />
        <path d="M436 118 L392 178 L436 236" />
        <path d="M118 58 V270 H462 a16 16 0 0 0 0 -32 a8 8 0 0 0 0 16" />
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
