import type { JSX } from 'react';

import { FLAME, FLAME_BOX, FLAME_CORE } from '../lib/flame';
import { chooseTheme, useTheme } from '../lib/theme';

/**
 * The mark's flame by itself, the one drawn over each i of the name (lib/flame.ts). Lit, it is filled with --flame
 * around a paler core; out, it is its outline in the text colour. `size` is its height in pixels.
 */
export function Flame({ size = 16, lit = true, className = '' }: { size?: number; lit?: boolean; className?: string }): JSX.Element {
  return (
    <svg
      className={`flame${lit ? ' flame--lit' : ''}${className ? ` ${className}` : ''}`}
      width={Math.round(((size * FLAME_BOX.width) / FLAME_BOX.height) * 100) / 100}
      height={size}
      viewBox={`${FLAME_BOX.x} ${FLAME_BOX.y} ${FLAME_BOX.width} ${FLAME_BOX.height}`}
      aria-hidden="true"
      focusable="false"
    >
      <path className="flame__body" d={FLAME} />
      <path className="flame__core" d={FLAME_CORE} />
    </svg>
  );
}

/** The lamp in the top bar: a flame that is lit on the light ground. A click puts it out, and the lights with it. */
export function Lamp(): JSX.Element {
  const lit = useTheme() === 'light';
  return (
    <button type="button" className={`lamp${lit ? ' lamp--lit' : ''}`} role="switch" aria-checked={lit} aria-label="Lights" title={lit ? 'Lights out' : 'Lights on'} onClick={() => chooseTheme(lit ? 'dark' : 'light')}>
      <Flame size={21} lit={lit} />
    </button>
  );
}
