import type { JSX } from 'react';

import { barState, fraction, sentence, stretchLabel, stretches } from '../lib/layout';
import { BuildBar } from './BuildBar';
import { ErrorNote } from './common';
import type { Update } from './useUpdate';

/**
 * An update on the Database and Wiki pages: the bar while it runs, and, when it failed or was stopped, where and why.
 * Nothing is shown of an update that ended well.
 */
export function UpdateBar({ u, compact = false }: { u: Update; compact?: boolean }): JSX.Element | null {
  const page = u.data;
  if (!page) return u.error ? <ErrorNote error={u.error} /> : null;
  const state = barState(u.running, page.update);
  const failed = page.update?.failed ?? null;
  const list = stretches(page.progress, null, u.running);
  return (
    <>
      {state === 'idle' || state === 'done' ? null : (
        <div className="lean__progress">
          <BuildBar list={list} state={state} compact={compact} />
          <div className="lean__status">
            <span>{u.running ? (page.progress?.label ?? '') : state === 'failed' && failed ? '' : 'Stopped'}</span>
            <span className="lean__percent">{Math.round(fraction(list) * 100)}%</span>
          </div>
          {state === 'failed' && failed ? (
            <div className="lean__fail" role="alert">
              <b>{failed.line ? stretchLabel(failed.line) : failed.line_title}</b> {sentence(failed.reason)}
            </div>
          ) : null}
        </div>
      )}
      {u.error ? <ErrorNote error={u.error} /> : null}
    </>
  );
}
