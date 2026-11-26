import type { JSX } from 'react';

import { type BarState, fraction, type Stretch } from '../lib/layout';
import { Flame } from './Flame';

/**
 * How far a build or an update has come: one bar in stretches (draft, find, screen, index, pages, check), lit up to
 * where it is, with the stretch in hand glowing while it runs and the mark's flame burning where its light ends.
 * `compact` leaves the stretches' names out.
 */
export function BuildBar({ list, state, compact = false }: { list: Stretch[]; state: BarState; compact?: boolean }): JSX.Element {
  const percent = Math.round(fraction(list) * 100);
  // the stretch in hand always shows a little light, so that its glow has somewhere to be
  const lit = (s: Stretch): number => (s.state === 'done' ? 100 : s.state === 'now' ? Math.max(s.part * 100, 7) : s.part * 100);
  return (
    <div className={`bar bar--${state}${compact ? ' bar--compact' : ''}`}>
      <div className="bar__track" role="progressbar" aria-label="Progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        {list.map((s) => (
          <span key={s.id} className={`bar__seg is-${s.state}`} style={{ flexGrow: s.weight }}>
            <i style={{ width: `${lit(s)}%` }}>{state === 'running' && s.state === 'now' ? <Flame className="bar__flame" size={compact ? 17 : 23} /> : null}</i>
          </span>
        ))}
      </div>
      {compact ? null : (
        <div className="bar__names" aria-hidden="true">
          {list.map((s) => (
            <span key={s.id} className={`is-${s.state}`} style={{ flexGrow: s.weight }}>
              {s.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
